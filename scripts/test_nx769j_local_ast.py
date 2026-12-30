"""Replay local assertion publication and stock fallback with a simulated CPU word."""
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdatomic.h>
#define NX769J_RESIDENT_IO 1
#define MACH_ASSERT 1
#define __ARM_FEATURE_ATOMICS 1
#define __arm64__ 1
#define DAIF_ALL 0x3c0u
#define DAIF_DEBUGF 0x200u
#define AST_DEBUG_ASSERT 0x800000u
#define URGENT 4u
typedef unsigned ast_t;
typedef unsigned spl_t;
typedef struct { unsigned ast, rwlock_count; } *thread_t;
static struct {unsigned depth, irq, calls, pins, checks, stores; } state;
static unsigned cpu, inject, change;
static _Atomic unsigned pending[2];
static thread_t self;
static thread_t current_thread(void) {return self;}
static unsigned thread_ast_peek(thread_t t,unsigned m) {return t->ast & m;}
static void thread_ast_set(thread_t t,unsigned m) {t->ast|=m;}
#define thread_ast_get(t) ((t)->ast)
static unsigned ast_peek(unsigned m) {return pending[cpu]&m;}
#define __builtin_arm_rsr64(x) (state.irq)
#if NX769J_AST_LOCAL
static void disable_preemption(void) {
    assert(state.irq==DAIF_DEBUGF);
    if(!state.depth && (change&1)) {
        cpu=1;
        pending[1]|=self->ast;
    }
    if(change&2)self->ast|=0x40;
    ++state.depth;
    ++state.pins;
}
static void enable_preemption(void) {
    assert(state.depth>0);
    if(!--state.depth && (pending[cpu]&URGENT))++state.checks;
}
static _Atomic unsigned *ast_pending(void) {
    assert(state.depth && state.irq==DAIF_DEBUGF);
    return &pending[cpu];
}
static void merge(_Atomic unsigned *p,unsigned mask) {
    assert(p==&pending[cpu] && state.depth && mask==AST_DEBUG_ASSERT);
    ++state.stores;
    // An interrupt before or after the LSE instruction must retain both bits.
    if(inject==1)*p|=0x400;
    atomic_fetch_or_explicit(p,mask,memory_order_relaxed);
    if(inject==2)*p|=0x400;
}
#define os_atomic_or(p,m,order) merge(p,m)
#endif
static unsigned splsched(void) {
    ++state.calls;
    unsigned prev=state.irq;
    state.irq|=DAIF_ALL;
    return prev;
}
static void ast_propagate(thread_t t) {
    assert(state.irq==DAIF_ALL);
    pending[cpu]|=t->ast;
}
static void splx(unsigned prev) {
    state.irq=prev;
    if(prev==DAIF_DEBUGF && !state.depth && (pending[cpu]&URGENT))++state.checks;
}
@CODE@
int main(void) {
    unsigned cases=0;
    for(unsigned d=0;d<2;d++)for(unsigned mask=0;mask<16;mask++)
    for(unsigned locks=0;locks<3;locks++)for(unsigned mixed=0;mixed<2;mixed++)
    for(unsigned urgent=0;urgent<2;urgent++)for(inject=0;inject<3;inject++)
    for(change=0;change<4;change++) {
        const unsigned flags=mask<<6;
        state=(__typeof__(state)){.depth=d,.irq=flags};
        __typeof__(*self) t={mixed?0x20u:0u,locks};
        self=&t; cpu=0;
        pending[0]=0x1000u|(urgent?URGENT:0);
        pending[1]=0x2000u|(urgent?URGENT:0);
        act_set_debug_assert();
        bool pin=NX769J_AST_LOCAL && flags==DAIF_DEBUGF;
        bool fast=pin && locks==1 && !mixed && !(change&2);
        assert(state.pins==pin && state.stores==fast && state.calls==!fast);
        assert(state.depth==d && state.irq==flags && (t.ast&AST_DEBUG_ASSERT));
        assert((pending[cpu]&t.ast)==t.ast);
        assert((pending[0]&0x1000) && (pending[1]&0x2000));
        assert(!(pending[cpu^1]&AST_DEBUG_ASSERT));
        assert(!fast || !inject || (pending[cpu]&0x400));
        assert(!urgent || d || flags!=DAIF_DEBUGF || state.checks);
        unsigned calls=state.calls, stores=state.stores;
        act_set_debug_assert();
        assert(state.calls==calls && state.stores==stores);
        ++cases;
    }
    printf("AST_LOCAL=%d %u cases\n", NX769J_AST_LOCAL, cases);
}
"""


class Ast(unittest.TestCase):
    def test_selector(self):
        enabled = runpy.run_path(str(ROOT/'scripts/build-nx769j-resident-objects.py'))['ast_local_enabled']
        cfg = dict(NX769J_AST_LOCAL='1', UNIXNU_IPSW_BUILD='24A446',
                   UNIXNU_XNU_ARCH='arm64e', XNU_RESIDENT_IO='1')
        self.assertFalse(enabled({}))
        self.assertTrue(enabled(cfg))
        for key in cfg:
            with self.subTest(key=key), self.assertRaises(ValueError):
                enabled(dict(cfg, **{key:'other'}))

    @unittest.skipUnless(os.getenv('NX769J_XNU_WORK'), 'requires the patched XNU tree')
    def test_local_and_fallback(self):
        source = (Path(os.environ['NX769J_XNU_WORK'])/'osfmk/kern/thread_act.c').read_text()
        start = source.index('#if defined(NX769J_AST_LOCAL)')
        end = source.index('\n}',source.index('void\nact_set_debug_assert(void)',start))+2
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            for inc in ('arm64/proc_reg.h','kern/cpu_data.h'):
                (path/inc).parent.mkdir(exist_ok=True)
                (path/inc).touch()
            for mode in (0,1):
                exe = path/'ast'
                subprocess.run([os.getenv('CC','cc'),'-std=gnu11','-O2','-Wall','-Wextra',
                                '-Werror','-UNDEBUG',*shlex.split(os.getenv('CFLAGS','')),
                                '-I',path,'-DNX769J_AST_LOCAL='+str(mode),'-x','c','-','-o',exe],
                               input=HARNESS.replace('@CODE@',source[start:end]),text=True,
                               check=True,timeout=20)
                subprocess.run([exe],check=True,timeout=10)


if __name__ == '__main__':
    unittest.main()
