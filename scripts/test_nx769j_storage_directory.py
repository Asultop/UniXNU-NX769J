"""Check cold APFS directory identity against the staged read-only source."""
import io
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

HEADER = r"""
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <string.h>
#define APFS_INO_EXT_TYPE_NAME 4
#define APFS_S_IFMT 0170000
#define APFS_S_IFDIR 0040000
#define APFS_S_IFREG 0100000
#define APFS_ROOT_DIR_INO_NUM 2
#define APFS_SYNTH_BASE (UINT64_C(0x0fffffffffffffff)-4095)
#define APFS_DT_DIR 4
#define APFS_DT_REG 8
#define bzero(p,n) memset((p),0,(n))
static uint16_t le16(const uint8_t *p) { return p[0] | (p[1]<<8); }
struct apfs_inode { uint64_t obj_id,parent_id; uint16_t mode; int32_t nchildren; };
static int calls, lookup_error;
static uint64_t returned_id;
static uint8_t returned_type;
static int apfs_lookup(int *vol, uint64_t parent, const char *s, size_t n,
                       uint64_t *child, uint8_t *type) {
    assert(*vol == 1 && parent == 5 && s[0] == 'a' && n == strlen(s));
    ++calls;
    *child = returned_id;
    *type = returned_type;
    return lookup_error;
}
"""

GET_NAME = r"""
static void get_name(struct apfs_inode *ino, void *val, uint16_t size,
                     char *name, size_t capacity) {
    struct {uint8_t *val; uint16_t val_len;} rec = {val,size};
    const uint8_t *xf;
    uint16_t xf_len;
"""

COMPONENT = r"""
}
static int component_for(struct apfs_inode ino, char *component_name) {
    int error = 0;
    uint64_t obj_id = ino.obj_id;
    struct {int am_vol; uint64_t am_root_id;} mount = {1,2}, *am = &mount;
    struct {char *cn_nameptr; int cn_namelen;} component, *cnp = NULL;
"""

TESTS = r"""
    if (error) {
        assert(!cnp);
        return -error;
    }
    if (cnp) assert(cnp->cn_nameptr == component_name);
    return cnp ? cnp->cn_namelen : 0;
}
int main(void) {
    struct apfs_inode ino = {10,5,APFS_S_IFDIR,3};
    uint8_t record[92 + 8 + 264] = {0}, *fields = record + 92;
    char name[256];
    fields[0]=1;
    fields[4]=APFS_INO_EXT_TYPE_NAME;
    uint8_t *value = fields + 8;
    returned_id = ino.obj_id;
    returned_type = APFS_DT_DIR;
    const char *invalid[] = {"", ".", "..", "a/b"};
    for (unsigned i=0; i<4; ++i) {
        fields[6]=(uint8_t)(strlen(invalid[i])+1);
        memcpy(value,invalid[i],fields[6]);
        get_name(&ino, record, sizeof(record), name, sizeof(name));
        assert(!component_for(ino,name) && !calls);
    }
    fields[6]=4;
    memcpy(value,"a\0b\0",4);
    get_name(&ino,record,sizeof(record),name,sizeof(name));
    assert(!name[0]);
    memcpy(value,"abcd",4);
    get_name(&ino,record,sizeof(record),name,sizeof(name));
    assert(!name[0]);
    fields[6]=0; fields[7]=1;
    memset(value,'a',255); value[255]=0;
    get_name(&ino,record,sizeof(record),name,255);
    assert(!name[0]);
    get_name(&ino,record,sizeof(record),name,sizeof(name));
    assert(component_for(ino,name)==255 && calls==1);
    ino.obj_id=2; assert(!component_for(ino,name));
    ino.obj_id=5; assert(component_for(ino,name)==-EIO);
    ino.obj_id=10; ino.parent_id=APFS_SYNTH_BASE;
    assert(component_for(ino,name)==-EIO && calls==1);
    ino.parent_id=1;
    assert(component_for(ino,name)==-EIO && calls==1);
    ino.parent_id=5; returned_id=11;
    assert(component_for(ino,name)==-EIO);
    returned_id=10; returned_type=APFS_DT_REG;
    assert(component_for(ino,name)==-EIO);
    returned_type=APFS_DT_DIR; lookup_error=EIO;
    assert(component_for(ino,name)==-EIO && calls==4);
    lookup_error=ENOENT;
    assert(component_for(ino,name)==-EIO && calls==5);
    lookup_error=ENXIO;
    assert(component_for(ino,name)==-ENXIO && calls==6);
    lookup_error=0;
    ino.mode=APFS_S_IFREG;
    /* A multi-link inode must use its sibling origin. */
    get_name(&ino,record,sizeof(record),name,sizeof(name));
    assert(!component_for(ino,name) && calls==6);
    ino.nchildren=1;
    get_name(&ino,record,sizeof(record),name,sizeof(name));
    assert(component_for(ino,name)==-EIO && calls==7);
    returned_type=APFS_DT_REG;
    assert(component_for(ino,name)==255 && calls==8);
}
"""


class DirectoryIdentity(unittest.TestCase):
    def test_cold_component(self):
        tool = runpy.run_path(str(ROOT/'scripts/build-nx769j-resident-apfs.py'))
        repo = Path(os.getenv('NX769J_REFERENCE', ROOT/'3rds/nx789j-hakios-ios26'))
        blob = subprocess.check_output(['git', '-C', repo, 'archive', '--format=tar',
                                        tool['REV'], tool['REL']])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with tarfile.open(fileobj=io.BytesIO(blob)) as archive:
                archive.extractall(root/'src', filter='data')
            dest = root/'staged'
            tool['stage'](root/'src'/tool['REL'], dest, ROOT)
            lib = (dest/'apfs_lib.c').read_text()
            vfs = (dest/'apfs_vfsops.c').read_text()
            unpack = lib[lib.index('static int\nxfields_find'):lib.index('int\napfs_inode_get(')]
            name = lib[lib.index('\tif (name && capacity)'):lib.index('\t/* the size of the contents is')]
            begin = vfs.index('\tif (!error && component_name[0]')
            check = vfs[begin:vfs.index('\tapfs_unlock(am);', begin)]
            self.assertIn('dvp == NULLVP && cnp == NULL ? component_name : NULL', vfs)
            alias = vfs.index('am->am_synth[i].alias && am->am_synth[i].id == obj_id')
            self.assertIn("component_name[0] = '\\0';", vfs[alias:begin])
            source = root/'directory.c'
            source.write_text(HEADER + unpack + GET_NAME + name + COMPONENT + check + TESTS)
            compiler = os.getenv('CC') or shutil.which('clang') or shutil.which('gcc')
            binary = root/'directory.exe'
            subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Werror',
                            str(source), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
