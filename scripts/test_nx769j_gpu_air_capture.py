"""Compile the real isolated compositor observer against mock vnode and CDC providers."""
import io
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from .test_nx769j_gpu_air_seed import air, sample
else:
    from test_nx769j_gpu_air_seed import air, sample

ROOT = Path(__file__).resolve().parents[1]
STORAGE = ROOT / 'package/storage'
USB = ROOT / 'package/usb'
CC = os.getenv('CC', 'clang')

MODEL = r"""
#include <assert.h>
#include <stdbool.h>
#include <string.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <sys/types.h>
#include <openssl/sha.h>
#include "Nx769jEarlyConsole.h"
#include "Nx769jCdcWatchdog.h"
#include "Nx769jUfsShutdown.h"
#define NX769J_AIR_CAPTURE 1
#define NX769J_ROOT_IDENTITY 1
#define NX769J_RESIDENT_IO 1
#define DEVELOPMENT 1
#define XNU_TARGET_OS_OSX 0
#define NODEV ((dev_t)-1)
#define KAUTH_VNODE_READ_DATA 2
#define UIO_READ 0
#define UIO_SYSSPACE 1
#define MNT_NOATIME 1
typedef int vnode_t, mount_t, vfs_context_t;
struct vnode_attr { unsigned va_uid, va_gid, va_mode, va_data_size, va_fileid, va_linkid, va_nlink; };
struct componentname { const char *cn_nameptr; unsigned cn_namelen; };
struct vfsstatfs { const char *f_fstypename; unsigned f_bsize, f_blocks; };
struct process { const char *p_name; };
typedef struct process *proc_t;
static struct process caller={"backboardd"};
static struct vnode_attr mock_file={501,501,0644,0,4,4,1};
static struct vfsstatfs mock_fs={"hfs",4096,4194304};
static char mock_path[160];
static uint8_t blob[65536];
static unsigned state=7, perms, is_bad, mock_enabled=1, uid=501, bad_io, bad_uuid;
static int holds;
static unsigned nx769j_ufs_shutdown_state_model(void){return state;}
#define nx769j_ufs_shutdown_state nx769j_ufs_shutdown_state_model
#define current_proc() (&caller)
#define vfs_context_proc(ctx) ((void)(ctx), &caller)
#define vfs_context_ucred(ctx) uid
#define kauth_cred_getuid(cred) (cred)
#define proc_getpid(p) 76
#define vnode_isreg(vp) ((vp)==1)
#define vnode_isnamedstream(vp) 0
#define vnode_isdir(vp) ((vp)==2)
#define vnode_mount(vp) 1
#define vfs_isrdonly(mp) 0
#define vfs_flags(mp) MNT_NOATIME
#define vfs_statfs(mp) (&mock_fs)
#define vfs_devvp(mp) (++holds,3)
#define vnode_isblk(vp) ((vp)==3)
#define vnode_specrdev(vp) (is_bad?4u:2u)
#define vnode_put(vp) (--holds)
#define vn_getpath(vp,dst,len) (memcpy(dst,mock_path,*len),0)
#define VATTR_INIT(va) memset(va,0,sizeof(*(va)))
#define VATTR_WANTED(va,key) ((void)0)
#define VATTR_IS_SUPPORTED(va,key) 1
#define VATTR_IS(va,key,val) ((va)->key==(val))
#define vnode_authorize(...) perms
#define vnode_getattr(vp,va,ctx) (*(va)=mock_file,0)
#define vn_rdwr(op,vp,dst,n,off,seg,flags,cred,res,p) (memcpy(dst,blob,n),*(res)=bad_io,0)
#define PE_parse_boot_argn(s,v,n) (*(v)=mock_enabled,1)
#define proc_getexecutableuuid(p,b,n) do { memcpy(b,compositor,n); b[0]^=bad_uuid; } while(0)
dev_t nx769j_resident_device(unsigned slot){return slot;}
int32_t nx769j_hfs_shadow_budget(void){return 1;}
static struct nx_early_console nx769j_cdc_mailbox;
static unsigned early_writer, cdc_heartbeat_running=1, mode, sent;
static uint64_t ticks=1000000;
#define IOSleep(n) (ticks+=(n)*1000)
#define counter_ticks() ticks
#define observer_active() 1
int nx769j_cdc_observer_status(struct nx_observer_usb_status *s) {
    *s=(struct nx_observer_usb_status){.rx_generation=1,.state=31,.sample_ticks=ticks};
    if (mode==1) s->console_tail=1;
    if (mode==2) s->sample_ticks=1;
    if (mode==3) s->state=23;
    if (mode==4) s->error=1;
    if (mode==5) s->rx_generation=2;
    return 1;
}
static void early_publish_locked(const char *s,unsigned n) {
    assert(early_writer && n>0 && n<=256);
    ++sent;
    assert(n==fwrite(s,1,n,stdout));
}
"""

CASES = r"""
int main(void) {
    unsigned n=mock_file.va_data_size=fread(blob,1,sizeof(blob),stdin);
    assert(n>757 && nx_air_record(blob,n,blob+64));
    for (unsigned i=0; i<n; i++) {
        blob[i]^=1;
        assert(!nx_air_record(blob,n,blob+64));
        blob[i]^=1;
    }
    char name[80],tmp[64]; uint8_t key[32];
    for(unsigned i=0;i<32;i++) snprintf(name+2*i,3,"%02x",blob[64+i]);
    strcpy(name+64,".nmir3");
    snprintf(tmp,sizeof(tmp),".%.16s.76.9.tmp",name);
    snprintf(mock_path,sizeof(mock_path),"/private/var/mobile/Library/Caches/com.apple.backboardd/air-v3/%.2s/%.2s",name,name+2);
    unsigned len=strlen(tmp);
    assert(nx_air_name(tmp,len,name,70,mock_path,76,key) && !memcmp(key,blob+64,32));
    assert(!nx_air_name(tmp,len,name,70,mock_path,75,key));
    for(unsigned j=0;j<70;j++) assert(!nx_air_name(tmp,len,name,j,mock_path,76,key));
    for(unsigned j=0;j<len;j++) assert(!nx_air_name(tmp,j,name,70,mock_path,76,key));
    struct componentname from={tmp,len}, to={name,70};
    #define ADD() nx_air_created(1,1,2,&from,&to)
    #define SKIP(field,value,restore) do {field=value;ADD();field=restore;assert(!nx_air_used && !holds);}while(0)
    SKIP(state,11,7);
    SKIP(state,7|NX_UFS_TRANSFER_ERROR,7);
    SKIP(mock_enabled,0,1);
    SKIP(caller.p_name,"other","backboardd");
    SKIP(bad_uuid,1,0);
    SKIP(uid,0,501);
    SKIP(mock_file.va_nlink,2,1);
    SKIP(mock_file.va_linkid,123,4);
    SKIP(mock_file.va_mode,0666,0644);
    SKIP(mock_file.va_data_size,65537,n);
    SKIP(mock_fs.f_blocks,786432,4194304);
    SKIP(is_bad,1,0);
    SKIP(perms,13,0);
    SKIP(mock_path[0],'x','/');
    bad_io=1;ADD();bad_io=0;
    blob[757]^=1;ADD();blob[757]^=1;
    ADD();
    unsigned size=0;
    assert(!holds && !nx769j_air_entry(0,&size) && !nx769j_air_entry(1,&size));
    assert(nx769j_air_entry(2,&size) && size==n && !nx769j_air_entry(32,&size));
    for (unsigned i=0;i<2*n;i++) assert(nx_air_pool[i]==0);
    state=11;nx_air_output();state=7;
    assert(!sent);
    struct nx_air_stream s={1000000,0,1};
    for(mode=1;mode<=5;mode++){
        ticks=1000000;
        assert(!nx_air_send(&s,"xyz",3) && !sent && !early_writer && ticks<=7002000);
    }
    mode=0;early_writer=1;ticks=1000000;
    assert(!nx_air_send(&s,"xyz",3) && early_writer && !sent);
    early_writer=0;
    nx_air_output();
    assert(sent && !early_writer);
    unsigned off;
    nx_air_used=0;
    for(unsigned i=0;i<8;i++) assert(nx_air_claim(65536,&off)==(int)i && off==i*65536);
    assert(nx_air_claim(1,&off)<0);
    nx_air_used=0;
    for(unsigned i=0;i<32;i++) assert(nx_air_claim(n,&off)==(int)i && off==i*n);
    assert(nx_air_claim(1,&off)<0);
}
"""


class Capture(unittest.TestCase):
    def test_profile(self):
        opt = runpy.run_path(str(ROOT / 'scripts/build-nx769j-resident-objects.py'))['air_capture']
        required = 'XNU_RESIDENT_IO XNU_RESIDENT_DRIVERS NX769J_ORDERLY_EDL NX769J_HFS_SHADOW_GROW ' \
                   'NX769J_HFS_SHADOW NX769J_HFS_BV4 NX769J_APFS_APP_ALIAS NX769J_ROOT_IDENTITY'
        env = dict.fromkeys(required.split(), '1')
        env.update(NX769J_AIR_CAPTURE='1', UNIXNU_IPSW_BUILD='24A446', NX769J_METAL_PROFILE='r272')
        self.assertTrue(opt(env))
        self.assertFalse(opt({}))
        for key in env:
            with self.subTest(key=key), self.assertRaises(ValueError):
                opt({**env, key: 'bad'})
        with self.assertRaises(ValueError):
            opt(dict(env, NX769J_HFS_16G='1'))

    @unittest.skipUnless(shutil.which(CC), 'requires a C compiler and OpenSSL')
    def test_vfs_to_observer(self):
        capture = (STORAGE / 'Nx769jAirCapture.inc').read_text()
        capture = '\n'.join(line for line in capture.splitlines() if not line.startswith('#include <'))
        output = (USB / 'Nx769jAirOutput.inc').read_text().replace(
            '__asm__ volatile("mrs %0, cntfrq_el0" : "=r"(s.hz));', 's.hz=1000000;')
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'capture'
            subprocess.run([CC, '-x', 'c', '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                            '-Wno-deprecated-declarations', *shlex.split(os.getenv('CFLAGS', '')),
                            '-UNDEBUG', '-I', STORAGE, '-I', USB, '-', '-o', exe, '-lcrypto'],
                           input='\n'.join((MODEL, capture, output, CASES)), text=True, check=True)
            blob = sample()
            wire = subprocess.run([exe], input=blob, check=True, stdout=subprocess.PIPE, timeout=10).stdout
            result = air.parse_stream(io.BytesIO(wire), set())
            self.assertEqual(list(result.entries), [3])
            self.assertFalse(result.rejected)
            self.assertEqual(result.entries[3].content, blob)


if __name__ == '__main__':
    unittest.main()
