#!/usr/bin/env python3
"""Build ShengUfs for the NX769J 24A446 verified source runtime."""
import shutil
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


def hfs_aligned_enabled(env, arch, ios):
    """Allow a single staging copy only for the grown physical HFSX volume."""
    option = env.get('NX769J_HFS_ALIGNED', '0')
    if option == '0':
        return False
    if (option != '1' or arch != 'arm64e' or ios != '27.0' or env.get('UNIXNU_IPSW_BUILD') != '24A446'
            or env.get('XNU_RESIDENT_IO') != '1' or env.get('NX769J_HFS_16G') != '1'
            or any(env.get(k, '0') != '0' for k in
                   ('NX769J_HFS_SHADOW', 'NX769J_HFS_SHADOW_GROW', 'NX769J_HFS_SHADOW_PACK'))):
        raise ValueError('NX769J_HFS_ALIGNED requires the 24A446 Resident physical 16 GiB HFSX volume')
    return True


def root_verify_pair_enabled(env, arch, ios):
    """Only the 24A446 resident pipeline links the APFS verification pool."""
    option = env.get('NX769J_ROOT_VERIFY_PAIR', '0')
    if option == '0':
        return False
    required = ('XNU_RESIDENT_IO', 'NX769J_UFS_ROOT_PAIR', 'NX769J_RESIDENT_SHA2',
                'NX769J_CS_POOL', 'NX769J_CS_PIPELINE')
    if (option != '1' or arch != 'arm64e' or ios != '27.0' or env.get('UNIXNU_IPSW_BUILD') != '24A446'
            or any(env.get(flag) != '1' for flag in required)):
        raise ValueError('NX769J_ROOT_VERIFY_PAIR requires 24A446 Resident paired reads, SHA2 and the CS pool pipeline')
    return True


def root_table_pair_enabled(env, arch, ios):
    """Table loading precedes publication and needs only the paired UFS transport."""
    option = env.get('NX769J_ROOT_TABLE_PAIR', '0')
    if option == '0':
        return False
    if (option != '1' or arch != 'arm64e' or ios != '27.0' or env.get('UNIXNU_IPSW_BUILD') != '24A446'
            or env.get('XNU_RESIDENT_IO') != '1' or env.get('NX769J_UFS_ROOT_PAIR') != '1'):
        raise ValueError('NX769J_ROOT_TABLE_PAIR requires 24A446 Resident IO with NX769J_UFS_ROOT_PAIR=1')
    return True


def table_sha256_enabled(env, arch, ios):
    option = env.get('NX769J_TABLE_SHA256', '0')
    if option == '0':
        return False
    required = ('XNU_RESIDENT_IO', 'NX769J_RESIDENT_SHA2', 'NX769J_CS_PIPELINE')
    if (option != '1' or arch != 'arm64e' or ios != '27.0' or env.get('UNIXNU_IPSW_BUILD') != '24A446'
            or any(env.get(flag) != '1' for flag in required)):
        raise ValueError('NX769J_TABLE_SHA256 requires the 24A446 Resident SHA2 and CS pipeline build')
    return True


def resident_root_source(device, work, *, table_pair, table_sha256=False):
    """Stage optional table reads and the per-open digest provider on a private copy."""
    storage = device / 'package/storage'
    source = storage / 'Nx769jResidentRoot.cpp'
    if not table_pair and not table_sha256:
        return source
    staged = work / source.name
    staged.write_bytes(source.read_bytes())
    if table_pair:
        subprocess.run(['git', 'apply', '--no-index', '--whitespace=error', '--include=' + source.name, '-'],
                       input=(storage / 'Nx769jRootTablePair.patch').read_bytes(), cwd=work,
                       env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(work.resolve().parent)), check=True)
        if staged.read_bytes().count(b'NX769J ROOTTABLE volume=') != 1:
            raise ValueError('Resident root table patch did not apply')
    if table_sha256:
        text = staged.read_text()
        publish = 'extern "C" int nx769j_resident_publish(void)\n{\n'
        verify = 'vr_open(data,size,verified_root_key,1,&vr_xnu_crypto,&views[i])'
        if text.count(publish) != 1 or text.count(verify) != 1:
            raise ValueError('Unexpected 24A446 root table publication')
        text = text.replace(publish, '#include "Nx769jTableSha256.inc"\n\n' + publish +
                            '    const struct vr_crypto table_crypto = nx_table_crypto();\n')
        staged.write_text(text.replace(verify, verify.replace('&vr_xnu_crypto', '&table_crypto')))
    return staged


SHA2_SOURCE = {
    'sha256_compress_arm64.s': 'a7394460ecc7390f0142a6c68e782c761afbed81cc003023faf5db347b30023d',
    'arm64_isa_compatibility.h': 'c77623b4fa44a64198b6dd7cc230f705a0a522ebf68c386db4156cc549402f93',
    'ccarm_pac_bti_macros.h': 'c4445e3ad5db386834d7bae924faaeace5fd370e67a5b19117dfda31213d8f34',
}


def manifest_sha384_enabled(env, arch, ios):
    option = env.get('NX769J_MANIFEST_SHA384', '0')
    if option == '0':
        return False
    if (option != '1' or arch != 'arm64e' or ios != '27.0' or env.get('UNIXNU_IPSW_BUILD') != '24A446'
            or env.get('XNU_RESIDENT_IO') != '1'):
        raise ValueError('NX769J_MANIFEST_SHA384 requires 24A446 Resident IO')
    return True


def manifest_helper_enabled(env, arch, ios):
    option = env.get('NX769J_MANIFEST_HELPER', '0')
    if option == '0':
        return False
    if (option != '1' or not manifest_sha384_enabled(env, arch, ios) or env.get('NX769J_CS_POOL') != '1'):
        raise ValueError('NX769J_MANIFEST_HELPER requires the 24A446 Resident SHA-384 adapter and APFS pool')
    return True


def check_cs_scratch(apfs, storage, root_obj, module):
    """Bind the private reader to the same direct APFS scan and staged inputs."""
    receipt = json.loads((apfs / 'apfs.json').read_bytes())
    inputs = {name: hashlib.sha256((storage / name).read_bytes()).hexdigest()
              for name in (module['SCRATCH_PATCH'], module['SCRATCH_SOURCE'])}
    archive = apfs / 'libNX769JApfs.a'
    required = ('NX769J_CS_SCRATCH', 'NX769J_CS_DIRECT_READ', 'NX769J_CS_POOL', 'NX769J_APFS_BOOT_QUARTERS')
    if (any(receipt.get(flag) != 1 for flag in required) or receipt.get('cs_scratch_inputs') != inputs or
            receipt.get('archive_sha256') != hashlib.sha256(archive.read_bytes()).hexdigest()):
        raise ValueError('Unexpected APFS scratch inputs')
    imports = subprocess.check_output(['llvm-nm', '-ju', root_obj], text=True).splitlines()
    symbols = subprocess.check_output(['llvm-nm', '-jU', archive], text=True).splitlines()
    if (imports.count('_nx769j_cs_borrow') != 1 or
            any(symbols.count('_nx769j_cs_' + name) != 1 for name in ('workspace', 'enter', 'borrow', 'leave'))):
        raise ValueError('Unpaired APFS scratch archive')


def sha2_assembly_recipe(tree):
    """Use the selected XNU assembler flags and matching PAC/BTI macros."""
    source = tree / '.cache/xnu-work/osfmk/arm64/corecrypto'
    for file, sha in SHA2_SOURCE.items():
        if hashlib.sha256((source / file).read_bytes()).hexdigest() != sha:
            raise ValueError('Unexpected 24A446 SHA2 input: ' + file)
    root = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT'
    recipe = json.loads((root / 'sha256_compress_arm64.o.json').read_text().strip().rstrip(','))
    args = recipe['arguments'].copy()
    original = str(source / 'sha256_compress_arm64.s')
    if (recipe['file'] != original or args.count(original) != 1 or args.count('-o') != 1
            or '--target=arm64e-apple-ios27.0' not in args or '-xassembler-with-cpp' not in args
            or any('BUILDKERNEL' in v or 'AccelerateCrypto_SHA' in v for v in args)):
        raise ValueError('Unexpected SHA2 assembly recipe')
    return args, root, original


def resident_sha2(tree, work, check_object):
    """Build an isolated kernel instance of the selected XNU compression routine."""
    args, root, _ = sha2_assembly_recipe(tree)
    # The hibernation object omits SIMD saves. Keep it untouched and put
    # the kernel variant in the ordinary resident text under its own name.
    obj = work / 'Nx769jResidentSha2.o'
    args[args.index('-o') + 1] = str(obj)
    args += ['-DBUILDKERNEL=1', '-D_AccelerateCrypto_SHA256_compress=_nx769j_sha256_compress']
    subprocess.run(args, cwd=root, check=True)
    check_object(obj.read_bytes(), obj.name)
    dis = subprocess.check_output(['llvm-objdump', '-d', '--no-show-raw-insn', obj], text=True)
    if ('<_nx769j_sha256_compress>:' not in dis or 'sha256h.' not in dis
            or 'st1.4s' not in dis or '[sp], #16' not in dis):
        raise ValueError('Expected the kernel SHA2 implementation with SIMD save and restore')
    return obj


def manifest_sha384(tree, work, check_object):
    """Compile the pinned corecrypto SHA-512 compressor used by SHA-384."""
    args, root, original = sha2_assembly_recipe(tree)
    source = tree / 'refer/corecrypto-2023/acceleratecrypto/Source/sha512/arm64/sha512_compress_arm64hw.s'
    blob = source.read_bytes()
    if hashlib.sha256(blob).hexdigest() != (
            'b718578250bccf617f443fcbd1f4f870b7b5ba3742278ef0b782f2b6de775e80'):
        raise ValueError('Unexpected 24A446 SHA-512 input')
    # Isolate the extension to this object. Always use XNU's pinned BTI header.
    staged = work / source.name
    staged.write_bytes(blob)
    obj = work / 'Nx769jManifestSha384.o'
    args[args.index(original)] = str(staged)
    args[args.index('-o') + 1] = str(obj)
    args += ['-DBUILDKERNEL=1', '-D_AccelerateCrypto_SHA512_compress_hwassist=_nx769j_manifest_sha512_compress',
             '-iquote', str(Path(original).parent), '-march=armv8.2-a+sha3']
    subprocess.run(args, cwd=root, check=True)
    check_object(obj.read_bytes(), obj.name)
    dis = subprocess.check_output(['llvm-objdump', '--mattr=+sha3', '-d', '--no-show-raw-insn', obj], text=True)
    exports = subprocess.check_output(['llvm-nm', '-g', obj], text=True)
    if (' T _nx769j_manifest_sha512_compress' not in exports or ' U _ccsha512_K' not in exports
            or 'sha512h.2d' not in dis or dis.count('st1.4s') != 7 or dis.count('ld1.4s') != 7):
        raise ValueError('Expected the kernel SHA-512 implementation with SIMD save and restore')
    return obj


# ShengUfs 31f953f, resolved by the format-2 catalog. NativeUfs.cpp and all
# Root*.h are staged from this exact snapshot; the other headers are checked
# and read from the locked source checkout. Board edits cover GPT selection and
# geometry, wired scratch allocation, and the NX789J-derived completion policy.
SHENGUFS_INPUTS = {
    'NativeUfs.cpp': '921bf605f0cc97eaca2b68c7340203a24f2019c0a1e5287a0b38426bb628d0b4',
    'GccUfs.h': '1ef7030533184ecb7efebb8ad3a6fa8e155a8b5b9eea19a6a2af758027d483c3',
    'CompletionWait.h': '1e6e506a73d8684f4e484d554f3dabf78b8b0ad5d62b7c91b944fba17404b499',
    'SmmuTakeover.h': '0e96bf65ea565ecb592cff3ef076ad9e83d266a607f6598d565e7dd7f241594a',
    'WriteBooster.h': '6e65b714e95fb53055fceb747be4f1a75d5a35c238c6925021a99ec09f0f6a71',
    'TransferPoll.h': '742df51cdce6d06df6bf93294176f01305c9d1359c8ffdfb99daff7b76a1ece3',
    'RootCommands.h': '077ce1d9850b57e431738c8e9e0e857216f3b02b1d316c43d554210b75ca92f0',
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


def rewrite_completion_wait(text):
    # ShengUfs now applies the six-slot cutoff. Count yields against the
    # same effective budget selected for the current wait.
    spin = ('  const uint64_t effSpin = ufsAdaptiveSpinTicks (gSpinTicks, __atomic_load_n (&gSlotsBusy, __ATOMIC_RELAXED));\n'
            '  const UfsWaitStep step = ufsWaitStep (gWaitMode, hostInterruptMode (), '
            'canBlock, preemptPending, now - started, effSpin);')
    if text.count(spin) != 1:
        raise ValueError('Unrecognized ShengUfs completion spin policy')
    yielded = 'now - started < gSpinTicks'
    if text.count(yielded) != 1:
        raise ValueError('Unrecognized ShengUfs completion yield telemetry')
    text = text.replace(yielded, 'now - started < effSpin')
    bounces = ('  static constexpr unsigned kBounces = 16;\n'
               '  uint8_t *bounces[kBounces] = {};')
    if text.count(bounces) != 1:
        raise ValueError('Unrecognized ShengUfs bounce pool')
    # Keep the 16-command policy without growing NativeUfsBlock in the full
    # native __DATA window. The pointer table is freed with the buffers.
    text = text.replace(bounces,
        '  static constexpr unsigned kBounces = 16;\n'
        '  uint8_t **bounces = nullptr;')
    allocate = ('  windowLock = IOLockAlloc ();\n'
                '  if (!windowLock) return false;\n'
                '  for (unsigned k = 0; k < kBounces; ++k) {')
    if text.count(allocate) != 1:
        raise ValueError('Unrecognized ShengUfs bounce allocation')
    text = text.replace(allocate,
        '  windowLock = IOLockAlloc ();\n'
        '  if (!windowLock) return false;\n'
        '  bounces = static_cast<uint8_t **> (IOMalloc (kBounces * sizeof (*bounces)));\n'
        '  if (!bounces) return false;\n'
        '  bzero (bounces, kBounces * sizeof (*bounces));\n'
        '  for (unsigned k = 0; k < kBounces; ++k) {')
    first_failure = ('    if (!bounces[k]) {\n'
                     '      if (!k) return false;\n'
                     '      break;\n'
                     '    }')
    if text.count(first_failure) != 1:
        raise ValueError('Unrecognized ShengUfs bounce failure path')
    text = text.replace(first_failure,
        '    if (!bounces[k]) {\n'
        '      if (!k) {\n'
        '        IOFree (bounces, kBounces * sizeof (*bounces));\n'
        '        bounces = nullptr;\n'
        '        return false;\n'
        '      }\n'
        '      break;\n'
        '    }')
    release = ('  for (unsigned k = 0; k < kBounces; ++k) {\n'
               '    if (bounces[k]) IOFree (bounces[k], kDataMax);\n'
               '    bounces[k] = nullptr;\n'
               '  }')
    if text.count(release) != 1:
        raise ValueError('Unrecognized ShengUfs bounce release')
    return text.replace(release,
        '  for (unsigned k = 0; bounces && k < kBounces; ++k) {\n'
        '    if (bounces[k]) IOFree (bounces[k], kDataMax);\n'
        '    bounces[k] = nullptr;\n'
        '  }\n'
        '  if (bounces) {\n'
        '    IOFree (bounces, kBounces * sizeof (*bounces));\n'
        '    bounces = nullptr;\n'
        '  }')


def rewrite_spin_budget(commands):
    # NX789J defaults to a 40 us direct poll. A small command normally
    # completes inside that window, while a slower command sleeps promptly.
    budget = 'static uint32_t gSpinUs = 200;'
    acquire = '__atomic_add_fetch (&gSlotsBusy, 1, __ATOMIC_RELAXED)'
    release = '__atomic_sub_fetch (&gSlotsBusy, 1, __ATOMIC_RELAXED)'
    if commands.count(budget) != 1:
        raise ValueError('Unrecognized ShengUfs spin budget')
    # Both hostSlotTake and hostSlotTryTake use the catalog's atomic counters.
    if commands.count(acquire) != 2 or commands.count(release) != 1:
        raise ValueError('Unrecognized ShengUfs slot counters')
    return commands.replace(budget, 'static uint32_t gSpinUs = 40;')


def reserve_display_bank(text):
    # NX769J owns the paired display bank in Nx769jDpuSmmu.cpp. The
    # catalog's optional scanout setup runs first during media discovery
    # and would install a second set of translations for the same SIDs.
    parse = '  PE_parse_boot_argn ("dpu-scanout", &scanout, sizeof (scanout));'
    initial = '  uint32_t dpu = 0, scanout = 0;'
    if (text.count(parse) != 1 or text.count(initial) != 1 or
            text.count('dpuEnable (') != 2 or text.count('if (scanout && found !=') != 1):
        raise ValueError('Review ShengUfs display ownership')
    # Leave the dpu=2 read-only survey available. A const zero also rules
    # out future assignments to the scanout control in this staged unit.
    text = text.replace(initial, '  uint32_t dpu = 0;\n  constexpr uint32_t scanout = 0;')
    return text.replace(parse, '  // Display translation belongs to the NX769J display driver.')


def stage_source(source, work):
    inputs = {name: (source / name).read_text(encoding='utf-8') for name in SHENGUFS_INPUTS}
    for name, digest in SHENGUFS_INPUTS.items():
        if hashlib.sha256(inputs[name].encode()).hexdigest() != digest:
            raise ValueError('Review changed ShengUfs ' + name)
    if inputs['NativeUfs.cpp'].count('#include "RootLayout.h"') != 1:
        raise ValueError('ShengUfs no longer includes the expected GPT parser')
    inputs['RootLayout.h'] = rewrite_scratch_layout(rewrite_layout(inputs['RootLayout.h']))
    inputs['RootCommands.h'] = rewrite_spin_budget(inputs['RootCommands.h'])
    inputs['NativeUfs.cpp'] = rewrite_completion_wait(rewrite_scratch_native(inputs['NativeUfs.cpp']))
    inputs['NativeUfs.cpp'] = reserve_display_bank(inputs['NativeUfs.cpp'])
    for name in STAGED:
        (work / name).write_text(inputs[name], encoding='utf-8')
    return work / 'NativeUfs.cpp'


# RamBlock 847e720 has optional weak store imports. arm64e.kernel resolves
# them even when the runtime persistence flags are off. Stage just the sparse
# path, leaving the catalog checkout and the 20F66 adapter unchanged.
RAM_INPUTS = {
    'SeedDisk.h': 'd8a654529b5d56703bcf491c3834b407590995eebcb7a26004448990c200e4a0',
    'NativeRamBlock.cpp': 'ff0d0beb7d01d66326e68b4f32603de5982b4f1f74d2ae3d00e6d92976424280',
    'SparseDisk.h': '5ab6516488b7daaef88e788fffef17195e7d2f74746da2206c6d9ed3a63c8c74',
}


def stage_ram(source, work, shadow=False):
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

    replace_between('#include "PersistOverlay.h"', 'extern "C" {', '#include "SeedDisk.h"\n#include "Nx769jSparseData.h"\n')
    replace_between("// The kernel's release of loader memory", 'int native_ram_block_volume_device(')
    replace_between('volatile uint32_t native_ram_block_seed_released', 'uint8_t native_ram_block_seed_sha256')
    replace_between('// Optional persistence', 'volatile uint64_t native_data_io_reads')
    replace_between('volatile uint32_t native_data_write_back', '\n}')
    replace_between('  // A disk above 2 GiB', '  uint8_t seedHash')
    replace_between('  persist::Overlay overlay;', '  bool available()', 'public:\n')
    # The 4 MiB limits belong to RamBlock's direct-mode stage pool. The
    # sparse adapter removed that pool and retains the original 128 KiB limit.
    replace_between('  // Transfer limits for IOBlockStorageDriver,', '  online = true;')
    text = text.replace('#include <IOKit/IOKitKeys.h>\n', '')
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
      !nx_sparse_data::accepts(logical)) return false;
  struct ImportOps { uint8_t *allocate() { return static_cast<uint8_t *>(IOMallocZero(4096)); } } ops;
  sparse.bytes = logical;
  sparse.pages = static_cast<uint8_t **>(IOMallocZero((logical / 4096) * sizeof(uint8_t *)));
  if (!sparse.pages) return false;
  // Use the upstream SHNGSEED2 identity for large images. Transfer ownership
  // of imported pages to the volatile map, never to a direct UFS overlay.
  SeedDisk seed = {};
  seed.bytes = logical;
  if (!seedCountNonzero(memory, bytes, &seed.capacity) || !seed.capacity) return false;
  const size_t indexes = seed.capacity * sizeof(uint64_t);
  const size_t pointers = seed.capacity * sizeof(uint8_t *);
  seed.index = static_cast<uint64_t *>(IOMallocZero(indexes));
  seed.page = static_cast<uint8_t **>(IOMallocZero(pointers));
  const bool imported = seedImportSparse(seed, memory, bytes, ops) && seed.count == seed.capacity;
  for (uint64_t i = 0; i < seed.count; ++i) sparse.pages[seed.index[i]] = seed.page[i];
  sparse.resident = seed.resident;
  if (imported) {
    SHA256_CTX context;
    seedIdentity(seed, context, [](SHA256_CTX &c){ SHA256_Init(&c); },
                 [](SHA256_CTX &c, const void *p, size_t n){ SHA256_Update(&c, p, n); },
                 [](SHA256_CTX &c, uint8_t *out){ SHA256_Final(out, &c); }, seedHash);
  }
  if (seed.index) IOFree(seed.index, indexes);
  if (seed.page) IOFree(seed.page, pointers);
  if (!imported) return false;
  memory = nullptr;
  capacity = logical / 512;
""")
    replace_between('  native_ram_block_sparse=', '  OSDictionary *characteristics', """
  native_ram_block_sparse = 1;
  native_ram_block_resident_bytes = sparse.resident;
  uint32_t ownerMode = 0;
  PE_parse_boot_argn("nx-data", &ownerMode, sizeof(ownerMode));
  if (ownerMode != 0) return false;
  OSDictionary *protocol = OSDictionary::withCapacity(2);
  OSString *location = OSString::withCString(kIOPropertyInternalKey);
  OSString *kind = OSString::withCString(kIOPropertyPhysicalInterconnectTypeVirtual);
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
    # The gate serializes allocation. A larger advertised filesystem must
    # never increase the maximum writable RAM footprint beyond 4 GiB.
    replace_between('      uint8_t *allocate()', '      uint64_t read(', """
      const RamSparseDisk *disk;
      uint8_t *allocate() {
        if (disk->resident >= nx_sparse_data::residentLimit) return nullptr;
        return static_cast<uint8_t *>(IOMallocZero(4096));
      }
""")
    text = text.replace('} ops={buffer};', '} ops={buffer, &sparse};')
    if text.count('} ops={buffer, &sparse};') != 1:
        raise ValueError('Missing sparse residency limit')
    replace_between('    if(!direct && write', '    if(write)__atomic_fetch_add')
    replace_between('    native_ram_block_resident_bytes=isBig', '  IOReturn status = actual',
                    '    native_ram_block_resident_bytes = sparse.resident;\n  }\n')
    replace_between('// A direct-mode request', 'void NativeRamBlock::stop')
    replace_between('  if (flushCall)', '  IOBlockStorageDevice::stop',
                    '  if (gate) { IOLockLock(gate); online = false; IOLockUnlock(gate); }\n')
    replace_between('  if (flushCall)', '  if(sparse.pages){', '  if (gate) IOLockFree(gate);\n')
    text = text.replace('      ram->attachStore();\n', '')
    # The installed 16 GiB HFSX range covers the former APFS window.
    # Publish only the memory-backed transport, even with stale boot arguments.
    if text.count('actual=ramSparseIO(sparse,write,block*512,bytes,ops,noMemory);') != 1:
        raise ValueError('Missing volatile sparse transfer')
    if any(name in text for name in ('nx_owner_', 'ownerStage', 'native_ufs_store_')):
        raise ValueError('Physical storage detected in volatile Data adapter')
    if shadow:
        text = text.replace('#include "SeedDisk.h"','')
        # This build publishes only the validated, whole shadow provider.
        # The packed input remains part of the loader ABI, never its Data.
        text = text.replace('#include "Nx769jSparseData.h"',
                            '#include "Nx769jSparseData.h"\n#include "Nx769jHfsRam.inc"')
        replace_between('  struct ImportOps', '  memory = nullptr;', """
  if (logical != NX_HFS_BYTES || !nxStartShadow(seedHash)) return false;
""")
        text = text.replace('online && sparse.pages && capacity', 'online && nxBounce && capacity')
        replace_between('    actual=ramSparseIO(', '    if(write)__atomic_fetch_add', """
    actual = nx_hfs_ram::transfer(nxShadow, native_ufs_part_read, ops, nxBounce,
                                 write, block*512, bytes);
    nxPublishBudget();
    }
""")
        text = text.replace('= sparse.resident;', '= nxShadow.allocated_bytes;')
        replace_between('  OSDictionary *properties =', '  OSIterator *iterator =',
                        '  bool ready = matching != nullptr;\n  if (!ready) return 0;\n')
        replace_between('    if (++matches', '    OSString *name =', """
    if (media->getProperty("Whole") != kOSBooleanTrue) continue;
    OSNumber *sizeBytes = OSDynamicCast(OSNumber, media->getProperty("Size"));
    if (!sizeBytes || sizeBytes->unsigned64BitValue() != NX_HFS_BYTES) continue;
""")
        text = text.replace('!identity || strcmp(identity->getCStringNoCopy(), uuid) || ', '')
        text = text.replace('      selected = true;', '      ++matches; selected = true;')
        text = text.replace('  *device = candidate;', """
  dev_t expected = NODEV;
  if (!__atomic_compare_exchange_n(&nxShadowDevice,&expected,candidate,false,
        __ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE) && expected != candidate) return 0;
  *device = candidate;""")
        if 'ramSparseIO(' in text or text.count('++matches') != 1:
            raise ValueError('Unexpected whole HFSX disk selector')
    (work / 'SparseDisk.h').write_text(inputs['SparseDisk.h'])
    (work / 'SeedDisk.h').write_text(inputs['SeedDisk.h'])
    cpp = work / 'NativeRamBlock.cpp'
    cpp.write_text(text)
    return cpp


def check_ram_symbols(exports, imports):
    required = {'_native_ram_block_volume_seed', '_native_ram_block_volume_device',
                '_native_ram_block_bytes', '_native_ram_block_sparse', '_native_ram_block_gpu_addon'}
    forbidden = {sym for sym in exports | imports if sym.startswith(('_nx_owner_', '_native_ufs_store_',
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
    layout = ''
    if env.get('XNU_RESIDENT_IO')=='1':
        spans=sorted((r['offset'],r['offset']+r['size']) for r in report['windows']+report['objects'])
        if (len(spans)!=4 or any((a|b)%4096 for a,b in spans) or
            any(a[1]>b[0] for a,b in zip(spans,spans[1:]))):
            raise ValueError('Unaligned or overlapping signed windows')
        for field,rows,key in [('nxRootStart','windows','offset'),('nxRootBytes','windows','size'),
                               ('nxTableStart','objects','offset')]:
            layout+='static constexpr uint64_t '+field+'[2] = {'+','.join(str(r[key])+'ULL' for r in report[rows])+'};\n'
    manifest = bytes.fromhex(report['manifest_sha256'])
    if len(manifest) != 32 or identities[0] == identities[1]:
        raise ValueError('Invalid root manifest or duplicate identity')
    def array(data):
        return '{' + ','.join(map(str, data)) + '}'
    return ('#pragma once\n' + layout +
            'static const uint8_t nxRootManifest[32] = ' + array(manifest) + ';\n'
            'static const uint8_t nxRootUuid[2][16] = {' + ','.join(array(u.bytes) for u in identities) + '};\n'
            'static const char *const nxRootUuidString[2] = {' +
            ','.join(json.dumps(str(u).upper()) for u in identities) + '};\n')


def build_media(tree, source, work, cpp, recipe, policies):
    shutil.copyfile(tree / "kits/Sm8550Platform/Sm8650Ufs.h", work / "Sm8650Ufs.h")
    native = cpp.read_text()
    if native.count('"qcom,sm8550-ufshc"') != 2 or native.count('smmuBypassStream (0x60,') != 2:
        raise ValueError('Review ShengUfs matching and stream selection')
    cpp.write_text('#include "Sm8650Ufs.h"\n' +
        native.replace('"qcom,sm8550-ufshc"', 'SM8650_UFS_COMPATIBLE')
              .replace('smmuBypassStream (0x60,', 'smmuBypassStream (SM8650_UFS_SID,'))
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
        if os.environ.get('XNU_OWNER_DATA_MOUNT') != '1':
            raise ValueError('The D94AP RAM disk requires owner Data mounting')
        # The catalog adapter uses the same public IOBlockStorageDevice base.
        # Defer its class until the original family loads. No store provider is linked.
        (work / 'Nx769jSparseData.h').write_bytes((adapter.parent / 'Nx769jSparseData.h').read_bytes())
        shadow = '-DNX769J_FUXI_SHADOW=1' in os.environ.get('XNU_EXTRA_CFLAGS', '').split()
        if shadow:
            command_header = work / 'RootCommands.h'
            body = command_header.read_text()
            hook = '  *ocs = 15;\n  if (prds > kMaxPrds'
            if body.count(hook) != 1:
                raise ValueError('Review the final UFS submission point')
            body = body.replace(hook, '  *ocs = 15;\n  if (!nxShadowCommand(slot.ucd, direction, dataBytes)) return kIOReturnNotPermitted;\n  if (prds > kMaxPrds')
            command_header.write_text('#include "Nx769jShadowCommand.h"\n' + body)
            flags.extend(['-DNX769J_HFS_SHADOW=1','-DNX769J_HFS_16G=1'])
            device = Path(os.environ['UNIXNU_DEVICE'])
            hfs = runpy.run_path(str(device / 'scripts/build-nx769j-resident-hfs.py'))
            hfs['build'](tree, device, tree / 'build/resident-hfs', fuxi_shadow=True)
        late_sources.append(stage_ram(tree / 'drivers/RamBlock', work, shadow))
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



def resident_commands(commands):
    """Apply the same per-command policy in Resident and the DMA harness."""
    body=commands.split('// SYNCHRONIZE CACHE(10)')[0]
    if body.count('static IOReturn hostWrite4k (')!=1 or 'hostQueryReadDesc (' in body:
        raise ValueError('Unexpected resident UFS command boundary')
    guard='  *ocs = 15;'
    at=body.index(guard,body.index('static IOReturn hostIssue ('))
    return body[:at]+"""  if (!quarantine || gUfsProbing || gUfsCoherent || prds ||
      !nxPolicy.allows(slot.ucd,direction,dataBytes,slot.entry))
    return kIOReturnNotPermitted;
""" +body[at:]


def resident_source(text):
    # Keep the catalog's low-level root transport and the board GPT parser.
    # Keep the scoped WRITE(10) implementation. No descriptor pass-through,
    # log window, generic store user client or RPMB transport is exported.
    def cut(a,b):
        nonlocal text
        start=text.index(a)
        text=text[:start]+text[text.index(b,start):]
    cut('class NativeUfs :','static uint32_t read32 (')
    cut('static bool contains (','static uintptr_t mapPhys (')
    cut('void NativeUfs::inspect (','namespace {\nstruct UfsResult')
    cut('extern "C" volatile uint32_t native_ufs_extra_stream;', 'static void smmuBypassStream (')
    cut('void NativeUfs::adoptAndRead (','namespace {\n#include "RootTransportLayout.h"')
    cut("  // The board's WiFi endpoint", '  uint32_t idr1 = read32 (gHost.smmu, 0x24);')
    # Keep the original noncoherent DMA path. The catalog's new bring-up
    # can restart the queue, move a warm stream or change device flags.
    # Resident owns one bypass stream and keeps the original stop boundary.
    cut('// Stage-1 36-bit 1 GiB WB-IS', 'static void hostEnableInterrupt (void)')
    cut('// T2: UFSHCI Auto-Hibern8', '// The request list on a write-combined page')
    cut('// With the queue stopped: give up a cached request list page', '// Bring the live controller up for reading:')
    cut('      if (!probeUfsCoherence (', '      hostEnableInterrupt ();')
    cut('      hostConfigureAutoHibern8 ();', '      return true;')
    text=text.replace('  gUfsSmmuBank = report[0] >> 16;', '  const uint32_t gUfsSmmuBank = report[0] >> 16;')
    text=text.replace('gListDma = list; gListCached = useWc ? nullptr : cached; gUtrlPhys = listPhys;',
                      'gListDma = list; gUtrlPhys = listPhys;')
    text=text.replace('hostSlotsUpgrade (regionSlots, entries, wide, !ufsCoherenceWanted ());',
                      'hostSlotsUpgrade (regionSlots, entries, wide, true);')
    text=text.replace('gHost.phys, gHost.dmaBytes, 1);', 'gHost.phys, gHost.dmaBytes, 0);')
    text=text[:text.index('#include "RootWindowRead.h"')]+'}\n#include "Nx769jResidentDirect.inc"\n'
    text=text.replace('  gHost.smmu = gHost.smmuMap->getVirtualAddress ();',
        '  if (!gHost.smmuMap) { *why="UFS SMMU map";return false; }\n  gHost.smmu = gHost.smmuMap->getVirtualAddress ();')
    if (text.count('smmuBypassStream (0x60, gHost.smmuMap, report, gHost.phys, gHost.dmaBytes, 0);') != 1 or
            text.count('hostSlotsUpgrade (regionSlots, entries, wide, true);') != 1 or
            any(k in text for k in ('hostRestartQueue (', 'probeUfsCoherence (', 'hostConfigureWriteBooster (',
                                    'hostConfigureAutoHibern8 (', 'hostListUncached ('))):
        raise ValueError('Unexpected Resident UFS stream or queue policy')
    return '#include "Nx769jResidentUfs.h"\nstatic nx_ufs::Policy nxPolicy;\n'+text


def resident_transport(source,work,device,tree,build,recipe,*,aligned):
    cpp=stage_source(source,work)
    cpp.write_text(resident_source(cpp.read_text()))
    commands=work/'RootCommands.h'
    commands.write_text(resident_commands(commands.read_text()))
    obj=work/'ResidentTransport.o'
    includes=['-iquote',str(work),'-iquote',str(source),'-iquote',str(device/'package/storage'),
        '-I',str(tree/'build/storage-abi/include'),'-I',str(tree/'kits/VerifiedRoot/include'),
        '-I',str(tree/'drivers/VirtioMmioBlock'),'-I',str(tree/'.cache/xnu-work/osfmk')]
    cmd=build['compile_command'](recipe,cpp,obj,includes,['-DNATIVE_UFS_SOURCE_API=1',
        '-DNATIVE_VERIFIED_BLOCK=1','-DNATIVE_VERIFIED_BLOCK_MULTI_POLICY=1'])
    shadow = os.environ.get('NX769J_HFS_SHADOW', '0')
    if shadow not in ('0','1'):
        raise ValueError('Invalid NX769J_HFS_SHADOW selection')
    if shadow == '1':
        cmd.append('-DNX769J_HFS_SHADOW=1')
    if os.environ.get('NX769J_HFS_16G') == '1':
        cmd.append('-DNX769J_HFS_16G=1')
    if aligned:
        cmd.append('-DNX769J_HFS_ALIGNED=1')
    if os.environ.get('NX769J_HFS_SHADOW_GROW') == '1':
        cmd.append('-DNX769J_HFS_SHADOW_GROW=1')
    if os.environ.get('NX769J_HFS_SHADOW_PACK') == '1':
        cmd.append('-DNX769J_HFS_SHADOW_PACK=1')
    if os.environ.get('NX769J_UFS_ROOT_PAIR') == '1':
        cmd.append('-DNX769J_UFS_ROOT_PAIR=1')
    cmd+=['-mgeneral-regs-only','-Wno-unused-function','-Wno-unused-variable',
          '-Wno-missing-designated-field-initializers']
    subprocess.run(cmd,cwd=recipe['directory'],check=True)
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, default=TREE)
    parser.add_argument('--output', type=Path, help='override the archive path for an isolated build')
    args = parser.parse_args()
    tree = args.tree.resolve()
    sys.path.insert(0, str(tree / 'scripts'))
    from kernel_target import ARCH, IOS_VERSION, check_object
    arm64e = ARCH == 'arm64e'
    aligned = hfs_aligned_enabled(os.environ, ARCH, IOS_VERSION)
    verify_pair = root_verify_pair_enabled(os.environ, ARCH, IOS_VERSION)
    table_pair = root_table_pair_enabled(os.environ, ARCH, IOS_VERSION)
    table_sha256 = table_sha256_enabled(os.environ, ARCH, IOS_VERSION)
    manifest = manifest_sha384_enabled(os.environ, ARCH, IOS_VERSION)
    manifest_helper = manifest_helper_enabled(os.environ, ARCH, IOS_VERSION)
    scratch = os.environ.get('NX769J_CS_SCRATCH', '0')
    if scratch not in ('0', '1') or (scratch == '1' and not verify_pair):
        raise ValueError('NX769J_CS_SCRATCH requires paired 24A446 root verification')
    if arm64e and os.environ.get('UNIXNU_IPSW_BUILD') != '24A446':
        raise SystemExit('The arm64e ShengUfs source runtime requires the 24A446 target')
    build = runpy.run_path(str(tree / 'scripts/build-sheng-source-drivers.py'))
    compile_command = runpy.run_path(str(tree / 'scripts/build-nx769j-probes.py'))['compile_command']
    record = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    recipe = json.loads(record.read_text().strip().rstrip(','))
    source = tree / 'drivers/ShengUfs'
    device = Path(os.environ.get('UNIXNU_DEVICE', tree))
    policies = device / '.cache/verified-root/policies/ios-27.0.1-24A446'
    media = arm64e and os.environ.get('XNU_SOURCE_STORAGE') == '1'
    pair = os.environ.get('NX769J_UFS_ROOT_PAIR', '0')
    if pair not in ('0', '1') or (pair == '1' and (not arm64e or
            os.environ.get('XNU_RESIDENT_IO') != '1' or os.environ.get('UNIXNU_IPSW_BUILD') != '24A446')):
        raise ValueError('Root read pairs require the 24A446 resident transport')
    sha2 = os.environ.get('NX769J_RESIDENT_SHA2', '0')
    if sha2 not in ('0', '1') or (sha2 == '1' and (not arm64e or
            os.environ.get('XNU_RESIDENT_IO') != '1' or os.environ.get('NX769J_CS_PIPELINE') != '1')):
        raise ValueError('Resident SHA2 requires the 24A446 resident pipeline')
    if any(os.environ.get(k, '0') != '0' for k in
           ('NX769J_HFS_16G', 'NX769J_HFS_SHADOW_GROW', 'NX769J_HFS_SHADOW_PACK')):
        if not arm64e or os.environ.get('XNU_RESIDENT_IO') != '1':
            raise ValueError('16 GiB HFSX requires the Resident UFS transport')
        runpy.run_path(str(device/'scripts/build-nx769j-resident-hfs.py'))['bv4_enabled'](os.environ)
    archive = args.output or tree / 'build/sheng-ufs/libShengUfs.a'
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive.parent) as temp:
        work = Path(temp).resolve()
        if arm64e and os.environ.get('XNU_RESIDENT_IO')=='1':
            apfs = runpy.run_path(str(device/'scripts/build-nx769j-resident-apfs.py'))
            apfs_dir = archive.parent/'resident-apfs' if args.output else tree/'build/resident-apfs'
            apfs['build'](tree, device, apfs_dir)
            (work/'NxRootIdentity.h').write_text(root_inputs(policies,os.environ))
            root = resident_root_source(device, work, table_pair=table_pair, table_sha256=table_sha256)
            obj = work/'Nx769jResidentRoot.o'
            includes = ['-iquote',str(work),'-I',str(tree/'kits/VerifiedRoot/include'),
                        '-I',str(device/'firmware/xnup'),'-I',str(device/'package/drivers'),
                        '-I',str(tree/'drivers/VirtioMmioBlock'),'-I',str(tree/'.cache/xnu-work/osfmk')]
            if table_pair or table_sha256:
                includes += ['-iquote', str(device / 'package/storage')]
            cmd = build['compile_command'](recipe,root,obj,includes,['-DNATIVE_UFS_SOURCE_API=1'])
            profile = os.environ.get('NX769J_METAL_PROFILE', 'r245')
            if profile not in ('r245', 'r272', 'mainline'):
                raise ValueError('Unknown resident NativeMetal profile')
            if profile == 'mainline':
                if os.environ.get('UNIXNU_IPSW_BUILD') != '24A446' or os.environ.get('XNU_RESIDENT_IO') != '1':
                    raise ValueError('Mainline NativeMetal requires 24A446 Resident IO')
                cmd.append('-DNX769J_METAL_MAINLINE=1')
                if os.environ.get('NX769J_TB_STACK') == '1':
                    cmd.append('-DNX769J_TB_STACK=1')
            elif profile == 'r272':
                cmd.append('-DNX769J_METAL_R272=1')
            cs_stats = os.environ.get('NX769J_RESIDENT_CS_STATS', '0')
            if cs_stats not in ('0', '1'):
                raise ValueError('Invalid NX769J_RESIDENT_CS_STATS selection')
            if cs_stats == '1':
                cmd.append('-DNX769J_RESIDENT_CS_STATS=1')
            if pair == '1':
                cmd.append('-DNX769J_UFS_ROOT_PAIR=1')
            if verify_pair:
                cmd.append('-DNX769J_ROOT_VERIFY_PAIR=1')
            if scratch == '1':
                cmd.append('-DNX769J_CS_SCRATCH=1')
            fast = []
            if sha2 == '1':
                cmd.append('-DNX769J_RESIDENT_SHA2=1')
                fast.append(resident_sha2(tree, work, check_object))
            if table_sha256:
                cmd.append('-DNX769J_TABLE_SHA256=1')
            if manifest:
                cmd.append('-DNX769J_MANIFEST_SHA384=1')
                fast.append(manifest_sha384(tree, work, check_object))
            if manifest_helper:
                cmd.append('-DNX769J_MANIFEST_HELPER=1')
            # XNU 12377 kalloc.h omits kt_zearly in the IOLib templates.
            cmd.append('-Wno-missing-designated-field-initializers')
            subprocess.run(cmd,cwd=recipe['directory'],check=True)
            check_object(obj.read_bytes(),root.name)
            if scratch == '1':
                check_cs_scratch(apfs_dir, device / 'package/storage', obj, apfs)
            transport=resident_transport(source,work,device,tree,build,recipe,aligned=aligned)
            check_object(transport.read_bytes(),'ResidentTransport')
            # The Resident VFS table registers HFS alongside APFS. Use the
            # existing force-loaded transport archive in both link workflows.
            hfs=runpy.run_path(str(device/'scripts/build-nx769j-resident-hfs.py'))
            hdir=archive.parent/'resident-hfs'
            report=hfs['build'](tree,device,hdir)
            objects=[work/Path(src).with_suffix('.o').name for src in report['files']]
            if len(objects)!=35 or len(set(objects))!=35 or any(p.exists() for p in objects):
                raise ValueError('Unexpected HFS object inventory')
            subprocess.run(['llvm-ar','x',(hdir/hfs['LIB']).resolve()],cwd=work,check=True)
            staged=work/'libShengUfs.a'
            subprocess.run(['llvm-ar','--format=darwin','rcsD',staged,obj,transport,*fast,*objects],check=True)
            staged.replace(archive)
            return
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
                        '-DNATIVE_VERIFIED_BLOCK=1', '-DNATIVE_VERIFIED_BLOCK_MULTI_POLICY=1',
                        '-DNATIVE_UFS_SOURCE_API=1']
            subprocess.run(command, cwd=recipe['directory'], check=True)
            check_object(obj.read_bytes(), 'NativeUfs')
            objects = [obj]
            if os.environ.get('XNU_NATIVE_STORAGE_BASE') == '1':
                # Resident native links need the real IOStorageFamily base
                # class even when signed root policies are intentionally not
                # enabled. Compile Apple's source with the board metaclass
                # parent; never provide an empty vtable or weak success stub.
                headers = runpy.run_path(str(tree / 'scripts/prepare-storage-headers.py'))
                storage = tree / 'refer/IOStorageFamily'
                headers['prepare'](storage, '7edb88fbae296fb7c8ce2f64e115e116e566d51c', work / 'base-headers')
                (work / 'NxRootIdentity.h').write_text(root_inputs(policies, os.environ))
                base = work / 'IOBlockStorageDevice.cpp'
                impl = (storage / base.name).read_text()
                macro = 'OSDefineMetaClassAndAbstractStructors(IOBlockStorageDevice,IOService)'
                if impl.count(macro) != 1: raise ValueError('IOStorageFamily registration changed')
                base.write_text(impl.replace(macro, '''
extern "C" const OSMetaClass *native_source_storage_parent(void);
OSDefineMetaClassWithInit(IOBlockStorageDevice, IOService, )
IOBlockStorageDevice::MetaClass::MetaClass()
    : OSMetaClass("UniXNUBlockStorageDevice", native_source_storage_parent(), sizeof(IOBlockStorageDevice)) {}
OSDefineAbstractStructors(IOBlockStorageDevice, IOService)
OSDefineOperatorMethods(IOBlockStorageDevice)
'''))
                base_obj = work / 'IOBlockStorageDevice.o'
                base_includes = ['-iquote', str(work), '-I', str(work / 'base-headers/include'),
                                 '-I', str(tree / '.cache/xnu-work/osfmk'), '-I', str(tree / 'kits/VerifiedRoot/include'),
                                 '-I', str(tree / 'drivers/VirtioMmioBlock')]
                base_cmd = build['compile_command'](recipe, base, base_obj, base_includes, ['-DNATIVE_UFS_SOURCE_API=1'])
                base_cmd.append('-Wno-error')
                subprocess.run(base_cmd, cwd=recipe['directory'], check=True)
                base_late = work / 'IOBlockStorageDevice.late.o'
                subprocess.run([sys.executable, tree / 'scripts/macho-object-edit.py',
                                '--empty-section=__DATA,__mod_init_func',
                                '--globalize-symbol=__GLOBAL__sub_I_IOBlockStorageDevice.cpp',
                                base_obj, base_late], check=True)
                objects.append(base_late)
                adapter = tree / 'kits/nx769j/storage/Nx769jSourceStorage.cpp'
                adapter_obj = work / 'Nx769jSourceStorage.o'
                adapter_cmd = build['compile_command'](recipe, adapter, adapter_obj, base_includes, ['-DNATIVE_UFS_SOURCE_API=1'])
                if os.environ.get('XNU_RESIDENT_IO') == '1': adapter_cmd.append('-DNX769J_RESIDENT_IO=1')
                adapter_cmd.append('-Wno-error')
                subprocess.run(adapter_cmd, cwd=recipe['directory'], check=True)
                objects.append(adapter_obj)
                native_late = work / 'NativeUfs.late.o'
                subprocess.run([sys.executable, tree / 'scripts/macho-object-edit.py',
                                '--empty-section=__DATA,__mod_init_func',
                                '--globalize-symbol=__GLOBAL__sub_I_NativeUfs.cpp', obj, native_late], check=True)
                objects = [native_late] + objects[1:]
        staged = work / 'libShengUfs.a'
        subprocess.run(['xcrun', 'ar', 'rcs', staged, *objects], check=True)
        staged.replace(archive)
    print(f'ShengUfs: GPT partition unixnu, verified media={media}, archive {archive}')


if __name__ == '__main__':
    main()
