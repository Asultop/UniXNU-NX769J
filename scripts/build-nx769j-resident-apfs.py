#!/usr/bin/env python3
"""Build the pinned NX789J read-only APFS implementation for the NX769J resident kernel."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

REV='2399474bf91ca7bde0b535b628e609440dfd3cf6'
REL='patches/xnu-12377/added/bsd/miscfs/apfs'
RAMFS='patches/xnu-12377/added/bsd/miscfs/ramfs/ramfs.c'
SOURCES=['apfs_deflate','apfs_zbitmap','apfs_lib','apfs_vfsops','apfs_vnops','ramfs']

def ramfs_directory_attributes(source):
    """Publish the real locked entry count requested by desktop admission."""
    anchor='\tVATTR_RETURN(vap, va_nlink, node->rn_nlink);'
    if source.count(anchor)!=1:
        raise ValueError('RAMFS getattr entry-count anchor changed')
    return source.replace(anchor,anchor+'\n\tif (node->rn_type == VDIR) {\n'
        '\t\tVATTR_RETURN(vap, va_nchildren, node->rn_nentries);\n\t}',1)

def stage(src,dest):
    shutil.copytree(src,dest)
    p=dest/'apfs_vfsops.c'
    text=p.read_text()
    text=text.replace('#include <sys/redwood_input.h>\n#include <sys/redwood_virtio_blk.h>',
        'extern int nx769j_resident_volume_matches(dev_t,const uint8_t *);')
    text=text[:text.index('/* kern.redwood_memory:')]+text[text.index('SYSCTL_PROC(_kern, OID_AUTO, apfs_stats'):]
    text=text.replace('bool is_ufs = redwood_ufs_dev(rdev);','bool is_ufs = true;')
    text=text.replace('!is_ufs && !redwood_virtio_blk_dev(rdev)','false')
    text=text.replace('if (apfs_inode_get(&am->am_vol, APFS_ROOT_DIR_INO_NUM, &ino) == 0)',
        'if (nx769j_resident_volume_matches(vnode_specrdev(devvp),am->am_vol.volume_uuid) &&\n'
        '\t\t\t    apfs_inode_get(&am->am_vol, APFS_ROOT_DIR_INO_NUM, &ino) == 0)')
    if text.count('nx769j_resident_volume_matches')!=2:raise ValueError('missing signed volume binding')
    text=text.replace('extern int nx769j_resident_volume_matches', 'extern void nx769j_resident_mounted(dev_t,int);\nextern int nx769j_resident_volume_matches')
    text=text.replace('am->am_rdev = vnode_specrdev(devvp);','am->am_rdev = vnode_specrdev(devvp);\n\tnx769j_resident_mounted(am->am_rdev,1);')
    text=text.replace('if (apfs_the_mount == am) {','nx769j_resident_mounted(am->am_rdev,0);\n\tif (apfs_the_mount == am) {')
    text=text.replace('memcpy(fsap->f_uuid, am->am_nx.uuid','memcpy(fsap->f_uuid, am->am_vol.volume_uuid')
    text+='''
vnode_t nx769j_apfs_device(mount_t mp);
vnode_t nx769j_apfs_device(mount_t mp) {
    if (!mp || mp->mnt_op != &apfs_vfsops || !APFS_MP(mp)) return NULLVP;
    return APFS_MP(mp)->am_devvp;
}
'''
    p.write_text(text)
    p=dest/'apfs_lib.h'
    p.write_text(p.read_text().replace('struct apfs_vol {','struct apfs_vol {\n\tuint8_t volume_uuid[16];'))
    p=dest/'apfs_lib.c'
    p.write_text(p.read_text().replace('vol->incompat = le64(blk + 56);',
        'memcpy(vol->volume_uuid,blk+__builtin_offsetof(struct apfs_superblock,apfs_vol_uuid),16);\n\tvol->incompat = le64(blk + 56);'))
    # Exclude scheduling instrumentation private to the reference kernel.
    p=dest/'apfs_vnops.c'
    text=p.read_text().replace(', runnable0, run0;', ';').replace('\tthread_runnable_and_run_self(&runnable0, &run0);\n','')
    first=text.index('\t\t\tuint64_t runnable, run;')
    last=text.index('\t\t\tam->am_long_cpu',first)
    text=text[:first]+'\t\t\tam->am_prio_long[b]++;\n\t\t\tam->am_prio_long_wait[b] += waited;\n'+text[last:]
    text=text.replace('#define VOPFUNC int (*)(void *)',
        'static int nx_default_vnop(void *args) { (void)args; return vn_default_error(); }\n#define VOPFUNC int (*)(void *)')
    text=text.replace('(VOPFUNC)vn_default_error','nx_default_vnop')
    p.write_text(text)

def build(tree,device,out):
    repo=Path(os.environ.get('NX769J_REFERENCE',device/'3rds/nx789j-hakios-ios26'))
    source=repo/REL
    if not source.is_dir():raise ValueError('Missing NX789J APFS source tree')
    sys.path.insert(0,str(tree/'scripts'))
    recipe=tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/bsd_init.o.json'
    record=json.loads(recipe.read_text().strip().rstrip(','))
    compiler=runpy.run_path(str(tree/'scripts/build-nx769j-battery.py'))['compile_command']
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work=Path(tmp)
        dest=work/'miscfs/apfs'
        # Only source recorded in the selected revision is built.
        import tarfile,io
        archive=subprocess.check_output(['git','-C',repo,'archive','--format=tar',REV,REL,RAMFS])
        with tarfile.open(fileobj=io.BytesIO(archive)) as tf:tf.extractall(work/'ref',filter='data')
        stage(work/'ref'/REL,dest)
        ram=(work/'ref'/RAMFS).read_text()
        ram=ramfs_directory_attributes(ram)
        ram=ram.replace('#define VOPFUNC int (*)(void *)',
            'static int nx_ram_default(void *args) { (void)args; return vn_default_error(); }\n#define VOPFUNC int (*)(void *)')
        ram=ram.replace('(VOPFUNC)vn_default_error','nx_ram_default')
        ram=ram.replace('/* mount(2) with no arguments: an empty filesystem appears. */',
            'static void ramfs_free_tree(struct ramfs_node *);\n#include "Nx769jResidentSeed.inc"')
        ram=ram.replace('rm->rm_nodes = 1;', '''rm->rm_nodes = 1;
    int error = nx_import_seed(rm);
    if (error) {
        ramfs_free_tree(rm->rm_root);
        ramfs_node_free(rm->rm_root);
        lck_mtx_destroy(&rm->rm_lock,&ramfs_lck_grp);
        kfree_type(struct ramfs_node *,RAMFS_HASH_SIZE,rm->rm_hash);
        kfree_type(struct ramfs_mount,rm);
        return error;
    }''')
        if ram.count('nx_import_seed(rm)')!=1:raise ValueError('missing volatile import')
        (dest/'ramfs.c').write_text(ram)
        # Use the same D94AP group names as the host-side Data builder.
        groups=runpy.run_path(str(device/'scripts/build-nx769j-root.py'))['USERLAND_SYSTEM_GROUP_NAMES']
        (dest/'Nx769jSystemGroups.inc').write_text(''.join(
            json.dumps('systemgroup.com.apple.'+name)+',\n' for name in groups))
        shutil.copyfile(device/'package/storage/Nx769jResidentSeed.inc',dest/'Nx769jResidentSeed.inc')
        shutil.copyfile(device/'package/storage/Nx769jSkipSetup.h',dest/'Nx769jSkipSetup.h')
        shutil.copyfile(device/'package/storage/Nx769jSkipSetup.h',work/'Nx769jSkipSetup.h')
        objs=[]
        for name in SOURCES:
            obj=work/(name+'.o')
            cmd=compiler(record,obj,dest/(name+'.c'),tree)+['-I',str(work),'-Wno-missing-field-initializers',
                '-Wno-unused-function','-Wno-unused-variable','-Wno-sign-compare','-mstrict-align']
            if name=='apfs_deflate':
                resource=subprocess.check_output([cmd[0],'-print-resource-dir'],text=True).strip()
                cmd+=['-idirafter',resource+'/include']
            else:cmd+=['-mgeneral-regs-only']
            subprocess.run(cmd,cwd=record['directory'],check=True)
            objs.append(obj)
        lib=work/'libNX769JApfs.a'
        subprocess.run(['llvm-ar','--format=darwin','rcsD',lib,*objs],check=True)
        lib.replace(out/lib.name)
        (out/'apfs.json').write_text(json.dumps({'reference':REV,'path':REL,'files':SOURCES,
            'archive_sha256':hashlib.sha256((out/lib.name).read_bytes()).hexdigest()},indent=2)+'\n')

if __name__=='__main__' and os.environ.get('XNU_RESIDENT_IO')=='1':
    tree=Path(__file__).resolve().parents[1]
    build(tree,Path(os.environ['UNIXNU_DEVICE']),tree/'build/resident-apfs')
