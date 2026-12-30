"""Check the staged APFS vnode path without a preceding pathname lookup.

Use --volume-check ROOT.dmg on Linux to inspect the 24A446 staged bundles.
"""
import hashlib
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import sys
import tempfile
import unittest

links = runpy.run_path(str(Path(__file__).with_name('test_nx769j_apfs_links.py')))
section = links['section']
SAFARI_ID = '0x0fffffff000874fdULL'
PROBE_MACRO = '-DNX769J_COLD_SAFARI_INFO_ID='


def stubs(dest):
    mock = links['MOCK']
    host = (mock[:mock.index('#define APFS_ROOT_DIR_INO_NUM')]
            + '#include "apfs_lib.h"\n'
            + section((dest/'apfs.h').read_text(), '#define APFS_SYNTH_BASE ', '\n')
            + section(mock, '#define MAKEENTRY', 'struct apfs_inode {')
            + section(mock, 'struct apfs_synth {', 'static uint16_t le16('))
    host = host.replace('bool multi,recycled;', 'bool multi,recycled; char name[256];')
    host = host.replace('assert(!locked && (vp)->multi)', 'assert(!locked && (vp)->an->an_attached)')
    # XNU vnode_create_internal preserves cn_nameptr even with a null parent
    # and VNFS_NOCACHE. The component storage belongs to the caller.
    host = host.replace('static unsigned allocations,', 'static int create_error;\nstatic unsigned allocations,')
    host = host.replace('*vp=calloc', 'if(create_error) return create_error;\n    *vp=calloc')
    return host.replace('    __atomic_fetch_add(&allocations', r"""
    if (p->vnfs_cnp) {
        const struct componentname *c = p->vnfs_cnp;
        assert(c->cn_namelen > 0 && c->cn_namelen < 256);
        memcpy((*vp)->name, c->cn_nameptr, c->cn_namelen);
    }
    __atomic_fetch_add(&allocations""")


def vnode_source(dest):
    vfs = (dest/'apfs_vfsops.c').read_text()
    return (section((dest/'apfs.h').read_text(), 'struct apfs_origins {', '/* The private part')
            + section(vfs, 'static uint32_t\napfs_hash_index', '/* A synthetic directory by where')
            + section(vfs, 'static int\napfs_vget(', 'static int\napfs_vfs_getattr')
            + section(links['CASES'], 'static void release_all(', 'int main('))


RECORDS = r"""
enum { ROOT=2, APP=34, INFO=35, SHARED=36, SYMBOLIC=37 };
enum { OK, NO_NAME, SLASH, DOT, DOTDOT, EMBEDDED, TRUNCATED, WRONG_ID, WRONG_KIND,
       BAD_PARENT, SELF_PARENT, RESERVED, DREC_GONE, DISK_ERROR };
static int fault;
static uint16_t le16(const void *p){uint16_t n;memcpy(&n,p,2);return n;}
static uint32_t le32(const void *p){uint32_t n;memcpy(&n,p,4);return n;}
static uint64_t le64(const void *p){uint64_t n;memcpy(&n,p,8);return n;}
int apfs_seek(struct apfs_btree *tree,uint64_t id,uint8_t type,struct apfs_cursor *cur) {
    assert(locked && type==APFS_TYPE_INODE);
    cur->node[0]=id;
    return 0;
}
int apfs_cursor_next(struct apfs_cursor *cur,struct apfs_rec *rec) {
    static _Thread_local uint8_t bytes[384];
    uint64_t id=cur->node[0];
    if(id!=ROOT && (id<APP || id>SYMBOLIC)) return ENOENT;
    uint64_t parent=id==APP ? ROOT : APP;
    if(fault==BAD_PARENT) parent=1;
    if(fault==SELF_PARENT) parent=id;
    if(fault==RESERVED) parent=APFS_SYNTH_BASE;
    uint32_t count=id==SHARED ? 2 : 1;
    uint16_t mode=(id==ROOT || id==APP) ? APFS_S_IFDIR :
                  id==SYMBOLIC ? APFS_S_IFLNK : APFS_S_IFREG;
    const char *name=id==APP ? "Weather.app" : "Info.plist";
    if(fault==SLASH) name="bad/path";
    if(fault==DOT) name=".";
    if(fault==DOTDOT) name="..";
    uint16_t length=strlen(name)+1;
    memset(bytes,0,sizeof(bytes));
    memcpy(bytes,&parent,8);
    memcpy(bytes+56,&count,4);
    memcpy(bytes+80,&mode,2);
    bytes[92]=1;
    bytes[96]=APFS_INO_EXT_TYPE_NAME;
    memcpy(bytes+98,&length,2);
    memcpy(bytes+100,name,length);
    if(fault==EMBEDDED) bytes[101]=0;
    *rec=(struct apfs_rec){.obj_id=id,.type=APFS_TYPE_INODE,.val=bytes,
        .val_len=fault==NO_NAME ? 92 : 100+length-(fault==TRUNCATED)};
    return 0;
}
int apfs_inode_size(struct apfs_vol *vol,const struct apfs_inode *ino,uint64_t *size) {
    *size=ino->size;
    return 0;
}
int apfs_lookup(struct apfs_vol *v,uint64_t parent,const char *p,size_t n,
                uint64_t *id,uint8_t *kind) {
    assert(locked);
    if(fault==DISK_ERROR) return ENXIO;
    if(fault==DREC_GONE) return ENOENT;
    assert(n==strlen(p));
    if(parent==ROOT && !strcmp(p,"Weather.app")) {
        *id=APP; *kind=APFS_DT_DIR;
    } else {
        assert(parent==APP && !strcmp(p,"Info.plist"));
        *id=INFO; *kind=APFS_DT_REG;
    }
    if(fault==WRONG_ID) (*id)++;
    if(fault==WRONG_KIND) *kind=(*kind==APFS_DT_REG) ? APFS_DT_DIR : APFS_DT_REG;
    return 0;
}
int apfs_link_file(struct apfs_vol *vol,uint64_t link,uint64_t *id) {
    assert(link==90);
    *id=SHARED;
    return 0;
}
int apfs_link_origin(struct apfs_vol *vol,uint64_t id,uint64_t link,uint64_t parent,
                     const char *name,size_t n,struct apfs_origin *o) {
    assert(id==SHARED && (!link || link==90));
    *o=(struct apfs_origin){.link=90,.parent=APP,.name="sibling"};
    return 0;
}
"""


CASES = r"""
static struct apfs_node directory={.an_id=APP};
static struct vnode parent={.an=&directory};
static void *compete(void *arg) {
    tid=(uintptr_t)arg;
    vnode_t vp=NULL;
    if(tid==101) {
        struct componentname c={MAKEENTRY,"Info.plist",10};
        assert(!apfs_node_vnode(&mount_data,INFO,&parent,&c,&vp));
    } else {
        assert(!apfs_vget(&mount_data,INFO,&vp,0));
    }
    assert(!strcmp(vp->name,"Info.plist") && vp->an->an_parent==APP);
    vnode_put(vp);
    return vp;
}
int main(void) {
    mount_data.am_mp=&mount_data;
    mount_data.am_root_id=ROOT;
    tid=1;
    vnode_t vp=NULL;
    for(uint64_t id=INFO;id!=ROOT;) {
        assert(!apfs_vget(&mount_data,id,&vp,0));
        assert(!strcmp(vp->name,id==INFO ? "Info.plist" : "Weather.app"));
        assert(vp->an->an_parent==(id==INFO ? APP : ROOT));
        id=vp->an->an_parent;
        vnode_put(vp);
    }
    release_all();
    for(fault=NO_NAME;fault<=TRUNCATED;fault++) {
        assert(!apfs_vget(&mount_data,INFO,&vp,0));
        assert(!vp->name[0]);
        vnode_put(vp);
        release_all();
    }
    for(fault=WRONG_ID;fault<=DISK_ERROR;fault++) {
        for(uint64_t id=APP;id<=INFO;id++) {
            vp=NULL;
            assert(apfs_vget(&mount_data,id,&vp,0)==(fault==DISK_ERROR ? ENXIO : EIO));
            assert(!vp && !locked);
        }
    }
    fault=OK;
    create_error=ENOMEM;
    assert(apfs_vget(&mount_data,INFO,&vp,0)==ENOMEM && !vp);
    create_error=0;
    mount_data.am_nsynth=1;
    mount_data.am_synth[0]=(struct apfs_synth){APP,77,true};
    assert(!apfs_vget(&mount_data,APP,&vp,0) && !vp->name[0] && vp->an->an_parent==77);
    vnode_put(vp);
    mount_data.am_nsynth=0;
    assert(!apfs_vget(&mount_data,90,&vp,0) && !vp->name[0] && vp->multi);
    struct apfs_origin origin;
    apfs_current_origin(vp->an,&origin);
    assert(origin.link==90 && origin.parent==APP && !strcmp(origin.name,"sibling"));
    vnode_put(vp);
    assert(!apfs_vget(&mount_data,SYMBOLIC,&vp,0) && !vp->name[0]);
    vnode_put(vp);
    release_all();

    /* All three lookups reach vnode_create before any candidate publishes. */
    for(unsigned n=0;n<64;n++) {
        unsigned discarded=discards, named=mount_data.am_node_named;
        pthread_t worker[3];
        void *winner[3];
        collision=0;
        for(unsigned i=0;i<3;i++)
            assert(!pthread_create(&worker[i],NULL,compete,(void *)(uintptr_t)(100+i)));
        for(unsigned i=0;i<3;i++) assert(!pthread_join(worker[i],&winner[i]));
        assert(winner[0]==winner[1] && winner[1]==winner[2] && discards==discarded+2);
        assert(mount_data.am_node_named==named+1);
        if(n!=63) release_all();
    }
    stale=1; vp=NULL;
    assert(apfs_vget(&mount_data,INFO,&vp,0)==EAGAIN && !vp && failed_gets==4);
    stale=0; reclaim_now=1;
    assert(!apfs_vget(&mount_data,INFO,&vp,0) && failed_gets==5 && !strcmp(vp->name,"Info.plist"));
    vnode_put(vp);
    release_all();
    puts("PASS cold file, parent, malformed names, reverse lookup, alias, hard link, 64 races, reclaim");
    return 0;
}
"""


VOLUME = r"""
#include <sys/stat.h>
#include <unistd.h>
#include <fcntl.h>
static int disk(void *ctx, uint64_t off, void *data, size_t len) {
    return pread(*(int *)ctx, data, len, off) == (ssize_t)len ? 0 : EIO;
}
static void safari_first(void) {
    const uint64_t expected=NX769J_COLD_SAFARI_INFO_ID;
    const uint64_t parent=UINT64_C(0x0fffffff000874e4);
    const uint32_t truncated=(uint32_t)expected;
    vnode_t vp=NULL;
    assert(!mount_data.am_node_made && !mount_data.am_node_found);
    int error=apfs_vget(&mount_data,expected,&vp,0);
    printf("Safari first VGET expected=0x%016llx error=%d\n",
           (unsigned long long)expected,error);
    assert(!error && vp && !vp->multi && vp->an->an_id==expected);
    assert(!strcmp(vp->name,"Info.plist") && vp->an->an_parent==parent);
    assert((vp->an->an_mode & APFS_S_IFMT)==APFS_S_IFREG &&
           vp->an->an_ino.nchildren==1 && vp->an->an_size==4380);
    vnode_put(vp);
    release_all();
    vp=NULL;
    error=apfs_vget(&mount_data,truncated,&vp,0);
    printf("Safari truncated VGET id=%u error=%d\n",(unsigned)truncated,error);
    assert(truncated==554237 && error==ENOENT && !vp);

    /* Only consult the directory and absolute path after both ID probes. */
    uint64_t actual;
    uint8_t kind;
    assert(!apfs_lookup(&mount_data.am_vol,parent,"Info.plist",10,&actual,&kind));
    assert(actual==expected && kind==APFS_DT_REG);
    const char *path="/private/var/staged_system_apps/MobileSafari.app/Info.plist";
    assert(!apfs_path_lookup(&mount_data.am_vol,path,&actual,&kind));
    printf("Safari named actual=0x%016llx parent=0x%016llx type=%u\n",
           (unsigned long long)actual,(unsigned long long)parent,(unsigned)kind);
    assert(actual==expected && kind==APFS_DT_REG);
}
static unsigned bundles, singles, links, missing;
static int bundle(void *ctx, const char *name, size_t len, uint64_t id, uint8_t type) {
    if (type != APFS_DT_DIR || len < 5 || memcmp(name+len-4, ".app", 4)) return 0;
    uint64_t file;
    uint8_t kind;
    assert(!apfs_lookup(&mount_data.am_vol, id, "Info.plist", 10, &file, &kind));
    assert(kind == APFS_DT_REG);
    vnode_t vp=NULL;
    assert(!apfs_vget(&mount_data, file, &vp, 0));
    if (vp->multi) {
        links++;
    } else {
        singles++;
        if (strcmp(vp->name, "Info.plist") || vp->an->an_parent != id) {
            if (!missing) fprintf(stderr,"First cold VGET mismatch %.*s/Info.plist name='%s'\n",
                                   (int)len,name,vp->name);
            missing++;
        }
    }
    vnode_put(vp);
    assert(!apfs_vget(&mount_data, id, &vp, 0));
    assert(strlen(vp->name)==len && !memcmp(vp->name,name,len));
    assert(vp->an->an_parent == *(uint64_t *)ctx);
    uint64_t parent_id=vp->an->an_parent;
    vnode_put(vp);
    const char *chain[]={"staged_system_apps","var","private"};
    for(unsigned i=0;i<3;i++) {
        assert(!apfs_vget(&mount_data,parent_id,&vp,0));
        assert(!strcmp(vp->name,chain[i]) && (vp->an->an_mode & APFS_S_IFMT)==APFS_S_IFDIR);
        parent_id=vp->an->an_parent;
        vnode_put(vp);
    }
    assert(parent_id==mount_data.am_root_id);
    bundles++;
    release_all();
    return 0;
}
int main(int argc,char **argv) {
    assert(argc==2);
    setbuf(stdout,NULL);
    int fd=open(argv[1],O_RDONLY|O_NOFOLLOW);
    struct stat st;
    assert(fd>=0 && !fstat(fd,&st) && S_ISREG(st.st_mode));
    struct apfs_dev dev={&fd,st.st_size,disk,disk,NULL};
    struct apfs_nx nx;
    mount_data.am_root_id=APFS_ROOT_DIR_INO_NUM;
    mount_data.am_mp=&mount_data;
    tid=1;
    assert(!apfs_nx_open(&nx,&dev) && !apfs_vol_open(&nx,0,&mount_data.am_vol));
    const uint8_t uuid[]={0xe3,0xf4,0xae,0xd0,0x44,0x54,0x4d,0x5b,
                          0x83,0x3c,0xe2,0x7e,0x99,0xc4,0xf6,0x7b};
    assert(!memcmp(mount_data.am_vol.volume_uuid,uuid,sizeof(uuid)));
    safari_first();
    uint64_t parent;
    uint8_t type;
    assert(!apfs_path_lookup(&mount_data.am_vol,"/private/var/staged_system_apps",&parent,&type));
    assert(!apfs_readdir(&mount_data.am_vol,parent,bundle,&parent));
    printf("bundles=%u single=%u hardlink=%u cold_mismatch=%u\n",bundles,singles,links,missing);
    apfs_nx_close(&nx);
    close(fd);
    return bundles!=52 || singles!=52 || missing;
}
"""


def exercise(volume=None):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dest = links['stage'](root)
        source = dest/'cold.c'
        if volume:
            extra = [PROBE_MACRO + SAFARI_ID, dest/'apfs_lib.c', dest/'apfs_zbitmap.c',
                     '-l:libdeflate.so.0', '-lz', '-lcrypto']
            source.write_text(stubs(dest) + vnode_source(dest) + VOLUME)
        else:
            extra = []
            lib = (dest/'apfs_lib.c').read_text()
            parser = section(lib, 'static int\nxfields_find(', 'int\napfs_inode_size(')
            source.write_text(stubs(dest) + RECORDS + parser + vnode_source(dest) + CASES)
        binary = root/'cold.exe'
        print('APFS reference', links['BUILD']['REV'], 'staged vfs SHA-256',
              hashlib.sha256((dest/'apfs_vfsops.c').read_bytes()).hexdigest(), flush=True)
        subprocess.run([links['CC'], '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                        '-Wno-unused-parameter', '-Wno-sign-compare', '-pthread', '-O2',
                        *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG', source,
                        *extra, '-o', binary], check=True)
        subprocess.run([binary, *([volume] if volume else [])], check=True, timeout=90)


@unittest.skipUnless(links['CC'], 'C compiler required')
class ColdVget(unittest.TestCase):
    def test_cold_identity(self):
        exercise()

    def test_safari_probe_id_guard(self):
        patch = links['ROOT']/'patches/xnu-12377/nx769j-resident-cold-probe.patch'
        added = '\n'.join(line[1:] for line in patch.read_text(encoding='utf-8').splitlines()
                          if line.startswith('+') and not line.startswith('+++'))
        guard = section(added, '#if defined(NX769J_COLD_SAFARI_INFO_ID)', 'static void\n')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/'guard.c'
            source.write_text(guard + '#endif\n')
            for value in (None, SAFARI_ID, '554237'):
                with self.subTest(value=value):
                    flags = [PROBE_MACRO + value] if value else []
                    result = subprocess.run([links['CC'], '-std=c11', '-fsyntax-only', *flags, source],
                                            capture_output=True)
                    if value == '554237':
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(b'complete APFS file ID', result.stderr)
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--volume-check':
        path = Path(sys.argv[2])
        if not path.is_file() or path.is_symlink():
            raise ValueError('supply a regular unmounted 24A446 root image')
        exercise(path)
    else:
        unittest.main()
