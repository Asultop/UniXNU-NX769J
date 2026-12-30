"""Read-only 24A446 APFS app namespace trial. Requires Linux and an unmounted image."""
import sys
import unittest
import os
from pathlib import Path
import runpy
import subprocess
import tempfile


DEVICE = Path(__file__).resolve().parents[1]
ALIAS = 'NX769J_APFS_APP_ALIAS'
BUILD = runpy.run_path(str(DEVICE/'scripts/build-nx769j-resident-apfs.py'))
SHIM = r"""
#define NX769J_APFS_APP_ALIAS 1
#define APFS_SYNTH_MAX 64
#define APFS_SYNTH_NAMELEN 96
#define kalloc_data(n,flags) calloc(1,n)
#define kfree_data(p,n) free(p)
#define vnode_isdir(v) (((v)->an->an_mode & APFS_S_IFMT)==APFS_S_IFDIR)
#define vnode_get(v) vnode_getwithvid(v,(v)->vid)
#define cache_lookup(d,v,c) 0
#undef cache_enter
#define cache_enter(d,v,c) assert(!locked)
enum { ISDOTDOT=2, ISLASTCN=4, LOOKUP=0, CREATE=1, RENAME=2 };
struct vnop_lookup_args { vnode_t a_dvp; struct componentname *a_cnp; vnode_t *a_vpp; };
#define DT_DIR 4
#define MAXNAMLEN 255
#define VNODE_READDIR_EXTENDED 1
#define VNODE_READDIR_REQSEEKOFF 2
#define VNODE_READDIR_SEEKOFF32 4
#define uio_isuserspace(u) 0
typedef int64_t user_ssize_t;
struct dirent { uint32_t d_ino; uint16_t d_reclen; uint8_t d_type,d_namlen; char d_name[256]; };
struct direntry { uint64_t d_ino,d_seekoff; uint16_t d_reclen,d_namlen; uint8_t d_type; char d_name[1024]; };
#define d_fileno d_ino
struct uio { off_t offset; unsigned used; uint64_t buf[256]; };
struct vnop_readdir_args { vnode_t a_vp; struct uio *a_uio; int a_flags; int *a_eofflag,*a_numdirent; };
#define uio_offset(u) ((u)->offset)
#define uio_setoffset(u,n) ((u)->offset=(n))
#define uio_resid(u) (sizeof((u)->buf)-(u)->used)
static int uiomove(char *p,int n,struct uio *u) {
    assert(n>0 && (size_t)n<=uio_resid(u));
    memcpy((char *)u->buf+u->used,p,n); u->used+=n; u->offset+=n; return 0;
}
"""
CASES = r"""
#include <openssl/sha.h>

static vnode_t get(uint64_t id) {
    vnode_t v=NULL; assert(!apfs_vget(&mount_data,id,&v,0) && v && v->an->an_id==id); return v;
}
static int find(vnode_t parent,const char *name,vnode_t *out) {
    struct componentname cn={.cn_nameptr=(char*)name,.cn_namelen=(int)strlen(name),
        .cn_flags=!strcmp(name,"..") ? ISDOTDOT : MAKEENTRY};
    struct vnop_lookup_args a={parent,&cn,out};
    return apfs_vnop_lookup(&a);
}
static void check_tree(vnode_t parent,unsigned expected,unsigned aliases) {
    int eof=0;
    struct uio u={0};
    unsigned apps=0,found=0;
    bool seen[52]={0};
    for(unsigned page=0;!eof && page<64;page++) {
        int count=0;
        u.used=0;
        uint64_t last=u.offset;
        struct vnop_readdir_args a={parent,&u,3,&eof,&count};
        assert(!apfs_vnop_readdir(&a));
        for(unsigned at=0;at<u.used;) {
            struct direntry *e=(void*)((char*)u.buf+at);
            assert(e->d_reclen && e->d_reclen<=u.used-at && e->d_seekoff>last);
            last=e->d_seekoff; at+=e->d_reclen; --count;
            if(!strcmp(e->d_name,"..")) assert(e->d_ino==parent->an->an_parent);
            if(e->d_namlen<5 || strcmp(e->d_name+e->d_namlen-4,".app")) continue;
            ++apps;
            const struct apfs_synth *s=apfs_synth_find(&mount_data,parent->an->an_id,e->d_name,e->d_namlen);
            if(s) {
                unsigned i=(unsigned)(s-mount_data.am_synth);
                assert(i<52 && !seen[i] && s->id==e->d_ino);seen[i]=true;found++;
            }
        }
        assert(count==0 && last==(uint64_t)u.offset);
    }
    assert(eof && apps==expected && found==aliases);
}
static int install(void) {
    apfs_lock(&mount_data);
    int err=nx_app_install(&mount_data);
    apfs_unlock(&mount_data);
    return err;
}
static const struct apfs_synth *racing;
static vnode_t racing_parent;
static void *lookup_race(void *tag) {
    tid=(uintptr_t)tag;
    vnode_t vp=NULL;
    if(tid==101) assert(!find(racing_parent,racing->name,&vp));
    else vp=get(racing->id);
    assert(vp && vp->an->an_staged && vp->an->an_id==racing->id);
    assert(vp->an->an_parent==NX_APPS_ID && vp->an->an_ino.parent_id==NX_APPS_ID);
    assert(!strcmp(vp->name,racing->name) && !vp->an->an_ino.owner && !vp->an->an_ino.group);
    vnode_put(vp);
    return vp;
}
static void race_alias(const struct apfs_synth *s) {
    racing=s;
    racing_parent=get(NX_APPS_ID);
    unsigned before=discards;
    collision=0;
    pthread_t readers[3];
    void *results[3];
    for(unsigned i=0;i<3;i++) assert(!pthread_create(&readers[i],NULL,lookup_race,(void *)(uintptr_t)(100+i)));
    for(unsigned i=0;i<3;i++) assert(!pthread_join(readers[i],&results[i]));
    assert(collision==3 && discards==before+2 && results[0]==results[1] && results[1]==results[2]);
    vnode_put(racing_parent);
    release_all();
}
static void check_alias(const struct apfs_synth *s) {
    uint8_t type;
    uint64_t id;
    struct apfs_inode raw;
    assert(!apfs_lookup(&mount_data.am_vol,s->id,"Info.plist",10,&id,&type));
    assert(type==APFS_DT_REG && id>UINT32_MAX);
    assert(!apfs_inode_get(&mount_data.am_vol,s->id,&raw) && raw.parent_id==NX_STAGE_ID && raw.owner==501);
    assert(apfs_lookup(&mount_data.am_vol,NX_APPS_ID,s->name,strlen(s->name),&id,&type)==ENOENT);
    assert(!apfs_lookup(&mount_data.am_vol,s->id,"Info.plist",10,&id,&type));
    // Start at a cold leaf before the directory or any /Applications lookup.
    vnode_t info=get(id),app=get(info->an->an_parent),apps=get(app->an->an_parent),out=NULL;
    assert(!strcmp(info->name,"Info.plist") && info->an->an_parent==s->id);
    assert(!strcmp(app->name,s->name) && app->an->an_parent==NX_APPS_ID);
    assert(!strcmp(apps->name,"Applications") && apps->an->an_parent==2);
    assert(app->an->an_ino.parent_id==NX_APPS_ID && app->an->an_ino.owner==0 && app->an->an_ino.group==0);
    assert(info->an->an_ino.owner==0 && info->an->an_ino.group==0);
    assert(!find(apps,s->name,&out) && out==app);vnode_put(out);
    assert(!find(app,"Info.plist",&out) && out==info);vnode_put(out);
    assert(!find(app,"..",&out) && out==apps);vnode_put(out);
    vnode_t stage=get(NX_STAGE_ID);
    assert(find(stage,s->name,&out)==ENOENT && !out);
    vnode_put(stage);vnode_put(info);vnode_put(app);vnode_put(apps);release_all();
    // Normal name-first lookup after reclaim must give the same parent and ID.
    apps=get(NX_APPS_ID);
    assert(!find(apps,s->name,&app) && app->an->an_id==s->id && app->an->an_staged);
    assert(!find(app,"Info.plist",&info) && info->an->an_id==id && info->an->an_staged);
    assert(app->an->an_ino.owner==0 && info->an->an_ino.owner==0);
    vnode_put(info);vnode_put(app);vnode_put(apps);release_all();
}
struct walked { uint64_t id, parent; uint8_t type; };
static struct walked walked[20568];
static unsigned total;
static int collect(void *arg, const char *name, size_t len, uint64_t id, uint8_t type) {
    assert(total<20568 && len<256 && (type==APFS_DT_DIR || type==APFS_DT_REG));
    walked[total++]=(struct walked){id,*(uint64_t*)arg,type};
    return 0;
}
static int compare_ids(const void *a,const void *b) {
    uint64_t x=((const struct walked *)a)->id,y=((const struct walked *)b)->id;
    return (x>y)-(x<y);
}
static void audit_tree(void) {
    uint64_t source=NX_STAGE_ID;
    assert(!apfs_readdir(&mount_data.am_vol,source,collect,&source));
    assert(total==52);
    unsigned mobile=0;
    for(unsigned i=0;i<total;i++){
        struct walked *w=&walked[i];
        struct apfs_inode ino;
        assert(!apfs_inode_get(&mount_data.am_vol,w->id,&ino));
        assert(ino.parent_id==w->parent && ino.obj_id==w->id);
        if(w->type==APFS_DT_DIR) assert(!apfs_readdir(&mount_data.am_vol,w->id,collect,&w->id));
        else assert((ino.mode&APFS_S_IFMT)==APFS_S_IFREG && ino.nchildren==1);
        if(ino.owner==501 && ino.group==501) mobile++;
        else assert(!ino.owner && !ino.group);
        vnode_t v=get(w->id);
        assert(v->an->an_ino.owner==0 && v->an->an_ino.group==0);
        assert(v->an->an_ino.bsd_flags==ino.bsd_flags && v->an->an_mode==ino.mode);
        assert(v->an->an_parent==(w->parent==NX_STAGE_ID ? NX_APPS_ID : w->parent));
        vnode_put(v);release_all();
    }
    qsort(walked,total,sizeof(*walked),compare_ids);
    for(unsigned i=1;i<total;i++) assert(walked[i-1].id!=walked[i].id);
    assert(total==20568 && mobile==19948);
    printf("PASS objects=%u owner_projection=%u no_cross_links=1\n",total,mobile);
}

// LaunchServices can resolve a nested file ID before any lookup by name.
static void calendar_cold(void) {
    const char *leaves[]={
        "MobileCal", "Info.plist",
        "PlugIns/CalendarWidgetExtension.appex/Info.plist",
        "PlugIns/CalendarWidgetExtension.appex/CalendarWidgetExtension",
        "PlugIns/CalendarWidgetExtension.appex/_CodeSignature/CodeResources",
        "PlugIns/FacetimeExtension.appex/FacetimeExtension",
        "Extensions/CalendarIntentsExtension.appex/Info.plist",
        "Extensions/CalendarIntentsExtension.appex/CalendarIntentsExtension",
    };
    for(unsigned i=0;i<sizeof(leaves)/sizeof(*leaves);i++) {
        char path[256];
        uint64_t id;
        uint8_t type;
        int n=snprintf(path,sizeof(path),"/private/var/staged_system_apps/MobileCal.app/%s",leaves[i]);
        assert(n>0 && (size_t)n<sizeof(path));
        assert(!apfs_path_lookup(&mount_data.am_vol,path,&id,&type) && type==APFS_DT_REG);
        n=snprintf(path,sizeof(path),"/Applications/MobileCal.app/%s",leaves[i]);
        assert(n>0 && (size_t)n<sizeof(path));
        while(id!=APFS_ROOT_DIR_INO_NUM) {
            vnode_t v=get(id);
            char *tail=strrchr(path,'/');
            assert(tail && !strcmp(tail+1,v->name));
            // The projected root-owned executables must also be usable by mobile.
            if((v->an->an_mode&APFS_S_IFMT)==APFS_S_IFREG &&
               strcmp(v->name,"Info.plist") && strcmp(v->name,"CodeResources"))
                assert((v->an->an_mode&5)==5);
            *tail=0;
            if(id!=NX_APPS_ID) assert(v->an->an_staged && !v->an->an_ino.owner && !v->an->an_ino.group);
            id=v->an->an_parent;
            vnode_put(v);
        }
        assert(!*path);
        release_all();
    }
}

// Independent 24A446 APFS extraction. Hash each kind ('D' or '.'), relative
// path including NUL and SHA-256 of its bytes (empty for a directory).
// Sorting the hashes makes the comparison independent of directory order.
static uint8_t calendar_digests[269][32];
static unsigned calendar_entries,calendar_files;
static size_t calendar_bytes;
static int compare_hashes(const void *a,const void *b) { return memcmp(a,b,32); }
static void calendar_walk(vnode_t parent,const char *prefix,unsigned depth) {
    assert(depth<16 && parent->an->an_staged && (parent->an->an_mode&5)==5);
    struct uio u={0};
    int eof=0;
    for(unsigned page=0;!eof && page<64;page++) {
        int n=0;
        u.used=0;
        uint64_t last=u.offset;
        struct vnop_readdir_args a={parent,&u,3,&eof,&n};
        assert(!apfs_vnop_readdir(&a));
        for(unsigned at=0;at<u.used;) {
            struct direntry *e=(void*)((char*)u.buf+at);
            assert(e->d_reclen && e->d_reclen<=u.used-at && e->d_seekoff>last);
            last=e->d_seekoff; at+=e->d_reclen; --n;
            if(!strcmp(e->d_name,".") || !strcmp(e->d_name,"..")) continue;
            char key[1024];
            key[0]=e->d_type==DT_DIR ? 'D' : '.';
            int len=snprintf(key+1,sizeof(key)-1,"%s%s%s",prefix,*prefix ? "/" : "",e->d_name);
            assert(len>0 && (size_t)len+2+32<=sizeof(key));
            vnode_t child=NULL;
            assert(!find(parent,e->d_name,&child) && child && child->an->an_id==e->d_ino);
            assert(child->an->an_parent==parent->an->an_id && child->an->an_staged);
            assert(!child->an->an_ino.owner && !child->an->an_ino.group && (child->an->an_mode&4));
            vnode_t warm=get(e->d_ino);
            assert(warm==child);
            vnode_put(warm);
            uint8_t *hash=(uint8_t*)key+len+2;
            if(e->d_type==DT_DIR) {
                vnode_t up=NULL;
                assert(!find(child,"..",&up) && up==parent);
                vnode_put(up);
                calendar_walk(child,key+1,depth+1);
                assert(SHA256((const uint8_t*)"",0,hash));
            } else {
                assert(e->d_type==APFS_DT_REG && child->an->an_size<=6492943);
                size_t size=child->an->an_size,got=0;
                struct apfs_cfile cf={0};
                uint8_t *buf=malloc(size+1);
                assert(buf);
                if(size) assert(!apfs_read_file(&mount_data.am_vol,&child->an->an_ino,&cf,0,buf,size,&got));
                assert(got==size && SHA256(buf,size,hash));
                apfs_cfile_fini(&cf);
                free(buf);
                ++calendar_files;
                calendar_bytes+=size;
            }
            assert(calendar_entries<269);
            assert(SHA256((const uint8_t*)key,len+2+32,calendar_digests[calendar_entries]));
            ++calendar_entries;
            vnode_put(child);
        }
        assert(!n && last==(uint64_t)u.offset);
    }
    assert(eof);
}
static void calendar_check(void) {
    calendar_cold();
    vnode_t apps=get(NX_APPS_ID),cal=NULL;
    assert(!find(apps,"MobileCal.app",&cal) && cal && cal->an->an_parent==NX_APPS_ID);
    calendar_walk(cal,"",0);
    vnode_put(cal);vnode_put(apps);release_all();
    assert(calendar_entries==269 && calendar_files==37 && calendar_bytes==6492943);
    qsort(calendar_digests,calendar_entries,32,compare_hashes);
    uint8_t digest[32];
    char hex[65];
    assert(SHA256(&calendar_digests[0][0],sizeof(calendar_digests),digest));
    for(unsigned i=0;i<32;i++) snprintf(hex+2*i,3,"%02x",digest[i]);
    assert(!strcmp(hex,"86eee172fae5338dda7a48b49e64d74f39372a7424fd28d3997ef773aa056f7e"));
    printf("PASS MobileCal cold=8 entries=%u files=%u bytes=%zu sha256=%s\n",
           calendar_entries,calendar_files,calendar_bytes,hex);
}
int main(int argc,char **argv) {
    assert(argc==2);
    int fd=open(argv[1],O_RDONLY|O_NOFOLLOW);
    struct stat st;
    assert(fd>=0 && !fstat(fd,&st) && S_ISREG(st.st_mode));
    struct apfs_dev dev={&fd,st.st_size,disk,disk,NULL};
    struct apfs_nx nx;
    mount_data.am_root_id=APFS_ROOT_DIR_INO_NUM;
    mount_data.am_mp=&mount_data;
    tid=1;
    assert(!apfs_nx_open(&nx,&dev) && !apfs_vol_open(&nx,0,&mount_data.am_vol));
    vnode_t apps=get(NX_APPS_ID),stage=get(NX_STAGE_ID),out=NULL;
    check_tree(apps,219,0);check_tree(stage,52,0);
    assert(find(apps,"MobileSafari.app",&out)==ENOENT && !out);
    assert(install()==EBUSY);
    vnode_put(apps);vnode_put(stage);release_all();
    mount_data.am_vol.volume_uuid[0]^=1;
    assert(install()==EXDEV && !mount_data.am_synth);
    mount_data.am_vol.volume_uuid[0]^=1;
    struct apfs_synth records[2]={0};
    struct nx_app_list list={records,0};
    assert(!nx_app_collect(&list,"A.app",5,NX_STAGE_ID+1,APFS_DT_DIR));
    assert(nx_app_collect(&list,"A.app",5,NX_STAGE_ID+2,APFS_DT_DIR)==EEXIST);
    assert(nx_app_collect(&list,"B.app",5,NX_STAGE_ID+1,APFS_DT_DIR)==EEXIST);
    assert(nx_app_collect(&list,"B.app",5,1,APFS_DT_DIR)==EIO);
    assert(nx_app_collect(&list,"B.app",5,NX_STAGE_ID+3,APFS_DT_REG)==EIO);
    for(unsigned pass=0;pass<2;pass++){
        assert(!install() && mount_data.am_nsynth==52 && mount_data.am_alias_apps);
        assert(install()==EXDEV);
        if(!pass) {
            calendar_check();
            audit_tree();
        }
        for(unsigned i=0;i<52;i++) {
            check_alias(&mount_data.am_synth[i]);
            if(!pass) race_alias(&mount_data.am_synth[i]);
        }
        apps=get(NX_APPS_ID);stage=get(NX_STAGE_ID);
        check_tree(apps,271,52);check_tree(stage,0,0);
        assert(!find(apps,"Preferences.app",&out));
        assert(out->an->an_ino.owner==0 && out->an->an_ino.group==80 && !out->an->an_staged);
        vnode_put(out);vnode_put(apps);vnode_put(stage);release_all();
        free(mount_data.am_synth);mount_data.am_synth=NULL;mount_data.am_nsynth=0;
        mount_data.am_alias_apps=false;
    }
    apps=get(NX_APPS_ID);stage=get(NX_STAGE_ID);
    check_tree(apps,219,0);check_tree(stage,52,0);
    vnode_put(apps);vnode_put(stage);release_all();
    apfs_nx_close(&nx);close(fd);
    puts("PASS 24A446 native=219 staged=52 merged=271 cold=52 warm=52 races=52 stable_rounds=2 rollback=1");
}
"""


def stage_pair(cold, root):
    legacy = cold['links']['stage'](root)
    dest = root/'alias'
    BUILD['stage'](root/'src'/BUILD['REL'], dest, DEVICE, app_alias=True)
    for tree, enabled in ((legacy, False), (dest, True)):
        vfs = (tree/'apfs_vfsops.c').read_text()
        ops = (tree/'apfs_vnops.c').read_text()
        if ('nx_app_install(am)' in vfs) != enabled or ('am_alias_apps' in ops) != enabled:
            raise AssertionError('staging leaked the alias mode between configurations')
        if vfs.count('VOL_CAP_FMT_64BIT_OBJECT_IDS') != 2 or 'VA_64BITOBJIDS' not in ops:
            raise AssertionError('64-bit volume and object capabilities required in both builds')
    return dest


def exercise(image):
    if not image.is_file() or image.is_symlink():
        raise ValueError('supply a regular unmounted 24A446 root image')
    cold = runpy.run_path(str(DEVICE/'scripts/test_nx769j_apfs_cold.py'))
    section = cold['section']
    with tempfile.TemporaryDirectory() as path:
        dest = stage_pair(cold, Path(path))
        host = cold['stubs'](dest)
        host = host.replace('bool alias;', 'bool alias; char name[96];')
        host = host.replace('struct apfs_synth am_synth[1];', 'struct apfs_synth *am_synth; bool am_alias_apps; unsigned am_lookup_positive_hits,am_lookup_negative_hits,am_lookup_negative;')
        host = host.replace('bool an_attached;', 'bool an_attached,an_staged;')
        host = host.replace('struct componentname {', 'struct componentname {int cn_nameiop;')
        vfs = (dest/'apfs_vfsops.c').read_text()
        ops = (dest/'apfs_vnops.c').read_text()
        helper = section(vfs, 'const struct apfs_synth *\napfs_synth_find(', '/*\n * sysctl kern.apfs_synthetic')
        lookup = section(ops, 'static int\napfs_vnop_lookup(', '/* ------------------------------------------------------------------ attributes')
        readdir = section(ops, '#define APFS_DIRSIZ', 'static int\napfs_vnop_readlink')
        disk = cold['VOLUME'].split('static void safari_first')[0]
        (dest/'trial.c').write_text(host+SHIM+helper+cold['vnode_source'](dest)+lookup+readdir+disk+CASES)
        subprocess.run([os.getenv('CC','gcc'), '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror',
                        '-Wno-unused-parameter','-Wno-sign-compare','-pthread','-fsanitize=address,undefined',
                        '-fno-sanitize-recover=all','-no-pie','-UNDEBUG','trial.c','apfs_lib.c','apfs_zbitmap.c',
                        '-l:libdeflate.so.0','-lz','-lcrypto','-o','trial'], cwd=dest, check=True)
        subprocess.run([dest/'trial', image], cwd=dest, check=True, timeout=120)


class ApplicationNamespace(unittest.TestCase):
    def test_build_opt_in(self):
        enabled = BUILD['app_alias_enabled']
        self.assertFalse(enabled({}))
        for flag in ('0', '1'):
            self.assertEqual(enabled({ALIAS: flag}), flag == '1')
        for bad in ('', 'true', '01', '2'):
            with self.assertRaises(ValueError):
                enabled({ALIAS: bad})

    def test_stage_isolation(self):
        cold = runpy.run_path(str(DEVICE/'scripts/test_nx769j_apfs_cold.py'))
        with tempfile.TemporaryDirectory() as tmp:
            stage_pair(cold, Path(tmp))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--volume-check':
        exercise(Path(sys.argv[2]).absolute())
    else:
        unittest.main()
