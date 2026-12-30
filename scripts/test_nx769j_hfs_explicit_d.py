"""Exercise the staged HFSX explicit D marker and mount gates on a mock B-tree."""
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest

DEVICE = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(DEVICE/'scripts/build-nx769j-resident-hfs.py'))
REFERENCE = Path(os.environ.get('NX769J_REFERENCE', DEVICE/'3rds/nx789j-hakios-ios26'))
KPATCH = DEVICE/'patches/xnu-12377/nx769j-resident-explicit-d.patch'

STUB = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#ifndef ENOTSUP
#define ENOTSUP 45
#endif
struct volume {uint64_t id, flags; char f_fstypename[8];};
typedef struct volume *mount_t;
struct tree { int present; unsigned id; unsigned char payload[64]; uint16_t len; };
struct hfsmount {mount_t hfs_mp;struct tree *hfs_attribute_vp;int hfs_flags,jnl;};
struct cnode {
    uint32_t c_fileid,c_flag;
    struct {uint16_t ca_recflags;} c_attr;
    bool c_touch_chgtime;
};
struct vnode {struct cnode *cp;int type;bool system,rsrc,journal;};
typedef struct vnode *vnode_t;
typedef int vfs_context_t;
struct vnode_attr {uint64_t va_active,va_supported;uint32_t va_dataprotect_class;};
struct BTreeIterator {unsigned key;};
typedef unsigned HFSPlusAttrKey;
typedef struct __attribute__((packed)) {
    uint32_t recordType,reserved[2],attrSize;uint8_t attrData[2];
} HFSPlusAttrData;
typedef struct {void *bufferAddress;uint32_t itemSize,itemCount;} FSBufferDescriptor;
enum {
    MNT_CPROTECT=128, MNT_RDONLY=1, HFS_READ_ONLY=1, kHFSFirstUserCatalogNodeID=16,
    kHFSPlusAttrInlineData=16,kHFSHasAttributesMask=4,HFS_ROLLBACK_FAILED=2,
    SFL_CATALOG=1,SFL_ATTRIBUTE=8,HFS_EXCLUSIVE_LOCK=1,HFS_SHARED_LOCK=2,HFS_UPDATE_FORCE=1,
    C_NOEXISTS=1,C_MODIFIED=2,btNotFound=-32735, KAUTH_VNODE_WRITE_ATTRIBUTES=256
};
#define NULLVP NULL
#define vfs_flags(v) ((v)->flags)
#define vfs_statfs(v) (v)
#define vfs_mount_id(v) ((v)->id)
#define VTOF(t) (t)
#define VTOC(v) ((v)->cp)
#define VNODE_IS_RSRC(v) ((v)->rsrc)
#define vnode_isreg(v) ((v)->type==1)
#define vnode_isdir(v) ((v)->type==2)
#define vnode_issystem(v) ((v)->system)
#define hfs_is_journal_file(m,c) ((vp)->journal)
#define VATTR_BIT UINT64_C(0x80000000)
#define VATTR_IS_ACTIVE(v,k) ((v)->va_active & VATTR_BIT)
#define VATTR_IS_SUPPORTED(v,k) ((v)->va_supported & VATTR_BIT)
#define VATTR_NOT_RETURNED(v,k) (VATTR_IS_ACTIVE(v,k) && !VATTR_IS_SUPPORTED(v,k))
#define VATTR_SET_SUPPORTED(v,k) ((v)->va_supported |= VATTR_BIT)
#define VATTR_RETURN(v,k,x) do { (v)->k=(x); VATTR_SET_SUPPORTED(v,k); } while(0)
static uint64_t nx769j_ram_mount_id;
static int perm, begin_error, key_error, insert_error, read_error, update_error;
static int txn,lock,flush_error,del_error,rollback,lookups,inserts,updates,commits;
static int MacToVFSError(int n) { return n<0 ? EIO:n; }
static int vnode_authorize(vnode_t vp,vnode_t parent,unsigned mode,int ctx){
    assert(!txn&&!lock&&!parent&&mode==KAUTH_VNODE_WRITE_ATTRIBUTES);
    return perm;
}
static int hfs_start_transaction(struct hfsmount *mp){
    assert(!txn&&!lock);
    if(begin_error)return begin_error;
    txn=1;return 0;
}
static void hfs_end_transaction(struct hfsmount *mp){
    assert(txn&&!lock);txn=0;++commits;
}
static int hfs_systemfile_lock(struct hfsmount *mp,int req,int mode){
    assert(!lock);
    assert((mode==HFS_SHARED_LOCK && req==SFL_ATTRIBUTE && !txn)||
           (mode==HFS_EXCLUSIVE_LOCK && req==(SFL_ATTRIBUTE|SFL_CATALOG) && txn));
    lock=req;return req;
}
static void hfs_systemfile_unlock(struct hfsmount *mp,int held){assert(lock==held);lock=0;}
static int hfs_buildattrkey(unsigned id,const char *key,HFSPlusAttrKey *out){
    assert(!strcmp(key,"com.apple.system.unixnu.explicit-d.v1"));*out=id;return key_error;
}
static int BTSearchRecord(struct tree *db,struct BTreeIterator *it,FSBufferDescriptor *bd,
                          uint16_t *len,void *hint){
    assert(lock&SFL_ATTRIBUTE);++lookups;
    if(read_error)return read_error;
    if(!db->present||it->key!=db->id)return btNotFound;
    *len=db->len;
    memcpy(bd->bufferAddress,db->payload,*len<bd->itemSize?*len:bd->itemSize);
    return 0;
}
static int BTInsertRecord(struct tree *db,struct BTreeIterator *it,FSBufferDescriptor *bd,uint16_t len){
    assert(txn&&lock==(SFL_CATALOG|SFL_ATTRIBUTE)&&len==18);++inserts;
    if(insert_error)return insert_error;
    if(db->present)return EEXIST;
    db->present=1;db->id=it->key;db->len=len;memcpy(db->payload,bd->bufferAddress,len);return 0;
}
static int BTDeleteRecord(struct tree *db,struct BTreeIterator *it){
    assert(txn&&lock==(SFL_CATALOG|SFL_ATTRIBUTE)&&db->present&&db->id==it->key);
    if(del_error)return del_error;
    db->present=0;return 0;
}
static int BTFlushPath(struct tree *db){
    assert(txn&&lock==(SFL_CATALOG|SFL_ATTRIBUTE));
    int err=flush_error;flush_error=0;return err;
}
static int hfs_update(vnode_t vp,int flags) {
    assert(txn&&lock==(SFL_CATALOG|SFL_ATTRIBUTE)&&flags==HFS_UPDATE_FORCE);
    ++updates;return update_error;
}
static void hfs_mark_inconsistent(struct hfsmount *mp,int why){assert(why==HFS_ROLLBACK_FAILED);++rollback;}
"""
CHECK = r"""
static struct volume volume={99,0,"hfs"};
static struct tree tree;
static struct hfsmount mount={&volume,&tree,0,1};
static struct cnode node;
static struct vnode file;
static struct vnode_attr va;
static void reset(void) {
    assert(!txn&&!lock);
    tree=(struct tree){0};
    va=(struct vnode_attr){VATTR_BIT,0,0};
    node=(struct cnode){.c_fileid=1024,.c_attr={8}};
    file=(struct vnode){.cp=&node,.type=1};
    mount=(struct hfsmount){&volume,&tree,0,1};
    volume=(struct volume){99,0,"hfs"};nx769j_ram_mount_id=99;
    perm=begin_error=key_error=insert_error=read_error=update_error=0;
    flush_error=del_error=rollback=lookups=inserts=updates=commits=0;
}
static int get(void){
    va.va_supported=0;va.va_dataprotect_class=0;
    int err=nx_d_get(&file,&mount,&node,&va);
    assert(!txn&&!lock);
    if(err)return err;
    return VATTR_IS_SUPPORTED(&va,va_dataprotect_class)?0:ENOTSUP;
}
static int set(uint32_t c) {
    va.va_dataprotect_class=c;va.va_supported=0;
    int err=nx_d_authorize(&file,&mount,&va,0);
    if(!err)err=nx_d_set(&file,&mount,&node,&va);
    assert(!txn&&!lock&&!!va.va_supported==!err);
    return err;
}
static int cat_fail,removed,created;
static int cat_create(struct hfsmount *mp,unsigned id,void *in,void *attr,void *out){
    assert(txn&&lock==(SFL_CATALOG|SFL_ATTRIBUTE));if(!cat_fail)created++;return cat_fail;
}
static int cat_delete(struct hfsmount *mp,void *out,void *attr){assert(created==1&&!removed);++removed;return 0;}
static int create(bool explicit_d) {
    struct hfsmount *hfsmp=&mount;
    struct vnode_attr *vap=&va;
    int in_desc=0,attr=0,out_desc=0,error=0;
    const uint32_t new_id=node.c_fileid;
    removed=created=0;
    assert(!hfs_start_transaction(hfsmp));
    int held=hfs_systemfile_lock(hfsmp,SFL_CATALOG|SFL_ATTRIBUTE,HFS_EXCLUSIVE_LOCK);
    // INSERT_CREATE
    hfs_systemfile_unlock(hfsmp,held);hfs_end_transaction(hfsmp);
    return error;
}
int main(void) {
    reset();
    assert(get()==ENOTSUP&&!lookups&&!inserts&&!va.va_supported);
    node.c_attr.ca_recflags|=4;
    assert(get()==ENOTSUP&&lookups==1&&!inserts);
    for(unsigned i=0;i<10;i++)if(i!=4)assert(set(i)==ENOTSUP&&!inserts);
    assert(set(UINT32_MAX)==ENOTSUP);
    perm=EACCES;assert(set(4)==EACCES&&!commits);
    perm=EPERM;assert(set(4)==EPERM&&!commits);perm=0;
    assert(!set(4)&&inserts==1&&updates==1);
    assert(!get()&&va.va_dataprotect_class==4);
    assert(!set(4)&&inserts==1&&updates==1);
    assert(set(3)==ENOTSUP&&!get()&&va.va_dataprotect_class==4);
    printf("PASS unmarked, valid, invalid, denied and repeated D\n");

    // Exercise cnode replacement, a different inode, read-only mounts and stale IDs.
    struct cnode restored=node;file.cp=&restored;
    struct vnode_attr copy={VATTR_BIT,0,0};
    assert(!nx_d_get(&file,&mount,&restored,&copy)&&copy.va_dataprotect_class==4);
    ++node.c_fileid;file.cp=&node;assert(get()==ENOTSUP);--node.c_fileid;
    volume.flags=MNT_CPROTECT;assert(get()==ENOTSUP&&!nx_d_selected(&mount));
    volume.flags=MNT_RDONLY;assert(get()==ENOTSUP&&!nx_d_selected(&mount));
    volume.flags=0;++volume.id;assert(get()==ENOTSUP&&!nx_d_selected(&mount));
    --volume.id;strcpy(volume.f_fstypename,"apfs");assert(get()==ENOTSUP);
    strcpy(volume.f_fstypename,"hfs");file.type=2;
    assert(!get()&&va.va_dataprotect_class==4);
    file.type=3;assert(get()==ENOTSUP&&set(4)==ENOTSUP);
    file.type=1;file.rsrc=true;assert(get()==ENOTSUP&&set(4)==ENOTSUP);
    file.rsrc=false;file.system=true;assert(get()==ENOTSUP&&set(4)==ENOTSUP);
    file.system=false; file.journal=true;assert(get()==ENOTSUP&&set(4)==EPERM);
    file.journal=false;node.c_fileid=2;assert(get()==ENOTSUP&&set(4)==ENOTSUP);
    printf("PASS volume lifetime, inode identity and excluded types\n");

    reset();assert(!set(4));
    for(int i=0;i<18;i++){
        tree.payload[i]^=1;assert(get()==EIO&&set(4)==EIO&&inserts==1);
        tree.payload[i]^=1;
    }
    tree.len=0;assert(get()==EIO);tree.len=19;assert(get()==EIO);tree.len=18;
    read_error=EIO;assert(get()==EIO&&set(4)==EIO);
    read_error=EACCES;assert(get()==EACCES&&set(4)==EACCES);
    read_error=0;key_error=ENOMEM;assert(get()==ENOMEM&&set(4)==ENOMEM);
    key_error=0;assert(!get()&&va.va_dataprotect_class==4);
    va.va_supported=VATTR_BIT;va.va_dataprotect_class=3;
    assert(!nx_d_get(&file,&mount,&node,&va)&&va.va_dataprotect_class==3);
    printf("PASS malformed markers and native error propagation\n");

    reset();mount.jnl=0;assert(set(4)==ENOTSUP);
    mount.jnl=1;mount.hfs_attribute_vp=NULL;assert(set(4)==ENOTSUP);
    mount.hfs_attribute_vp=&tree;mount.hfs_flags=HFS_READ_ONLY;assert(set(4)==EROFS);
    mount.hfs_flags=0;node.c_flag=C_NOEXISTS;assert(set(4)==ENOENT);node.c_flag=0;
    begin_error=EBUSY;assert(set(4)==EBUSY&&!tree.present);
    begin_error=0;insert_error=ENOSPC;assert(set(4)==ENOSPC&&!tree.present);
    insert_error=0;flush_error=EIO;assert(set(4)==EIO&&!tree.present);
    update_error=ENOMEM;assert(set(4)==ENOMEM&&!tree.present&&node.c_attr.ca_recflags==8);
    del_error=EIO;assert(set(4)==EIO&&rollback==1);
    printf("PASS transaction, flush, allocation and rollback failures\n");

    reset();cat_fail=EEXIST;assert(create(true)==EEXIST&&!removed&&!inserts);
    cat_fail=0;assert(!create(false)&&!tree.present&&!removed);
    insert_error=ENOSPC;assert(create(true)==ENOSPC&&removed&&!tree.present);
    insert_error=0;flush_error=EIO;assert(create(true)==EIO&&removed&&!tree.present);
    assert(!create(true)&&!removed&&tree.present&&va.va_supported);
    assert(!txn&&!lock);
    printf("PASS create before publication and failure rollback\n");
    return 0;
}
"""


class ExplicitD(unittest.TestCase):
    def test_physical_image_cannot_include_the_experiment(self):
        guard = runpy.run_path(str(DEVICE/'scripts/build-nx769j-resident-image.py'))['check_hfs_mode']
        marks = [b'NX769J OwnerData HFSX explicit D only, unencrypted',
                 b'com.apple.system.unixnu.explicit-d.v1', b'_nx769j_hfs_d_mount\0']
        isolated = b'NX769J HFSX shadow base=read-only volatile=1 physical_writes=disabled'
        real = b'NX769J HFSX LUN0 first='
        guard(real, 'persistent', True)
        guard(isolated + b''.join(marks), 'shadow', True)
        for i in range(1, 8):
            subset = b''.join(v for j, v in enumerate(marks) if i & (1 << j))
            with self.assertRaises(ValueError):
                guard(real + subset, 'persistent', True)
            if i != 7:
                with self.assertRaises(ValueError):
                    guard(isolated + subset, 'shadow', True)

    def test_overlay_only(self):
        enabled = BUILD['explicit_d_enabled']
        self.assertFalse(enabled({}))
        self.assertFalse(enabled({'NX769J_HFS_SHADOW': '1'}))
        self.assertTrue(enabled({'NX769J_HFS_SHADOW': '1', 'NX769J_HFS_EXPLICIT_D': '1'}))
        for wrong in ('', '0', '2'):
            with self.assertRaises(ValueError):
                enabled({'NX769J_HFS_SHADOW': wrong, 'NX769J_HFS_EXPLICIT_D': '1'})
        with self.assertRaises(ValueError):
            enabled({'NX769J_HFS_SHADOW': '1', 'NX769J_HFS_EXPLICIT_D': '2'})

    def test_explicit_only(self):
        cc = os.environ.get('CC') or shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('C compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = BUILD['stage'](REFERENCE, DEVICE, root, explicit_d=True)
            vnode = next(p for p in files if p.name == 'hfs_vnops.c').read_text('latin-1')
            attr = next(p for p in files if p.name == 'hfs_attrlist.c').read_text('latin-1')
            self.assertIn('nx769j_hfs_d_mount(vnode_mount(ap->a_vp))) return ENOTSUP;', attr)
            self.assertLess(vnode.index('error = nx_d_authorize('), vnode.index('error = decmpfs_update_attributes(vp, vap);'))
            code = '\n'.join(s[1:] for s in KPATCH.read_text().splitlines() if s.startswith('+'))
            gate = code[code.index('bool nx769j_hfs_d_mount('):].split('\n#endif', 1)[0]
            helpers = vnode[vnode.index('extern bool nx769j_hfs_d_mount('):vnode.index('/*\n * Create a regular file.')]
            create = vnode[vnode.index('error = cat_create(hfsmp, new_id, &in_desc'):].split(
                '\n\tif (error == 0) {\n\t\t/* Update the parent directory */', 1)[0]
            source = root/'explicit.c'
            source.write_text(STUB + gate + '\n' + helpers + CHECK.replace('// INSERT_CREATE', create))
            exe = root/'explicit.exe'
            subprocess.run([cc, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-Wno-unused-parameter', *shlex.split(os.environ.get('CFLAGS','')),
                            '-UNDEBUG', source, '-o', exe], check=True, timeout=60)
            subprocess.run([exe], check=True, timeout=20)


if __name__ == '__main__':
    unittest.main()

