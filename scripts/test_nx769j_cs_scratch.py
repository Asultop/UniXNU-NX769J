"""Test direct boot scan scratch eligibility, lifetime and failure cleanup.

NX769J_ROOT_TREE selects the resolved 24A446 tree. NX769J_REFERENCE selects
the pinned NX789J APFS checkout. Set CXXFLAGS for C and C++ sanitizers.
"""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
STORAGE = HERE.parent / 'package/storage'
PAIR = runpy.run_path(str(HERE / 'test_nx769j_root_verify_pair.py'))
APFS = runpy.run_path(str(HERE / 'build-nx769j-resident-apfs.py'))
UFS = runpy.run_path(str(HERE / 'build-nx769j-sheng-ufs.py'))
REF = Path(os.getenv('NX769J_REFERENCE', HERE.parent / '3rds/nx789j-hakios-ios26'))
TREE = os.getenv('NX769J_ROOT_TREE')
ENV = dict(NX769J_CS_SCRATCH='1', NX769J_CS_DIRECT_READ='1', UNIXNU_IPSW_BUILD='24A446',
           UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0', XNU_RESIDENT_IO='1',
           NX769J_APFS_APP_ALIAS='1', NX769J_CS_POOL='1', NX769J_CS_PIPELINE='1',
           NX769J_APFS_BOOT_QUARTERS='1', NX769J_UFS_ROOT_PAIR='1',
           NX769J_ROOT_VERIFY_PAIR='1', NX769J_RESIDENT_SHA2='1')


STUBS = r'''
#include <pthread.h>
#define NX769J_CS_DIRECT_READ 1
#define NX769J_CS_SCRATCH 1
#define NX_CS_DIRECT_BYTES (1024u*1024u)
#define current_thread() pthread_self()
static struct {uintptr_t thread; unsigned nested;uint8_t *dst;} nx_cs_read;
extern "C" {
#include "Nx769jCsScratch.inc"
}
'''

CASES = r'''
static constexpr unsigned chunk=1024*1024;
alignas(page) static uint8_t dst[chunk],stage[chunk];
static uint64_t open_scope(uint64_t offset) {
    nx_cs_read.thread=(uintptr_t)pthread_self();
    const auto gen=nx_cs_arm(dst,stage);
    uint8_t *tmp=nullptr;
    assert(gen && nx769j_cs_workspace(dst,offset,&tmp)==gen && tmp==stage);
    assert(!nx769j_cs_workspace(dst,offset,&tmp));
    return gen;
}
static void guard_cases() {
    nx_cs_read.thread=(uintptr_t)pthread_self();
    assert(!nx_cs_arm(nullptr,stage));
    assert(!nx_cs_arm(dst,dst));
    assert(!nx_cs_arm(dst,stage+1));
    assert(!nx_cs_arm(dst,dst+page));
    nx_cs_read.nested=1;assert(!nx_cs_arm(dst,stage));nx_cs_read.nested=0;
    nx_cs_read.dst=dst;assert(!nx_cs_arm(dst,stage));nx_cs_read.dst=nullptr;
    uint8_t *tmp=nullptr;
    auto gen=nx_cs_arm(dst,stage);
    assert(gen && !nx_cs_arm(dst,stage));
    assert(!nx769j_cs_workspace(dst+1,0,&tmp));
    assert(!nx769j_cs_workspace(dst,1,&tmp));
    assert(!nx769j_cs_workspace(dst,UINT64_MAX-4095,&tmp));
    assert(nx769j_cs_workspace(dst,0,&tmp)==gen && tmp==stage);
    assert(!nx769j_cs_enter(gen,4,dst,stage,0));
    assert(!nx769j_cs_enter(gen+1,0,dst,stage,0));
    assert(!nx769j_cs_enter(gen,1,dst,stage,0));
    assert(!nx769j_cs_enter(gen,0,dst+page,stage,0));
    assert(!nx769j_cs_enter(gen,0,dst,stage+page,0));
    assert(!nx769j_cs_enter(gen,0,dst,stage,page));
    assert(nx769j_cs_enter(gen,0,dst,stage,0));
    assert(!nx769j_cs_enter(gen,1,dst+quarter,stage+quarter,quarter));
    assert(!nx769j_cs_borrow(dst+page,0) && !nx769j_cs_borrow(dst,page));
    nx_cs_read.nested=1;
    assert(!nx769j_cs_borrow(dst,0) && !nx769j_cs_leave(gen,0,dst,stage,0));
    nx_cs_read.nested=0;
    nx_cs_slice[0].generation++;assert(!nx769j_cs_borrow(dst,0));nx_cs_slice[0].generation--;
    nx_cs_slice[0].item=3;assert(!nx769j_cs_borrow(dst,0));nx_cs_slice[0].item=0;
    nx_cs_slice[0].scratch+=page;assert(!nx769j_cs_borrow(dst,0));nx_cs_slice[0].scratch-=page;
    std::thread other([&]{
        assert(!nx769j_cs_workspace(dst,0,&tmp));
        assert(!nx769j_cs_borrow(dst,0));
        assert(!nx769j_cs_enter(gen,0,dst,stage,0));
        assert(!nx769j_cs_leave(gen,0,dst,stage,0));
        assert(!nx_cs_close(gen,dst,stage));
    });
    other.join();
    assert(nx769j_cs_borrow(dst,0)==stage && !nx769j_cs_borrow(dst,0));
    memset(stage,0x44,quarter);
    assert(!nx769j_cs_leave(gen+1,0,dst,stage,0));
    assert(!nx769j_cs_leave(gen,1,dst,stage,0));
    assert(!nx769j_cs_leave(gen,0,dst+1,stage,0));
    assert(!nx769j_cs_leave(gen,0,dst,stage+1,0));
    assert(!nx769j_cs_leave(gen,0,dst,stage,page));
    assert(stage[0]==0x44 && stage[quarter-1]==0x44);
    assert(nx769j_cs_leave(gen,0,dst,stage,0));
    assert(!nx769j_cs_enter(gen,0,dst,stage,0) && !nx769j_cs_borrow(dst,0));
    assert(!nx_cs_close(gen+1,dst,stage) && !nx_cs_close(gen,dst+1,stage) &&
           !nx_cs_close(gen,dst,stage+1));
    assert(nx_cs_close(gen,dst,stage));
    for(auto v:stage)assert(v==0);
    auto next=open_scope(0);
    assert(next!=gen && !nx769j_cs_enter(gen,0,dst,stage,0));
    assert(nx769j_cs_enter(next,0,dst,stage,0));
    assert(nx769j_cs_borrow(dst,0)==stage);
    memset(stage,0x44,quarter);
    // A missed return must fail the whole operation after the join.
    assert(!nx_cs_close(next,dst,stage));
    assert(!nx769j_cs_borrow(dst,0) && nx_cs_faults==1);
    for(auto v:stage)assert(v==0);
}
static void one(bool ok,bool use=true,unsigned idx=1,size_t n=quarter) {
    memset(stage,0,chunk);memset(dst,0x59,chunk);
    const auto gen=open_scope(0);
    unsigned count=nx_cs_loans;
    assert(nx769j_cs_enter(gen,0,dst,stage,0));
    assert(nx769j_verified_read(idx,0,n,dst)==int(ok));
    assert(nx769j_cs_leave(gen,0,dst,stage,0));
    assert(nx_cs_close(gen,dst,stage));
    assert(nx_cs_loans-count==unsigned(use));
    if(ok)assert(!memcmp(dst,media+nxRootStart[idx],n));
    for(size_t i=ok?n:0;i<chunk;i++)assert(dst[i]==0x59);
    for(auto v:stage)assert(v==0);
    assert(!nx_cs_window.generation && !nx_cs_slice[0].thread && !nx_cs_slice[0].dst && !nx_cs_slice[0].scratch);
}
static void trial() {
    start_pool(5);
    guard_cases();
    reset();one(true);coverage(64);
    reset();transfer=-1;one(true);assert(reads==3);coverage(64);
    reset();transfer=1;one(false);coverage(0);
    reset();stopped=true;one(false);coverage(0);
    for(int i=1;i<=3;i++){reset();cpu_state(0,i);one(true,false);coverage(64);}
    reset();one(true,false,0);coverage(64);
    reset();one(true,false,1,quarter-page);coverage(63);
    reset();mode=Reverse;damage=12;other=44;one(false);
    assert(strstr(failure,"stage=verify volume=1 block=12 count=1"));
    for(int i=0;i<64;i++){reset();damage=i;one(false);}
    for(Mode m:{Missing,WrongWorker,WrongItem,Reject}){reset();mode=m;one(false);}
    for(unsigned r=0;r<24;++r) {
        reset();
        unsigned before=nx_cs_loans;
        uint64_t gen=open_scope(0);
        std::atomic<unsigned> barrier{};
        std::thread workers[4];
        for (unsigned i=0;i<4;++i) workers[i]=std::thread([&,i]{
            unsigned pos=i*quarter;
            assert(nx769j_cs_enter(gen,i,dst+pos,stage+pos,pos));
            ++barrier;
            while(barrier.load()!=4)std::this_thread::yield();
            assert(nx769j_verified_read(1,pos,quarter,dst+pos));
            assert(nx769j_cs_leave(gen,i,dst+pos,stage+pos,pos));
        });
        for(auto &t:workers)t.join();
        assert(nx_cs_close(gen,dst,stage));
        assert(nx_cs_loans-before==4 && !memcmp(dst,media+span,span));
        for(auto v:stage)assert(!v);
        coverage(256);
    }
    printf("PASS ownership, epochs, 64 single-page corruptions, dual failure, four join failures, serial fallback, stop and 24 four-way jobs\n");
}
'''


def reader():
    source = PAIR['reader']()
    prefix = '#if defined(NX769J_RESIDENT_SHA2)'
    main = 'int main(int argc,char **argv) {'
    return (source.replace(prefix, STUBS + prefix, 1)
            .replace(main, CASES + main)
            .replace('if(!strcmp(argv[1],"contexts")) {',
                     'if(!strcmp(argv[1],"trial")) {trial();} else if(!strcmp(argv[1],"contexts")) {'))


class Scratch(unittest.TestCase):
    def test_selection(self):
        enabled = APFS['cs_scratch_enabled']
        self.assertFalse(enabled({}))
        self.assertFalse(enabled(dict(ENV, NX769J_CS_SCRATCH='0')))
        self.assertTrue(enabled(ENV))
        for name in ENV:
            with self.subTest(name=name), self.assertRaises(ValueError):
                enabled({**ENV, name: 'wrong'})
        with self.assertRaises(ValueError):
            APFS['stage'](None, None, cs_scratch=True)

    def test_archive_receipt(self):
        check = UFS['check_cs_scratch']
        required = ('NX769J_CS_SCRATCH', 'NX769J_CS_DIRECT_READ', 'NX769J_CS_POOL', 'NX769J_APFS_BOOT_QUARTERS')
        symbols = ['_nx769j_cs_' + s for s in ('workspace', 'enter', 'borrow', 'leave')]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, obj = base / 'libNX769JApfs.a', base / 'Nx769jResidentRoot.o'
            archive.write_bytes(b'fixture')
            data = {name: 1 for name in required}
            data['archive_sha256'] = hashlib.sha256(archive.read_bytes()).hexdigest()
            data['cs_scratch_inputs'] = {n: hashlib.sha256((STORAGE / n).read_bytes()).hexdigest()
                                         for n in (APFS['SCRATCH_PATCH'], APFS['SCRATCH_SOURCE'])}
            receipt = base / 'apfs.json'
            for key in data:
                receipt.write_text(json.dumps({**data, key: 0}))
                with self.subTest(key=key), self.assertRaises(ValueError):
                    check(base, STORAGE, obj, APFS)
            receipt.write_text(json.dumps(data))
            with patch('subprocess.check_output', side_effect=[symbols[2], '\n'.join(symbols)]):
                check(base, STORAGE, obj, APFS)
            for missing in symbols:
                entries = '\n'.join(n for n in symbols if n != missing)
                with patch('subprocess.check_output', side_effect=[symbols[2], entries]), self.assertRaises(ValueError):
                    check(base, STORAGE, obj, APFS)
            with patch('subprocess.check_output', side_effect=['', '\n'.join(symbols)]), self.assertRaises(ValueError):
                check(base, STORAGE, obj, APFS)

    @unittest.skipUnless(TREE and REF.is_dir() and os.name == 'posix' and shutil.which('c++'),
                         'requires prepared 24A446, NX789J and the Linux host toolchain')
    def test_ownership_and_verified_reads(self):
        kit = Path(TREE).resolve() / 'kits/VerifiedRoot'
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / 'sha.c').write_text(PAIR['sha_source']())
            (work / 'scheduler.c').write_text(PAIR['scheduler'](work))
            (work / 'read.cpp').write_text(reader())
            staged = work / 'direct'
            APFS['stage'](work/'src'/APFS['REL'], staged, HERE.parent, app_alias=True, cs_direct=True, cs_scratch=True)
            self.assertEqual((staged/APFS['SCRATCH_SOURCE']).read_bytes(), (STORAGE/APFS['SCRATCH_SOURCE']).read_bytes())
            flags = ['-O2', '-pthread', '-I', str(kit/'include'), '-I', str(staged), '-Wno-deprecated-declarations',
                     *shlex.split(os.getenv('CXXFLAGS', '')), '-UNDEBUG']
            subprocess.run([PAIR['CC'], '-std=gnu11', *flags, '-c', 'sha.c', 'scheduler.c', kit/'src/verified_root.c'],
                           cwd=work, check=True, timeout=45)
            subprocess.run([PAIR['CXX'], '-std=c++17', *flags, '-DNX769J_UFS_ROOT_PAIR=1',
                            '-DNX769J_RESIDENT_SHA2=1', '-DNX769J_ROOT_VERIFY_PAIR=1', 'read.cpp',
                            'sha.o', 'scheduler.o', 'verified_root.o', '-lcrypto', '-o', 'reader'],
                           cwd=work, check=True, timeout=45)
            for case in ('contexts', 'corruption', 'nested', 'overlap', 'trial'):
                with self.subTest(case=case):
                    subprocess.run([work/'reader', case], cwd=work, check=True, timeout=45)


if __name__ == '__main__':
    unittest.main()
