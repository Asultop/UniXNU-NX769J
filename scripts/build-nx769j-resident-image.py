#!/usr/bin/env python3
"""Prepare an offline 24A446 XNUP, then place the matching EFI app in R93b's FAT."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import sys
import subprocess
import os
from unittest.mock import patch
import tempfile
import tomllib
import zlib
from pyfatfs.PyFatFS import PyFatFS
from nx769j_data_adt import parse_node

HERE=Path(__file__).resolve().parent
ADT_PATCH=runpy.run_path(str(HERE/'patch-adt-no-sep.py'))
import sys
if str(HERE) not in sys.path: sys.path.insert(0, str(HERE))
from nx769j_driver_pack import parse as parse_driver_pack
import nx769j_clock as clock
import nx769j_adsp_payload as adsp
BOOT=runpy.run_path(str(HERE/'repack-nx769j-boot-adt.py'))
XNUP=runpy.run_path(str(HERE/'build-nx769j-xnup.py'))
SHA=lambda b:hashlib.sha256(b).hexdigest()
BASE='2c907cca7f3280ea22015241096ca90567e7557393f2dd037bd9a9ee6f419bff'
STATIC_CACHE='7418154b87a78b0149f33c93466de4035d69eeb6c33a7fead7c8afe98d0f7911'
R245_CACHE='c369ae600db725edb35d65186ca77b1f6f038b5b24e11bf501ecef3b07a7b631'
R245_ADDON='6afc595ac12d0431b587cfe29843fddf00ec348c5b9c9f531533b1d388667cf6'

R272_CACHE='ca23da47409148a3caa491f4d4372bd608410dae34e02e5b3e06b8e02e029464'
R272_ADDON='d0975010b355939a736bcd6316c99f02518bd586b2d535f0a5b4cefcf1701c9d'
R272_PLUGIN='8e3b758a03c0094fc44cc12285b331b70a1df8bd14f7fc1ddd450366d26258de'
MAINLINE_ADDON='b346a67a90536576fec81c0b6eb3eaa2880aa3aebed94fbaa60298693b3f168e'
MAINLINE_CACHE='25aca1698824fae248093dfeca87aef5faf38027b14349f04cb3a694d7ebb60f'
MAINLINE_RECEIPT='6249fc268a38bc36b707eb591f0e9530b5a8637eed52011a8e29aebab51b6966'
TB_STACK = os.environ.get('NX769J_TB_STACK') == '1'
if TB_STACK:
    MAINLINE_ADDON='0c544fb7687e3db296a6b3ab81a8ae93b047c97933847dc7198f17ba78cd228f'
    MAINLINE_CACHE='851a122b7a7c929b480fa7cbdf2af8c56a4c0fe603ee78fbb3b2df886c56c196'
    MAINLINE_RECEIPT='99e741159d7c3fd475e03bf36afb9602eb1c3cc3b9992b065b38570b74766a07'


def mainline_record():
    """Bind the reviewed signed build to the board source and kernel wire ABI."""
    import nx769j_nativemetal_mainline as metal
    name = 'nx769j-tb710fu-pair.json' if TB_STACK else 'nx769j-mainline-pair.json'
    raw = (HERE/'data'/name).read_bytes().replace(b'\r\n', b'\n')
    require(SHA(raw)==MAINLINE_RECEIPT, 'unexpected mainline build receipt')
    record = json.loads(raw)
    identity = metal.identity(metal.pins())
    require(all(record.get(k)==v for k,v in identity.items()) and
            record['gpuaddon_sha256']==MAINLINE_ADDON and record['trustcache_sha256']==MAINLINE_CACHE,
            'mainline source or kernel ABI differs from the signed pair')
    return record

def verify_resident_cache(kernel,items):
    digest=SHA(items['trustcache'])
    addon=SHA(items['gpuaddon'])
    expected={R245_ADDON:R245_CACHE, R272_ADDON:R272_CACHE, MAINLINE_ADDON:MAINLINE_CACHE}.get(addon, STATIC_CACHE)
    if addon==MAINLINE_ADDON:
        require(kernel.count(bytes.fromhex(MAINLINE_ADDON))==1 and
                not any(bytes.fromhex(k) in kernel for k in (R245_CACHE,R245_ADDON,R272_CACHE,R272_ADDON)) and
                all(v in kernel for v in (b'_native_legacy_gpu_delivered\0',b'_native_legacy_gpu_bind\0',
                                         b'_nx769j_gop_client_call\0',b'_nx769j_gop_client_closed\0')),
                'mainline requires matching Adreno and GOP handoff hooks')
    elif any(bytes.fromhex(k) in kernel for k in (MAINLINE_ADDON,MAINLINE_CACHE)):
        raise ValueError('mainline kernel requires the matching signed GPU pair')
    elif addon==R272_ADDON:
        require(kernel.count(bytes.fromhex(R272_ADDON))==1 and
                not any(bytes.fromhex(k) in kernel for k in (R245_CACHE, R245_ADDON)) and
                b'NX769J COST seq=' in kernel,'R272 requires the paired frame cost kernel')
    elif addon==R245_ADDON:
        require(not any(bytes.fromhex(k) in kernel for k in (R272_CACHE, R272_ADDON)),
                'both NativeMetal profiles in one kernel')
    require(digest==expected and kernel.count(bytes.fromhex(expected))==1,
            'resident GPU addon, boot cache and kernel pin disagree')

FILES={'ramdisk':'scratch-data.img','trustcache':'kernel.macho.trustcache',
       'devicetree':'kernel.macho.adt','gpuaddon':'kernel.macho.gpuaddon'}
BOOT_FAT_BYTES = 64 << 20
VENDOR_BOOT_BYTES = 96 << 20
XNUP_REQUIRED_ENTRIES = frozenset(('kernel', 'devicetree', 'cmdline', 'ramdisk', 'gpuaddon', 'trustcache'))
BOOT_FAT_FORBIDDEN_MEMBERS = ('NX769J.XNUP', 'kernel.macho', 'kernel.macho.gpuaddon',
                              'kernel.macho.trustcache', 'scratch-data.img')
MENU='/EFI/UniXNU/unixnu.toml'
PREFIX='/EFI/UniXNU/Payloads/'
COMMAND=('-v serial=3 kt_fixed_zones=120 vm_compression_limit=524288 use_contiguous_hint=0 cpumask=4 '
         'nx769j-cdc=1 nx769j-cdc-wd=1 nx769j-cdc-early=1 nx769j-kick=1 '
         'nx769j-bringup=gpu nx769j-gpu=11 nx769j-gpu-display-vote=0 nx769j-touch=1 nx769j-fb=1 dpu-scanout=2 '
         'nx769j-ufs-ro=1 native-ufs-root=1 nx769j-root=1 data-persist=0 sheng-data-persist=0 '
         'nx769j_canvas=native outside-splash-tail=0 '
         'vsync=120 fb-gpu=1 sheng-gpu-addon=1 offline-key-events=1 '
         'offline-mobile-graphics-load=1 offline-legacy-register=1 offline-legacy-phase=4 '
         'offline-legacy-gop=1 offline-legacy-pm=1 offline-legacy-validate=1 '
         'offline-legacy-transfer=1 offline-legacy-cpu-present=1 '
         'sheng-aks=1 nx769j-keys=1 nx769j-hid=1 nx769j-epss=0 '
         'nx-data=1 nx-sa=1 owner-dataprotect=1 nx769j-wallpaper=1 '
         'owner-staged-apps=1')

def require(ok,msg):
    if not ok:raise ValueError(msg)

APP_NAMESPACES = ('bind', 'alias')
APP_NS_HELPERS = (b'_nx769j_apfs_app_view', b'_nx769j_apfs_app_member',
                  b'_nx769j_apfs_vnops_alias_v1')
R281_DIGEST = bytes.fromhex('8b2cb00187fd25a3b65222f8da242d218ba8bdbab8684bb020759e246457e08d')
LS_MAIN = b'com.apple.LaunchServices-33554481-v2.csstore'
R281_SLOT = b'.nx769j-r281-' + LS_MAIN + b'\0'
ALIAS_PHYSICAL = ('persistent', 'persistent-ls', 'persistent-16g')
HFS_GROWN = ('shadow-16g', 'persistent-16g')
HFS_SUPERVISED = ('shadow', *HFS_GROWN)


def check_app_namespace(blob, segments, symbols, namespace, hfs_mode=None):
    """Match the resident runtime, APFS mount and vnode operations in the linked kernel."""
    require(namespace in APP_NAMESPACES, 'invalid application namespace')
    alias = namespace == 'alias'
    markers = ((b'NX769J apps union=', not alias), (b'NX769J APPNS names=', alias),
               (b'NX769J APPNS native=', alias))
    for marker, required in markers:
        require(blob.count(marker) == int(required), 'application namespace marker mismatch')
    for name in APP_NS_HELPERS:
        require(len(symbols.get(name, ())) == int(alias), 'application namespace interface mismatch')
    if not alias:
        return
    for marker in (b'NX769J APPDIR bundles=', b'NX769J COLDAPP vget=',
                   b'NX769J HFSX preboot reuse status='):
        require(blob.count(marker) == 1, 'missing application namespace prerequisite')

    # An unattached marker in a stale force-loaded archive is insufficient.
    # These arm64e kernel objects use direct BL between translation units.
    def executable(name):
        values = symbols.get(name, ())
        require(len(values) == 1, 'missing or duplicate namespace function ' + name.decode())
        value, = values
        for va, _, off, size, prot in segments:
            if prot & 4 and va <= value and value + 4 <= va + size and not value % 4:
                return value, off + value - va, va + size
        raise ValueError('non-executable namespace function ' + name.decode())

    def linked(caller, callee):
        start, offset, end = executable(caller)
        target, _, _ = executable(callee)
        end = min((v for addresses in symbols.values() for v in addresses if start < v < end),
                  default=end)
        require(offset + end - start <= len(blob) and not end % 4, 'invalid namespace function size')
        for pc in range(start, end, 4):
            word, = struct.unpack_from('<I', blob, offset + pc - start)
            if (word >> 26) == 0x25:
                delta = word & 0x3ffffff
                if delta & 0x2000000:
                    delta -= 0x4000000
                if pc + 4 * delta == target:
                    return
        raise ValueError('missing namespace call ' + callee.decode())

    linked(b'_apfs_mount_common', APP_NS_HELPERS[2])
    linked(b'_nx769j_d94_runtime', APP_NS_HELPERS[0])
    linked(b'_nx769j_d94_runtime', b'_nx769j_app_directory')
    linked(b'_nx769j_app_directory', APP_NS_HELPERS[0])
    linked(b'_nx769j_app_pages', APP_NS_HELPERS[1])
    if hfs_mode in HFS_GROWN:
        linked(b'_nx769j_publish_disks', b'_nx769j_owner_hfs_blocks')
        executable(b'_nx769j_hfs_16g_active' if hfs_mode == 'persistent-16g'
                   else b'_nx769j_hfs_shadow_active')

    # The second physical archive is only for the recovered R281 main store.
    # Keep the historical union and volatile replay independent of this pin.
    archive = b'_nx769j_ls_archive'
    physical = b'_nx769j_hfs_physical_active'
    if hfs_mode not in ALIAS_PHYSICAL:
        require(not symbols.get(archive) and not symbols.get(physical) and
                b'NX769J LS archive ready=' not in blob and b'NX769J HFSX LUN0 first=' not in blob,
                'unexpected physical alias kernel')
        return

    check_hfs_mode(blob, hfs_mode, True)
    executable(physical)
    require(not symbols.get(b'_nx769j_hfs_shadow_active') and
            not symbols.get(b'_nx769j_archive_session') and b'.nx769j-' + LS_MAIN not in blob,
            'mixed physical alias kernel')
    migration = hfs_mode == 'persistent-ls'
    require(len(symbols.get(archive, ())) == int(migration) and
            blob.count(R281_SLOT[:-1]) == int(migration), 'physical LS entry point or slot mismatch')
    for marker, expected in ((b'NX769J HFSX LUN0 first=', 1), (b'NX769J LS archive ready=', migration),
                             (R281_SLOT, migration), (R281_DIGEST, migration)):
        require(blob.count(marker) == int(expected), 'R281 physical alias policy mismatch')
        if expected:
            start = blob.index(marker)
            require(any(off <= start and start + len(marker) <= off + size <= len(blob)
                        and prot in (1, 5) for _, _, off, size, prot in segments),
                    'physical alias constant outside read-only kernel data')
    if migration:
        linked(b'_nx769j_d94_runtime', archive)
        linked(archive, physical)


def check_namespace_record(inputs, namespace, *other_records):
    # Only the original bind receipts can omit their namespace selection.
    require(namespace in APP_NAMESPACES and inputs.get('app_namespace', 'bind') == namespace,
            'application namespace receipt mismatch')
    mode = inputs.get('hfs_mode')
    require(mode not in HFS_GROWN or namespace == 'alias', '16 GiB HFSX requires application aliases')
    for row in (inputs, inputs.get('kernel', {}), *other_records):
        require(row.get('app_namespace', namespace) == namespace, 'conflicting application namespace')
        if 'NX769J_APFS_APP_ALIAS' in row:
            bit = row['NX769J_APFS_APP_ALIAS']
            require(type(bit) is int and bit == int(namespace == 'alias'), 'conflicting namespace bit')
        if 'NX769J_HFS_16G' in row:
            bit = row['NX769J_HFS_16G']
            require(type(bit) is int and bit == int(mode in HFS_GROWN), 'conflicting HFSX geometry')
        if mode in HFS_GROWN:
            require(row.get('hfs_mode', mode) == mode, 'conflicting 16 GiB HFSX mode')
            for key, expected in (('NX769J_HFS_BV4', 1), ('NX769J_HFS_SHADOW', int(mode == 'shadow-16g'))):
                value = row.get(key, expected)
                require(type(value) is int and value == expected, 'conflicting 16 GiB HFSX flags')
        if namespace == 'alias' and mode in ALIAS_PHYSICAL:
            require(row.get('hfs_mode', mode) == mode, 'conflicting physical alias mode')
            for flag in ('NX769J_LS_R281_SLOT', 'NX769J_HFS_LS_ARCHIVE', 'NX769J_HFS_SHADOW'):
                if flag in row:
                    expected = int(mode == 'persistent-ls' and flag != 'NX769J_HFS_SHADOW')
                    require(type(row[flag]) is int and row[flag] == expected,
                            'conflicting physical alias flag ' + flag)


def check_namespace_policy(namespace, hfs_mode, fields):
    require(namespace in APP_NAMESPACES, 'invalid application namespace')
    grown = hfs_mode in HFS_GROWN
    require((not grown or namespace == 'alias') and
            [s for s in fields if s.partition('=')[0] == 'nx-hfs-16'] ==
            (['nx-hfs-16=1'] if grown else []), 'HFSX geometry argument mismatch')
    staged = [s for s in fields if s.partition('=')[0] in ('owner-staged-apps', 'staged-apps')]
    require(staged == ['owner-staged-apps=1'], 'conflicting application staging arguments')
    if namespace == 'alias':
        require(hfs_mode in HFS_MODES and hfs_mode != 'persistent-archive' and
                [s for s in fields if s.partition('=')[0] == 'nx-hfs'] == ['nx-hfs=1'],
                'application aliases require HFSX without a persona migration')
        if hfs_mode in ALIAS_PHYSICAL or grown or 'nx-hfs-grow=1' in fields:
            for arg in ('nx-owner-disk=1', 'nx-hfs-hi=0x145e1624', 'nx-hfs-lo=0x85db3cbd'):
                key = arg.partition('=')[0]
                require([s for s in fields if s.partition('=')[0] == key] == [arg],
                        'physical aliases require the verified R281 HFSX volume')


def resident_binding(offsets, items):
    header=''.join(f'#define {k} {hex(v)}ULL\n' for k,v in offsets.items())
    header+='#define NX_LOADER_XNU_UFS 1\n'
    header+='#define NX_PACK_TEXT_BYTES 0x10000ULL\n#define NX_PACK_DATA_BYTES 0x4000ULL\n'
    header+='static const struct { const char *name; UINT32 size,crc; } nx_members[] = {\n'
    for name,data in items.items():
        header+='    {"%s",%du,0x%08xu},\n'%(name,len(data),zlib.crc32(data))
    header+='};\n'
    return header.encode()


def check_namespace_inputs(items, inputs, receipt, namespace):
    check_namespace_record(inputs, namespace, receipt)
    kernel = items['kernel']
    require(SHA(kernel) == inputs['kernel']['sha256'] == inputs['members']['kernel'],
            'namespace kernel hash mismatch')
    offsets = bind_kernel(kernel, namespace, inputs.get('hfs_mode'))
    require({k: hex(v) for k,v in offsets.items()} == inputs['offsets'], 'stale kernel offsets')
    require(SHA(resident_binding(offsets,items)) == inputs['binding'] == receipt['binding_sha256'],
            'stale kernel loader binding')
    require('\0' not in inputs['command'] and items['cmdline'] == inputs['command'].encode() + b'\0',
            'stale namespace command')
    check_namespace_policy(namespace, inputs.get('hfs_mode'), inputs['command'].split())


def bind_kernel(blob, app_namespace="bind", hfs_mode=None):
    at=32
    segments=[]
    sym=None
    for _ in range(struct.unpack_from('<I',blob,16)[0]):
        cmd,n=struct.unpack_from('<II',blob,at)
        if cmd==0x19:
            va,size,off,fb,_,prot=struct.unpack_from('<4Q2I',blob,at+24)
            if size:segments.append((va,size,off,fb,prot))
        if cmd==2:sym=struct.unpack_from('<4I',blob,at+8)
        at+=n
    low=min(s[0] for s in segments)
    high=max(s[0]+s[1] for s in segments)
    require(low==0xfffffff007004000 and sym,'unexpected native link base or stripped kernel')
    so,count,strings,ss=sym
    symbols={}
    for i in range(count):
        pos,kind,_,_,value=struct.unpack_from('<IBBHQ',blob,so+16*i)
        if kind&0xe0 or kind&14!=14:continue
        name=blob[strings+pos:blob.index(b'\0',strings+pos,strings+ss)]
        symbols.setdefault(name,[]).append(value)
    for name in ['resident_ufs_open','resident_ufs_read','resident_sample','resident_gpu_command','resident_gpu_publish','resident_read','resident_stop','resident_verify_manifest','display_dpu_start',
                 'hid_touch','touch_start','native_driver_startup','cdc_console',
                 'static_register','static_verify','static_seal','static_admit']:
        require(len(symbols.get(('_nx769j_'+name).encode(),[]))==1,'missing provider '+name)
    for name in ('_nx769j_resident_publish','_nx769j_verified_read','_nx769j_resident_presenter_start',
                 '_ramfs_vfsops','_nx769j_resident_seed_bytes','_native_ram_block_gpu_addon',
                 '_apfs_mountroot','_apfs_vfsops','_nx769j_apfs_device','_vr_verify_block',
                 '_native_verified_block_root_authorized','_native_verified_block_manifest_sha384'):
        require(len(symbols.get(name.encode(),[]))==1,'missing resident symbol '+name)
    check_app_namespace(blob, segments, symbols, app_namespace, hfs_mode)
    verify_ramfs_registration(blob,segments,symbols)
    offsets={'NX_KERNEL_BASE':low,'NX_KERNEL_SPAN':high-low}
    for label,name,extent,magic,alignment in [
        ('NX_PAGE_OFFSET',b'_nx769j_resident_page',512+32*4096,0x3136434953584e,4096),
        ('NX_CONSOLE_OFFSET',b'_nx769j_cdc_mailbox',0x10180,0x31474f4c3732584e,64)]:
        value,=symbols[name]
        va,size,off,fb,prot=next(s for s in segments if s[0]<=value and value+extent<=s[0]+s[3])
        data=blob[off+value-va:off+value-va+extent]
        require(prot==3 and value%alignment==0 and int.from_bytes(data[:8],'little')==magic,
                'invalid writable mailbox '+label)
        if label=='NX_PAGE_OFFSET':require(struct.unpack_from('<II',data,8)==(1,extent),'service ABI')
        require(not any(data[16 if label=='NX_PAGE_OFFSET' else 8:]),'nonempty mailbox')
        offsets[label]=value-low
    for label,name,extent in [('NX_PACK_TEXT_OFFSET',b'_nx769j_pack_text_slot',0x10000),
                              ('NX_PACK_DATA_OFFSET',b'_nx769j_pack_data_slot',0x4000)]:
        require(len(symbols.get(name,[]))==1,'missing pack slot '+name.decode())
        value,=symbols[name]
        require(value%16384==0 and low<value<high and value+extent<=high,'invalid pack slot '+label)
        offsets[label]=value-low
    return offsets

def verify_ramfs_registration(blob,segments,symbols):
    """Check the static tables in the arm64e 12377 kernel before relocation."""
    def symbol(name):
        values=symbols.get(name,[])
        require(len(values)==1,'missing or ambiguous '+name.decode())
        return values[0]
    def read(address,size):
        for va,_,off,file_bytes,_ in segments:
            if va<=address and address+size<=va+file_bytes:
                start=off+address-va
                require(start+size<=len(blob),'short VFS table')
                return blob[start:start+size]
        raise ValueError('unmapped VFS table')
    # The high bits of an unrebased threaded pointer describe the fixup.
    def points_to(raw,address):
        return not (raw & (1<<62)) and (raw & ((1<<43)-1))==(address & ((1<<43)-1))
    count,=struct.unpack('<I',read(symbol(b'_maxvfsslots'),4))
    require(0<count<=128,'invalid VFS slot count')
    table=read(symbol(b'_vfstbllist'),96*count)
    entries=[struct.unpack_from('<Q16sI',table,i*96) for i in range(count)]
    ram=[ptr for ptr,name,num in entries if name==b'ramfs'.ljust(16,b'\0') and num==0x72616d66]
    require(len(ram)==1 and points_to(ram[0],symbol(b'_ramfs_vfsops')),'unregistered ramfs')
    vector=symbol(b'_vfs_opv_descs')
    target=symbol(b'_ramfs_vnodeop_opv_desc')
    for index in range(128):
        ptr,=struct.unpack('<Q',read(vector+index*8,8))
        if not ptr:break
        if points_to(ptr,target):return
    raise ValueError('missing ramfs vnode registration')

def verify_gpuaddon_payload(blob, *, writer=False, store=False, ubwc=False):
    """Reject a kernel package that publishes IOAcceleratorES without its UI client.

    Main-branch desktop boots only became meaningful when the signed
    NativeAdrenoMetal bundle and the SpringBoard/backboardd client allow-list
    travelled with the kernel.  Checking only the NGPUADD2 magic lets an old
    probe-only addon through and defers the failure to lsd/SpringBoard on the
    handset.  Keep this check format-only and independent of ramfs so the
    eventual persistent Data provider can reuse it unchanged.
    """
    require(not (writer or store or ubwc) or SHA(blob)==MAINLINE_ADDON, 'graphics option needs signed mainline frontend')
    require(blob[:8] == b'NGPUADD2' and len(blob) >= 24, 'invalid GPU addon header')
    count, flags, total = struct.unpack_from('<IIQ', blob, 8)
    require(0 < count <= 128 and total == len(blob), 'invalid GPU addon extent')
    at = 24
    entries = {}
    for _ in range(count):
        require(at + 24 <= len(blob), 'truncated GPU addon entry')
        name_len, mode, size, packed = struct.unpack_from('<IIQQ', blob, at)
        at += 24
        require(0 < name_len <= 4096 and at + ((name_len + 7) & ~7) <= len(blob),
                'invalid GPU addon name')
        raw_name = blob[at:at + name_len]
        require(raw_name.endswith(b'\0') and b'\0' not in raw_name[:-1],
                'invalid GPU addon name bytes')
        name = raw_name[:-1].decode('ascii')
        at += (name_len + 7) & ~7
        require(at + packed <= len(blob), 'truncated GPU addon stream')
        stream = zlib.decompressobj()
        data = stream.decompress(blob[at:at + packed])
        require(stream.eof and not stream.unused_data and len(data) == size,
                'invalid GPU addon compression')
        at += (packed + 7) & ~7
        require(name not in entries, 'duplicate GPU addon entry')
        entries[name] = data
    require(at == len(blob), 'unexpected GPU addon tail')
    required = {
        'addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal',
        'addons/NativeAdrenoMetal.bundle/Info.plist',
        'addons/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources',
        'addons/NativeAdrenoMetal.manifest',
        'addons/NativeAdrenoMetal.clients',
    }
    require(required <= entries.keys(), 'NativeMetal UI bundle is incomplete')
    manifest = entries['addons/NativeAdrenoMetal.manifest'].decode('ascii', 'strict')
    require('format NGPUADD2\n' in manifest and 'backend NativeMetalV2\n' in manifest and
            'abi 2\n' in manifest, 'GPU addon is not the NativeMetal V2 backend')
    clients = set(entries['addons/NativeAdrenoMetal.clients'].decode('ascii', 'strict').split())
    require({'backboardd', 'SpringBoard', 'Preferences'} <= clients or '@ios-apps' in clients,
            'GPU addon omits the system UI clients')
    if SHA(blob)==MAINLINE_ADDON:
        import nx769j_nativemetal_mainline as metal
        record = mainline_record()
        marker = metal.marker(metal.identity(metal.pins()))
        plugin = entries['addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal']
        if ubwc:
            require(writer and b'nx-ub=1\0' in plugin and b'nx_ub_stage' in plugin,
                    'missing companion stage in signed plugin')
        if store:
            require(b'nx-store=1\0' in plugin, 'missing linear store selector in signed plugin')
        if writer:
            require(b'nx-writer=1\0' in plugin, 'missing display writer handshake in signed plugin')
        probe = entries.get('bin/vktest', b'')
        require(count==record['entries'] and len(blob)==record['gpuaddon_bytes'] and
                SHA(plugin)==record['plugin_sha256'] and SHA(probe)==record['vktest_sha256'] and
                plugin.count(marker)==probe.count(marker)==1, 'mainline executable or provenance mismatch')
    elif SHA(blob)==R272_ADDON:
        require(count==17 and SHA(entries['addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal'])==R272_PLUGIN,
                'R272 GPU plugin mismatch')
    return {'entries': count, 'native_metal': True, 'ui_clients': sorted(clients)}

def check_calendar_cache(kernel, command, selected, mode, refresh=False, repair=False):
    options = [arg for arg in command.split() if arg.partition('=')[0] == 'nx769j-calendar']
    require(type(selected) is bool and options == (['nx769j-calendar=1'] if selected else []),
            'calendar cache argument mismatch')
    markers = (b'NX769J CHRONO expired shadow moved=', b'nx769j-calendar\0')
    require(type(refresh) is bool and type(repair) is bool and sum((selected, refresh, repair)) <= 1 and
            all((s in kernel) == selected for s in markers) and
            (b'NX769J WIDGET refresh moved=' in kernel) == refresh and
            (b'NX769J WIDGET cache moved=' in kernel) == repair and
            (not repair or (mode == 'persistent-16g' and command.split().count('nx-widget-repair=1') == 1)) and
            (b'.nx769j-com.apple.CalendarWidget.CalendarUpNextWidget\0' in kernel) == (selected or refresh or repair),
            'calendar cache kernel mismatch')
    if selected:
        require(mode == 'shadow' and b'physical_writes=disabled' in kernel and
                b'_nx769j_hfs_shadow_active\0' in kernel and b'NX769J HFSX bv41 register=' in kernel and
                b'_nx769j_hfs_physical_active\0' not in kernel, 'calendar cache requires the isolated overlay')


def check_shadow_grow(kernel, command, selected, mode, namespace):
    opts = [field for field in command.split() if field.partition('=')[0] == 'nx-hfs-grow']
    require(type(selected) is bool and opts == (['nx-hfs-grow=1'] if selected else []),
            'shadow growth argument mismatch')
    tags = (b'NX769J HFSX shadow grow status=', b'nx-hfs-grow\0', b'_nx769j_hfs_shadow_grow_ready\0')
    require(all((tag in kernel) == selected for tag in tags), 'shadow growth kernel mismatch')
    if b'NX769J HFSX packed current=' in kernel:
        require(selected and all(k in kernel for k in (b'_lz4raw_encode_buffer\0', b'_lz4raw_decode_buffer\0')),
                'RAM packing requires the native codecs and shadow growth')
    if selected:
        require(mode == 'shadow' and namespace == 'alias' and
                all(tag in kernel for tag in (b'physical_writes=disabled', b'_hfs_extendfs\0',
                    b'NX769J HFSX bv41 register=', b'_nx769j_hfs_shadow_active\0',
                    b'_nx769j_hfs_shadow_budget\0', b'_nx769j_owner_hfs_blocks\0')) and
                not any(tag in kernel for tag in (b'_nx769j_hfs_physical_active\0', b'nx-hfs-16\0',
                    b'NX769J HFSX readcheck ino=', b'NX769J CHRONO expired shadow moved=',
                    b'NX769J LS shadow ready=', b'NX769J LS archive ready=')) and
                (b'NX769J WIDGET LS ready=' not in kernel or
                 (b'NX769J LSFS project=OS\0' in kernel and
                  ('nx-widget-ls=2' if b'NX769J WIDGET refresh moved=' in kernel else 'nx-widget-ls=1') in command.split())),
                'shadow growth requires an isolated, ordinary HFSX alias shadow')


def check_widget_trial(kernel, command, selected, identity, mode, namespace, refresh=False, repair=False):
    require(type(selected) is bool and type(identity) is int and identity in (0, 1, 2, 3),
            'invalid root identity or widget metadata')
    fields = command.split()
    opts = [v for v in fields if v.partition('=')[0] == 'nx-widget-ls']
    require(type(refresh) is bool and (b'NX769J WIDGET refresh moved=' in kernel) == refresh and
            (not refresh or (selected and b'NX769J HFSX shadow grow status=' in kernel and
                             b'_nx769j_hfs_shadow_grow_ready\0' in kernel)), 'widget refresh mismatch')
    desired = 'nx-widget-ls=2' if refresh else 'nx-widget-ls=1'
    require(opts == ([desired] if selected else []), 'widget LS argument mismatch')
    tags = (b'NX769J WIDGET LS ready=', b'nx-widget-ls\0')
    require(all((key in kernel) == selected for key in tags), 'widget LS kernel mismatch')
    repair_args = [v for v in fields if v.partition('=')[0] == 'nx-widget-repair']
    marker = (b'NX769J WIDGET repair moved=', b'NX769J WIDGET cache moved=', b'nx-widget-repair\0')
    slots = (b'.nx769j-widget-main\0', b'.nx769j-widget-system\0')
    require(type(repair) is bool and repair_args == (['nx-widget-repair=1'] if repair else []) and
            all((key in kernel) == repair for key in marker) and
            all((key in kernel) == (selected or repair) for key in slots),
            'physical widget repair selection mismatch')
    if repair:
        require(not selected and not refresh and identity == 3 and namespace == 'alias' and
                mode == 'persistent-16g' and len(command.encode()) < 1024 and
                all(field.split('=', 1)[0] not in ('nx-air', 'nx-hfs-grow', 'nx769j-calendar') for field in fields) and
                all(tag in kernel for tag in (b'_nx769j_hfs_16g_active\0', b'_nx769j_hfs_physical_active\0',
                    b'NX769J HFSX 16GiB admitted', b'NX769J HFSX preboot reuse status=',
                    b'NX769J APPDIR bundles=', b'NX769J SystemOS system mount=1', b'NX769J UFS FINAL fence=1 ',
                    b'_nx769j_cdc_orderly_finish\0')) and
                not any(tag in kernel for tag in (b'physical_writes=disabled', b'_nx769j_hfs_shadow_active\0',
                    b'NX769J AIR seed added=', b'NX769J AIRB i=', b'NX769J HFSX shadow grow status=')),
                'widget repair requires physical Data, verified mounts and orderly shutdown')
    require((b'NX769J LSFS project=OS\0' in kernel) == (identity == 1) and
            (b'NX769J LSFS observe=1\0' in kernel) == (identity == 2) and
            (b'NX769J LSFS production=OS\0' in kernel) == (identity == 3) and
            (b'NX769J LSFS mode=' in kernel) == (identity in (1, 2)), 'union identity kernel mismatch')
    if identity == 3:
        require(not selected and namespace == 'alias' and mode in HFS_SUPERVISED and
                b'NX769J HFSX bv41 register=' in kernel and
                not any(tag in kernel for tag in (b'NX769J CHRONO expired shadow moved=',
                    b'NX769J HFSX readcheck ino=', b'NX769J LS shadow ready=', b'NX769J LS archive ready=')),
                'OS projection requires the verified HFSX alias profile')
        return
    if selected or identity:
        require(not selected or identity == 1, 'widget LS requires OS root projection')
        require(mode == 'shadow' and namespace == 'alias' and
                not any(x.partition('=')[0] in ('nx769j-calendar', 'nx-hfs-16') for x in fields) and
                all(tag in kernel for tag in (b'physical_writes=disabled', b'NX769J HFSX bv41 register=',
                                              b'_nx769j_hfs_shadow_active\0', b'_nx769j_hfs_shadow_budget\0')) and
                not any(tag in kernel for tag in (b'_nx769j_hfs_physical_active\0', b'NX769J HFSX 16GiB admitted',
                                                   b'NX769J LS shadow ready=', b'NX769J LS archive ready=',
                                                   b'NX769J CHRONO expired shadow moved=')),
                'widget or root identity trial requires the original isolated HFSX alias shadow')


def check_clock_appearance(kernel, command, selected):
    fields = [f for f in command.split() if f.partition('=')[0] == 'nx769j-plain-clock']
    require(type(selected) is bool and fields == (['nx769j-plain-clock=1'] if selected else []),
            'clock appearance option mismatch')
    if selected:
        require(all(s in kernel for s in (b'nx769j-plain-clock\0', b'-SBDisallowGlassTime\0YES\0',
                                         b'NX769J CLOCK SpringBoard plain=1')),
                'missing native SpringBoard clock option')


def check_display_delta(kernel, command, selected, profile):
    fields = [f for f in command.split() if f.partition('=')[0] == 'nx-rgb']
    require(type(selected) is bool and fields == (['nx-rgb=1'] if selected else []),
            'display delta option mismatch')
    if selected:
        markers = (b'nx-rgb\0', b' posted=%llu change=%u\n', b'NX769J DIRECT confirmed=',
                   b'_nx769j_gop_client_closed\0', b'_nx769j_gc_release_slot\0')
        require(profile == 'mainline' and all(marker in kernel for marker in markers)
                and 'nx769j-direct=0' not in command.split(),
                'sampled display changes require mainline DIRECT with client close')


def graphics_suffix(delta, writer, irq, store=False, ubwc=False):
    require(all(type(k) is bool for k in (delta, writer, irq, store, ubwc)), 'invalid graphics selection')
    return ''.join(' '+name+'=1' for name, on in
                   [('nx-rgb', delta), ('nx-writer', writer), ('nx-irq', irq),
                    ('nx-store', store), ('nx-ub', ubwc)] if on)


def check_graphics_options(kernel, command, profile, delta, writer, irq, store=False, ubwc=False):
    check_display_delta(kernel, command, delta, profile)
    suffix = graphics_suffix(delta, writer, irq, store, ubwc)
    fields = command.split()
    selected = [arg for arg in fields if arg.partition('=')[0] in ('nx-rgb', 'nx-writer', 'nx-irq', 'nx-store','nx-ub')]
    require(selected == suffix.split() and command.endswith(suffix) and len(command.encode()) < 1024,
            'graphics arguments or command size mismatch')
    if TB_STACK:
        require(profile=='mainline' and ubwc and all(symbol in kernel for symbol in (
            b'_tb710fu_a750_start\0',b'_tb710fu_a750_prepare_firmware\0',
            b'_tb710fu_governor_wait\0',b'_tb710fu_interaction_started\0',
            b'_nx769j_tb_vote_receipt\0',b'_nx769j_tb_latch\0')),
            'Missing TB710FU A750 Resident hooks')
    else:
        require(b'_tb710fu_a750_start\0' not in kernel, 'TB710FU stack requires its paired frontend')
    if ubwc:
        require(delta and writer and irq and not store and 'dpu-scanout=2' in fields and
                all(mark in kernel for mark in (b'nx-ub\0',b'NX769J TBIRQ irq=',b'NX769J UBWC pair=',
                    b'NX769J UBWC latch=',b'_nx769j_tb710_seal\0',b'_tb710fu_dpu_ubwc_note_gpu_write\0',
                    b'_nx769j_display_dpu_live\0')), 'incomplete TB710FU graphics binding')
    if store:
        require(profile == 'mainline' and 'nx769j-direct=0' not in fields,
                'linear stores require mainline DIRECT')
    if writer:
        require(profile == 'mainline' and 'nx769j-direct=0' not in fields and
                all(marker in kernel for marker in
                    (b'nx-writer\0', b'NX769J WRITER total=', b'_nx769j_gop_client_closed\0'))
                and b'_nx769j_writer_fences\0' not in kernel,
                'missing paired display writer')
    if irq:
        require(profile == 'mainline' and 'smp=1' in fields and
                all(marker in kernel for marker in
                    (b'nx-irq\0', b'NX769J CP IRQ state=', b'NX769J CP IRQ done=',
                     b'_nx769j_gpu_spi_claim\0', b'_nx769j_gpu_spi_mask\0', b'_nx769j_resident_gpu_drain\0')),
                'missing paired GPU interrupt route')


def check_resident_vote(kernel, command, selected, cooling, local, profile):
    fields = command.split()
    request = [field for field in fields if field.startswith('nx769j-gpu-display-vote=')]
    require(type(selected) is bool and request == ['nx769j-gpu-display-vote=' + str(int(selected))],
            'resident GPU vote selection mismatch')
    if selected:
        marks = (b'_nx769j_resident_gpu_vote_start\0', b'_nx769j_resident_gpu_vote_stop\0',
                 b'_nx769j_gpu_supply_mv\0', b'NX769J GPU resident vote armed',
                 b'NX769J GPU resident vote n=', b'NX769J GPU resident vote stopped')
        require(cooling is True and local is True and profile in ('r272','mainline') and
                all(marker in kernel for marker in marks) and
                all(key in fields for key in ('nx769j-pmic-ro=1', 'nx769j-bringup=pack', 'smp=1')),
                'GPU votes require a managed NativeMetal profile, power observer and vote worker')


def check_bo_walk(kernel, command, walk, mode, vote):
    """Permit the validated span walk on a supervised physical 16 GiB image."""
    require(type(walk) is int and walk in (0,1,2), 'invalid BO walk mode')
    fields = command.split()
    opts = [field for field in fields if field.partition('=')[0] == 'nx-bo-walk']
    require(opts == ([f'nx-bo-walk={walk}'] if walk else []), 'BO walk argument mismatch')
    prefix = (b'_nx769j_bo_prepare_prefix_path\0' in kernel, b'_nx769j_bo_claim_prefix\0' in kernel)
    require(b'_nx769j_bo_prepare_prefix\0' not in kernel and
            (not any(prefix) or (all(prefix) and walk == 1 and b'_nx769j_is_current_presenter\0' in kernel)),
            'BO prefix requires the matching VM, descriptor and presenter')
    if walk:
        shadow = (b'_nx769j_hfs_shadow_active\0', b'physical_writes=disabled')
        physical = (b'_nx769j_hfs_physical_active\0', b'_nx769j_hfs_16g_active\0',
                    b'NX769J UFS FINAL fence=1 ', b'_nx769j_cdc_orderly_finish\0')
        allowed = ((mode == 'shadow' and all(t in kernel for t in shadow) and physical[0] not in kernel) or
                   (mode == 'persistent-16g' and walk == 1 and not any(t in kernel for t in shadow) and
                    all(t in kernel for t in physical) and
                    [k for k in fields if k.partition('=')[0] == 'nx-hfs-16'] == ['nx-hfs-16=1']))
        require(allowed and vote is True and len(command.encode()) < 1024 and
                fields.count('nx769j-gpu-display-vote=1') == 1 and
                all(tag in kernel for tag in (b'nx-bo-walk\0', b'NX769J BO id=', b'NX769J GM id=')),
                'BO walk requires the matching GPU and supervised transport')


def check_air_capture(kernel, command, enabled, mode, grow, profile, seed=False):
    tags = (b'NX769J AIRB i=', b'NX769J AIRD i=', b'NX769J AIRE i=',
            b'_nx769j_air_entry\0', b'_nx769j_air_stats\0')
    args = [v for v in command.split() if v.partition('=')[0] == 'nx-air']
    require(type(seed) is bool and not (enabled and seed) and
            (b'NX769J AIR seed added=' in kernel) == seed and
            (b'nx-air\0' in kernel) == (enabled or seed), 'compositor seed mismatch')
    require(type(enabled) is bool and all((t in kernel) == enabled for t in tags) and
            args == (['nx-air=1'] if enabled else ['nx-air=2'] if seed else []),
            'compositor cache capture mismatch')
    if seed:
        marker = struct.pack('<4I', 0x43414d4e, 12, 6, 0x43051401)
        first = kernel.find(marker)
        require(first >= 0 and kernel.count(marker) == 31 and
                hashlib.sha256(kernel[first:first+205743]).hexdigest() ==
                '1a5d37c81f6f4d04759e4da0f0ab875231c5df88fca09dd4345dc5e203cf1608' and
                b'NX769J SystemOS system mount=1' in kernel,
                'unexpected R272 compositor cache or SystemOS lifecycle')
    if enabled or seed:
        require(mode == 'shadow' and grow is True and profile == 'r272' and
                len(command.encode()) < 1024 and b'_nx769j_hfs_physical_active\0' not in kernel and
                all(t in kernel for t in (b'_nx769j_cdc_orderly_finish\0', b'physical_writes=disabled',
                    b'_nx769j_hfs_shadow_grow_ready\0', b'NX769J LSFS project=OS')),
                'compositor cache capture requires the R272 orderly development shadow')


def verify_graphics_record(kernel,items,record):
    if 'cmdline' in items:
        check_air_capture(kernel, items['cmdline'].rstrip(b'\0').decode(), record.get('air_capture', False),
                          record.get('hfs_mode'), record.get('shadow_grow', False), record.get('metal_profile'),
                          record.get('air_seed', False))
        require(record.get('shadow_pack',False) is (b'NX769J HFSX packed current=' in kernel),
                'RAM packing receipt mismatch')
        check_bo_walk(kernel, items['cmdline'].rstrip(b'\0').decode(), record.get('gpu_bo_walk', 0),
                      record.get('hfs_mode'), record.get('gpu_display_vote', False))
        check_shadow_grow(kernel, items['cmdline'].rstrip(b'\0').decode(), record.get('shadow_grow', False),
                          record.get('hfs_mode'), record.get('app_namespace'))
        check_widget_trial(kernel, items['cmdline'].rstrip(b'\0').decode(),
                           record.get('widget_ls_shadow', False), record.get('root_identity', 0),
                           record.get('hfs_mode'), record.get('app_namespace'), record.get('widget_refresh', False),
                           record.get('widget_ls_persist', False))
        check_calendar_cache(kernel, items['cmdline'].rstrip(b'\0').decode(), record.get('calendar_cache', False),
                             record.get('hfs_mode'), record.get('widget_refresh', False),
                             record.get('widget_ls_persist', False))
        check_clock_appearance(kernel, items['cmdline'].rstrip(b'\0').decode(), record.get('plain_clock', False))
        check_graphics_options(kernel, items['cmdline'].rstrip(b'\0').decode(),
                               record.get('metal_profile'), record.get('display_delta', False),
                               record.get('display_writer', False), record.get('cp_irq', False),
                               record.get('linear_store', False), record.get('tb_ubwc', False))
        check_resident_vote(kernel, items['cmdline'].rstrip(b'\0').decode(),
                            record.get('gpu_display_vote', False), record.get('fan_auto', False),
                            record.get('local_power_estimate', False), record.get('metal_profile'))
    verify_resident_cache(kernel,items)
    pins=verify_payload_pins(kernel,items)
    require(record.get('payload_pins')==pins,'resident payload pin record mismatch')
    require(record.get('gpuaddon_contract')==verify_gpuaddon_payload(items['gpuaddon'],
                        writer=record.get('display_writer', False), store=record.get('linear_store', False),
                        ubwc=record.get('tb_ubwc', False)),
            'resident GPU addon contract mismatch')
    profile=record.get('metal_profile')
    if pins['gpuaddon']==MAINLINE_ADDON or profile=='mainline' or 'metal_mainline' in record:
        require(profile=='mainline' and pins['gpuaddon']==MAINLINE_ADDON and
                not record.get('gpu_bo_walk') and record.get('metal_mainline')==mainline_record(),
                'resident mainline profile mismatch')
        return
    if profile is not None or pins['gpuaddon']==R272_ADDON:
        require(profile in ('r245','r272','base') and
                profile=={R245_ADDON:'r245', R272_ADDON:'r272'}.get(pins['gpuaddon'],'base'),
                'resident NativeMetal profile mismatch')

def verify_root_inputs(kernel):
    policies=HERE.parent/'.cache/verified-root/policies/ios-27.0.1-24A446'
    report=json.loads((policies/'unixnu.json').read_bytes())
    digest=bytes.fromhex(report['manifest_sha256'])
    require(report['profile']=='ios-27.0.1-24A446' and report['target_partition']=='unixnu' and
            len(digest)==32 and kernel.count(digest)==1,'wrong resident unixnu manifest pin')
    pins={'unixnu_manifest':digest.hex()}
    for name,size in [('OS.policy.bin',544),('SystemOS.policy.bin',544),('trusted-key.bin',395)]:
        value=(policies/name).read_bytes()
        require(len(value)==size and kernel.count(value)==1,'missing or duplicate 24A446 '+name)
        pins[name]=SHA(value)
    return pins

def verify_payload_pins(kernel,items):
    """Ensure the kernel's embedded SHA-256 pins match the packed ramdisk and gpuaddon."""
    pins={}
    for name in ('ramdisk','gpuaddon'):
        digest=hashlib.sha256(items[name]).digest()
        require(kernel.count(digest)==1,
                f'kernel SHA-256 pin mismatch for {name}: expected {digest.hex()} once in kernel')
        pins[name]=digest.hex()
    return pins

REMOTE_MAP = 'nx769j-remote-map'
REMOTE_MARKER = b'NX769J REMOTE map descriptors='


def add_chosen_slot(blob, name, value):
    root = ADT_PATCH['parse_adt'](blob)
    chosen, = [n for n in root['children'] if n['property_map'].get('name') == (7, b'chosen\0')]
    require(name not in chosen['property_map'] and chosen['property_count'] < 64,
            f'duplicate or full chosen property {name}')
    pos = chosen['property_end']
    prop = ADT_PATCH['encode_property'](name, value)
    result = bytearray(blob[:pos] + prop + blob[pos:])
    struct.pack_into('<I', result, chosen['start'], chosen['property_count'] + 1)
    return bytes(result)


def add_clock_slot(blob, kernel, reference):
    if clock.MARKER not in kernel:
        require(reference is None, 'RTC calibration requires the Resident clock')
        return blob
    return add_chosen_slot(blob, clock.NAME, clock.wire(reference))


def check_remote_map(kernel, props, manifest, loader, staged):
    present = REMOTE_MARKER in kernel
    require(manifest.get('remote_map',False) is present and
            (REMOTE_MAP in props) == present and
            (not present or (staged and props[REMOTE_MAP] == bytes(64) and
                             b'NX769J EFI remote reservations observed' in loader)),
            'remote reservation record mismatch')


def add_mapped_slot(blob, name):
    root=ADT_PATCH['parse_adt'](blob)
    chosen=[n for n in root['children'] if n['property_map'].get('name')==(7,b'chosen\0')]
    require(len(chosen)==1,'ADT requires one chosen node')
    memory=[n for n in chosen[0]['children'] if n['property_map'].get('name')==(11,b'memory-map\0')]
    require(len(memory)==1,'ADT requires one memory-map node')
    node=memory[0]
    existing=node['property_map'].get(name)
    if existing is not None:
        require(existing==(16,bytes(16)),name+' memory-map slot must be zeroed')
        return blob
    require(node['property_count'] < 64, 'memory-map property limit')
    result=bytearray(blob[:node['property_end']]+ADT_PATCH['encode_property'](name,bytes(16))+blob[node['property_end']:])
    struct.pack_into('<I',result,node['start'],node['property_count']+1)
    changed=bytes(result)
    check=ADT_PATCH['parse_adt'](changed)
    chosen=[n for n in check['children'] if n['property_map'].get('name')==(7,b'chosen\0')]
    memory=[n for n in chosen[0]['children'] if n['property_map'].get('name')==(11,b'memory-map\0')]
    require(memory[0]['property_map'].get(name)==(16,bytes(16)),name+' ADT slot readback failed')
    return changed


def add_driver_pack_slot(blob):
    return add_mapped_slot(blob, 'DriverPack')


def check_adsp_member(items, chosen, manifest, loader):
    selected = adsp.ENTRY in items
    check_remote_map(items['kernel'],chosen.get('props',{}),manifest,loader,selected)
    memory, = [node for node in chosen['children'] if node['name'] == 'memory-map']
    slot = memory['props'].get(adsp.PROPERTY)
    markers = [b'_nx769j_resident_adsp_prepare\0', b'NX769J ADSP resident rc=']
    require(all((m in items['kernel']) == selected for m in markers) and
            (slot is not None) == selected and ('adsp_stage' in manifest) == selected,
            'incomplete ADSP staging binding')
    check_q6_binding(items['kernel'], selected, manifest.get('q6_prepare', False), manifest.get('hfs_mode'))
    check_tcs_control(items['kernel'], manifest.get('q6_prepare',False),
                      manifest.get('fan_auto',False), manifest.get('tcs_control',False),
                      manifest.get('vote_snapshot',False), manifest.get('lpass_control',False))
    if selected:
        require('driver-pack' in items and manifest.get('hfs_mode') in HFS_SUPERVISED and
                manifest.get('local_power_estimate') is True and slot == bytes(16) and
                b'stage=adsp private=1 submitted=0' in loader and
                adsp.validate(items[adsp.ENTRY]) == manifest['adsp_stage'],
                'private ADSP firmware, loader or manifest mismatch')


def check_tcs_control(kernel, prepare, cooling, control, votes=False, lpass=False):
    marks = (b'NX769J TCS0 l14b rc=', b'NX769J TCS0 early=')
    require(type(control) is bool and all((m in kernel) == control for m in marks) and
            (not control or (prepare is True and cooling is True and
                             b'NX769J COOLING owner=local' in kernel and
                             b'NX769J VREG stable=' in kernel)),
            'incomplete TCS0 readback binding')
    require(type(votes) is bool and (not votes or control) and
            all((m in kernel) == votes for m in (b'NX769J VOTES rc=', b'NX769J VOTES i=')),
            'incomplete DRV2 survey binding')
    require(type(lpass) is bool and (not lpass or votes) and
            (b'NX769J LPASS control=' in kernel) == lpass,
            'incomplete LPASS control binding')


def supervised_hfs(kernel, mode):
    if mode in HFS_GROWN:
        check_hfs_mode(kernel, mode, True)
        return True
    return mode == 'shadow' and b'_nx769j_hfs_shadow_active\0' in kernel


def check_q6_binding(kernel, staged, prepare, mode='shadow'):
    marks = (b'_nx769j_q6_observe\0', b'_nx769j_q6_offer\0',
             b'NX769J Q6 qmp=', b'NX769J Q6 stage=')
    require(type(prepare) is bool and all((m in kernel) == prepare for m in marks) and
            (not prepare or (staged and b'NX769J ADSP passive pas_checked=' in kernel and
                             supervised_hfs(kernel, mode))),
            'incomplete or mismatched Q6 preparation')


def resident_command(bringup='gpu', memory_check=False, smp=False, epss_cap_khz=0, lease_probe=False, compressor_pages=524288, pmic_ro=False, apfs_serial=False):
    require(bringup and len(bringup)<=16 and all(c.isalnum() or c in '_-' for c in bringup),
            'invalid bring-up profile')
    base=COMMAND.replace('nx769j-bringup=gpu','nx769j-bringup='+bringup)
    if smp:
        base=base.replace('cpumask=4','cpumask=0xfd')+' smp=1 armcpu-spi-ipi=1 armcpu-self-ipi=1 armcpu-diagnostics=1'
    require(not epss_cap_khz or (smp and 500000<=epss_cap_khz<=1500000),'invalid resident EPSS cap')
    if epss_cap_khz:base+=' nx769j-epss-cap-khz='+str(epss_cap_khz)
    require(compressor_pages in (262144,524288),'invalid resident compressor page limit')
    base=base.replace('vm_compression_limit=524288','vm_compression_limit='+str(compressor_pages))
    if apfs_serial:
        require(bringup == 'pack' and smp, 'serial APFS control requires the SMP pack')
        base+=' apfs_par=1'
    if pmic_ro:
        require(bringup == 'pack' and smp and epss_cap_khz, 'PMIC survey requires the capped SMP pack')
        base+=' nx769j-pmic-ro=1'
    if lease_probe:base+=' nx769j-lease-probe=1'
    if memory_check:base+=' nx769j-memory-check=1'
    return base


def storage_profile(mode, kernel, bringup='gpu', memory_check=False, smp=False, epss_cap_khz=0, lease_probe=False, compressor_pages=524288, pmic_ro=False, apfs_serial=False):
    base=resident_command(bringup,memory_check,smp,epss_cap_khz,lease_probe,compressor_pages,pmic_ro,apfs_serial)
    # Catch reused pre-survey kernels during preparation and final pair checks.
    # The actual selection still needs the APFS and PMIC lines from the device.
    if pmic_ro:
        require(b'nx769j-pmic-ro\0' in kernel and b'NX769J SCPQ n=' in kernel and
                b'NX769J QBG n=' in kernel, 'kernel lacks resident PMIC survey')
    if apfs_serial:
        require(b'apfs_par\0' in kernel and b'threads on a request of many pieces' in kernel,
                'kernel lacks APFS worker selection')
    if mode=='off':
        return base,'ShengUfs XNU read-only'
    grown = b'NX769J HFSX 16GiB admitted' in kernel
    require(mode in ('ro','rw') and b'_nx769j_owner_prepare\0' in kernel and
            ((mode == 'ro' and b'_nx769j_owner_hfs_blocks\0' in kernel) if grown else
             (b'_nx769j_owner_validate_apfs\0' in kernel and b'_nx769j_owner_transfer\0' in kernel)),
            'missing resident OwnerData provider')
    command=base+' nx-owner-disk='+('1' if mode=='ro' else '2')
    require(len(command.encode())<1024,'resident command overflow')
    return command,'ShengUfs verified roots, OwnerData '+mode+', volatile /private/var'

HFS_MODES = ('shadow', 'shadow-trial', 'shadow-ls', 'persistent', 'persistent-archive',
             'persistent-ls', *HFS_GROWN)

def check_local_power(kernel, fields, mode, selected):
    """Keep diagnostic-only builds separate from the voltage estimate."""
    flags = (b'_nx769j_local_power_sample\0' in kernel,
             b'NX769J LOCALPS published' in kernel, b'NX769JCapacityEstimated' in kernel,
             b'NX769J PEER adsp' in kernel, b'_nx769j_resident_peers\0' in kernel)
    require(type(selected) is bool and all(flag == selected for flag in flags),
            'incomplete resident local power binding')
    if selected:
        require((mode == 'shadow' or supervised_hfs(kernel, mode)) and fields.count('nx769j-pmic-ro=1') == 1 and
                fields.count('nx769j-bringup=pack') == 1 and
                b'NX769J HFSX readcheck ino=' not in kernel and
                b'_Nx769jBatteryReport\0' not in kernel and b'_nx769j_adsp_battery_active\0' not in kernel,
                'local power requires a supervised HFSX profile without a second publisher')


def check_auto_fan(kernel, mode, local, selected, pulse, loader=None):
    marks = (b'NX769J FAN auto policy=', b'NX769J FAN auto hall', b'_nx769j_fan_cutoff\0',
             b'_nx769j_fan_arm_observer\0', b'nx769j_fan_rpm', b'nx769j_fan_level')
    require(type(selected) is bool and all((m in kernel) == selected for m in marks),
            'automatic cooling binding mismatch')
    # R304 to R306 used the strict Boolean reader. The new reader and
    # its only caller must be linked together.
    detailed = b'_nx769j_cdc_fan_sample\0' in kernel
    require(detailed == (b'NX769J FAN supervision result=' in kernel) and
            (not detailed or selected), 'fan supervision reader mismatch')
    managed = b'_nx769j_cooling_bind\0' in kernel
    require(managed == (b'NX769J COOLING owner=local' in kernel) and
            (not managed or (selected and detailed and b'_nx769j_power_adapter_initialize\0' in kernel)),
            'cooling owner and driver manager mismatch')
    if selected:
        require(local is True and pulse is False and supervised_hfs(kernel, mode) and
                (mode != 'persistent-16g' or managed),
                'automatic cooling requires a supervised HFSX profile without the fixed pulse')
    if loader is not None:
        require((b'NX769J FAN observer cutoff=1' in loader) == selected,
                'automatic cooling requires the paired CPU1 cutoff')


def check_fan_pulse(kernel, mode, local, pulse):
    tags = (b'NX769J FAN pulse level=3', b'NX769J FAN pulse stage=', b'NX769J FAN hall fall=')
    require(type(pulse) is bool and all((tag in kernel) == pulse for tag in tags),
            'fan pulse binding mismatch')
    if pulse:
        require(local is True and mode == 'shadow' and b'NX769J FAN route ppid=' in kernel and
                b'_nx769j_hfs_shadow_active\0' in kernel and b'_thread_call_cancel_wait\0' in kernel,
                'fan pulse requires a supervised shadow and the power observer')


def check_hfs_mode(kernel, mode, enabled):
    """Check the linked transport and mount path against the requested Data policy."""
    grown = enabled and mode in HFS_GROWN
    for marker in (b'NX769J HFSX 16GiB admitted', b'nx-hfs-16\0', b'NX769J HFSX bv41 geometry=16GiB'):
        require(kernel.count(marker) == int(grown), 'HFSX transport or mount geometry mismatch')
    require((b'_nx769j_hfs_16g_active\0' in kernel) == (grown and mode == 'persistent-16g'),
            'HFSX physical geometry mismatch')
    if grown:
        require(b'_nx769j_owner_hfs_blocks\0' in kernel and b'NX769J HFSX readcheck ino=' not in kernel and
                (b'_nx769j_hfs_shadow_active\0' in kernel) == (mode == 'shadow-16g') and
                (b'_nx769j_hfs_physical_active\0' in kernel) == (mode == 'persistent-16g'),
                '16 GiB HFSX geometry requires a matching ordinary transport')
    reader = (b'NX769J HFSX bv41 register=' in kernel,
              b'NX769J HFSX bv41 op=' in kernel,
              b'_nx769j_hfs_bv4_start\0' in kernel,
              b'_nx769j_hfs_bv4_fileid\0' in kernel)
    policy = (b'NX769J OwnerData HFSX explicit D only, unencrypted' in kernel,
              b'com.apple.system.unixnu.explicit-d.v1' in kernel,
              b'_nx769j_hfs_d_mount\0' in kernel)
    if any(policy):
        require(enabled and mode == 'shadow' and all(policy),
                'explicit protection metadata requires a matched volatile HFSX kernel')
    if any(reader) or grown:
        require(enabled and mode in HFS_SUPERVISED and all(reader) and not any(policy),
                'bv41 requires a matching ordinary HFSX reader and mount')
    base = b'NX769J HFSX shadow base=read-only volatile=1' in kernel
    disabled = b'physical_writes=disabled' in kernel
    trial = b'NX769J HFSX isolated native session trial' in kernel
    physical = b'NX769J HFSX LUN0 first=' in kernel
    archive = b'NX769J HFSX archive state=' in kernel
    rebuild = b'NX769J LS shadow ready=' in kernel
    reuse = b'NX769J HFSX preboot reuse status=' in kernel
    ls_archive = b'NX769J LS archive ready=' in kernel
    directory = b'NX769J APPDIR bundles=' in kernel
    require(ls_archive == (enabled and mode == 'persistent-ls') and
            (not ls_archive or (reuse and directory)), 'physical LaunchServices mode mismatch')
    require(rebuild == (enabled and mode == 'shadow-ls') and (not rebuild or reuse),
            'isolated LaunchServices mode mismatch')
    if not enabled:
        require(mode is None and not (base or disabled or trial or archive),
                'unexpected HFSX mode or isolated kernel without HFSX seed')
        return
    require(mode in HFS_MODES, 'select --hfs-mode with --hfs-seed')
    if mode in (*ALIAS_PHYSICAL, 'persistent-archive'):
        require(physical and not (base or disabled or trial) and archive == (mode == 'persistent-archive'),
                'persistent HFSX kernel mismatch')
    else:
        require(base and disabled and not physical, 'isolated HFSX transport mismatch')
        require(not archive and trial == (mode == 'shadow-trial'), 'isolated HFSX session mode mismatch')

def hfs_command(command,kernel,source,mode=None,shadow_grow=False):
    require(command.split().count('nx-owner-disk=1')==1 and
            not any(x.startswith('nx-hfs') for x in command.split()),
            'HFSX requires the read-only OwnerData admission path')
    require(all(tag in kernel for tag in (b'/dev/nxvar',b'nx-hfs-hi\0',b'nx-hfs-lo\0',
            b'.nx769j-hfs-seed',b'_hfs_vfsops\0')), 'missing resident HFSX support')
    seed=runpy.run_path(str(HERE/'build-nx769j-hfs-seed.py'))
    require(source.is_file() and source.stat().st_size==seed['SIZE'],'wrong HFSX image')
    with source.open('rb') as image:
        ids=[]
        for position in (1024,seed['SIZE']-1024):
            image.seek(position)
            header=image.read(512)
            seed['check_header'](header)
            ids.append(struct.unpack_from('>II',header,104))
    require(ids[0]==ids[1] and any(ids[0]),'wrong HFSX volume ID')
    command+=' nx-hfs=1 nx-hfs-hi=0x%08x nx-hfs-lo=0x%08x'%ids[0]
    if mode in HFS_GROWN:
        require(ids[0] == (0x145e1624, 0x85db3cbd), 'wrong HFSX growth source')
        command+=' nx-hfs-16=1'
    if shadow_grow:
        require(mode == 'shadow' and ids[0] == (0x145e1624, 0x85db3cbd), 'wrong shadow growth source')
        command+=' nx-hfs-grow=1'
    require(len(command.encode())<1024,'resident HFSX command overflow')
    return command

def prepare(a):
    require(SHA(a.base.read_bytes())==BASE,'expected full R93b backup')
    kernel=a.kernel.read_bytes()
    audit=runpy.run_path(str(HERE/'audit-nx769j-native-kernel.py'))['audit'](a.kernel)
    record=json.loads(a.kernel.with_suffix('.json').read_text())
    require(record['candidate_sha256']==SHA(kernel)==audit['sha256'] and
            record['prelink_skipped'] and record['mode']=='native-only','kernel provenance')
    namespace=getattr(a,'app_namespace','bind')
    hfs=getattr(a,'hfs_seed',None)
    hfs_mode=getattr(a,'hfs_mode',None)
    check_namespace_record({'app_namespace':namespace, 'hfs_mode':hfs_mode}, namespace, record)
    check_hfs_mode(kernel,hfs_mode,hfs is not None)
    if namespace == 'alias':
        require(hfs is not None and hfs_mode != 'persistent-archive', 'invalid alias storage policy')
    offsets=bind_kernel(kernel,namespace,hfs_mode)
    root_pins=verify_root_inputs(kernel)
    a.out.mkdir(parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(dir=a.out) as tmp:
        fat=Path(tmp)/'r93b.fat'
        fat.write_bytes(BOOT['unpack_boot'](a.base.read_bytes())[1][BOOT['FAT_OFFSET']:])
        with PyFatFS(str(fat),read_only=True) as fs:
            items={name:fs.readbytes(PREFIX+path) for name,path in FILES.items()}
    require(SHA(items['trustcache'])==STATIC_CACHE,'unexpected 24A446 boot caches')
    old_metal=getattr(a,'r245_metal',None)
    frame_metal=getattr(a,'r272_metal',None)
    main_metal=getattr(a,'mainline_metal',None)
    require(sum(map(bool,(old_metal,frame_metal,main_metal)))<=1,'ambiguous NativeMetal profile')
    metal=main_metal or frame_metal or old_metal
    metal_profile='mainline' if main_metal else 'r272' if frame_metal else 'r245' if old_metal else 'base'
    if metal:
        if main_metal:
            require(SHA((metal/'pair.json').read_bytes())==MAINLINE_RECEIPT and
                    json.loads((metal/'pair.json').read_bytes())==mainline_record() and
                    not getattr(a,'gpu_bo_walk',0),'unexpected mainline pair or retired BO option')
        items['gpuaddon']=(metal/'gpuaddon').read_bytes()
        items['trustcache']=(metal/'trustcache').read_bytes()
        require(SHA(items['gpuaddon'])==(MAINLINE_ADDON if main_metal else R272_ADDON if frame_metal else R245_ADDON),
                'unexpected NativeMetal addon for '+metal_profile)
        verify_resident_cache(kernel,items)
    tree=bytearray(items['devicetree'])
    end,root=parse_node(tree,0)
    require(end==len(tree) and root['props']['target-sub-type']==b'D94AP\0','ADT identity')
    cpus,=[n for n in root['children'] if n['name']=='cpus']
    require([int.from_bytes(n['props']['reg'],'little') for n in cpus['children']]==[i<<8 for i in range(8)],'CPU ordering')
    # Change CPU states and the selected Data lifetime. Preserve ADT padding.
    def walk(at,path):
        props,children=struct.unpack_from('<II',tree,at);at+=8
        fields={}
        for _ in range(props):
            key,n=struct.unpack_from('<32sI',tree,at);at+=36;n&=0x7fffffff
            fields[key.rstrip(b'\0')]=(at,n);at+=(n+3)&~3
        pos,n=fields[b'name'];path=path+[bytes(tree[pos:pos+n-1])]
        if path==[b'device-tree',b'chosen']:
            pos,n=fields[b'ephemeral-storage']
            require(n==4,'unexpected ephemeral-storage property size')
            require(tree[pos:pos+4]==b'\x01\0\0\0','expected volatile Data')
            if hfs:
                tree[pos:pos+4]=bytes(4)
        if path[:-1]==[b'device-tree',b'cpus']:
            pos,n=fields[b'state']
            require(bytes(tree[pos:pos+n])==(b'running\0' if path[-1]==b'cpu0' else b'waiting\0'),'unexpected boot CPU')
            tree[pos:pos+n]=b'running\0' if path[-1]==b'cpu2' else b'waiting\0'
        for _ in range(children):at=walk(at,path)
        return at
    require(walk(0,[])==len(tree),'ADT extent')
    command,storage=storage_profile(getattr(a,'owner_disk','off'),kernel,getattr(a,'bringup','gpu'),getattr(a,'memory_check',False),getattr(a,'smp',False),getattr(a,'epss_cap_khz',0),getattr(a,'lease_probe',False),getattr(a,'compressor_pages',524288),getattr(a,'pmic_ro',False),getattr(a,'apfs_serial',False))
    plain = getattr(a, 'plain_clock', False)
    if plain:
        require(hfs and namespace == 'alias', 'plain clock requires the resident HFSX profile')
        command = command.replace(' nx-owner-disk=1', ' nx769j-plain-clock=1 nx-owner-disk=1')
    check_clock_appearance(kernel, command, plain)
    calendar = getattr(a, 'calendar_cache', False)
    if calendar:
        require(hfs and namespace == 'alias', 'calendar cache requires the resident alias view')
        command = command.replace(' nx-owner-disk=1', ' nx769j-calendar=1 nx-owner-disk=1')
    refresh = getattr(a, 'widget_refresh', False)
    repair = getattr(a, 'widget_ls_persist', False)
    if repair:
        require(hfs and hfs_mode == 'persistent-16g', 'widget repair requires physical HFSX')
        command = command.replace(' nx-owner-disk=1', ' nx-widget-repair=1 nx-owner-disk=1')
    check_calendar_cache(kernel, command, calendar, hfs_mode, refresh, repair)
    widget = getattr(a, 'widget_ls_shadow', False)
    identity = getattr(a, 'root_identity', 0)
    if widget:
        command = command.replace(' nx-owner-disk=1', f' nx-widget-ls={2 if refresh else 1} nx-owner-disk=1')
    check_widget_trial(kernel, command, widget, identity, hfs_mode, namespace, refresh, repair)
    shadow_grow = getattr(a, 'shadow_grow', False)
    if hfs:
        command=hfs_command(command,kernel,hfs,hfs_mode,shadow_grow)
        storage='ShengUfs verified roots, separate journaled HFSX /dev/nxvar on /private/var'
    check_shadow_grow(kernel, command, shadow_grow, hfs_mode, namespace)
    check_namespace_policy(namespace,hfs_mode,command.split())
    local_power = getattr(a, 'local_power', False)
    check_local_power(kernel, command.split(), hfs_mode, local_power)
    pulse = getattr(a, 'fan_pulse', False)
    check_fan_pulse(kernel, hfs_mode, local_power, pulse)
    auto_fan = getattr(a, 'fan_auto', False)
    check_auto_fan(kernel, hfs_mode, local_power, auto_fan, pulse)
    vote = getattr(a, 'gpu_display_vote', False)
    if vote:
        command = command.replace('nx769j-gpu-display-vote=0', 'nx769j-gpu-display-vote=1')
    walk = getattr(a, 'gpu_bo_walk', 0)
    if walk:
        command = command.replace(' nx769j-gpu-display-vote=1', f' nx769j-gpu-display-vote=1 nx-bo-walk={walk}')
    capture = getattr(a, 'air_capture', False)
    air_seed = getattr(a, 'air_seed', False)
    if capture:
        command += ' nx-air=1'
    if air_seed:
        command += ' nx-air=2'
    delta = getattr(a, 'display_delta', False)
    writer = getattr(a, 'display_writer', False)
    irq = getattr(a, 'cp_irq', False)
    store = getattr(a, 'linear_store', False)
    ubwc = getattr(a, 'tb_ubwc', False)
    command += graphics_suffix(delta, writer, irq, store, ubwc)
    check_graphics_options(kernel, command, metal_profile, delta, writer, irq, store, ubwc)
    check_air_capture(kernel, command, capture, hfs_mode, shadow_grow, metal_profile, air_seed)
    check_bo_walk(kernel, command, walk, hfs_mode, vote)
    check_resident_vote(kernel, command, vote, auto_fan, local_power, metal_profile)
    ramdisk=getattr(a,'ramdisk',None)
    if ramdisk:
        items['ramdisk']=ramdisk.read_bytes()
    items.update(kernel=kernel,cmdline=command.encode()+b'\0')
    driver_pack=getattr(a,'driver_pack',None)
    if driver_pack:
        pack_bytes=driver_pack.read_bytes()
        items['driver-pack']=pack_bytes
        parse_driver_pack(pack_bytes)
        tree=bytearray(add_driver_pack_slot(bytes(tree)))
    adsp_path = getattr(a, 'adsp_pair', None)
    q6_prepare = getattr(a, 'q6_prepare', False)
    check_q6_binding(kernel, bool(adsp_path), q6_prepare, hfs_mode)
    control = getattr(a, 'tcs_control', False)
    votes = getattr(a, 'vote_snapshot', False)
    lpass = getattr(a, 'lpass_control', False)
    check_tcs_control(kernel, q6_prepare, auto_fan, control, votes, lpass)
    require(bool(adsp_path) == (b'_nx769j_resident_adsp_prepare\0' in kernel),
            'ADSP member requires its matching kernel')
    if adsp_path:
        require(driver_pack and local_power and hfs_mode in HFS_SUPERVISED and
                adsp_path.stat().st_size <= adsp.MAX_BYTES, 'invalid ADSP private stage')
        items[adsp.ENTRY] = adsp_path.read_bytes()
        stage_report = adsp.validate(items[adsp.ENTRY])
        tree = bytearray(add_mapped_slot(bytes(tree), adsp.PROPERTY))
    reference_path = getattr(a, 'rtc_reference', None)
    reference = json.loads(reference_path.read_bytes()) if reference_path else None
    if reference_path:
        require(reference is not None and getattr(a, 'pmic_ro', False),
                'a clock reference requires --pmic-ro and a valid reference')
    if REMOTE_MARKER in kernel:
        require(adsp_path, 'remote map requires the staged ADSP pair')
        tree = add_chosen_slot(bytes(tree), REMOTE_MAP, bytes(64))
    items['devicetree'] = add_clock_slot(bytes(tree), kernel, reference)
    require(items['ramdisk'].startswith(b'DBRDISK1') and items['gpuaddon'].startswith(b'NGPUADD2'),'R93b payload format')
    payload_pins=verify_payload_pins(kernel,items)
    gpu_contract = verify_gpuaddon_payload(items['gpuaddon'], writer=writer, store=store, ubwc=ubwc)
    header=resident_binding(offsets,items)
    for name,data in items.items():
        (a.out/name).write_bytes(data)
    (a.out/'ResidentBinding.h').write_bytes(header)
    manifest={'base':BASE,'target':'ios-27.0.1-24A446','kernel':audit,'offsets':{k:hex(v) for k,v in offsets.items()},
              'members':{k:SHA(v) for k,v in items.items()},'binding':SHA(header),'command':command,
              'app_namespace':namespace,
              'storage':storage,'hfs_mode':hfs_mode,'root_pins':root_pins,'payload_pins':payload_pins,
              'gpuaddon_contract':gpu_contract,'metal_profile':metal_profile}
    if main_metal:
        manifest['metal_mainline'] = mainline_record()
    if reference is not None:
        manifest['clock_reference'] = reference
    if local_power:
        manifest['local_power_estimate'] = True
    if pulse:
        manifest['fan_pulse'] = True
    if auto_fan:
        manifest['fan_auto'] = True
    if vote:
        manifest['gpu_display_vote'] = True
    if delta:
        manifest['display_delta'] = True
    if writer:
        manifest['display_writer'] = True
    if irq:
        manifest['cp_irq'] = True
    if store:
        manifest['linear_store'] = True
    if ubwc:
        manifest['tb_ubwc'] = True
    if walk:
        manifest['gpu_bo_walk'] = walk
    if plain:
        manifest['plain_clock'] = True
    if calendar:
        manifest['calendar_cache'] = True
    if identity:
        manifest['root_identity'] = identity
    if widget:
        manifest['widget_ls_shadow'] = True
    if repair:
        manifest['widget_ls_persist'] = True
    if refresh:
        manifest['widget_refresh'] = True
    if capture:
        manifest['air_capture'] = True
    if air_seed:
        manifest['air_seed'] = True
    if shadow_grow:
        manifest['shadow_grow'] = True
        if b'NX769J HFSX packed current=' in kernel:
            manifest['shadow_pack'] = True
    if adsp_path:
        manifest['adsp_stage'] = stage_report
    if REMOTE_MARKER in kernel:
        manifest['remote_map'] = True
    if q6_prepare:
        manifest['q6_prepare'] = True
    if control:
        manifest['tcs_control'] = True
    if votes:
        manifest['vote_snapshot'] = True
    if lpass:
        manifest['lpass_control'] = True
    (a.out/'inputs.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print('Prepared',manifest['offsets'])

def bind_firmware(core,base_image,driver,menu=None,*,single_fv_menu=False):
    sys.path.insert(0,str(core/'scripts'))
    from unixnu import boot_template as bt
    guid='1b64af87-8415-4b57-9b16-680d70913b9f'
    menu_guid='9b665204-a133-47a2-9396-9e2b370a4e25'
    start=0x2820000+192
    original=BOOT['unpack_boot'](base_image)[1][start:start+(3<<20)]
    require(SHA(original)=='7c32d27d83d5b3d73c7ee6dd8f087767090874f9d0a949a0d3beba27dadab047','R93b FD')
    pe=struct.unpack_from('<I',driver,60)[0]
    require(struct.unpack_from('<H',driver,pe+24+68)[0]==11,'EFI boot service driver required')
    # Use the same Mu compressor as the board FD recipe. Its length-delimited
    # LZMA stream must also round-trip through the shared firmware reader.
    mu=os.environ.get('UNIXNU_EDK2')
    if not mu:
        mu=(HERE.parent/'out/r24-uefi/wsl-path.txt').read_text().strip()+'/Mu_Basecore'
    tool=Path(mu)/'BaseTools/Source/C/bin/LzmaCompress'
    command=[str(tool)]
    if os.name=='nt' and not tool.drive:
        tool_path=tool.as_posix()
        command=['wsl','-d','Ubuntu-24.04','--exec',tool_path]
        tool=Path('//wsl.localhost/Ubuntu-24.04'+tool_path)
    require(SHA(tool.read_bytes())=='120f4721fbe14cf9d00c90e71db3e63581331f5741edad7fa7152fbfb2c893dc','Mu compressor pin')
    def convert(data, argv):
        with tempfile.TemporaryDirectory() as name:
            work=Path(name)
            (work/'expanded.bin').write_bytes(data)
            path=work.as_posix()
            if command[0]=='wsl':
                path='/mnt/'+work.drive[0].lower()+path[2:]
            subprocess.run([*argv,'-o',path+'/encoded.bin',path+'/expanded.bin'],check=True)
            return (work/'encoded.bin').read_bytes()
    def compress(data,**kwargs):
        return convert(data,[*command,'-e'])
    with patch.object(bt.lzma,'compress',compress):
        updated,receipt=bt.replace_loader(original,driver,guid)
        if menu:
            require(all(name in menu for name in (b'boot-android',b'boot-recovery',b'fastboot',b'shutdown',b'edl')),
                    'missing dual boot menu action')
            updated,menu_receipt=bt.replace_loader(updated,menu,menu_guid)
            require(bt.loader_pe(updated,menu_guid)==menu,'unexpected menu PE')
            receipt['menu']=menu_receipt
            receipt['menu_sha256']=SHA(menu)
    receipt['compressor_sha256']=SHA(tool.read_bytes())
    def inventory(blob):
        return [(g,data) for _,g,data in bt.fv_files(bt.compressed_volume(blob)[4],8)[2]
                if g!=guid and (not menu or g!=menu_guid)]
    require(inventory(original)==inventory(updated) and bt.loader_pe(updated,guid)==driver,
            'unexpected change outside resident loader')
    if single_fv_menu:
        import nx769j_bds as bds
        require(menu and SHA(menu)==bds.MENU_SHA, 'single FV selection requires the reviewed menu')
        tiano=tool.with_name('TianoCompress')
        require(SHA(tiano.read_bytes())==bds.TIANO, 'Mu Tiano compressor pin')
        tiano_cmd=[*command[:-1],str(Path(mu)/'BaseTools/Source/C/bin/TianoCompress')]
        if command[0]=='wsl':
            tiano_cmd[-1]=Path(tiano_cmd[-1]).as_posix()
        def codec(data,decode):
            return convert(data,[*tiano_cmd,'-d' if decode else '-e','--uefi'])
        updated=bds.build(bt,updated,codec,compress)
        receipt['single_fv_menu']=bds.receipt()
    return updated,receipt

def build_vendor(a,payload):
    from unixnu import vendor_boot
    profile=tomllib.loads((HERE/'data/nx769j-xnup.toml').read_text())['carrier']
    stock=a.vendor_boot.read_bytes()
    require(len(stock)==profile['partition_bytes']==VENDOR_BOOT_BYTES and SHA(stock)==profile['stock_vendor_boot_sha256'],
            'unexpected NX769J vendor_boot_a backup')
    parts=vendor_boot.parse(stock)
    require(parts['table_count']==1 and parts['table_entry']==108 and
            vendor_boot.pack(parts,parts['ramdisk'])[0]==stock,'vendor_boot v4 round trip')
    # Bound both the recorded normal layout and a combined recovery initrd.
    # Reserve another 16 MiB for ABL alignment, the FDT, generic ramdisk and bootconfig.
    parsed=XNUP['parse'](payload)
    payload_entries=[entry['name'] for entry in parsed['entries']]
    require(XNUP_REQUIRED_ENTRIES.issubset(payload_entries), 'vendor XNUP misses resident members')
    ramdisk=payload+parts['ramdisk']
    require(len(payload)%8==0 and len(parts['ramdisk'])==8815839 and zlib.crc32(parts['ramdisk'])==0x315df825,
            'unexpected Android ramdisk or XNUP alignment')
    require(0x80000+BOOT['FAT_OFFSET']+(64<<20)+len(ramdisk)+48973166+(16<<20)<=0x10000000,
            'vendor payload exceeds normal/recovery ABL aperture')
    raw,layout=vendor_boot.pack(parts,ramdisk)
    # The stock AVB hash descriptor describes the original ramdisk. Rebuild
    # it with the same stock NONE algorithm, salt, property and partition size.
    path=a.out/'vendor_boot.img'
    path.write_bytes(raw[:layout['vbmeta_offset']])
    avb=[sys.executable,str(a.avbtool)]
    subprocess.run([*avb,'add_hash_footer','--image',str(path),'--partition_name','vendor_boot',
        '--partition_size',str(len(stock)),'--algorithm','NONE','--hash_algorithm','sha256',
        '--salt','37b29a30e2ded1eba6d6391ecb5f1fe430ecefc0e394ae204243d254ef42cabe',
        '--prop','com.android.build.vendor_boot.fingerprint:nubia/NX769J/NX769J:14/UKQ1.230917.001/20250331.162825:user/release-keys'],check=True)
    subprocess.run([*avb,'verify_image','--image',str(path)],check=True)
    result=path.read_bytes()
    final=vendor_boot.parse(result)
    require(len(result)==len(stock)==VENDOR_BOOT_BYTES and result[:layout['vbmeta_offset']]==raw[:layout['vbmeta_offset']] and
            final['ramdisk']==ramdisk and final['dtb']==parts['dtb'] and final['bootconfig']==parts['bootconfig'] and
            final['table'][8:]==parts['table'][8:] and final['ramdisk_address']==parts['ramdisk_address'],
            'vendor_boot readback mismatch')
    return dict(carrier='vendor_boot_a', partition_bytes=VENDOR_BOOT_BYTES,
                source_sha256=SHA(stock),output_sha256=SHA(result),layout=layout,
                xnup_bytes=len(payload),xnup_sha256=SHA(payload),
                payload_entries=payload_entries,payload_limit=XNUP['DEFAULT_LIMIT'],
                payload_headroom=XNUP['DEFAULT_LIMIT']-len(payload),
                android_ramdisk_sha256=SHA(parts['ramdisk']))

def menu_fat(path,menu):
    from pyfatfs.PyFat import PyFat
    path.touch()
    fat=PyFat()
    fat.mkfs(str(path),PyFat.FAT_TYPE_FAT16,size=BOOT_FAT_BYTES,label='NX769J',volume_id=0x76924a44)
    fat.close()
    with PyFatFS(str(path)) as fs:
        fs.makedirs('/EFI/UniXNU')
        fs.writebytes(MENU,menu.encode())
    with PyFatFS(str(path),read_only=True) as fs:
        require(list(fs.walk.files())==[MENU] and fs.readbytes(MENU)==menu.encode(),'menu-only FAT')
    data=path.read_bytes()
    require(len(data)==BOOT_FAT_BYTES, 'resident boot FAT is not 64 MiB')
    return data

def package(a):
    inputs=json.loads((a.inputs/'inputs.json').read_text())
    namespace=getattr(a,'app_namespace','bind')
    check_namespace_record(inputs,namespace)
    receipt=json.loads(a.loader.with_suffix('.json').read_text())
    efi=a.loader.read_bytes()
    core=getattr(a,'fv_core',None)
    split=getattr(a,'vendor_boot',None) is not None
    require((not split or core) and receipt.get('payload_source','boot_a')==
            ('vendor_boot_a' if split else 'boot_a'),'wrong resident payload carrier')
    role='resident-fv-protocol' if core else 'resident-cross-core-compile'
    require(SHA(a.base.read_bytes())==BASE and receipt['sha256']==SHA(efi) and
            receipt['binding_sha256']==inputs['binding']==SHA((a.inputs/'ResidentBinding.h').read_bytes()) and
            receipt['artifact_role']==role,'mixed build inputs')
    require(bool(getattr(a,'dual_menu',None))==split and bool(getattr(a,'dual_entry',None))==split,
            'split packaging needs --dual-menu, --dual-entry and --vendor-boot together')
    dual_entry_bytes=a.dual_entry.read_bytes() if split else None
    if split:
        BOOT['verify_dual_entry'](dual_entry_bytes)
    items={name:(a.inputs/name).read_bytes() for name in inputs['members']}
    require({k:SHA(v) for k,v in items.items()}==inputs['members'],'changed input')
    check_namespace_inputs(items,inputs,receipt,namespace)
    end, adt = parse_node(items['devicetree'], 0)
    chosen, = [n for n in adt['children'] if n['name'] == 'chosen']
    require(end == len(items['devicetree']), 'invalid ADT length')
    clock.check(items['kernel'], chosen['props'], inputs, receipt)
    check_adsp_member(items, chosen, inputs, efi)
    check_auto_fan(items['kernel'], inputs.get('hfs_mode'), inputs.get('local_power_estimate',False),
                   inputs.get('fan_auto',False), inputs.get('fan_pulse',False),efi)
    require(inputs.get('fan_auto',False) is receipt.get('fan_auto',False),'observer fan receipt mismatch')
    fields=inputs['command'].split()
    check_local_power(items['kernel'], fields, inputs.get('hfs_mode'), inputs.get('local_power_estimate', False))
    check_fan_pulse(items['kernel'], inputs.get('hfs_mode'), inputs.get('local_power_estimate', False),
                    inputs.get('fan_pulse', False))
    check_hfs_mode(items['kernel'],inputs.get('hfs_mode'),'nx-hfs=1' in fields)
    require(verify_root_inputs(items['kernel'])==inputs['root_pins'],'mixed root policy inputs')
    verify_graphics_record(items['kernel'],items,inputs)
    single_menu=getattr(a,'single_fv_menu',False)
    require(not single_menu or (core and split), 'single FV menu requires the split boot carrier')
    firmware,boundary=bind_firmware(core,a.base.read_bytes(),efi,a.dual_menu.read_bytes() if split else None,
                                    single_fv_menu=single_menu) if core else (None,None)
    payload=XNUP['pack'](list(items.items()))
    require(len(payload)<=XNUP['DEFAULT_LIMIT'],'XNUP too large')
    parsed=XNUP['parse'](payload)
    a.out.mkdir(parents=True,exist_ok=False)
    (a.out/'NX769J.XNUP').write_bytes(payload)
    (a.out/'loader.efi').write_bytes(efi)
    (a.out/'kernel.macho').write_bytes(items['kernel'])
    if split:vendor=build_vendor(a,payload)
    def edit(bundle,work):
        fat=work/'resident.fat'
        fat.write_bytes(bundle[BOOT['FAT_OFFSET']:])
        with PyFatFS(str(fat)) as fs:
            orig=fs.readbytes(MENU).decode()
            config=tomllib.loads(orig)
            if single_menu:
                import nx769j_bds as bds
                require(config['boot']==bds.SELECTOR, 'unexpected power menu timeout')
            require(config['entry'][0]['id']=='xnu' and config['boot']['default']=='xnu','menu layout')
            prefix,_,tail=orig.partition('[[entry]]')
            _,sep,actions=tail.partition('[[entry]]')
            menu=prefix+'[[entry]]\nid = "xnu"\ntitle = "NX769J resident XNU 24A446"\ntype = "efi"\npath = "Payloads/loader.efi"\n'+sep+actions
            if core:
                menu=prefix+'[[entry]]\nid = "xnu"\ntitle = "NX769J FV resident"\ntype = "xnu"\npath = "\\\\NX769J.XNUP"\n'+sep+actions
            require(tomllib.loads(menu)['entry'][1:]==config['entry'][1:],'changed recovery actions')
            if split:
                menu=menu.replace('NX769J FV resident','iOS 27.0.1').replace('title = "Android"','title = "Android / HyperOS"')
                for key,title in [('fastboot','Fastboot'),('shutdown','Power off')]:
                    menu+=f'\n[[entry]]\nid = "{key}"\ntitle = "{title}"\ntype = "action"\naction = "{key}"\n'
                require([e['id'] for e in tomllib.loads(menu)['entry']]==
                        ['xnu','android','twrp','edl','fastboot','shutdown'],'dual boot menu order')
                small=menu_fat(work/'menu.fat',menu)
                return bundle[:BOOT['FAT_OFFSET']]+small,{
                    'carrier':'vendor_boot_a','xnup_sha256':SHA(payload),
                    'loader_sha256':SHA(efi),'vendor_boot_a':vendor,
                    'boot_fat_role':'menu-only','boot_fat_bytes':len(small),
                    'boot_fat_files':[MENU],'boot_fat_forbidden':list(BOOT_FAT_FORBIDDEN_MEMBERS),
                    'menu_bytes':len(small)}
            for path in [*FILES.values(),'kernel.macho']:fs.remove(PREFIX+path)
            fs.remove(MENU)
            fs.writebytes(MENU,menu.encode())
            if not core:fs.writebytes(PREFIX+'loader.efi',efi)
            fs.writebytes('/NX769J.XNUP',payload)
        with PyFatFS(str(fat),read_only=True) as fs:
            require(fs.readbytes('/NX769J.XNUP')==payload and (core or fs.readbytes(PREFIX+'loader.efi')==efi) and
                    fs.readbytes(MENU)==menu.encode(),'FAT packaging mismatch')
        return bundle[:BOOT['FAT_OFFSET']]+fat.read_bytes(),{'xnup_sha256':SHA(payload),'loader_sha256':SHA(efi)}
    report=BOOT['repack'](a.base,a.out/'boot.img',a.avbtool,None,edit,firmware=firmware,menu_only=split,
                          dual_entry=dual_entry_bytes)
    if core:report['firmware_replacement']=boundary
    report.update(carrier='vendor_boot_a' if split else 'boot_a', inputs=inputs,loader=receipt,
                  entries=parsed['entries'],runtime_qualified=False,
                  device_write=False,scope='offline compilation and packaging only')
    (a.out/'manifest.json').write_text(json.dumps(report,indent=2)+'\n')
    print('Built',a.out/'boot.img',report['output_sha256'])

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    commands=cli.add_subparsers(dest='command',required=True)
    for name,fields in [('prepare',['kernel']),('package',['inputs','loader','avbtool'])]:
        cmd=commands.add_parser(name)
        cmd.add_argument('--app-namespace',choices=APP_NAMESPACES,default='bind',
                         help='require the linked bindfs union or same-volume application aliases')
        if name=='package':cmd.add_argument('--fv-core',type=Path,help='UniXNU checkout for the embedded protocol driver')
        if name=='package':cmd.add_argument('--vendor-boot',type=Path,help='stock v4 backup for a split XNUP carrier')
        if name=='package':cmd.add_argument('--dual-entry',type=Path,help='NX769J split Android entry shim')
        if name=='package':cmd.add_argument('--dual-menu',type=Path,help='power-on menu application')
        if name=='package':cmd.add_argument('--single-fv-menu',action='store_true',
            help='omit the empty preliminary BDS stall, retain the eight-second power menu')
        if name=='prepare':
            cmd.add_argument('--driver-pack',type=Path,help='optional NXDP vendor_boot driver pack')
            cmd.add_argument('--ramdisk',type=Path,help='optional DBRDISK1 RAMFS seed overriding R93b scratch-data.img')
            cmd.add_argument('--bringup',default='gpu',help='nx769j-bringup profile; pack selects the verified vendor_boot manifest')
        if name=='prepare':cmd.add_argument('--mainline-metal',type=Path,help='verified mainline NativeMetal pair and pair.json')
        if name=='prepare':cmd.add_argument('--r272-metal',type=Path,help='directory containing the pinned R272 GPU pair')
        if name=='prepare':cmd.add_argument('--r245-metal',type=Path,help='directory containing the pinned R245 gpuaddon and trustcache')
        if name=='prepare':cmd.add_argument('--compressor-pages',type=int,choices=(262144,524288),default=524288,help='select the compressor page budget without changing the EFI RAM donation')
        if name=='prepare':cmd.add_argument('--apfs-serial',action='store_true',help='use one worker per APFS request without changing the XNU CPU mask')
        if name=='prepare':cmd.add_argument('--rtc-reference',type=Path,help='PMK8550 counter and UTC from nx769j_clock.py')
        if name=='prepare':cmd.add_argument('--adsp-pair',type=Path,help='host-verified private NXADSP01 firmware member')
        if name=='prepare':cmd.add_argument('--q6-prepare',action='store_true',help='enable the supervised AP QMP and SMP2P handshake')
        if name=='prepare':cmd.add_argument('--tcs-control',action='store_true',help='compare TCS0 read responses with the Goodix request under Q6 supervision')
        if name=='prepare':cmd.add_argument('--vote-snapshot',action='store_true',help='observe the board DRV2 requests only after the TCS0 control matches')
        if name=='prepare':cmd.add_argument('--lpass-control',action='store_true',help='request and withdraw a single LP0 bandwidth unit under a verified cold AP reservation')
        if name=='prepare':cmd.add_argument('--fan-auto',action='store_true',help='run supervised TSENS cooling with Hall feedback')
        if name=='prepare':cmd.add_argument('--fan-pulse',action='store_true',help='one bounded level 3 fan pulse and readback on a supervised shadow')
        if name=='prepare':cmd.add_argument('--local-power',action='store_true',help='publish a BCL-based voltage estimate and SCPQ state with supervised HFSX')
        if name=='prepare':cmd.add_argument('--pmic-ro',action='store_true',help='sample SCPQ and power-on QBG diagnostics without publishing a battery percentage')
        if name=='prepare':cmd.add_argument('--lease-probe',action='store_true',help='test one GPU scanout lease without flipping the panel')
        if name=='prepare':cmd.add_argument('--gpu-display-vote',action='store_true',help='enable supervised GPU frequency and bandwidth requests')
        if name=='prepare':cmd.add_argument('--gpu-bo-walk', type=int, choices=(0,1,2), default=0,
            help='reuse validated Method 2 spans with mode 1, or measure the original shadow walk with mode 2')
        if name=='prepare':cmd.add_argument('--plain-clock', action='store_true', help='request the native non-glass SpringBoard clock')
        if name=='prepare':cmd.add_argument('--display-delta', action='store_true', help='report sampled RGB changes after DIRECT latch')
        if name=='prepare':cmd.add_argument('--display-writer', action='store_true', help='require matching guarded scanout writers')
        if name=='prepare':cmd.add_argument('--linear-store', action='store_true', help='select exact A750 interior tile stores')
        if name=='prepare':cmd.add_argument('--tb-ubwc', action='store_true', help='qualify TB710FU UBWC4 companions with linear fallback')
        if name=='prepare':cmd.add_argument('--cp-irq', action='store_true', help='enable the checked single-ring GPU interrupt path')
        if name=='prepare':cmd.add_argument('--calendar-cache', action='store_true', help='isolate the pinned expired Up Next cache in the 3 GiB shadow')
        if name=='prepare':cmd.add_argument('--root-identity', type=int, choices=(0,1,2,3), default=0, help='1 projects and traces, 2 traces, 3 projects without tracing')
        if name=='prepare':cmd.add_argument('--shadow-grow', action='store_true', help='grow the original 3 GiB volume to 16 GiB in RAM for this boot')
        if name=='prepare':cmd.add_argument('--widget-ls-shadow', action='store_true', help='preserve both saved LaunchServices stores in RAM for a native rebuild')
        if name=='prepare':cmd.add_argument('--widget-ls-persist', action='store_true', help='archive the verified physical widget stores once before native rebuilding')
        if name=='prepare':cmd.add_argument('--widget-refresh', action='store_true', help='isolate expired Calendar data only after both stores have moved in RAM')
        if name=='prepare':cmd.add_argument('--air-capture', action='store_true', help='record new R272 compositor shaders on orderly shadow shutdown')
        if name=='prepare':cmd.add_argument('--air-seed', action='store_true', help='use the pinned R272 cache on the volatile shadow')
        if name=='prepare':cmd.add_argument('--epss-cap-khz',type=int,default=0,help='lower the three performance-domain requests after seven-core timer and IPI validation')
        if name=='prepare':cmd.add_argument('--smp',action='store_true',help='select seven XNU cores with CPU1 reserved for the observer')
        if name=='prepare':cmd.add_argument('--memory-check',action='store_true',help='run the bounded resident memory diagnostic after boot')
        if name=='prepare':cmd.add_argument('--hfs-seed',type=Path,
            help='bind to a separately provisioned HFSX seed with --owner-disk ro')
        if name=='prepare':cmd.add_argument('--hfs-mode',choices=HFS_MODES,
            help='require the expected HFSX backend and session policy in the linked kernel')
        if name=='prepare':cmd.add_argument('--owner-disk',choices=('off','ro','rw'),default='off',
            help='publish the existing unixnu Data disk separately from RAMFS')
        for field in ['base','out']+fields:cmd.add_argument('--'+field,type=Path,required=True)
    args=cli.parse_args()
    (prepare if args.command=='prepare' else package)(args)
