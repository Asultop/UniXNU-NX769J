"""Exercise the opt-in 24A446 widget repair in a reference-counted memory VFS.

NX769J_WIDGET_REPAIR_BACKUP selects the five closed R346 files. No test
mounts or changes a volume. The executable receives the bytes through stdin.
"""
from hashlib import sha256
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import tempfile
import unittest

if __package__:
    from . import test_nx769j_widget_ls_shadow as shadow
else:
    import test_nx769j_widget_ls_shadow as shadow


INC = shadow.STORAGE / 'Nx769jWidgetLsPersist.inc'
CAL = shadow.STORAGE / 'Nx769jCalendarCache.inc'
REQUIRED = [name for name in shadow.REQUIRED if name not in ('HFS_SHADOW', 'WIDGET_LS_SHADOW')]
REQUIRED += ['WIDGET_LS_PERSIST', 'HFS_16G', 'ORDERLY_EDL', 'ROOT_IDENTITY']
FLAGS = ['-DNX769J_' + k + ('=3' if k == 'ROOT_IDENTITY' else '=1') for k in REQUIRED]
EXCLUDED = [k for k in shadow.EXCLUSIVE if k not in REQUIRED] + [
    'HFS_SHADOW', 'HFS_SHADOW_GROW', 'HFS_SHADOW_PACK', 'WIDGET_LS_SHADOW',
    'WIDGET_REFRESH', 'AIR_CAPTURE', 'AIR_SEED']
PINS = (
    (59917, 11726848, 'db623b6295c1be4d09cf38fed0327613e2a303fc1e42535004872e8b81b9d2d6'),
    (43754, 11152876, '2243912e92a7c08bb08bd49bc7cb13470b0cabab1ddd4c7e348125c2e663ddec'),
    (29447, 18744, '2809bb58c4c0d028c1ef0bb96dfcf3176ad4352d351507c0bbfc04e3011080a2'),
    (59724, 19864, '8ddd8dfc78a09ed9efcf242ec1795356f7d2f848a0291c1a3f32c3d5b9289166'),
    (30374, 19864, 'e89d989c2eb383e0cbeac7a04de52e18c1d3e3f4c46e67b12f51d1589fef3700'),
)


def fixture(backup):
    source = INC.read_text().replace('#include "Nx769jCalendarCache.inc"', CAL.read_text())
    blobs = []
    for index, (fid, size, digest) in enumerate(PINS):
        if backup:
            directory = Path(backup) if index < 2 else Path(backup)/'calendar'
            path = directory / f'file-{fid}.bin'
            if not path.is_file() or path.is_symlink() or path.stat().st_size != size:
                raise ValueError('Wrong input size or type')
            blob = path.read_bytes()
            if sha256(blob).hexdigest() != digest:
                raise ValueError('Wrong R346 backup')
        else:
            blob = bytes([fid % 251]) * size
            pattern = r',\s*'.join(f'0x{v:02x}' for v in bytes.fromhex(digest))
            replacement = ','.join(f'0x{v:02x}' for v in sha256(blob).digest())
            source, n = re.subn(pattern, replacement, source)
            if n != 1:
                raise ValueError('Expected one production pin')
        blobs.append(blob)

    vfs = shadow.VFS
    types = vfs[:vfs.index('static struct node dirs[')]
    access = vfs[vfs.index('#define vnode_mount'):vfs.index('int nx769j_hfs_shadow_active(')]
    access += vfs[vfs.index('dev_t nx769j_resident_device('):vfs.index('static int vnode_lookupat(')]
    attrs = vfs[vfs.index('struct vnode_attr {'):vfs.index('static int vnode_getattr(')]
    attrs = attrs.replace('unsigned requested,supported;', 'unsigned requested,supported,va_nchildren,va_flags;')
    attrs = attrs.replace('A_va_data_alloc=256', 'A_va_data_alloc=256,A_va_nchildren=512,A_va_flags=1024')
    flags = vfs[vfs.index('enum { LOOKUP='):vfs.index('static int open1(')]
    runtime = runpy.run_path(str(shadow.SCRIPTS / 'test_nx769j_runtime.py'))['additions']()
    begin = runtime.index('static int\nnx769j_ram_child(')
    child = runtime[begin:runtime.index('\n}', begin)+2]
    return '\n'.join((types, DECL, access, attrs, flags, MOCK, child, source, CASES)), b''.join(blobs)


DECL = r'''
#include <sys/time.h>
static struct node dirs[8],dev,original[4],replacement[4],parent[2],piece[3];
static vnode_t live[4],saved[4],binding;
static const char *const active_names[]={MAIN, "SystemDataOnly-" MAIN,
    "com.apple.CalendarWidget.CalendarUpNextWidget","com.apple.CalendarWidget.CalendarUpNextWidget"};
static const char *const backup_names[]={".nx769j-widget-main",".nx769j-widget-system",
    ".nx769j-com.apple.CalendarWidget.CalendarUpNextWidget",".nx769j-com.apple.CalendarWidget.CalendarUpNextWidget"};
static const unsigned ids[]={2,53,281,291,294,6728,6730,6732};
static const char *const parts[]={NULL,"mobile","Containers","Data","InternalDaemon",NULL,"Library","Caches"};
static const unsigned sizes[]={11726848,11152876,18744,19864,19864};
static const unsigned starts[]={399254,682626,170263,367198,476382};
static uint8_t *input[5],scratch[4096];
static unsigned state,refs,opened,held,allocated,attempts,reads[5],copies,syncs,fail_step,tests,trace;
static int64_t utc;
static bool healthy;
enum { F_FULLFSYNC=51 };
'''


MOCK = r'''
static bool nx769j_desktop_arg(const char *key,unsigned mode) {
    assert(!strcmp(key,"nx-widget-repair") && mode==1);
    return !IS("no-option");
}
static void microtime(struct timeval *tv) { tv->tv_sec=utc; tv->tv_usec=0; }
int nx769j_hfs_16g_active(void){return healthy;}
uint64_t nx769j_owner_hfs_blocks(void){return IS("bad-media") ? 786432 : 4194304;}
static int vnode_lookupat(const char *name,int flags,vnode_t *out,int ctx,vnode_t dir) {
    assert(flags==3 && ctx==11 && dir->refs && !strchr(name,'/'));
    for(unsigned i=0;i<4;i++){
        if(dir!=(i<2?dirs+7:parent+i-2)) continue;
        vnode_t v;
        if(!strcmp(name,active_names[i])) v=live[i];
        else if(!strcmp(name,backup_names[i])) v=saved[i];
        else continue;
        if(!v) return ENOENT;
        if(v->kind==SYMLINK_NODE) return ELOOP;
        *out=take(v);return 0;
    }
    for(unsigned i=1;i<8;i++) if(parts[i] && !strcmp(name,parts[i])){
        assert(dir==dirs+i-1);
        *out=take(dirs+i);return 0;
    }
    abort();
}
static int VFS_VGET(mount_t mp,unsigned id,vnode_t *out,int ctx) {
    assert(mp==&m && ctx==11 && !*out);
    if(id==6728) {*out=take(dirs+5);return 0;}
    for(unsigned i=0;i<2;i++) if(id==parent[i].id) {*out=take(parent+i);return 0;}
    for(unsigned i=0;i<3;i++) if(id==piece[i].id) {*out=take(piece+i);return 0;}
    return ENOENT;
}
static int vnode_authorize(vnode_t v,vnode_t q,int action,int ctx){
    assert(!q && ctx==11 && v->refs && action==(vnode_isdir(v)?KAUTH_VNODE_SEARCH:KAUTH_VNODE_READ_DATA));
    return IS("denied") && v==piece+2 ? EACCES : 0;
}
static int index_for(vnode_t v) {
    for(int i=0;i<2;i++) if(v==original+i) return i;
    for(int i=0;i<3;i++) if(v==piece+i) return i+2;
    abort(); // no read or attribute inspection of newly generated stores
}
static int vnode_getattr(vnode_t v,struct vnode_attr *a,int ctx){
    assert(v->refs && ctx==11);
    a->supported=a->requested;
    a->va_uid=a->va_gid=501;
    a->va_fileid=a->va_linkid=v->id;a->va_parentid=v->parent;
    if(vnode_isreg(v)){
        int i=index_for(v);
        a->va_mode=0100660;a->va_nlink=1;
        a->va_data_size=sizes[i];a->va_data_alloc=(sizes[i]+4095)&~4095u;
        if(i==1 && IS("bad-owner")) ++a->va_uid;
        if(i==1 && IS("bad-mode")) a->va_mode|=04000;
        if(i==3 && IS("hardlink")) ++a->va_nlink;
        if(i==2 && IS("wrong-size")) ++a->va_data_size;
    }
    if(v==original+2 || v==original+3)
        a->va_nchildren=(unsigned)(v-original)-1+IS("extra-child");
    return 0;
}
static int VNOP_BLOCKMAP(vnode_t v,unsigned off,size_t n,daddr64_t *block,size_t *run,
                         void *unused,int flags,int ctx) {
    int i=index_for(v);
    assert(v->refs && ctx==11 && !unused && flags==VNODE_READ);
    assert(n==sizes[i]-off && (!off || (i==1 && off==1537*4096)));
    *block=(off?684925:starts[i])*(4096/m.sector);
    *run=(!off && i==1)?1537*4096:n;
    if(i==1 && off && IS("bad-block")) ++*block;
    return 0;
}
static int vn_rdwr(int rw,vnode_t v,char *buf,unsigned n,unsigned off,int seg,int flags,
                   int cred,int *resid,int p){
    int i=index_for(v);
    assert(v->refs && p==1 && cred==12 && !flags && rw==UIO_READ && seg==UIO_SYSSPACE);
    assert(n && n<=16384 && off+n<=sizes[i]);
    if(IS("short") && i==4) *resid=1;
    memcpy(buf,input[i]+off,n);
    if(IS("corrupt") && i+1==(int)fail_step) buf[n-1]^=1;
    if(IS("drift") && attempts==fail_step && i==2) buf[n-1]^=1;
    reads[i]+=n;
    return 0;
}
static void *kalloc_data(size_t n,int flags){
    assert(n==16384 && flags==Z_WAITOK && !allocated);
    if(IS("oom")) return NULL;
    ++allocated;return malloc(n);
}
static void kfree_data(void *ptr,size_t n){assert(n==16384 && allocated--==1);free(ptr);}
static int VNOP_IOCTL(vnode_t vp,int op,void *arg,int flags,int ctx) {
    assert(vp->refs && op==F_FULLFSYNC && !arg && !flags && ctx==11 && healthy && !opened);
    ++syncs;
    if(IS("sync") && syncs==fail_step) return EIO;
    if(IS("sync-poison") && syncs==fail_step) state|=NX_UFS_SYNC_ERROR;
    return 0;
}
static int open1(int ctx,struct nameidata *nd,int flags,struct vnode_attr *va,
                 void *a,void *b,int32_t *fd,int authfd) {
    assert(ctx==11 && nd->ni_flag==48 && flags==7 && va && !a && !b && !opened && authfd==-1);
    binding=nd->ni_dvp;
    assert(binding==dirs+7 || binding==parent || binding==parent+1);
    *fd=17;++opened;return 0;
}
static int file_vnode(int fd,vnode_t *bound){
    assert(fd==17 && opened==1 && !held);
    *bound=IS("wrong-fd") && copies==2*fail_step ? dirs+6 : binding;
    ++held;return 0;
}
static void file_drop(int fd){assert(fd==17 && held--==1);}
static int close_nocancel(int p,int cred,int fd){
    assert(p==1 && cred==12 && fd==17 && !held && opened--==1);
    return IS("close") && attempts==fail_step ? EIO : 0;
}
static int renameatx_np(int p,struct renameatx_np_args *req,int32_t *result) {
    assert(healthy && opened==1 && held==1 && p==1 && result);
    assert(req->fromfd==17 && req->tofd==17 && req->flags==7);
    assert((state & (NX_UFS_ADMITTED|NX_UFS_HFSX|NX_UFS_PHYSICAL|NX_UFS_SHADOW))==
           (NX_UFS_ADMITTED|NX_UFS_HFSX|NX_UFS_PHYSICAL));
    for(int i=0;i<5;i++) assert(reads[i]>=sizes[i]);
    for(unsigned i=0;i<4;i++){
        if(binding!=(i<2?dirs+7:parent+i-2)) continue;
        bool rev=!strcmp((const char *)req->from,backup_names[i]);
        if(!rev && strcmp((const char *)req->from,active_names[i])) continue;
        assert(!strcmp((const char *)req->to,rev?active_names[i]:backup_names[i]));
        vnode_t *from=rev?saved+i:live+i,*to=rev?live+i:saved+i;
        assert(*from==original+i && !*to);
        for(unsigned j=0;j<i;j++) assert(saved[j]==original+j && !live[j]);
        for(unsigned j=i+1;j<4;j++) assert(live[j]==original+j && !saved[j]);
        ++attempts;
        trace=trace*10+i+1+(rev?4:0);
        if(IS("denied-reverse") && rev) return EACCES;
        if(IS("rename") && attempts==fail_step) return EIO;
        *to=*from;*from=NULL;
        if(attempts==fail_step){
            if(IS("late") || IS("denied-reverse")) return EIO;
            if(IS("lost-transport")) healthy=false;
            if(IS("raced-replacement")) {*from=replacement+i;return EIO;}
        }
        return 0;
    }
    abort();
}
'''


CASES = r'''
static void reset(const char *name, unsigned mask, unsigned fault) {
    scenario=name;fail_step=fault;
    m=(struct mount){{"hfs",4096,4194304},3,4096,false};
    for(unsigned i=0;i<8;i++) dirs[i]=(struct node){
        .mount=&m,.id=ids[i],.parent=i?ids[i-1]:1,.kind=DIR_NODE,.root=!i,.refs=!i};
    dev=(struct node){.mount=&m,.id=21,.kind=DEV_NODE};
    const unsigned cnid[]={59917,43754,26898,30369,29447,59724,30374};
    const unsigned parents[]={6732,6732,26897,30368,26898,30369,30369};
    for(unsigned i=0;i<2;i++) parent[i]=(struct node){.mount=&m,.id=parents[i+2],.kind=DIR_NODE};
    for(unsigned i=0;i<4;i++){
        original[i]=(struct node){.mount=&m,.id=cnid[i],.parent=parents[i],.kind=i<2?FILE_NODE:DIR_NODE};
        replacement[i]=original[i];replacement[i].id=90000+i;
        live[i]=(mask&(1u<<i))?NULL:original+i;
        saved[i]=live[i]?NULL:original+i;
    }
    for(int i=0;i<3;i++) piece[i]=(struct node){.mount=&m,.id=cnid[i+4],.parent=parents[i+4],.kind=FILE_NODE};
    utc=1798372802;
    state=NX_UFS_ADMITTED|NX_UFS_HFSX|NX_UFS_PHYSICAL|NX_UFS_WRITE_SEEN;
    healthy=true;
    attempts=copies=syncs=trace=0;memset(reads,0,sizeof(reads));
}
static int run(unsigned want,unsigned mask,unsigned expected_moves) {
    unsigned moved=99;
    int rc=nx769j_widget_ls_persist(IS("wrong-proc")?2:1,IS("overflow")?UINT64_MAX:(uintptr_t)scratch,
                                       dirs,&m,&moved);
    unsigned result=0;
    for(unsigned i=0;i<4;i++) if(saved[i]) result|=1u<<i;
    if(moved!=want || result!=mask || attempts!=expected_moves)
        fprintf(stderr,"%s step=%u status=%d moved=%u mask=%u attempts=%u trace=%u\n",
            scenario,fail_step,rc,moved,result,attempts,trace);
    assert(moved==want && result==mask && attempts==expected_moves);
    assert(!opened && !held && !refs && !allocated && dirs[0].refs==1);
    ++tests;
    return rc;
}
int main(void) {
    for(int i=0;i<5;i++){
        input[i]=malloc(sizes[i]);
        assert(input[i] && fread(input[i],1,sizes[i],stdin)==sizes[i]);
    }
    assert(fgetc(stdin)==EOF && !ferror(stdin));
    reset("success",0,0); assert(!run(2,15,4));assert(trace==1234 && syncs==9);
    reset("sector-512",0,0); m.sector=512;assert(!run(2,15,4));
    reset("already",15,0); assert(run(0,15,0)==EALREADY);assert(!syncs);
    for(unsigned i=1;i<4;i++){
        reset("rebuilt",15,0);
        for(unsigned j=0;j<2;j++) if(i&(1u<<j)) live[j]=replacement+j;
        assert(run(0,15,0)==EALREADY && !syncs && !reads[0] && !reads[1]);
        for(unsigned j=0;j<2;j++) if(i&(1u<<j)) assert(live[j]==replacement+j);
    }
    // Restore all three possible interrupted prefixes without starting a new attempt.
    for(unsigned i=1;i<=3;i++){
        reset("restart",(1u<<i)-1,0);
        assert(run(0,0,i)==EAGAIN);
        assert(trace==(i==1?5u:i==2?65u:765u));
        reset("restart-stale",(1u<<i)-1,0);
        piece[0].parent++;
        assert(run(MIN(i,2u),(1u<<i)-1,0));
    }
    for(unsigned mask=1;mask<15;mask++){
        if(mask==1 || mask==3 || mask==7) continue;
        reset("impossible",mask,0);
        assert(run((mask&3)==3?2:(mask&3)==1?1:0,mask,0));
    }
    const char *reject[]={"no-option","not-init","wrong-proc","overflow","denied","oom","bad-media",
        "missing-devvp","no-device","hardlink","bad-owner","bad-mode","bad-block","short","wrong-size","extra-child"};
    for(unsigned i=0;i<sizeof(reject)/sizeof(reject[0]);i++){
        reset(reject[i],0,0);assert(run(0,0,0) && !syncs);
    }
    for(unsigned i=1;i<=5;i++){
        reset("corrupt",0,i);assert(run(0,0,0)==EAUTH && !syncs);
        reset("sync",0,i);assert(run(0,0,0)==EIO && syncs==i);
    }
    for(unsigned i=1;i<=4;i++){
        unsigned pending=MIN(i,2u), mask=(1u<<i)-1;
        reset("wrong-fd",0,i); assert(run(0,0,2*(i-1)));
        reset("rename",0,i); assert(run(0,0,2*i-1));
        reset("late",0,i); assert(run(0,0,2*i));
        reset("close",0,i); assert(run(0,0,2*i));
        reset("sync",0,i+5); assert(run(0,0,2*i));
        reset("sync-poison",0,i+5); assert(run(pending,mask,i));
        reset("lost-transport",0,i); assert(run(pending,mask,i));
        reset("drift",0,i); assert(run(pending,mask,i));
        reset("raced-replacement",0,i); assert(run(pending,mask,i) && live[i-1]==replacement+i-1);
        reset("denied-reverse",0,i); assert(run(pending,mask,i+1));
    }
    const unsigned failures[]={NX_UFS_SHADOW,NX_UFS_HW_ERROR,NX_UFS_DRAIN_DONE,NX_UFS_SESSION_ERROR,
                               NX_UFS_TRANSFER_ERROR,NX_UFS_SYNC_ERROR};
    for(unsigned i=0;i<sizeof(failures)/sizeof(failures[0]);i++){
        reset("transport",0,0);state|=failures[i];assert(run(0,0,0));
    }
#define REFUSE(change) do{reset("reject",0,0); change; assert(run(0,0,0) && !syncs);}while(0)
    REFUSE(m.ro=true); REFUSE(m.flags=1); REFUSE(m.flags=2); REFUSE(m.fs.f_blocks=786432);
    REFUSE(state&=~NX_UFS_ADMITTED); REFUSE(state&=~NX_UFS_PHYSICAL); REFUSE(healthy=false);
    REFUSE(dev.id++); REFUSE(dirs[5].parent++); REFUSE(original[0].id=53739);
    REFUSE(original[1].id++); REFUSE(original[1].kind=SYMLINK_NODE); REFUSE(original[0].mount=&foreign);
    REFUSE(piece[1].id=53538); REFUSE(piece[1].parent++); REFUSE(piece[1].stream=true);
    REFUSE(original[3].id++); REFUSE(utc=1797926399); REFUSE(utc=4102444800LL);
    for(int i=0;i<5;i++) free(input[i]);
    printf("PASS physical LS and Calendar cases=%u\n",tests);
}
'''


@unittest.skipUnless(shadow.CC and os.name == 'posix' and Path('/usr/include/openssl/sha.h').exists(),
                     'requires POSIX, C compiler and OpenSSL')
class WidgetLsPersist(unittest.TestCase):
    def test_build_guards(self):
        def refused(flags):
            result = subprocess.run([shadow.CC, '-E', '-x', 'c', *flags, INC], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'dedicated physical 16 GiB HFSX build', result.stderr)
        for key in FLAGS:
            other = [v for v in FLAGS if v != key]
            refused(other)
            refused(other + [key[:-1]+'0'])
            refused(other + [key[:-1]+'2'])
        for name in EXCLUDED:
            refused(FLAGS + [f'-DNX769J_{name}=1'])
        refused(FLAGS + ['-DNX_HFS_HOST_GEOMETRY=1'])

    def exercise(self, backup):
        source, data = fixture(backup)
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'check'
            subprocess.run([shadow.CC, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-Wno-deprecated-declarations', *shlex.split(os.getenv('CFLAGS', '')),
                            '-UNDEBUG', '-I', shadow.STORAGE, *FLAGS,
                            '-x', 'c', '-', '-lcrypto', '-o', exe], input=source.encode(), check=True)
            result = subprocess.run([exe], input=data, capture_output=True, timeout=100)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            self.assertIn(b'NX769J WIDGET cache moved=2 status=0', result.stdout)
            self.assertIn(b'PASS physical LS and Calendar', result.stdout)
            print('R346' if backup else 'Synthetic', result.stdout.decode().splitlines()[-1])

    def test_simulated(self):
        self.exercise(None)

    @unittest.skipUnless(os.getenv('NX769J_WIDGET_REPAIR_BACKUP'), 'requires R346 backup')
    def test_r346(self):
        self.exercise(Path(os.environ['NX769J_WIDGET_REPAIR_BACKUP']))


if __name__ == '__main__':
    unittest.main()
