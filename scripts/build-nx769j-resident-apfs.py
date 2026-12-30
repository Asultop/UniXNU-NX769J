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
UNION_PATCH = 'Nx769jApfsUnionMkdir.patch'
DIRECT_PATCH = 'Nx769jApfsCsDirect.patch'
SCRATCH_PATCH = 'Nx769jApfsCsScratch.patch'
SCRATCH_SOURCE = 'Nx769jCsScratch.inc'


def union_mkdir_enabled(environ):
    return (app_alias_enabled(environ) and environ.get('XNU_RESIDENT_IO') == '1'
            and environ.get('UNIXNU_IPSW_BUILD') == '24A446')


def cs_direct_enabled(environ):
    option = environ.get('NX769J_CS_DIRECT_READ', '0')
    if option == '0':
        return False
    required = ('NX769J_CS_POOL', 'NX769J_CS_PIPELINE', 'NX769J_APFS_BOOT_QUARTERS',
                'NX769J_UFS_ROOT_PAIR', 'NX769J_ROOT_VERIFY_PAIR', 'NX769J_RESIDENT_SHA2')
    if (option != '1' or not union_mkdir_enabled(environ)
            or environ.get('UNIXNU_XNU_ARCH') != 'arm64e' or environ.get('UNIXNU_IOS_VERSION') != '27.0'
            or any(environ.get(k) != '1' for k in required)):
        raise ValueError('NX769J_CS_DIRECT_READ requires the paired arm64e 24A446 APFS scan')
    return True


def cs_scratch_enabled(environ):
    option = environ.get('NX769J_CS_SCRATCH', '0')
    if option == '0':
        return False
    if option != '1' or not cs_direct_enabled(environ):
        raise ValueError('NX769J_CS_SCRATCH requires the 24A446 direct four-way signature scan')
    return True


def ramfs_directory_attributes(source):
    """Publish the real locked entry count requested by desktop admission."""
    anchor='\tVATTR_RETURN(vap, va_nlink, node->rn_nlink);'
    if source.count(anchor)!=1:
        raise ValueError('RAMFS getattr entry-count anchor changed')
    return source.replace(anchor,anchor+'\n\tif (node->rn_type == VDIR) {\n'
        '\t\tVATTR_RETURN(vap, va_nchildren, node->rn_nentries);\n\t}',1)

def ramfs_data_pages(source):
    """Keep changes local to the pinned writable Data implementation."""
    start = source.index('static void *\nramfs_page_alloc(bool wait)')
    end = source.index('/*\n * Make the page array', start)
    source = source[:start] + '#include "Nx769jRamfsPages.inc"\n\n' + source[end:]
    edits = [
        ('\t\terror = ramfs_store(node, off, bounce, len, &spare);\n'
         '\t\tlck_mtx_unlock(&rm->rm_lock);',
         '\t\terror = ramfs_store(node, off, bounce, len, &spare);\n'
         '\t\tuint64_t used = rm->rm_pages;\n'
         '\t\tunsigned cause = !error ? 0 : off / PAGE_SIZE >= node->rn_nslots ? 1 :\n'
         '\t\t    used >= rm->rm_max_pages ? 2 : 3;\n'
         '\t\tlck_mtx_unlock(&rm->rm_lock);\n'
         '\t\tnx_ramfs_write_event(vp, off, len, used, rm->rm_max_pages, cause, error);'),
        ('\tsp->f_bfree = sp->f_bavail = rm->rm_max_pages;\n\tsp->f_bused = 0;',
         '\tsp->f_bfree = sp->f_bavail = rm->rm_max_pages - MIN(rm->rm_pages, rm->rm_max_pages);\n'
         '\tsp->f_bused = rm->rm_pages;'),
        ('\tsp->f_ffree = rm->rm_max_pages - 1;',
         '\tsp->f_ffree = rm->rm_max_pages - MIN(rm->rm_nodes, rm->rm_max_pages);'),
    ]
    for old, new in edits:
        if source.count(old) != 1:
            raise ValueError('RAMFS allocation or accounting anchor changed')
        source = source.replace(old, new, 1)
    return source

def app_alias_enabled(environ=None):
    value = (os.environ if environ is None else environ).get('NX769J_APFS_APP_ALIAS', '0')
    if value not in ('0', '1'):
        raise ValueError('NX769J_APFS_APP_ALIAS must be 0 or 1')
    return value == '1'


def boot_quarters_enabled(environ=None):
    value = (os.environ if environ is None else environ).get('NX769J_APFS_BOOT_QUARTERS', '0')
    if value not in ('0', '1'):
        raise ValueError('NX769J_APFS_BOOT_QUARTERS must be 0 or 1')
    return value == '1'


def stage(src,dest,device=None,*,app_alias=False,cs_direct=False,cs_scratch=False):
    if cs_scratch and not cs_direct:
        raise ValueError('CS scratch requires direct CS reads')
    if cs_direct and not app_alias:
        raise ValueError('Direct CS reads require the APFS alias configuration')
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
    # Restrict patch application to this temporary copy. A build directory
    # can itself live inside a Git checkout.
    device = device or Path(__file__).resolve().parents[1]
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(dest.resolve().parent))
    patches = ['Nx769jApfsDirectory.patch', 'Nx769jApfsLinks.patch',
               'Nx769jApfsNoCache.patch', 'Nx769jApfsCold.patch',
               'Nx769jApfsReaddir.patch', 'Nx769jApfsWideAttributes.patch',
               'Nx769jApfsBootRead.patch']
    if app_alias:
        patches += ['Nx769jApfsNamespace.patch', UNION_PATCH]
    if cs_direct:
        patches.append(DIRECT_PATCH)
    if cs_scratch:
        patches.append(SCRATCH_PATCH)
        shutil.copyfile(device/'package/storage'/SCRATCH_SOURCE, dest/SCRATCH_SOURCE)
    for name in patches:
        patch = device / 'package/storage' / name
        subprocess.run(['git','apply','--no-index','--whitespace=error','-'],
                       input=patch.read_text(encoding='utf-8').encode(),
                       cwd=dest, env=env, check=True)
    vfs = (dest/'apfs_vfsops.c').read_text()
    if vfs.count('apfs_inode_get_named(') != (2 if app_alias else 1):
        raise ValueError('APFS directory component patch did not apply')
    if vfs.count('error = nx_app_install(am);') != int(app_alias):
        raise ValueError('APFS application namespace selection mismatch')
    lookup = (dest/'apfs_vnops.c').read_text()
    if cs_scratch and (lookup.count('#include "Nx769jCsScratch.inc"') != 1 or
                       lookup.count('nx_cs_close(generation, target, buf)') != 1 or
                       (dest/'apfs_lib.c').read_text().count('nx769j_cs_enter(job->generation,') != 1 or
                       (dest/'apfs_lib.c').read_text().count('nx769j_cs_leave(job->generation,') != 1):
        raise ValueError('Incomplete APFS CS scratch handoff')
    if (lookup.count('nx769j_apfs_cs_read(') != 2 * int(cs_direct) or
            lookup.count('nx_cs_take_buffer(vp, uio, &ino)') != int(cs_direct)):
        raise ValueError('APFS direct CS read selection mismatch')
    if (lookup.count('if (nx769j_union_mkdir_miss(dvp, cnp))') != int(app_alias)
            or lookup.count('nx769j_union_mkdir_miss(') != 2 * int(app_alias)):
        raise ValueError('APFS union mkdir lookup selection mismatch')
    if (dest/'apfs_vnops.c').read_text().count('apfs_current_origin(an, &origin)') != 1:
        raise ValueError('APFS link identity patch did not apply')
    if (dest/'apfs_vnops.c').read_text().count('uio->uio_segflg == UIO_SYSSPACE') != 1:
        raise ValueError('APFS kernel read policy patch did not apply')

def build(tree,device,out):
    app_alias = app_alias_enabled()
    union_mkdir = union_mkdir_enabled(os.environ)
    cs_direct = cs_direct_enabled(os.environ)
    cs_scratch = cs_scratch_enabled(os.environ)
    quarters = boot_quarters_enabled()
    pool = os.environ.get('NX769J_CS_POOL', '0')
    if pool not in ('0', '1'):
        raise ValueError('NX769J_CS_POOL must be 0 or 1')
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
        stage(work/'ref'/REL,dest,device,app_alias=app_alias,cs_direct=cs_direct,cs_scratch=cs_scratch)
        if pool == '1':
            shutil.copyfile(device/'package/storage/Nx769jBootPool.inc', dest/'Nx769jBootPool.inc')
            with (dest/'apfs_vfsops.c').open('a') as f:
                f.write('\n#include "Nx769jBootPool.inc"\n')
        ram=(work/'ref'/RAMFS).read_text()
        ram=ramfs_data_pages(ramfs_directory_attributes(ram))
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
        shutil.copyfile(device/'package/storage/Nx769jRamfsPages.inc',dest/'Nx769jRamfsPages.inc')
        shutil.copyfile(device/'package/storage/Nx769jSkipSetup.h',dest/'Nx769jSkipSetup.h')
        shutil.copyfile(device/'package/storage/Nx769jSkipSetup.h',work/'Nx769jSkipSetup.h')
        objs=[]
        for name in SOURCES:
            obj=work/(name+'.o')
            cmd=compiler(record,obj,dest/(name+'.c'),tree)+['-I',str(work),'-Wno-missing-field-initializers',
                '-Wno-unused-function','-Wno-unused-variable','-Wno-sign-compare','-mstrict-align']
            if app_alias:
                cmd.append('-DNX769J_APFS_APP_ALIAS=1')
            if union_mkdir and name == 'apfs_vnops':
                cmd.append('-DNX769J_APFS_UNION_MKDIR=1')
            if cs_direct and name == 'apfs_vnops':
                cmd.append('-DNX769J_CS_DIRECT_READ=1')
            if cs_scratch and name in ('apfs_lib', 'apfs_vnops'):
                cmd.append('-DNX769J_CS_SCRATCH=1')
            if quarters and name == 'apfs_lib':
                cmd.append('-DNX769J_APFS_BOOT_QUARTERS=1')
            if name=='apfs_deflate':
                resource=subprocess.check_output([cmd[0],'-print-resource-dir'],text=True).strip()
                cmd+=['-idirafter',resource+'/include']
            else:cmd+=['-mgeneral-regs-only']
            subprocess.run(cmd,cwd=record['directory'],check=True)
            objs.append(obj)
        lib=work/'libNX769JApfs.a'
        subprocess.run(['llvm-ar','--format=darwin','rcsD',lib,*objs],check=True)
        lib.replace(out/lib.name)
        manifest = {'reference':REV,'path':REL,'files':SOURCES,
                    'archive_sha256':hashlib.sha256((out/lib.name).read_bytes()).hexdigest()}
        if app_alias:
            manifest['NX769J_APFS_APP_ALIAS'] = 1
        if union_mkdir:
            manifest['NX769J_APFS_UNION_MKDIR'] = 1
            manifest['union_mkdir_sha256'] = hashlib.sha256(
                (device/'package/storage'/UNION_PATCH).read_bytes()).hexdigest()
        if cs_direct:
            manifest['NX769J_CS_DIRECT_READ'] = 1
            manifest['cs_direct_sha256'] = hashlib.sha256(
                (device/'package/storage'/DIRECT_PATCH).read_bytes()).hexdigest()
        if cs_scratch:
            manifest['NX769J_CS_SCRATCH'] = 1
            manifest['cs_scratch_inputs'] = {
                name: hashlib.sha256((device/'package/storage'/name).read_bytes()).hexdigest()
                for name in (SCRATCH_PATCH, SCRATCH_SOURCE)}
        if pool == '1':
            manifest['NX769J_CS_POOL'] = 1
        if quarters:
            manifest['NX769J_APFS_BOOT_QUARTERS'] = 1
        (out/'apfs.json').write_text(json.dumps(manifest,indent=2)+'\n')

if __name__=='__main__' and os.environ.get('XNU_RESIDENT_IO')=='1':
    tree=Path(__file__).resolve().parents[1]
    build(tree,Path(os.environ['UNIXNU_DEVICE']),tree/'build/resident-apfs')
