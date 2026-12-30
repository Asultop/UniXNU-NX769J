"""Replay XNU's 24A446 metadata reference, flush, drain and detach paths."""
import json
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch

BUILD = runpy.run_path(str(Path(__file__).with_name('build-nx769j-resident-objects.py')))
VM = BUILD['RECLAIM']
XNU = os.getenv('NX769J_XNU_WORK')
ENV = dict(NX769J_VM_RECLAIM_RELEASE='1', XNU_RESIDENT_IO='1', UNIXNU_IPSW_BUILD='24A446',
           UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0')

# Use the original C functions. Model one task reference, the map retained
# by the metadata, the gate and a scripted stream of reclaim_chunk results.
HOST = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#define KDBG(...)
#define DTRACE_VM2(...)
#define vmdr_log_debug(...)
#define MIN(x,y) ((x)<(y)?(x):(y))
#define TASK_NULL NULL
typedef int kern_return_t;
typedef unsigned mach_vm_reclaim_count_t, vm_deferred_reclamation_options_t;
enum {KERN_SUCCESS=0, KERN_INVALID_ARGUMENT=4, KERN_FAILURE=5,
      KERN_ABORTED=14, KERN_INVALID_TASK=16, kReclaimChunkSize=16};
typedef struct task *task_t;
typedef struct metadata {
    unsigned vdrm_refcnt;
    uint64_t vdrm_kernel_bytes_reclaimed;
    task_t vdrm_task;
    bool vdrm_is_registered;
} *vm_deferred_reclamation_metadata_t;
static struct task {
    bool active,halting;
    vm_deferred_reclamation_metadata_t deferred_reclamation_metadata;
} task;
static struct metadata buffer;
static unsigned retained,released,freed,maps,owned,turns,drop_at,chunk,scenarios;
static bool task_locked,meta_locked,reclaim_buffers_lock;
static struct event {unsigned entries; int result;} events[4];
#define task_is_active(t) ((t)->active)
#define task_is_halting(t) ((t)->halting)
static void lck_mtx_lock(bool *lock) {assert(!*lock);*lock=true;}
static void lck_mtx_unlock(bool *lock) {assert(*lock);*lock=false;}
#define task_lock(t) lck_mtx_lock(&task_locked)
#define task_unlock(t) lck_mtx_unlock(&task_locked)
#define vmdr_metadata_lock(m) lck_mtx_lock(&meta_locked)
#define vmdr_metadata_unlock(m) lck_mtx_unlock(&meta_locked)
#define assert3p(a,op,b) assert((a) op (b))
static void os_ref_retain(unsigned *ref) {assert(task_locked && *ref);++retained;++*ref;}
static unsigned os_ref_release(unsigned *ref) {
    assert(!task_locked && !meta_locked && !reclaim_buffers_lock && *ref);
    ++released;return --*ref;
}
static void vmdr_metadata_free(struct metadata *m) {
    assert(!m->vdrm_task && !m->vdrm_is_registered && !owned && !m->vdrm_refcnt);
    assert(!freed && maps==1);++freed;--maps;
}
static void vmdr_list_remove_locked(struct metadata *m) {
    assert(reclaim_buffers_lock && m->vdrm_is_registered);
    m->vdrm_is_registered=false;
}
@LIFETIME@
static void detach(void) {
    assert(task.deferred_reclamation_metadata==&buffer);
    task.active=false;
    vm_deferred_reclamation_buffer_deallocate(&buffer);
    task.deferred_reclamation_metadata=NULL;
}
static void vmdr_metadata_own(struct metadata *m) {
    assert(!owned && !task_locked && m->vdrm_refcnt && maps);++owned;
}
static void vmdr_metadata_disown(struct metadata *m) {
    assert(owned==1 && m->vdrm_refcnt && maps);
    --owned;
    if (++turns==drop_at) detach();
}
static uint64_t mach_absolute_time(void) {return 700;}
static uint64_t vmdr_sampling_period_for_ring(struct metadata *m) {
    assert(owned && m->vdrm_refcnt);return 30;
}
static int reclaim_chunk(struct metadata *m,size_t limit,size_t *bytes,unsigned n,unsigned *count) {
    assert(owned && m->vdrm_refcnt && limit==UINT64_MAX && n<=16 && chunk<4);
    struct event e=events[chunk++];assert(e.entries<=n);
    *count=e.entries;*bytes=e.entries*4096;return e.result;
}
static int vmdr_drain(struct metadata *m,size_t *bytes,unsigned options) {
    assert(owned && m->vdrm_refcnt==2 && !options);
    *bytes=8192;return events[0].result;
}
// The stock zero-count path relies on the kernel's explicit auto-init flag.
// GCC still warns about kr for that path even under auto-init.
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wmaybe-uninitialized"
#endif
@OPERATIONS@
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC diagnostic pop
#endif
static void reset(void) {
    assert(!task_locked && !meta_locked && !reclaim_buffers_lock && !owned);
    maps=1;retained=released=freed=turns=chunk=drop_at=0;
    buffer=(struct metadata){1,123,&task,true};
    task=(struct task){true,false,&buffer};
    ++scenarios;
}
static void finish(unsigned expected) {
    if (task.deferred_reclamation_metadata) detach();
    assert(buffer.vdrm_refcnt==expected && maps==!!expected && freed==!expected);
    assert(1+retained==released+expected && !owned && !meta_locked && !task_locked);
}
static void flush(unsigned n,unsigned count,int kr,unsigned gates,unsigned drop) {
    reset();drop_at=drop;
    size_t bytes=0;uint64_t deadline=0;
    assert(vm_deferred_reclamation_buffer_flush_internal(&task,n,&bytes,&deadline)==kr);
    assert(bytes==count*4096+123 && deadline==730 && !buffer.vdrm_kernel_bytes_reclaimed);
    assert(turns==gates && retained==1);
    finish(!FIXED);
}
int main(void) {
    for (unsigned i=0;i<3;++i) {
        reset();
        if (!i) task.active=false;
        if (i==1) task.halting=true;
        if (i==2) detach(),task.active=true;
        size_t bytes=9;uint64_t deadline=11;
        int kr=vm_deferred_reclamation_buffer_flush_internal(&task,1,&bytes,&deadline);
        assert(kr==(i?KERN_INVALID_ARGUMENT:KERN_INVALID_TASK));
        assert(!retained && !turns && bytes==9 && deadline==11);
        finish(0);
    }
    flush(0,0,KERN_SUCCESS,1,0); // same auto-init mode as the kernel recipe
    flush(1,0,KERN_SUCCESS,1,0);
    events[0]=(struct event){16,0};events[1]=(struct event){1,0};
    flush(17,17,0,1,0);
    flush(17,17,0,1,1); // task drops its reference during the final handoff
    events[0]=(struct event){0,KERN_FAILURE};
    flush(1,0,KERN_FAILURE,1,0);
    events[0]=(struct event){1,KERN_FAILURE};
    flush(2,1,KERN_FAILURE,1,0);
    events[0]=(struct event){0,KERN_ABORTED};
    flush(2,0,KERN_ABORTED,1,0);
    events[0]=(struct event){1,KERN_ABORTED};
    flush(2,2,0,2,0);
    flush(2,2,0,2,1); // keep the borrowed lifetime across the retry
    events[1]=(struct event){0,KERN_FAILURE};
    flush(2,1,KERN_FAILURE,2,1);
    reset();events[0]=(struct event){1,0};
    for (unsigned i=0;i<1024;++i) {
        size_t bytes=0;uint64_t deadline=0;
        chunk=0;
        assert(!vm_deferred_reclamation_buffer_flush_internal(&task,1,&bytes,&deadline));
        assert(bytes==4096+(i?0:123) && deadline==730 && maps==1);
    }
    finish(FIXED?0:1024);
    printf("fixed=%d after 1024 flushes and detach refs=%u maps=%u\n",FIXED,buffer.vdrm_refcnt,maps);
    for(int error=0;error<=1;++error) {
        reset();events[0].result=error;
        assert(vm_deferred_reclamation_task_drain(&task,0)==error);
        assert(buffer.vdrm_kernel_bytes_reclaimed==8192+123 && retained==1 && released==1);
        finish(0);
    }
    printf("PASS fixed=%d scenarios=%u\n",FIXED,scenarios);
}
'''


def function(text, name):
    start = text.rindex('\n', 0, text.index('\n' + name + '(')) + 1
    return text[start:text.index('\n}', start) + 2]


class Reclaim(unittest.TestCase):
    def test_selection(self):
        self.assertFalse(VM['enabled']({}))
        self.assertFalse(VM['enabled'](dict(ENV, NX769J_VM_RECLAIM_RELEASE='0')))
        self.assertTrue(VM['enabled'](ENV))
        for key in ENV:
            with self.subTest(key=key), self.assertRaises(ValueError):
                VM['enabled']({**ENV, key: 'other'})

    def test_reject_unrecognized_source(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            src = work / 'other.c'
            src.write_bytes(b'updated')
            with self.assertRaises(ValueError):
                VM['stage'](src, work)
            self.assertFalse((work / 'vm_reclaim.c').exists())

    @unittest.skipUnless(XNU, 'set NX769J_XNU_WORK to the selected XNU tree')
    @patch.dict(os.environ, ENV, clear=True)
    def test_private_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            tree = Path(temp)
            out = tree / 'objects'
            out.mkdir()
            original = tree / '.cache/xnu-work/osfmk/vm/vm_reclaim.c'
            original.parent.mkdir(parents=True)
            original.write_bytes((Path(XNU) / 'osfmk/vm/vm_reclaim.c').read_bytes())
            private = VM['stage'](original, out)
            recipe = tree / BUILD['OBJECT_ROOT'] / 'osfmk/DEVELOPMENT/vm_reclaim.o.json'
            recipe.parent.mkdir(parents=True)
            args = ['cc', '-xc', str(original), '-o', 'vm_reclaim.o', '--target=arm64e-apple-ios27.0',
                    '-ftrivial-auto-var-init=zero', '-D', 'CONFIG_DEFERRED_RECLAIM', '-DNX769J_RESIDENT_IO=1']
            record = dict(arguments=args, file=str(original))
            recipe.write_text(json.dumps(record))
            obj = out / 'vm_reclaim.o'
            obj.write_bytes(b'fixture')
            digest = BUILD['digest']
            detail = dict(cmd=BUILD['compile_command'](record, private, obj), sha256=digest(obj),
                          source_sha256=digest(private), recipe_sha256=digest(recipe))
            receipt = out / 'vm_reclaim.json'
            receipt.write_text(json.dumps(detail))
            inputs = dict(base_sha256=digest(original), source_sha256=digest(private), recipe_sha256=digest(recipe))
            verify = BUILD['verify_reclaim']
            info = dict(vm_reclaim_inputs=inputs)
            with patch.dict(VM, audit=lambda p: self.assertEqual(p, obj)):
                verify(tree, out, info)
                for key in inputs:
                    with self.subTest(key=key), self.assertRaises(ValueError):
                        verify(tree, out, dict(vm_reclaim_inputs={**inputs, key: 'changed'}))
                for key in detail:
                    bad = args if key == 'cmd' else 'changed'
                    receipt.write_text(json.dumps({**detail, key: bad}))
                    with self.subTest(key=key), self.assertRaises(ValueError):
                        verify(tree, out, info)
                receipt.write_text(json.dumps(detail))
                for path in (original, recipe, obj):
                    data = path.read_bytes()
                    path.write_bytes(data + b' ')
                    with self.subTest(path=path.name), self.assertRaises(ValueError):
                        verify(tree, out, info)
                    path.write_bytes(data)
            with patch.dict(os.environ, NX769J_VM_RECLAIM_RELEASE='0'), self.assertRaises(ValueError):
                BUILD['compile_command'](record, private, obj)

    @unittest.skipUnless(XNU, 'set NX769J_XNU_WORK to the selected XNU tree')
    def test_lifetime(self):
        src = Path(XNU) / 'osfmk/vm/vm_reclaim.c'
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            staged = VM['stage'](src, work)
            with self.assertRaises(FileExistsError):
                VM['stage'](src, work)
            with self.assertRaises(ValueError):
                VM['stage'](staged, work)
            self.assertEqual(BUILD['digest'](src), VM['ORIGINAL'])
            self.assertEqual(BUILD['digest'](staged), VM['FIXED'])
            for fixed, source in enumerate((src, staged)):
                code = source.read_text()
                lifetime = ('vmdr_metadata_retain', 'vmdr_metadata_release',
                            'vm_deferred_reclamation_buffer_deallocate', 'vmdr_acquire_task_metadata')
                operations = ('vm_deferred_reclamation_buffer_flush_internal', 'vm_deferred_reclamation_task_drain')
                test = HOST.replace('@LIFETIME@', '\n'.join(function(code, name) for name in lifetime))
                test = test.replace('@OPERATIONS@', '\n'.join(function(code, name) for name in operations))
                exe = work / ('test' + str(fixed))
                subprocess.run([os.getenv('CC', 'cc'), '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                                '-ftrivial-auto-var-init=zero', *shlex.split(os.getenv('CFLAGS', '')),
                                '-UNDEBUG', '-DFIXED=' + str(fixed), '-x', 'c', '-', '-o', exe],
                               input=test, text=True, check=True, timeout=30)
                subprocess.run([exe], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
