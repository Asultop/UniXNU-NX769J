"""Test the staged root publisher with the selected VerifiedRoot and signed full-size tables."""
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
TABLES = runpy.run_path(str(ROOT / 'scripts/test_nx769j_root_tables.py'))
BUILD = TABLES['BUILD']
TREE = os.getenv('NX769J_ROOT_TREE')


HOST = r'''
#include "verified_root.h"
#include <openssl/sha.h>
#include <cassert>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#define NX769J_TABLE_SHA256 1
#define NX769J_RESIDENT_SHA2 1
#define NX769J_UFS_ROOT_PAIR 1
static constexpr size_t header=VR_HEADER_BYTES+VR_SIGNATURE_BYTES;
static constexpr uint64_t nxRootBytes[]={10223616000ULL,6023020544ULL};
static constexpr uint64_t nxTableStart[]={16247685120ULL,16328425472ULL};
static struct {uint8_t manifest[header];} verified_root_policies[2];
static uint8_t verified_root_key[VR_KEY_BYTES],nxRootUuid[2][16],pages[2][4096],*envelopes[2];
static std::vector<uint8_t> media[2];
static vr_view views[2];
static bool online;
static unsigned cpu,calls,bad,keys,headers,full[2],rows,opens,published,allocations;
static int result;
static bool pinned,irq,off,masked,migrate,lose,deny;
static uint64_t el=4,isar=1<<12,cpacr=1<<20,pfr;
static struct {unsigned fast,seen,checked,failed;int hash_ok;} log_row[2];
static unsigned cpu_number() {assert(pinned);return cpu;}
static void disable_preemption() {assert(!pinned && !off && !irq && !masked);pinned=true;}
static void enable_preemption() {
    assert(pinned);pinned=false;
    if(migrate)cpu=(cpu+1)%7;
    if(lose && calls==1)isar=0;
}
static bool preemption_enabled() {return !pinned && !off;}
static bool ml_get_interrupts_enabled() {return !masked;}
static bool ml_at_interrupt_context() {return irq;}
static uint64_t mach_absolute_time() {static uint64_t now;return ++now;}
static void absolutetime_to_nanoseconds(uint64_t t,uint64_t *ns) {*ns=1000*t;}
static void IOLog(const char *format,...) {
    assert(!pinned);
    if (!strstr(format,"NX769J TABLESHA ")) return;
    va_list ap;
    va_start(ap,format);
    const unsigned index=va_arg(ap,unsigned);
    assert(index==rows && rows<2 && va_arg(ap,unsigned long long)==media[index].size());
    auto &r=log_row[rows++];
    r.fast=va_arg(ap,unsigned);r.seen=va_arg(ap,unsigned);
    r.checked=va_arg(ap,unsigned);r.failed=va_arg(ap,unsigned);
    assert(va_arg(ap,unsigned long long)>0 && va_arg(ap,unsigned long long)<=1);
    r.hash_ok=va_arg(ap,int);
    va_end(ap);
}
using ccdigest_state_t=SHA256_CTX *;
static void init(SHA256_CTX *c) {assert(!pinned && SHA256_Init(c));}
static void update(SHA256_CTX *c,const void *p,size_t n) {assert(!pinned && SHA256_Update(c,p,n));}
static void final(uint8_t *d,SHA256_CTX *c) {assert(!pinned && SHA256_Final(d,c));}
extern "C" void nx769j_sha256_compress(ccdigest_state_t c,size_t blocks,const void *p) {
    assert(pinned && cpu<7 && blocks==256 && !irq && !masked && !off);
    ++calls;
    assert(SHA256_Update(c,p,blocks*64-(calls==bad)));
}
struct Wrapped { SHA256_CTX ctx[1]; };
#define SHA256_CTX Wrapped
#define SHA256_Init(c) init((c)->ctx)
#define SHA256_Update(c,p,n) update((c)->ctx,p,n)
#define SHA256_Final(out,c) final(out,(c)->ctx)
#define CCSHA256_OUTPUT_SIZE 32
#define CCSHA256_STATE_SIZE 32
#define CCSHA256_BLOCK_SIZE 64
#define CC_IMPL_SHA256_VNG_ARM 2
struct ccdigest_info {
    size_t output_size,state_size,block_size,oid_size;
    void *oid,*initial_state;
    void (*compress)(ccdigest_state_t,size_t,const void *);
    void *final;
    int impl;
};
static ccdigest_info base={32,32,64,0,nullptr,nullptr,nullptr,nullptr,1};
static void feed(const ccdigest_info *di,ccdigest_state_t ctx,size_t n,const void *p) {
    assert(di!=&base && !base.compress && di->impl==2 && n==16384);
    di->compress(ctx,n/di->block_size,p);
}
static struct {const ccdigest_info *ccsha256_di;decltype(feed) *ccdigest_update_fn;}
    functions={&base,feed}, *g_crypto_funcs=&functions;
extern "C" const vr_crypto original_crypto;
static int provider(const void *p,size_t n,uint8_t *out) {
    assert(!pinned);
    if(n==VR_KEY_BYTES)++keys;
    else if(n==VR_HEADER_BYTES)++headers;
    else for(unsigned i=0;i<2;++i)if(n==media[i].size()) {
        ++full[i];
        if(deny)return 0;
    }
    return original_crypto.sha256(p,n,out);
}
static const vr_crypto vr_xnu_crypto={provider,original_crypto.rsa3072_sha256};
@ADAPTER@
static int inspect_open(const uint8_t *input,size_t size,const uint8_t *key,uint64_t generation,
                        const vr_crypto *crypto,vr_view *view) {
    assert(opens<2 && key==verified_root_key && generation==1 && view==&views[opens]);
    assert(input==envelopes[opens] && size==media[opens].size()+header);
    assert(crypto->rsa3072_sha256==original_crypto.rsa3072_sha256 && crypto->sha256==nx_table_sha256);
    ++opens;
    result=vr_open(input,size,key,generation,crypto,view);
    return result;
}
static void *IOMallocData(size_t bytes) {
    ++allocations;
    // Exercise unaligned pointers and the exact 544 byte header.
    return static_cast<uint8_t *>(malloc(bytes+7))+7;
}
static void IOFreeData(void *p,size_t) {
    assert(allocations);--allocations;free(static_cast<uint8_t *>(p)-7);
}
static int nx769j_resident_read(uint64_t block,unsigned count,void *out) {
    const uint64_t at=block*4096;
    const unsigned i=at>=nxTableStart[1];
    const uint64_t offset=at-nxTableStart[i];
    assert(count && count<=32 && offset<media[i].size() && count*4096<=media[i].size()-offset);
    memcpy(out,media[i].data()+offset,count*4096);
    return 0;
}
static int nx769j_resident_read_pair(uint64_t block,void *first,void *second) {
    return nx769j_resident_read(block,32,first) || nx769j_resident_read(block+32,32,second);
}
static int nx769j_publish_disks(const uint64_t *sizes) {
    assert(sizes==nxRootBytes && opens==2 && !published && !online);
    for(unsigned i=0;i<2;++i) {
        assert(views[i].hashes==envelopes[i]+header);
        assert(vr_verify_block(&views[i],0,pages[i],4096,&vr_xnu_crypto)==VR_OK);
    }
    ++published;return 1;
}
static void nx769j_resident_driver_pack_report() {assert(published && online);}
#define vr_open inspect_open
@PUBLISH@
#undef vr_open
static void load(const char *path,void *dst,size_t bytes) {
    FILE *file=fopen(path,"rb");
    assert(file && fread(dst,1,bytes,file)==bytes && fgetc(file)==EOF);
    fclose(file);
}
static unsigned runs;
static void check(int status,unsigned volumes,unsigned digests,unsigned count,unsigned fallback) {
    calls=keys=headers=rows=opens=published=full[0]=full[1]=0;
    assert(!online && !allocations);
    bool success=nx769j_resident_publish();
    assert(result==status && opens==volumes && rows==digests && calls==count && !pinned);
    assert(keys==opens && headers==(status==VR_KEY?0:opens));
    assert(full[0]+full[1]==fallback && published==success && online==success);
    assert(success==(status==VR_OK));
    if(success) {
        for(unsigned i=0;i<2;++i) {
            IOFreeData(envelopes[i],header+media[i].size());
            envelopes[i]=nullptr;views[i]={};
        }
        online=false;
    }
    assert(!allocations && !envelopes[0] && !envelopes[1] && !views[0].hashes && !views[1].hashes);
    ++runs;
}
int main() {
    load("anchor.bin",verified_root_key,sizeof(verified_root_key));
    for(unsigned i=0;i<2;++i) {
        memset(nxRootUuid[i],i+1,16);
        media[i].resize(nxRootBytes[i]/4096*32);
        load(i?"table1.bin":"table0.bin",media[i].data(),media[i].size());
        load(i?"policy1.bin":"policy0.bin",verified_root_policies[i].manifest,header);
        load(i?"page1.bin":"page0.bin",pages[i],4096);
    }
    constexpr unsigned chunks=4875+2872;
    check(VR_OK,2,2,chunks,0);
    assert(log_row[0].fast && log_row[0].checked==1 && log_row[1].hash_ok);
    migrate=true;isar=2<<12;check(VR_OK,2,2,chunks,0);
    for(auto r:log_row)assert(r.fast && r.seen==127 && r.checked==127 && !r.failed);
    cpu=0;bad=2;check(VR_OK,2,2,2+2872,1);
    assert(!log_row[0].fast && log_row[0].failed==2 && full[0]==1);
    bad=0;lose=true;check(VR_OK,2,2,1,2);
    lose=false;migrate=false;isar=1<<12;cpu=0;
    for(bool *flag:{&off,&irq,&masked}){*flag=true;check(VR_OK,2,2,0,2);*flag=false;}
    cpu=7;check(VR_OK,2,2,0,2);cpu=1;
    base.block_size=128;check(VR_OK,2,2,0,2);base.block_size=64;
    cpacr=0;check(VR_OK,2,2,0,2);
    deny=true;check(VR_HASH_TABLE,1,1,0,1);assert(!log_row[0].hash_ok);
    deny=false;cpacr=1<<20;
    // A wrong digest outside the first CPU probe must still fail vr_open.
    bad=2;check(VR_HASH_TABLE,1,1,4875,0);bad=0;
    verified_root_key[12]^=1;check(VR_KEY,1,0,0,0);verified_root_key[12]^=1;
    verified_root_policies[0].manifest[160]^=1;
    check(VR_SIGNATURE,1,0,0,0);verified_root_policies[0].manifest[160]^=1;
    verified_root_policies[1].manifest[191]^=1;
    check(VR_SIGNATURE,2,1,4875,0);verified_root_policies[1].manifest[191]^=1;
    media[0][0]^=1;check(VR_HASH_TABLE,1,1,4875,0);media[0][0]^=1;
    media[1].back()^=1;check(VR_HASH_TABLE,2,2,chunks,0);media[1].back()^=1;
    // Neither the length alone nor the address alone is eligible.
    uint8_t digest[32];
    calls=rows=0;
    assert(nx_table_sha256(media[0].data(),media[0].size(),digest));
    envelopes[0]=media[0].data();
    assert(nx_table_sha256(envelopes[0]+header,4096,digest));
    assert(!calls && !rows);
    printf("PASS %u signed root publication cases plus two out-of-scope hashes\n",runs);
}
'''


class TableSha256(unittest.TestCase):
    def test_selection(self):
        select = BUILD['table_sha256_enabled']
        env = dict(NX769J_TABLE_SHA256='1', NX769J_RESIDENT_SHA2='1', NX769J_CS_PIPELINE='1',
                   XNU_RESIDENT_IO='1', UNIXNU_IPSW_BUILD='24A446')
        self.assertFalse(select({}, 'arm64e', '27.0'))
        self.assertTrue(select(env, 'arm64e', '27.0'))
        for key in env:
            with self.subTest(key=key), self.assertRaises(ValueError):
                select({**env, key: 'wrong'}, 'arm64e', '27.0')
        for arch, ios in (('arm64', '27.0'), ('arm64e', '26.0')):
            with self.assertRaises(ValueError):
                select(env, arch, ios)

    def test_scoped_staging(self):
        with tempfile.TemporaryDirectory() as temp:
            for pair in (False, True):
                stage = BUILD['resident_root_source']
                original = stage(ROOT, Path(temp), table_pair=pair).read_text()
                selected = stage(ROOT, Path(temp), table_pair=pair, table_sha256=True).read_text()
                self.assertEqual(selected.count('vr_open(data,size,verified_root_key,1,&table_crypto,&views[i])'), 1)
                self.assertEqual(original, selected.replace('#include "Nx769jTableSha256.inc"\n\n', '')
                                 .replace('    const struct vr_crypto table_crypto = nx_table_crypto();\n', '')
                                 .replace('&table_crypto,&views[i]', '&vr_xnu_crypto,&views[i]'))

    @unittest.skipUnless(TREE, 'set NX769J_ROOT_TREE to the resolved 24A446 tree')
    def test_signed_publisher(self):
        kit = Path(TREE) / 'kits/VerifiedRoot'
        flags = shlex.split(os.getenv('CXXFLAGS', ''))
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            staged = BUILD['resident_root_source'](ROOT, work, table_pair=True, table_sha256=True)
            publish = TABLES['piece'](staged.read_text(), 'extern "C" int nx769j_resident_publish(void)\n{',
                                      '#if defined(NX769J_RESIDENT_SHA2)')
            adapter = (ROOT / 'package/storage/Nx769jTableSha256.inc').read_text()
            body = '\n'.join(line for line in adapter.splitlines()
                             if not line.startswith(('#include', '#pragma')) and '"=r"(' not in line)
            body = body.replace('uint64_t el, isar, cpacr, pfr;', '')
            provider = work / 'provider.c'
            provider.write_text((kit / 'tests/openssl_provider.c').read_text() +
                                '\nconst struct vr_crypto original_crypto = {hash, verify};\n')
            subprocess.run([os.getenv('CC', 'cc'), '-std=c11', '-O2', '-I', kit / 'include', *flags, '-c',
                            kit / 'src/verified_root.c', provider], cwd=work, check=True)
            (work / 'test.cpp').write_text(HOST.replace('@ADAPTER@', body).replace('@PUBLISH@', publish))
            subprocess.run([os.getenv('CXX', 'c++'), '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-Wno-deprecated-declarations', '-I', kit / 'include', *flags, '-UNDEBUG', 'test.cpp',
                            'verified_root.o', 'provider.o', '-lcrypto', '-o', 'test'], cwd=work, check=True)
            TABLES['fixtures'](work, kit)
            subprocess.run([work / 'test'], cwd=work, check=True, timeout=60)


if __name__ == '__main__':
    unittest.main()
