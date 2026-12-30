#!/usr/bin/env python3
"""Stage the read-only D94AP application view on a fresh strict-fileset source copy.

Use the prepared R87/R136 XNU .cache/xnu-work tree as --source. The optional
--kern-exec and --vfs-conf overrides must be supplied together and point at
the corresponding staged HFSX sources. Read kpi_vfs.c alongside vfs_conf.c.
Use --metal for the pinned gpuaddon, trustcache and pair.json directory.
Keep the storage adapter's include directory on the compiler search path. This command does not mount anything.
"""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import runpy

ROOT = Path(__file__).resolve().parents[1]
KERN = 'bsd/kern/kern_exec.c'
CONF = 'bsd/vfs/vfs_conf.c'
VFS = 'bsd/miscfs/bindfs/bind_vfsops.c'
VN = 'bsd/miscfs/bindfs/bind_vnops.c'
SYSCALLS = 'bsd/vfs/vfs_syscalls.c'
KPI = 'bsd/vfs/kpi_vfs.c'
FD = 'bsd/kern/kern_descrip.c'
RECLAIM = 'osfmk/vm/vm_reclaim.c'
VM = runpy.run_path(str(ROOT/'scripts/nx769j_vm_reclaim.py'))
BASE = {
    RECLAIM: VM['ORIGINAL'],
    SYSCALLS: '1a37671a4dbdc296ba85b6a7337aaa35a764d282d85fb7a4ffc4258b86d85e5b',
    KPI: 'b8beced215f10d45d95c5f0e540aeca755775ab6e85ab6654908bc89d57e93d0',
    FD: '032b0ea85b519941b9c719c0b7dc771f5afd79c00dcea0020fee3933c4209bb9',
    KERN: 'ab321a4847cc07767f88a0f0bf64548b27d48af579c1a3a74f21fa3919846512',
    CONF: '6d230506e246ed2cb27a378951c3bd459fb61e846026375dd868243405ac6eb1',
    VFS: 'e74801a32bbfa0d48e1a7778492c0ba59e5ac26984aac58cd1a90d77932188dc',
    VN: 'cd0dc538da216410b4c7e8c3290245fc700320a687c9831891fd2711fd3b159f',
}
PATCHES = ('nx769j-resident-bind-cold.patch', 'nx769j-resident-bind-readdir.patch',
           'nx769j-prelink-apps.patch', 'native-union-root-checkdirs.patch',
           'nx769j-resident-system-mount.patch', 'nx769j-resident-clock-appearance.patch',
           'nx769j-resident-hfs-file-class.patch')
HEADERS = ('Nx769jPrebootReuse.inc', 'Nx769jPrelinkApps.inc', 'Nx769jPrelinkAddon.inc', 'Nx769jPrelinkAirWarm.inc')
PAIR = 'Nx769jPrelinkPair.inc'


def require(value, error):
    if not value:
        raise ValueError(error)


def digest(data):
    return sha256(data).hexdigest()


def checked(path):
    require(path.is_file() and not path.is_symlink(), 'Expected regular source ' + str(path))
    return path.read_bytes()


def once(data, old, new):
    require(data.count(old) == 1, 'Unexpected source context ' + repr(old[:80]))
    return data.replace(old, new)


def port_patch(name, patch, kpi):
    """Keep the board fixes in one place. R136 has no resident IO or extra root ref."""
    guard = b'defined(NX769J_RESIDENT_IO) && NX769J_RESIDENT_IO'
    if name == 'native-union-root-checkdirs.patch':
        # The compensating vnode_ref in the other hunk never existed on R136.
        start = b'--- a/bsd/vfs/vfs_syscalls.c\n'
        require(patch.count(start) == 1, 'Expected one checkdirs hunk')
        return patch[patch.index(start):]
    if name == 'nx769j-resident-clock-appearance.patch':
        patch = once(patch, b' \treturn true;\n }\n', b' \treturn any;\n }\n')
        require(patch.count(guard + b' && (DEVELOPMENT || DEBUG)') == 2, 'Unexpected clock guards')
        return patch.replace(guard + b' && ', b'')
    if name == 'nx769j-resident-system-mount.patch':
        return once(patch, guard + b' && defined(XNU_OWNER_UNION_SYSTEMOS)',
                    b'defined(XNU_OWNER_UNION_SYSTEMOS)')
    if name == 'nx769j-resident-hfs-file-class.patch':
        # Use the authenticated Data mount ID. R136 has no resident-only
        # function above nx769j_ram_class_d() and builds both objects with CONFIG_PROTECT.
        anchor = b'\nstatic bool\nnx769j_ram_class_d(vnode_t vp)\n'
        require(kpi.count(anchor) == 1, 'Missing mount ID guard')
        prefix = kpi.split(anchor)[0].splitlines()[-2:]
        require(prefix[0].startswith(b'\tprintf("NX769J OwnerData class D ') and prefix[1] == b'}',
                'Unexpected OwnerData class setup')
        patch = once(patch, b' }\n #endif\n \n+#if ' + guard, b' ' + prefix[0] + b'\n }\n \n+#if ' + guard)
        # Preserve R136's handling of successful native metadata and ENOTSUP.
        patch = once(patch,
            b' \t\tif (!error && VATTR_IS_SUPPORTED(&va, va_dataprotect_class) &&\n'
            b' \t\t    va.va_dataprotect_class != 0) {\n \t\t\t*retval = va.va_dataprotect_class;',
            b' \t\tif (!error) {\n \t\t\tif (VATTR_IS_SUPPORTED(&va, va_dataprotect_class)) {\n'
            b' \t\t\t\t*retval = va.va_dataprotect_class;')
        require(patch.count(guard) == 6, 'Unexpected class guards')
        return patch.replace(guard, b'CONFIG_PROTECT')
    return patch


def metal_inputs(root):
    """Verify the exact signed D94AP pair and emit a read-only per-member inventory."""
    pair = runpy.run_path(str(ROOT/'scripts/nx769j_metal_pair.py'))
    metal = runpy.run_path(str(ROOT/'scripts/nx769j_nativemetal_mainline.py'))
    raw = pair['read_file'](root, 'pair.json', 65536)
    receipt = digest(raw)
    versioned = runpy.run_path(str(ROOT/'package/gpu/air/versioned_pair.py'))
    if receipt in versioned['PRODUCTION']:
        return versioned['metal_inputs'](root, receipt)
    require(receipt == versioned['BASE'] and
            raw == checked(ROOT/'scripts/data/nx769j-mainline-pair.json').replace(b'\r\n', b'\n'),
            'Wrong signed 19d7e705 receipt')
    record = json.loads(raw)
    identity = metal['identity'](metal['pins']())
    require(all(record.get(key) == val for key, val in identity.items()), 'Wrong GPU source or kernel ABI')
    addon = pair['read_file'](root, 'gpuaddon')
    trust = pair['read_file'](root, 'trustcache')
    require(digest(addon) == record['gpuaddon_sha256'] and digest(trust) == record['trustcache_sha256'],
            'Wrong NGPUADD2 or boot trust cache')
    entries = pair['decode_addon'](addon)
    require(len(entries) == record['entries'] == 17 and
            'daemons/org.unixnu.nx769j.vktest.plist' in entries and
            b'backend NativeMetalV2\nabi 2\n' in entries['addons/NativeAdrenoMetal.manifest'][1] and
            {b'backboardd', b'SpringBoard', b'Preferences'} <=
            set(entries['addons/NativeAdrenoMetal.clients'][1].splitlines()), 'Incomplete desktop addon')
    marker = metal['marker'](identity)
    pages = {}
    for key, name in (('plugin', pair['ADDON_PATH']), ('vktest', 'bin/vktest')):
        data = entries[name][1]
        external = {1: entries['addons/' + pair['INFO']][1], 3: entries['addons/' + pair['SEAL']][1]}
        cd, pages[key], _ = pair['signature'](data, key == 'plugin', external if key == 'plugin' else {})
        require(digest(data) == record[key+'_sha256'] and cd == record[key+'_cdhash'] and
                data.count(marker) == 1 and trust.count(bytes.fromhex(cd)) == 1,
                'Unexpected signed identity in ' + name)
    start, end = pair['OFFSETS'][2:4]
    require(trust[start:end] == pair['gpu_module'](record['plugin_cdhash'], record['vktest_cdhash']),
            'Wrong paired GPU module')
    def array(value):
        return '{' + ','.join(f'0x{byte:02x}' for byte in bytes.fromhex(value)) + '}'
    lines = [
        '// Generated from the reviewed 24A446 NativeMetal V2 pair.',
        f'#define NX_PRELINK_ADDON_SIZE {len(addon)}u',
        f'#define NX_PRELINK_FILES {len(entries)}u',
        'static const uint8_t nx_prelink_addon_sha[32] = ' + array(digest(addon)) + ';',
        'static const uint8_t nx_prelink_plugin_cd[20] = ' + array(record['plugin_cdhash']) + ';',
        'static const uint8_t nx_prelink_probe_cd[20] = ' + array(record['vktest_cdhash']) + ';',
        'static const struct nx_addon_member nx_prelink_files[NX_PRELINK_FILES] = {',
    ]
    for key, (mode, data, _) in entries.items():
        lines.append(f'\t{{ {json.dumps(key)}, 0{mode:o}, {len(data)}, {array(digest(data))} }},')
    return ('\n'.join(lines) + '\n};\n').encode(), dict(receipt=record, pages=pages, order=list(entries))


def reported_revision(header, addon, record):
    """Require the staged kernel's PLGPU line to identify its signed plugin."""
    prefix = b'#define NX_PAIR_METAL_REV '
    def definitions(data):
        return [line[len(prefix):] for line in data.splitlines() if line.startswith(prefix)]
    explicit = definitions(header)
    default = definitions(addon)
    rev = record['nativemetal_revision']
    require(len(rev) == 40 and all(c in '0123456789abcdef' for c in rev) and
            default == [b'"19d7e705"'] and
            (explicit or default) == [f'"{rev[:8]}"'.encode()] and
            addon.count(b'NX769J PLGPU rev=" NX_PAIR_METAL_REV " same=') == 1 and
            addon.index(b'#include "Nx769jPrelinkPair.inc"') <
            addon.index(b'#ifndef NX_PAIR_METAL_REV') < addon.index(b'NX769J PLGPU rev='),
            'Wrong PLGPU generation report')
    return rev[:8]


def addon_tail(source):
    source = once(source, b'native_gpu_addon_prepare(p, scratch);',
                  b'native_gpu_addon_prepare(p, scratch, data_mount);')
    source = once(source, b'\tif (!error) native_staged_apps_prepare(p, scratch, data_mount);\n', b'')
    call = b'\t\tnx769j_storage_service(p, scratch, data_mount);'
    return once(source, call, call + b'\n\t\tnx_air_start(data_mount);')


def addon_source(source):
    """Remove both R136 installers. Keep the overlay and Data mount helpers."""
    def replace_span(first, end, body=b''):
        nonlocal source
        require(source.count(first) == source.count(end) == 1 and source.index(first) < source.index(end),
                'Ambiguous legacy installer boundary ' + repr(first))
        source = source[:source.index(first)] + body + source[source.index(end):]

    replace_span(b'/* The GPU addon of the boot payload', b'/* Track this boot',
                 b'extern int native_ram_block_gpu_addon(const uint8_t **, uint64_t *) __attribute__((weak_import));\n')
    replace_span(b'static int\nnative_gpu_addon_equal(', b'/* The OS cryptex where')
    replace_span(b'static void\nnative_gpu_addon_prepare(', b'volatile int native_staged_apps_stage =')
    replace_span(b'static uint64_t native_staged_apps_bytes;', b'/* The 24A446 restore ships',
                 b'char native_staged_apps_path[96];\n\n')
    source = once(source, b'Only with boot-arg gpu-addon=1.', b'Only with boot-arg sheng-gpu-addon=1.')
    signature = b'nx769j_storage_file(const char *path, mount_t expected, uint32_t size, const uint8_t digest[32])'
    source = once(source, signature,
                  b'nx_prelink_checked_file(const char *path, mount_t expected, uint32_t size,\n'
                  b'    const uint8_t digest[32], uint32_t mode)')
    source = once(source,
        b'\t    (expected ? vnode_mount(vp) != expected || !VATTR_IS(&va, va_nlink, 1) :',
        b'\t    (mode && (va.va_mode & 07777) != mode) ||\n'
        b'\t    (expected ? vnode_mount(vp) != expected || !VATTR_IS(&va, va_nlink, 1) :')
    point = b'static int\nnx769j_storage_clones('
    source = once(source, point, b'static int\n' + signature +
                  b'\n{\n\treturn nx_prelink_checked_file(path, expected, size, digest, 0);\n}\n\n'
                  b'#include "Nx769jPrelinkAddon.inc"\n#include "Nx769jPrelinkAirWarm.inc"\n\n' + point)
    return addon_tail(source)


def bluetooth_tail(kernel):
    site = b'\tif (!error && desktop) nx769j_interface_namer(p, scratch, data_mount);'
    require(kernel.count(site)==1 and kernel.index(site)>kernel.index(b'nx769j_prelink_validate(data_mount, device)'),
        'Unverified Bluetooth startup site')
    kernel = kernel.replace(site,site+b"""
	if (!error && desktop) {
		extern void nx769j_bluetooth_start(void);
		nx769j_bluetooth_start();
	}""")
    return kernel


def audit(files, inputs, bluetooth=False, ubwc=False):
    source = files[KERN]
    for marker in (b'nx769j_hfs_preboot_tree(data_root)', b'nx_prelink_apps(apps)',
                   b'nx769j_ls_prepare(data_root, ready && !error)',
                   b'nx769j_apps_mount(p, scratch)', b'nx769j_d94_runtime(p, scratch, data_root, data_mount)'):
        require(source.count(marker) == 1, 'Missing or repeated ' + marker.decode())
    for marker in (b'native_ls_store_drop(', b'native_gestalt_cache_drop(',
                   b'nx769j_ls_move(', b'native_cryptex_os_view(', b'nx769j_ram_mkdir(',
                   b'native_gpu_addon_write(', b'native_staged_apps_prepare(', b'native_gpu_addon_parents('):
        require(marker not in source, 'Unsafe legacy action ' + marker.decode())
    tail = b'native_owner_data_prepare(proc_t'
    expected = addon_tail(inputs[KERN].split(tail, 1)[1])
    if bluetooth:
        expected = bluetooth_tail(expected)
    require(tail in source and source.split(tail, 1)[1] == expected,
            'Storage adapter changed after application staging')
    require(b'root_ref_balanced' not in source and
            files[SYSCALLS].count(b'if (fdp->fd_cdir == olddp && rootvnode == olddp)') == 1,
            'Mismatched rootvnode reference policy')
    auth = b'if (!cache_authorized) { error = EAUTH; goto done; }'
    mark = b'vfs_setmntsystem(cache_mount);'
    require(source.count(mark) == 1 and source.index(auth) < source.index(mark) <
            source.index(b'native_owner_cache_stage = 5;'), 'Unverified SystemOS flag')
    require(source.count(b'nx769j_clock_appearance(imgp, new_ptr_size);') == 1 and
            source.count(b'PE_parse_boot_argn("nx769j-plain-clock"') == int(not ubwc) and
            source.count(b'PE_parse_boot_argn("nx-clock"') == int(ubwc), 'Unexpected clock policy')
    require(files[KPI].count(b'nx769j_poster_class(ctx)') == 1 and
            files[KPI].count(b'vfs_mount_id(mp) == id') == 1 and
            files[FD].count(b'!VATTR_IS_SUPPORTED(&va, va_dataprotect_class) && nx769j_fd_class_d(vp)') == 1,
            'Missing scoped file class')
    require(digest(files[RECLAIM]) == VM['FIXED'], 'Unbalanced deferred reclaim')
    first = b'.vfc_vfsops = &bindfs_vfsops,'
    original = inputs[CONF]
    require(original.count(first) == 1, 'Expected a single bindfs registration')
    before, rest = original.split(first)
    expected = before + first + rest.replace(b'.vfc_vfsflags = VFC_VFS64BITREADY,',
        b'.vfc_vfsflags = VFC_VFS64BITREADY | VFC_VFSREADDIR_EXTENDED,', 1)
    require(expected != original and files[CONF] == expected, 'Unexpected VFS registration change')
    require(b'nx769j_bind_lower_path(' in files[VFS] and b'vn_getpath_fsenter(' in files[VFS],
            'Missing cold VGET fallback')
    require(b'bindfs_fix_dots(' in files[VN] and b'vnode_readdir64(lvp, reader,' in files[VN],
            'Missing extended directory path')


def stage(source, destination, kern_exec, vfs_conf, metal, bluetooth=False, handoff=False, hub=False, ubwc=False, wcn=False, board_smmu=False):
    require(not hub or handoff, 'SE4 requires verified peripheral handoff')
    source, out = Path(source).resolve(), Path(destination)
    require(bool(kern_exec) == bool(vfs_conf), 'Supply both HFSX overrides or neither')
    require(not out.exists() and not out.is_symlink() and not out.resolve().is_relative_to(source),
            'Choose an unused output directory outside the XNU tree')
    inputs = {name: checked(source/name) for name in BASE}
    require({k:digest(v) for k,v in inputs.items()} == BASE, 'Expected the exact R87/R136 fileset source')
    if kern_exec:
        inputs[KERN] = checked(Path(kern_exec))
        inputs[CONF] = checked(Path(vfs_conf))
        inputs[KPI] = checked(Path(vfs_conf).with_name('kpi_vfs.c'))
        require(digest(inputs[KPI]) == 'f6b20607ea5de527f48dcc511a51a350818693c6aace2af586c0cfcae8e9d238' and
                b'nx769j_prelink_validate(data_mount, device)' in inputs[KERN] and
                b'.vfc_vfsops = &hfs_vfsops,' in inputs[CONF], 'Wrong HFSX source inputs')
    header, signed = metal_inputs(Path(metal))
    revision = reported_revision(header, checked(ROOT/'package/storage/Nx769jPrelinkAddon.inc'),
                                 signed['receipt'])
    versioned = b'#define NX_PAIR_VERSIONED 1' in header
    extras=()
    if versioned:
        require(board_smmu and wcn and kern_exec and
                digest(inputs[KERN])=='f0c4aa8628d796f7ad26ad61d3896094470254c0e3c8ed007f8c29815cde94c6',
                'The new version requires the supervised board display and physical Data profile')
        extras=('Nx769jPrelinkGeneration.inc','Nx769jPairInflate.inc')
    out.mkdir(parents=True, exist_ok=False)
    out = out.resolve()
    for name, data in inputs.items():
        path = out/name
        path.parent.mkdir(exist_ok=True, parents=True)
        if name == RECLAIM:
            VM['stage'](source/name, path.parent)
        else:
            path.write_bytes(data)
    patches = {}
    for name in PATCHES:
        patch = checked(ROOT/'patches/xnu-12377'/name).replace(b'\r\n', b'\n')
        patch = port_patch(name, patch, inputs[KPI])
        subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--no-index', '--whitespace=error', '-'],
                       input=patch, cwd=out, env={**os.environ, 'GIT_CEILING_DIRECTORIES':str(out.parent)}, check=True)
        patches[name] = digest(patch)
    (out/KERN).write_bytes(addon_source(checked(out/KERN)))
    (out/'bsd/kern'/PAIR).write_bytes(header)
    for name in HEADERS:
        (out/'bsd/kern'/name).write_bytes(checked(ROOT/'package/storage'/name))
    if versioned:
        zlib=inputs[KERN].split(b'#include <libkern/zlib.h>',1)[1].split(b'/* Track this boot',1)[0]
        require(b'native_gpu_addon_inflate(' in zlib and b'vnode_open' not in zlib and
                b'native_gpu_addon_write' not in zlib and b'inflateEnd(' in zlib,
                'Unexpected NGPUADD2 inflater')
        (out/'bsd/kern'/extras[0]).write_bytes(checked(ROOT/'package/storage'/extras[0]))
        (out/'bsd/kern'/extras[1]).write_bytes(b'#include <libkern/zlib.h>'+zlib)
    if bluetooth:
        require(kern_exec,'Bluetooth requires the physical Data profile')
        (out/KERN).write_bytes(bluetooth_tail(checked(out/KERN)))
    if handoff:
        require(bluetooth and kern_exec, 'R396 requires the verified R395 desktop path')
        air = out/'bsd/kern/Nx769jPrelinkAirWarm.inc'
        # The storage pair is private to kern_exec. Resolve it while the
        # validated mount is live, before any asynchronous work escapes.
        marker = b'    if (__atomic_exchange_n(&started, 1u, __ATOMIC_ACQ_REL)) return;'
        data = checked(air)
        require(data.index(b'nx769j_storage_pair != NX_SA_PAIR') < data.index(marker),
                'Review private pair gate')
        air.write_bytes(once(data,marker,marker+b"""
    extern void nx769j_prelink_wifi_storage_ready(void);
    extern unsigned nx769j_haptic_resources(void);
    if (native_gpu_addon_files == 17 && !native_gpu_addon_error &&
        native_gpu_addon_stage == 5 && !native_gpu_addon_status &&
        native_gpu_addon2_stage == 5 && !native_gpu_addon2_status) {
        nx769j_prelink_wifi_storage_ready();
        (void)nx769j_haptic_resources();
    }"""))
        if hub:
            guard = b'        (void)nx769j_haptic_resources();'
            air.write_bytes(once(checked(air),guard,guard+b"""
        extern unsigned nx769j_haptic_se4_inspect(void);
        (void)nx769j_haptic_se4_inspect();"""))
    if wcn:
        require(hub,'The WCN preflight needs the matched clock snapshot')
        site=b'        (void)nx769j_haptic_se4_inspect();'
        air.write_bytes(once(checked(air),site,site+b"""
        extern unsigned nx769j_wcn_preflight(void);
        (void)nx769j_wcn_preflight();"""))
    if ubwc:
        require(hub, 'Require the R397 profile for the compressed scanout candidate')
        long_key=b'PE_parse_boot_argn("nx769j-plain-clock", &enabled, sizeof(enabled))'
        (out/KERN).write_bytes(once(checked(out/KERN),long_key,long_key.replace(b'nx769j-plain-clock',b'nx-clock')))
    if board_smmu:
        require(ubwc and wcn, 'The paired board mapper needs the full prelink profile')
        unit=checked(out/KERN)
        key=b'PE_parse_boot_argn("dpu-scanout", &mode, sizeof(mode)) && mode == 2'
        message=b'NX769J backboardd SDR environment requested for dpu-scanout=2'
        require(unit.count(b'dpu-scanout')==2 and b'nx-dpu' not in unit and
                unit.index(b'EXECUTABLE_KEY "/usr/libexec/backboardd"') < unit.index(key) <
                unit.index(b'CA_DISABLE_FRAMEBUFFER_COMPRESSION=1') < unit.index(message),
                'Unexpected compositor boot argument or consumer')
        for token in (key,message):
            unit=once(unit,token,token.replace(b'dpu-scanout',b'nx-dpu'))
        (out/KERN).write_bytes(unit)
    files = {name: checked(out/name) for name in BASE}
    audit(files, inputs, bluetooth, ubwc)
    report = dict(profile='ios-27.0.1-24A446', format='MH_FILESET', hfs_overrides=bool(kern_exec),
                  inputs={n:digest(data) for n,data in inputs.items()}, patches=patches,
                  outputs={n:digest(data) for n,data in files.items()},
                  headers={n:digest(checked(out/'bsd/kern'/n)) for n in (*HEADERS, PAIR,*extras)}, metal=signed,
                  scope='Offline source staging only. No boot, application or LaunchServices registration result.')
    if versioned:
        report.update(versioned=True, pair_sha256=digest(checked(Path(metal)/'pair.json')))
    if b'#define NX_PAIR_METAL_REV ' in header:
        report.update(plgpu_revision=revision)
    if bluetooth:
        report['bluetooth_late']=True
    if handoff:
        report['peripheral_handoff']=True
    if hub:
        report['se4_hub']=True
    if ubwc:
        report['clock_arg']='nx-clock'
    if wcn:
        report['wcn_preflight']=True
    if board_smmu:
        report['scanout_arg']='nx-dpu'
    (out/'source.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')
    return report


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--kern-exec', type=Path)
    p.add_argument('--vfs-conf', type=Path)
    p.add_argument('--bluetooth',action='store_true',help='Install the guarded WCN client after validated Data setup')
    p.add_argument('--handoff', action='store_true', help='Notify WCN and read actuator resources after both verified views')
    p.add_argument('--hub',action='store_true',help='Sample shared hub clocks without starting the bus')
    p.add_argument('--ubwc',action='store_true',help='Pair the compact clock token with the UBWC boot profile')
    p.add_argument('--wcn',action='store_true',help='Inspect common WCN radio prerequisites without granting power')
    p.add_argument('--board-smmu',action='store_true',help='Use nx-dpu for the backboardd SDR hint')
    p.add_argument('--metal', type=Path, required=True)
    args = p.parse_args()
    print(json.dumps(stage(args.source, args.out, args.kern_exec, args.vfs_conf, args.metal, args.bluetooth, args.handoff, args.hub, args.ubwc, args.wcn, args.board_smmu), indent=2))


if __name__ == '__main__':
    main()
