#!/usr/bin/env python3
"""Build ShengUfs for the NX769J 24A446 verified source runtime."""
import argparse
import hashlib
import json
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

TREE = Path(__file__).resolve().parents[1]


# ShengUfs 8f7ea0f, resolved by the format-2 catalog. NativeUfs.cpp and all
# Root*.h are staged from this exact snapshot; the other headers are checked
# and read from the locked source checkout. The only edits are the board GPT
# selector and geometry, plus the wired scratch allocation rewrite below.
SHENGUFS_INPUTS = {
    'NativeUfs.cpp': '67115dd4d1526138f042844ac1659758091bfde40fd36d92e6518030f34173f6',
    'GccUfs.h': '1ef7030533184ecb7efebb8ad3a6fa8e155a8b5b9eea19a6a2af758027d483c3',
    'CompletionWait.h': 'd676a7f442f377712326b752489658364dbc4dc9f2e6f2360fac79ce8b7829bb',
    'SmmuTakeover.h': '54868bf0745ee6093627e73ba8cec9ac3c574446955c359463507d0f122f90a8',
    'TransferPoll.h': '742df51cdce6d06df6bf93294176f01305c9d1359c8ffdfb99daff7b76a1ece3',
    'RootCommands.h': 'b472cde44b80c389a176cc80b4675f6d553bfaf39f7d4987bae19ba1c0144b2e',
    'RootDiagnostics.h': '0ad96da909e87d161b17694e32768a9d84500da96f975dcc6913535c413fde29',
    'RootLayout.h': 'a188e7886917d5b8e02f6e7dbab648f5b6ca798584557f1216f5abfcdde67ea9',
    'RootPublication.h': '3c289b44f4d7c082b3f214eda2d4225f53860dd007f4a89402bdc910f268aeda',
    'RootQueue.h': 'b211e1291532e520766567d6bf1b31853c0a0edadc4e8dedc88cf5844f189fcd',
    'RootTransportLayout.h': '5f52df07f7db0c47feccd9234ddc2cfad0057c3ce54cc4e2746a01fb05f44d5c',
    'RootWindowRead.h': 'e8d98556290cf540204227f863b043eb09996bb87d38e1d6894b83b351c8d112',
    'VerifiedTableCache.h': '32a81773eb0a2d20d290e7c9abb8042b41784f9aa8044f3b748d0e339c39c0d8',
}
STAGED = ('NativeUfs.cpp', 'RootCommands.h', 'RootDiagnostics.h', 'RootLayout.h', 'RootPublication.h',
          'RootQueue.h', 'RootTransportLayout.h', 'RootWindowRead.h')


def rewrite_layout(layout):
    # The lock and catalog revisions share this exact GPT selector. Keep the
    # component's CRC, overlap, duplicate-name and manifest checks intact.
    selector = 'static const char wanted[] = "userdata";'
    if layout.count(selector) != 1:
        raise ValueError('Unrecognized ShengUfs GPT selector in RootLayout.h')
    layout = layout.replace(selector, 'static const char wanted[] = "unixnu";')
    for message in ('duplicate userdata partition', 'no userdata partition', 'userdata first block read'):
        layout = layout.replace(message, message.replace('userdata', 'unixnu'))
    # Board GPT has a single 4 KiB entry array: 32 entries at LBA 2.
    geometry = 'entriesLba < 2 || entriesLba > 64 || !count || count > 128'
    if layout.count(geometry) != 1:
        raise ValueError('Unrecognized ShengUfs GPT geometry check in RootLayout.h')
    layout = layout.replace(geometry, 'entriesLba != 2 || count != 32')
    marker = '  gRootDiagnostic.first = layout->userdataFirst;'
    if layout.count(marker) != 1:
        raise ValueError('Unrecognized layout read boundary')
    return layout.replace(marker, """  // NX769J unixnu partition: board GPT first/last/backup LBA.
  if (layout->userdataFirst != 115613440ULL || layout->userdataLast != 124002047ULL ||
      backup != 124002303ULL || entriesLba != 2 || count != 32) {
    *why = "unexpected unixnu geometry";
    return false;
  }
""" + marker)


def rewrite_scratch_layout(layout):
    # The 128 KiB scratch buffer is a wired kernel allocation, not BSS. The
    # D94AP prelink keeps native __DATA in the original kernel window, and the
    # static array pushed it 64 KiB into a retained kext segment.
    old = 'static uint8_t gScratch[kDataMax];'
    if layout.count(old) != 1:
        raise ValueError('Unrecognized ShengUfs scratch buffer in RootLayout.h')
    layout = layout.replace(old, '''#ifdef NX_UFS_LAYOUT
static uint8_t gScratch[kDataMax];
static bool rootScratchAlloc (void) { return true; }
#else
static uint8_t *gScratch;
static bool rootScratchAlloc (void)
{
  if (!gScratch) gScratch = static_cast<uint8_t *> (IOMallocData (kDataMax));
  return gScratch != nullptr;
}
#endif''')
    find = 'static bool findRootLayout (RootLayout *layout, const char **why)\n{\n'
    if layout.count(find) != 1:
        raise ValueError('Unrecognized ShengUfs findRootLayout in RootLayout.h')
    return layout.replace(find, find + '  if (!rootScratchAlloc ()) {\n    *why = "scratch allocation";\n    return false;\n  }\n')


def rewrite_scratch_native(text):
    read = 'static bool readPolicyTable (const char *window, uint8_t *table, uint64_t tableBytes)\n{\n'
    if text.count(read) != 1:
        raise ValueError('Unrecognized ShengUfs readPolicyTable in NativeUfs.cpp')
    text = text.replace(read, read + '  if (!rootScratchAlloc ()) return false;\n')
    digest = '  uint8_t digest[32];\n  if (!hashPolicyTable (lba, hashBytes, gScratch, pageHashes, nullptr, digest)) return false;'
    if text.count(digest) != 1:
        raise ValueError('Unrecognized ShengUfs policy table read in NativeUfs.cpp')
    return text.replace(digest, '  if (!rootScratchAlloc ()) return false;\n' + digest)


def stage_source(source, work):
    inputs = {name: (source / name).read_text(encoding='utf-8') for name in SHENGUFS_INPUTS}
    for name, digest in SHENGUFS_INPUTS.items():
        if hashlib.sha256(inputs[name].encode()).hexdigest() != digest:
            raise ValueError('Review changed ShengUfs ' + name)
    if inputs['NativeUfs.cpp'].count('#include "RootLayout.h"') != 1:
        raise ValueError('ShengUfs no longer includes the expected GPT parser')
    inputs['RootLayout.h'] = rewrite_scratch_layout(rewrite_layout(inputs['RootLayout.h']))
    inputs['NativeUfs.cpp'] = rewrite_scratch_native(inputs['NativeUfs.cpp'])
    for name in STAGED:
        (work / name).write_text(inputs[name], encoding='utf-8')
    return work / 'NativeUfs.cpp'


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
    text = text.replace('#include <IOKit/storage/IOBlockStorageDevice.h>',
                        '#include <IOKit/storage/IOBlockStorageDevice.h>\n'
                        '#include <IOKit/storage/IOStorageProtocolCharacteristics.h>')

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
  if (!ramPackedLayout(memory, bytes, &logical) ||
      (logical > (2ULL << 30) && logical != (4ULL << 30))) return false;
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
    replace_between('  native_ram_block_sparse=', '  OSDictionary *characteristics', """
  native_ram_block_sparse = 1;
  native_ram_block_resident_bytes = sparse.resident;
  uint32_t ownerMode = 0;
  PE_parse_boot_argn("nx-data", &ownerMode, sizeof(ownerMode));
  if (ownerMode > 1 || (ownerMode && logical != nx_owner::Page * nx_owner::Blocks)) return false;
  OSDictionary *protocol = OSDictionary::withCapacity(2);
  OSString *location = OSString::withCString(kIOPropertyInternalKey);
  OSString *kind = OSString::withCString(ownerMode ? "UFS" : kIOPropertyPhysicalInterconnectTypeVirtual);
  bool identified = protocol && location && kind &&
      protocol->setObject(kIOPropertyPhysicalInterconnectLocationKey, location) &&
      protocol->setObject(kIOPropertyPhysicalInterconnectTypeKey, kind) &&
      setProperty(kIOPropertyProtocolCharacteristicsKey, protocol);
  OSSafeReleaseNULL(kind);
  OSSafeReleaseNULL(location);
  OSSafeReleaseNULL(protocol);
  if (!identified) return false;
""")
    replace_between('  if (direct) {', '    struct Operations {', '  uint64_t actual; bool noMemory = false;\n  {\n')
    replace_between('    if(!direct && write', '    if(write)__atomic_fetch_add')
    replace_between('    native_ram_block_resident_bytes=isBig', '  IOReturn status = actual',
                    '    native_ram_block_resident_bytes = sparse.resident;\n  }\n')
    replace_between('// A direct-mode request', 'void NativeRamBlock::stop')
    replace_between('  if (flushCall)', '  IOBlockStorageDevice::stop',
                    '  if (gate) { IOLockLock(gate); online = false; IOLockUnlock(gate); }\n')
    replace_between('  if (flushCall)', '  if(sparse.pages){', '  if (gate) IOLockFree(gate);\n')
    text = text.replace('      ram->attachStore();\n', '')
    text = text.replace('#include "SparseDisk.h"', '''#include "SparseDisk.h"
#include "Nx769jOwnerDisk.h"
extern "C" bool nx_owner_open(uint8_t *, const uint8_t *);
extern "C" bool nx_owner_io(uint64_t, uint32_t, void *, bool);
struct NxOwnerTransfer {
    bool read(uint64_t block, uint32_t n, void *dst) { return nx_owner_io(block, n, dst, false); }
    bool write(uint64_t block, uint32_t n, void *src) { return nx_owner_io(block, n, src, true); }
};''')
    text = text.replace('  RamSparseDisk sparse = {};', '''  RamSparseDisk sparse = {};
  uint8_t *ownerStage = nullptr;
  bool ownerFailed = false;''')
    text = text.replace('  online = true;', '''  if (ownerMode) {
    ownerStage = static_cast<uint8_t *>(IOMallocData(nx_owner::Chunk * nx_owner::Page));
    if (!ownerStage || !nx_owner_open(ownerStage, sparse.pages[0])) return false;
  }
  online = true;''')
    text = text.replace('    actual=ramSparseIO(sparse,write,block*512,bytes,ops,noMemory);', '''
    if (ownerStage) {
      NxOwnerTransfer disk;
      actual = (write && ownerFailed) ? 0 :
          nx_owner::transfer(disk, ops, write, block * 512, bytes, ownerStage);
      if (actual != bytes && !ownerFailed) {
        ownerFailed = true;
        printf("NX769J OwnerData I/O failed write=%u block=%llu count=%llu\\n",
               unsigned(write), (unsigned long long)block, (unsigned long long)count);
      }
      if (write && !native_ram_block_writes && actual == bytes)
        printf("NX769J OwnerData first durable write bytes=%llu\\n", (unsigned long long)actual);
    } else {
      actual=ramSparseIO(sparse,write,block*512,bytes,ops,noMemory);
    }''')
    text = text.replace('    if (!online) return kIOReturnNotReady;', '''    if (!gate) return kIOReturnNotReady;
    IOLockLock(gate);
    bool ready = online && !ownerFailed;
    IOLockUnlock(gate);
    if (!ready) return kIOReturnNotReady;''')
    text = text.replace('  if (gate) IOLockFree(gate);', '''  if (ownerStage) IOFreeData(ownerStage, nx_owner::Page * nx_owner::Chunk);
  if (gate) IOLockFree(gate);''')
    text = text.replace('const_cast<char *>("Owned RAM block storage")',
                        'const_cast<char *>(ownerStage ? "NX769J UFS Data" : "Owned RAM block storage")')
    text = text.replace('const_cast<char *>("volatile storage; no persistent trust claim")',
                        'const_cast<char *>(ownerStage ? "unixnu OwnerData" : "volatile storage")')
    for token in ('!nx_owner_open(', 'nx_owner::transfer(', 'if (ownerStage) IOFreeData(', 'online && !ownerFailed'):
        if text.count(token) != 1:
            raise ValueError('Missing direct Data hook ' + token)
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
            or not 0 < report['image_bytes'] <= (20 << 30) - (4 << 20)
            or report.get('manifest_bytes', report['image_bytes']) != report['image_bytes']
            or report['partition_bytes'] != 32 << 30):
        raise ValueError('Unexpected root profile or partition')
    if any(row['offset'] < 4096 or row['size'] <= 0 or row['offset'] + row['size'] > report['image_bytes']
           for row in report['windows'] + report['objects']):
        raise ValueError('Root window exceeds the read-only image')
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
    return ('#pragma once\n'
            'static const uint8_t nxRootManifest[32] = ' + array(manifest) + ';\n'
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
    adapter = tree / 'kits/nx769j/storage/Nx769jSourceStorage.cpp'
    includes = ['-iquote', str(work), '-iquote', str(source), '-I', str(work / 'headers/include'),
                '-I', str(kit / 'include'), '-I', str(tree / 'drivers/VirtioMmioBlock'),
                '-I', str(tree / '.cache/xnu-work/osfmk')]
    c_record = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json'
    c = json.loads(c_record.read_text().strip().rstrip(','))
    flags = ['-DNATIVE_VERIFIED_BLOCK=1', '-DNATIVE_VERIFIED_BLOCK_MULTI_POLICY=1',
             '-DNATIVE_UFS_SOURCE_API=1']
    late_sources = [base, cpp]
    firmware = []
    objects = []
    if os.environ.get('XNU_NATIVE_RAM_BLOCK') == '1':
        includes.extend(['-iquote', str(adapter.parent)])
        with cpp.open('a') as out:
            out.write('\n#include "Nx769jOwnerUfs.inc"\n')
        if os.environ.get('XNU_OWNER_DATA_MOUNT') != '1':
            raise ValueError('The D94AP RAM disk requires owner Data mounting')
        # The catalog adapter uses the same public IOBlockStorageDevice base.
        # Defer its class until the original family loads. No store provider is linked.
        late_sources.append(stage_ram(tree / 'drivers/RamBlock', work))
        flags.append('-DNX769J_RAM_DATA=1')
        firmware.append(tree / 'kits/nx769j/battery/adsp/FatVolume.c')
        firmware.append(adapter.parent / 'Nx769jMpssWorker.cpp')
        modem = runpy.run_path(str(Path(__file__).with_name('build-nx769j-baseband.py')))
        objects.extend(modem['compile_objects'](tree, work, check_object))
    for src in (*late_sources, adapter, *firmware, policy, kit / 'src/verified_root.c', kit / 'adapters/xnu_crypto.c'):
        record = c if src.suffix == '.c' else recipe
        obj = work / (src.stem + '.o')
        cmd = build['compile_command'](record, src, obj, includes, flags)
        if '-Wno-missing-designated-field-initializers' in record['arguments']:
            cmd.append('-Wno-missing-designated-field-initializers')
        if src == base:
            cmd.append('-Wno-error')
        subprocess.run(cmd, cwd=record['directory'], check=True)
        if src in late_sources:
            late = obj.with_suffix('.late.o')
            symbol = '__GLOBAL__sub_I_' + src.name
            subprocess.run([sys.executable, TREE / 'scripts/macho-object-edit.py',
                            '--empty-section=__DATA,__mod_init_func',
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
    arm64e = ARCH == 'arm64e'
    if arm64e and os.environ.get('UNIXNU_IPSW_BUILD') != '24A446':
        raise SystemExit('The arm64e ShengUfs source runtime requires the 24A446 target')
    compile_command = runpy.run_path(str(tree / 'scripts/build-nx769j-probes.py'))['compile_command']
    record = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    recipe = json.loads(record.read_text().strip().rstrip(','))
    source = tree / 'drivers/ShengUfs'
    device = Path(os.environ.get('UNIXNU_DEVICE', tree))
    policies = device / '.cache/verified-root/policies/ios-27.0.1-24A446'
    media = arm64e and os.environ.get('XNU_SOURCE_STORAGE') == '1'
    archive = args.output or tree / 'build/sheng-ufs/libShengUfs.a'
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive.parent) as temp:
        work = Path(temp).resolve()
        cpp = stage_source(source, work)
        if media:
            objects = build_media(tree, source, work, cpp, recipe, policies)
        else:
            obj = work / 'NativeUfs.o'
            command = compile_command(recipe, obj, cpp)
            command.append('-mgeneral-regs-only')
            command += ['-iquote', str(work), '-iquote', str(source),
                        '-I', str(tree / 'build/storage-abi/include'),
                        '-I', str(tree / 'kits/VerifiedRoot/include'),
                        '-I', str(tree / 'drivers/VirtioMmioBlock'),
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
