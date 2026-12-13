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
    if text.count(marker) != 1:
        raise ValueError('Unrecognized layout read boundary')
    layout.write_text(text.replace(marker, """  if (layout->userdataFirst != kNxFirst || layout->userdataLast != kNxLast ||
      backup != kNxLastLba || entriesLba != 2 || count != 32) {
    *why = "unexpected unixnu geometry";
    return false;
  }
""" + marker))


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
    archive = args.output or tree / 'build/sheng-ufs/libShengUfs.a'
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive.parent) as temp:
        work = Path(temp).resolve()
        if probe:
            stage_probe(source, work)
            cpp = tree / 'kits/nx769j/storage/Nx769jUfsProbe.cpp'
        else:
            cpp = stage_source(source, work)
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
        staged = work / 'libShengUfs.a'
        subprocess.run(['xcrun', 'ar', 'rcs', staged, obj], check=True)
        staged.replace(archive)
    print(f'ShengUfs: GPT partition unixnu, archive {archive}')


if __name__ == '__main__':
    main()
