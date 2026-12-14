#!/usr/bin/env python3
"""Build ShengUfs for the NX769J dedicated GPT root partition."""
import argparse
import hashlib
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TREE = Path(__file__).resolve().parents[1]


def stage_layout(source, work):
    # The lock and catalog revisions share this exact GPT selector. Keep the
    # component's CRC, overlap, duplicate-name and manifest checks intact.
    layout = (source / 'RootLayout.h').read_text()
    selector = 'static const char wanted[] = "userdata";'
    if layout.count(selector) != 1:
        raise ValueError('Unrecognized ShengUfs GPT selector in RootLayout.h')
    layout = layout.replace(selector, 'static const char wanted[] = "unixnu";')
    for message in ('duplicate userdata partition', 'no userdata partition', 'userdata first block read'):
        layout = layout.replace(message, message.replace('userdata', 'unixnu'))
    (work / 'RootLayout.h').write_text(layout)


def stage_source(source, work):
    stage_layout(source, work)
    implementation = source / 'NativeUfs.cpp'
    if implementation.read_text().count('#include "RootLayout.h"') != 1:
        raise ValueError('ShengUfs no longer includes the expected GPT parser')
    return Path(shutil.copyfile(implementation, work / implementation.name))


# ShengUfs 8f7ea0f, resolved by the format-2 catalog. The command split and
# the scope of the SMMU writes need review when these headers change.
PROBE_HEADERS = ('GccUfs.h', 'RootCommands.h', 'RootDiagnostics.h', 'RootLayout.h',
                 'RootQueue.h', 'RootTransportLayout.h', 'SmmuTakeover.h', 'TransferPoll.h')
PROBE_SHA256 = 'b4bdfcf6973e8a1f6bf94f3d4223533175a38f8e1c1d3b1a44b557650e484b00'


def stage_probe(source, work):
    headers = {name: (source / name).read_text(encoding='utf-8') for name in PROBE_HEADERS}
    if hashlib.sha256(''.join(headers.values()).encode()).hexdigest() != PROBE_SHA256:
        raise ValueError('Review the changed ShengUfs transport before probing the handset')
    # Keep only single-slot NOP, read query and SCSI. Enforce the board's
    # allowlist at the common submission point before touching the doorbell.
    commands = headers['RootCommands.h'].split('// ---- Command slots ', 1)[0]
    commands = commands.replace('  *ocs = 15;', '''  *ocs = 15;
  if (prds || buffer || slot.index || !nxUfsPermitted (slot.ucd, direction, dataBytes))
    return kIOReturnBadArgument;''')
    if commands.count('nxUfsPermitted') != 1 or 'static IOReturn hostWrite4k' in commands:
        raise ValueError('Invalid read-only ShengUfs command subset')
    headers['RootCommands.h'] = commands
    for name, text in headers.items():
        (work / name).write_text(text)
    stage_layout(work, work)
    layout = work / 'RootLayout.h'
    marker = '  gRootDiagnostic.first = layout->userdataFirst;'
    # Only one GPT sector or manifest block is read at a time. The shared
    # 128 KiB scratch array would overlap retained kext data in D94AP.
    text = layout.read_text().replace('gScratch[kDataMax]', 'gScratch[4096]')
    # Reject multi-sector entry arrays before handing the parser its 4 KiB buffer.
    text = text.replace('entriesLba < 2 || entriesLba > 64 || !count || count > 128',
                        'entriesLba != 2 || count != 32')
    if text.count(marker) != 1:
        raise ValueError('Unrecognized layout read boundary')
    layout.write_text(text.replace(marker, """  if (layout->userdataFirst != kNxFirst || layout->userdataLast != kNxLast ||
      backup != kNxLastLba || entriesLba != 2 || count != 32) {
    *why = "unexpected unixnu geometry";
    return false;
  }
""" + marker))


# RamBlock 00a6e5d has optional weak store imports. arm64e.kernel resolves
# them even when the runtime persistence flags are off. Stage just the sparse
# path, leaving the catalog checkout and the 20F66 adapter unchanged.
RAM_INPUTS = {
    'NativeRamBlock.cpp': '772d47a069c50c9bf92f6c9292668340e005a61d996651033d9af2b6474b897c',
    'SparseDisk.h': '5ab6516488b7daaef88e788fffef17195e7d2f74746da2206c6d9ed3a63c8c74',
}


def stage_ram(source, work):
    inputs = {name: (source / name).read_text(encoding='utf-8') for name in RAM_INPUTS}
    for name, digest in RAM_INPUTS.items():
        if hashlib.sha256(inputs[name].encode()).hexdigest() != digest:
            raise ValueError('Review changed RamBlock ' + name)
    text = inputs['NativeRamBlock.cpp']

    def replace_between(start, end, replacement=''):
        nonlocal text
        first = text.index(start)
        last = text.index(end, first + len(start))
        text = text[:first] + replacement + text[last:]

    replace_between('#include "PersistOverlay.h"', 'extern "C" {')
    replace_between("// The kernel's release of loader memory", 'int native_ram_block_volume_device(')
    replace_between('volatile uint32_t native_ram_block_seed_released', 'uint8_t native_ram_block_seed_sha256')
    replace_between('// Optional persistence', 'volatile uint64_t native_data_io_reads')
    replace_between('volatile uint32_t native_data_write_back', '\n}')
    replace_between('  // A disk above 2 GiB', '  uint8_t seedHash')
    replace_between('  persist::Overlay overlay;', '  bool available()', 'public:\n')
    text = text.replace('(memory || sparse.pages || isBig)', 'sparse.pages')
    text = text.replace('(sparse.pages||isBig)?0:reinterpret_cast<uint64_t>(memory)', '0')
    replace_between('    // Write through:', '  IOReturn doSynchronize(UInt64', '    return kIOReturnSuccess;\n  }\n')
    text = text.replace('*value = writeBack;', '*value = false;')

    # Reject dense or store-backed inputs before publishing any IOMedia. The
    # loader owns the packed bytes until reboot. Hash the complete logical disk.
    replace_between('  if(packed && range)', '  uint64_t physical',
                    '  if (!packed || range) { map->release(); return false; }\n  range = packed;\n')
    text = text.replace(' || (!packedInput && (bytes & 4095))', '')
    replace_between('  if (!memory || !(gate', '  memcpy(native_ram_block_seed_sha256', """  if (!memory || !(gate = IOLockAlloc())) return false;
  uint64_t logical = 0;
  if (!ramPackedLayout(memory, bytes, &logical) || logical > (2ULL << 30)) return false;
  struct ImportOps { uint8_t *allocate() { return static_cast<uint8_t *>(IOMallocZero(4096)); } } ops;
  sparse.bytes = logical;
  sparse.pages = static_cast<uint8_t **>(IOMallocZero((logical / 4096) * sizeof(uint8_t *)));
  if (!ramSparseImport(sparse, memory, bytes, ops)) return false;
  memory = nullptr;
  capacity = logical / 512;
  static const uint8_t zero[4096] = {};
  SHA256_CTX context;
  SHA256_Init(&context);
  for (uint64_t i = 0; i < logical / 4096; ++i)
    SHA256_Update(&context, sparse.pages[i] ? sparse.pages[i] : zero, 4096);
  SHA256_Final(seedHash, &context);
""")
    replace_between('  native_ram_block_sparse=', '  OSDictionary *characteristics',
                    '  native_ram_block_sparse = 1;\n  native_ram_block_resident_bytes = sparse.resident;\n')
    replace_between('  if (direct) {', '    struct Operations {', '  uint64_t actual; bool noMemory = false;\n  {\n')
    replace_between('    if(!direct && write', '    if(write)__atomic_fetch_add')
    replace_between('    native_ram_block_resident_bytes=isBig', '  IOReturn status = actual',
                    '    native_ram_block_resident_bytes = sparse.resident;\n  }\n')
    replace_between('// A direct-mode request', 'void NativeRamBlock::stop')
    replace_between('  if (flushCall)', '  IOBlockStorageDevice::stop',
                    '  if (gate) { IOLockLock(gate); online = false; IOLockUnlock(gate); }\n')
    replace_between('  if (flushCall)', '  if(sparse.pages){', '  if (gate) IOLockFree(gate);\n')
    text = text.replace('      ram->attachStore();\n', '')
    (work / 'SparseDisk.h').write_text(inputs['SparseDisk.h'])
    cpp = work / 'NativeRamBlock.cpp'
    cpp.write_text(text)
    return cpp


def check_ram_symbols(exports, imports):
    required = {'_native_ram_block_volume_seed', '_native_ram_block_volume_device',
                '_native_ram_block_bytes', '_native_ram_block_sparse', '_native_ram_block_gpu_addon'}
    forbidden = {sym for sym in exports | imports if sym.startswith(('_native_ufs_store_',
                 '_ml_static_mfree', '_IODTFreeLoaderInfo'))}
    if forbidden or required - exports:
        raise ValueError(f'Invalid volatile RamBlock ABI: forbidden={forbidden}, missing={required - exports}')


# ARM64e uses the original storage family and a late public base, as in
# build-sheng-source-storage.py. No shared persistent Data or log code runs.
def root_inputs(directory, env):
    import struct
    import uuid
    report = json.loads((directory / 'unixnu.json').read_bytes())
    if (report['target_partition'] != 'unixnu' or report['profile'] != 'ios-27.0.1-24A446'
            or not 0 < report['image_bytes'] <= 32 << 30 or report['partition_bytes'] != 32 << 30):
        raise ValueError('Unexpected root profile or partition')
    key = hashlib.sha256((directory / 'trusted-key.bin').read_bytes()).digest()
    identities = []
    for i, name in enumerate(('OS', 'SystemOS')):
        policy = (directory / (name + '.policy.bin')).read_bytes()
        checked = json.loads((directory / (name + '.verification.json')).read_bytes())
        prefix = 'UNIXNU_ROOT_' + name.upper()
        digest = bytes.fromhex(env[prefix + '_SHA256'])
        identity = uuid.UUID(env[prefix + '_UUID'])
        disk, table = report['windows'][i], report['objects'][i]
        if (len(policy) != 544 or policy[:8] != b'VROOT01\0' or policy[40:56] != identity.bytes or
                policy[56:88] != digest or policy[120:152] != key or
                struct.unpack_from('<QQ', policy, 24) != (disk['size'], checked['blocks_verified']) or
                checked['real_c_signature_and_block_verification'] is not True or
                checked['trusted_key_sha256'] != key.hex() or checked['volume_uuid'] != str(identity).upper() or
                checked['image_sha256'] != digest.hex() or checked['image_bytes'] != disk['size'] or
                disk['name'] != name or disk['sha256'] != digest.hex() or table['name'] != name + '.vroot' or
                table['size'] != checked['blocks_verified'] * 32 or table['sha256'] != policy[88:120].hex()):
            raise ValueError(f'{name}: policy, verification and 24A446 profile must agree')
        identities.append(identity)
    manifest = bytes.fromhex(report['manifest_sha256'])
    if len(manifest) != 32 or identities[0] == identities[1]:
        raise ValueError('Invalid root manifest or duplicate identity')
    def array(data):
        return '{' + ','.join(map(str, data)) + '}'
    return ('static const uint8_t nxRootManifest[32] = ' + array(manifest) + ';\n'
            'static const uint8_t nxRootUuid[2][16] = {' + ','.join(array(u.bytes) for u in identities) + '};\n'
            'static const char *const nxRootUuidString[2] = {' +
            ','.join(json.dumps(str(u).upper()) for u in identities) + '};\n')


def build_media(tree, source, work, cpp, recipe, policies):
    from kernel_target import check_object
    headers = runpy.run_path(str(tree / 'scripts/prepare-storage-headers.py'))
    build = runpy.run_path(str(tree / 'scripts/build-sheng-source-drivers.py'))
    crypto = runpy.run_path(str(tree / 'scripts/build-verified-root.py'))
    storage = tree / 'refer/IOStorageFamily'
    headers['prepare'](storage, '7edb88fbae296fb7c8ce2f64e115e116e566d51c', work / 'headers')
    for name, digest in [('RootWindowRead.h', 'e8d98556290cf540204227f863b043eb09996bb87d38e1d6894b83b351c8d112'),
                         ('RootPublication.h', '3c289b44f4d7c082b3f214eda2d4225f53860dd007f4a89402bdc910f268aeda')]:
        body = (source / name).read_text()
        if hashlib.sha256(body.encode()).hexdigest() != digest:
            raise ValueError(f'Review changed ShengUfs {name}')
        (work / name).write_text(body)
    (work / 'NxRootIdentity.h').write_text(root_inputs(policies, os.environ))
    code, count = crypto['policy_source'](policies)
    if count != 2:
        raise ValueError('Both 24A446 owner policies are required')
    policy = work / 'NxRootPolicies.cpp'
    policy.write_text(code)
    base = work / 'IOBlockStorageDevice.cpp'
    impl = (storage / base.name).read_text()
    macro = 'OSDefineMetaClassAndAbstractStructors(IOBlockStorageDevice,IOService)'
    if impl.count(macro) != 1:
        raise ValueError('IOBlockStorageDevice registration changed')
    base.write_text(impl.replace(macro, '''
extern "C" const OSMetaClass *native_source_storage_parent(void);
OSDefineMetaClassWithInit(IOBlockStorageDevice, IOService, )
IOBlockStorageDevice::MetaClass::MetaClass()
    : OSMetaClass("UniXNUBlockStorageDevice", native_source_storage_parent(), sizeof(IOBlockStorageDevice)) {}
OSDefineAbstractStructors(IOBlockStorageDevice, IOService)
OSDefineOperatorMethods(IOBlockStorageDevice)
'''))
    kit = tree / 'kits/VerifiedRoot'
    includes = ['-iquote', str(work), '-I', str(work / 'headers/include'), '-I', str(kit / 'include'),
                '-I', str(tree / 'drivers/VirtioMmioBlock'), '-I', str(tree / '.cache/xnu-work/osfmk')]
    c_record = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json'
    c = json.loads(c_record.read_text().strip().rstrip(','))
    flags = ['-DNX769J_VERIFIED_ROOT=1']
    late_sources = [base, cpp]
    firmware = []
    if os.environ.get('XNU_NATIVE_RAM_BLOCK') == '1':
        if os.environ.get('XNU_OWNER_DATA_MOUNT') != '1':
            raise ValueError('The D94AP RAM disk requires owner Data mounting')
        # The catalog adapter uses the same public IOBlockStorageDevice base.
        # Defer its class until the original family loads. No store provider is linked.
        late_sources.append(stage_ram(tree / 'drivers/RamBlock', work))
        flags.append('-DNX769J_RAM_DATA=1')
        firmware.append(tree / 'kits/nx769j/battery/adsp/FatVolume.c')
    objects = []
    for src in (*late_sources, *firmware, policy, kit / 'src/verified_root.c', kit / 'adapters/xnu_crypto.c'):
        record = c if src.suffix == '.c' else recipe
        obj = work / (src.stem + '.o')
        cmd = build['compile_command'](record, src, obj, includes, flags)
        if src == base:
            cmd.append('-Wno-error')
        subprocess.run(cmd, cwd=record['directory'], check=True)
        if src in late_sources:
            late = obj.with_suffix('.late.o')
            symbol = '__GLOBAL__sub_I_' + src.name
            subprocess.run(['llvm-objcopy', '--remove-section=__DATA,__mod_init_func',
                            '--globalize-symbol=' + symbol, obj, late], check=True)
            exports = build['nm'](late, '-gU')
            if src.name == 'NativeRamBlock.cpp':
                check_ram_symbols(exports, build['nm'](late, '-u'))
            if symbol not in exports:
                raise ValueError('Missing deferred initializer for ' + src.name)
            obj = late
        check_object(obj.read_bytes(), src.name)
        objects.append(obj)
    return objects



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, default=TREE)
    parser.add_argument('--output', type=Path, help='override the archive path for an isolated build')
    args = parser.parse_args()
    tree = args.tree.resolve()
    sys.path.insert(0, str(tree / 'scripts'))
    from kernel_target import ARCH, check_object
    probe = ARCH == 'arm64e'
    if probe and os.environ.get('UNIXNU_IPSW_BUILD') != '24A446':
        raise SystemExit('The arm64e UFS probe requires the 24A446 target')
    compile_command = runpy.run_path(str(tree / 'scripts/build-nx769j-probes.py'))['compile_command']
    record = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    recipe = json.loads(record.read_text().strip().rstrip(','))
    source = tree / 'drivers/ShengUfs'
    device = Path(os.environ.get('UNIXNU_DEVICE', tree))
    policies = device / '.cache/verified-root/policies/ios-27.0.1-24A446'
    media = probe and (os.environ.get('XNU_SOURCE_STORAGE') == '1' or os.environ.get('NX769J_VERIFIED_ROOT') == '1')
    archive = args.output or tree / 'build/sheng-ufs/libShengUfs.a'
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive.parent) as temp:
        work = Path(temp).resolve()
        if probe:
            stage_probe(source, work)
            cpp = tree / 'kits/nx769j/storage/Nx769jUfsProbe.cpp'
        else:
            cpp = stage_source(source, work)
        if media:
            objects = build_media(tree, source, work, cpp, recipe, policies)
        else:
            obj = work / 'NativeUfs.o'
            command = compile_command(recipe, obj, cpp)
            command.append('-mgeneral-regs-only')
            if probe:
                command += ['-iquote', str(work)]
            else:
                command += ['-iquote', str(source), '-I', str(tree / 'build/storage-abi/include'),
                            '-I', str(tree / 'kits/VerifiedRoot/include'), '-I', str(tree / 'drivers/VirtioMmioBlock'),
                            '-DNATIVE_VERIFIED_BLOCK=1', '-DNATIVE_VERIFIED_BLOCK_MULTI_POLICY=1']
            subprocess.run(command, cwd=recipe['directory'], check=True)
            check_object(obj.read_bytes(), 'NativeUfs')
            objects = [obj]
        staged = work / 'libShengUfs.a'
        subprocess.run(['xcrun', 'ar', 'rcs', staged, *objects], check=True)
        staged.replace(archive)
    print(f'ShengUfs: GPT partition unixnu, verified media={media}, archive {archive}')


if __name__ == '__main__':
    main()
