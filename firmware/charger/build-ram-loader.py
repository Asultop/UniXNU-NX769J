#!/usr/bin/env python3
"""Stage the NX769J DarwinBoot RAM media reader and rebuild the paired R24 FD."""
import argparse
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
R24 = '2b292c520b07782a6d2b9737b02732cc7488193335af1dfbe7b2c064d1143459'
LOADER = '1b64af87-8415-4b57-9b16-680d70913b9f'
COMPRESSOR = '120f4721fbe14cf9d00c90e71db3e63581331f5741edad7fa7152fbfb2c893dc'


def checked_replace(path, old, new):
    text = path.read_text()
    if text.count(old) != 1:
        raise ValueError(f'Expected a unique {old!r} in {path.name}')
    path.write_text(text.replace(old, new))


def stage(core, mu, work, base, late, wifi_kernel=None, inspect_only=False):
    component = core / 'drivers/DarwinBoot'
    head = subprocess.check_output(['git', '-C', component, 'rev-parse', 'HEAD'], text=True).strip()
    if head != '59fcf5d493a579d1a8a81b758a06686ff23f3910':
        raise ValueError('Unexpected DarwinBoot revision')
    tree = work / 'tree'
    (tree / 'drivers').mkdir(parents=True)
    (tree / 'drivers/DarwinBoot').symlink_to(component, target_is_directory=True)
    subprocess.run([sys.executable, ROOT / 'scripts/stage-nx769j-darwinboot.py', '--tree', tree],
                   env={**os.environ, 'UNIXNU_DEVICE': str(ROOT)}, check=True)
    pkg = work / 'DarwinBootPkg'
    shutil.copytree(tree / 'drivers/DarwinBoot/DarwinBootPkg', pkg)
    driver = pkg / 'Driver'
    files = ('NxAdspRam.c', 'NxAdspRam.h', 'NxAdspSha256.c', 'Nx769jChargerPil.c',
             'Nx769jChargerPil.h', 'Nx769jChargerProof.h')
    for name in files:
        shutil.copyfile(HERE / name, driver / name)
    decoder = mu / 'MdeModulePkg/Library/LzmaCustomDecompressLib'
    for name in ('LzmaDecompress.c', 'LzmaDecompressLibInternal.h', 'UefiLzma.h'):
        shutil.copyfile(decoder / name, driver / name)
    shutil.copytree(decoder / 'Sdk', driver / 'Sdk')
    inf = driver / 'DarwinBoot.inf'
    if late:
        # Each driver allowed to coexist with the GLINK owner is identified
        # by a file GUID from the original pinned FD. Keep the DXE core first.
        ffs = runpy.run_path(str(ROOT / 'scripts/extract-uefi-drivers.py'))
        rows = [r for r in ffs['flatten'](ffs['collect'](base)) if r['type'] in (5, 7, 9)]
        if (len(rows) != 40 or rows[0]['name'] != 'DxeCore' or
                len(set(r['guid'] for r in rows)) != len(rows)):
            raise ValueError('Unexpected R24 loaded-image inventory')
        (driver / 'NxAdspFv.inc').write_text(''.join(
            '  {' + ','.join(hex(x) for x in bytes.fromhex(r['guid'])) + '},\n' for r in rows))
        extra = ('NxAdspRuntime.c', 'NxAdspRuntime.h', 'NxAdspEdge.h', 'NxAdspBoard.c',
                 'NxAdspBridge.h', 'Nx769jChargerMailbox.h', 'Nx769jChargerEvidence.c',
                 'Nx769jChargerEvidence.h', 'NxAdspProviders.c', 'NxAdspProviders.h')
        for name in extra:
            source = HERE / 'owner' if name.startswith('NxAdspProviders') else HERE
            shutil.copyfile(source / name, driver / name)
        image = wifi_kernel.read_bytes() if wifi_kernel else b''
        rails = b'NX9RAIL1' in image
        mpss = b'NX9MPSS2' in image or b'NX9MPSS1' in image
        legacy = b'NX9MPSS1' in image
        if inspect_only and not (rails and mpss):
            raise ValueError('ADSP inspection needs both diagnostic records')
        if legacy and b'NX9MPSS2' in image:
            raise ValueError('Ambiguous MPSS record revision')
        del image
        if mpss:
            for name in ('NxMpssMap.h', 'NxMpssPages.h', 'NxMpssRecord.h'):
                shutil.copyfile(HERE / 'owner' / name, driver / name)
        if rails:
            for name in ('NxRailReport.h', 'NxRailCommandDb.h', 'NxRailRead.h', 'NxRailSnapshot.h'):
                shutil.copyfile(HERE / 'owner' / name, driver / name)
        files += extra
        incl = HERE.parent / 'Platforms/ZTE/nx769jPkg/Include'
        for name in ('Nx769jBootLayout.h', 'Nx769jAndroidBoot.h'):
            shutil.copyfile(incl / name, driver / name)
        checked_replace(driver / 'Nx769jChargerEvidence.c', '../Platforms/ZTE/nx769jPkg/Include/', '')
        checked_replace(inf, '[LibraryClasses]', '[LibraryClasses]\n  DevicePathLib\n  FdtLib\n  HobLib')
        checked_replace(inf, '[Guids]', '[Guids]\n  gEfiHobMemoryAllocModuleGuid')
        checked_replace(inf, '[Protocols]', '[Protocols]\n  gEfiFirmwareVolume2ProtocolGuid')
        with inf.open('a') as stream:
            flags = ' -DNX_RAIL_DIAGNOSTIC' if rails else ''
            if inspect_only:
                flags += ' -DNX_ADSP_INSPECT_ONLY'
            if mpss:
                flags += ' -DNX_MPSS_BOOT'
                if legacy:
                    flags += ' -DNX_MPSS_LEGACY'
            stream.write('\n[BuildOptions]\n  *_*_*_CC_FLAGS = -DNX_ADSP_LATE' + flags + '\n')
        checked_replace(pkg / 'DarwinBoot.dsc', '[LibraryClasses]',
                        '[LibraryClasses]\n  FdtLib|MdePkg/Library/BaseFdtLib/BaseFdtLib.inf\n'
                        '  HobLib|MdePkg/Library/DxeHobLib/DxeHobLib.inf')
    checked_replace(inf, '[Sources]', '[Sources]\n  ' + '\n  '.join(files) +
                    '\n  LzmaDecompress.c\n  Sdk/C/LzmaDec.c')
    checked_replace(inf, '[Packages]', '[Packages]\n  MdeModulePkg/MdeModulePkg.dec\n  CryptoPkg/CryptoPkg.dec')
    checked_replace(inf, '[Protocols]', '[Protocols]\n  gEfiPartitionInfoProtocolGuid')
    checked_replace(driver / 'DarwinBoot.c', '#include "Launch.h"', '#include "Launch.h"\n#include "NxAdspRam.h"')
    anchor = '  Status = ReadBootVideo (Video);'
    source = driver / 'DarwinBoot.c'
    if wifi_kernel:
        raw = wifi_kernel.read_bytes()
        if not 0 < len(raw) <= 256 << 20 or len(raw) % 4096 or b'NX769J WIFI worker ' not in raw:
            raise ValueError('Expected a page-aligned NX769J wireless kernel')
        pin = ','.join(f'0x{v:02x}' for v in hashlib.sha256(raw).digest())
        block = (HERE / 'SparseKernel.inc').read_text().replace('@DIGEST@', pin).replace('@BYTES@', str(len(raw)))
        checked_replace(source, '#include "PackedRamdisk.h"',
                        '#include "PackedRamdisk.h"\n#include <Library/BaseCryptLib.h>')
        parse = '  Status = ParseKernel (Image, ImageSize, &Kernel);'
        checked_replace(source, parse, block + '\n' + parse)
    if late:
        checked_replace(source, '#include "NxAdspRam.h"',
                        '#include "NxAdspRam.h"\n#include "NxAdspBridge.h"')
        checked_replace(source, '  EFI_PHYSICAL_ADDRESS            Observer = 0;',
                        '  EFI_PHYSICAL_ADDRESS            Observer = 0;\n'
                        '  EFI_HANDLE AdspVolume = NULL;\n  BOOLEAN AdspLoaded = FALSE;\n'
                        '  NX_ADSP_RUN AdspRun = {0};')
        checked_replace(source, anchor, (HERE / 'StageAdsp.inc').read_text() + '\n' + anchor)
        commit = '  Print (L"DARWINBOOT: inputs validated; exiting boot services\\n");'
        checked_replace(source, commit, (HERE / 'CommitAdsp.inc').read_text() + '\n' + commit)
        if mpss:
            marker = '    // No boot service runs between this map and ExitBootServices'
            checked_replace(source, marker, '''    MpssMask = 0;
    MpssHeld = FALSE;
    if (AdspRun.Committed && Status == EFI_SUCCESS && MapSize <= Capacity &&
        Version == EFI_MEMORY_DESCRIPTOR_VERSION) {
      MpssMask = NxMpssMapMask (Map, MapSize, Stride);
      MpssHeld = NxMpssPagesHeld (Map, MapSize, Stride, MpssPages);
    }
''' + marker)
        start = '      UINT64 Mailbox = (Observer != 0) ? NxStartObserver (Observer) : 0;'
        # Failed post-exit attestation leaves the mailbox preparing. XNU
        # refuses both owners but can still bring up its console and watchdog.
        publish = '''        if (NxMpssPublish (MpssBox, AdspRun.Pending.Generation,
                           MpssHeld ? MpssPages : 0, MpssMask)) {
          DarwinFlush ((UINTN)MpssBox, sizeof (*MpssBox));
        }
''' if mpss else ''
        checked_replace(source, start, '      if (AdspRun.Committed && NxAdspFinish (&AdspRun, Status)) {\n'
                        '        DarwinFlush ((UINTN)AdspRun.Box, sizeof (*AdspRun.Box));\n' +
                        publish + '      }\n' + start)
        checked_replace(source, 'Fail:\n  if (Observer != 0)', 'Fail:\n'
                        '  NxAdspAbort (AdspVolume, AdspLoaded, &AdspRun);\n  if (Observer != 0)')
    else:
        checked_replace(source, anchor, (HERE / 'RamHandoff.inc').read_text() + '\n' + anchor)
    checked_replace(pkg / 'DarwinBoot.dsc', '  Test/Validation.inf', '')


def build(core, mu, work, out):
    tools = mu / 'BaseTools'
    conf = work / 'Conf'
    conf.mkdir()
    for name in ('build_rule', 'tools_def', 'target'):
        shutil.copyfile(tools / 'Conf' / (name + '.template'), conf / (name + '.txt'))
    env = dict(os.environ, WORKSPACE=str(work), PACKAGES_PATH=f'{core}/package:{mu}',
               EDK_TOOLS_PATH=str(tools), CONF_PATH=str(conf), CLANG_BIN='/usr/bin/',
               SOURCE_DATE_EPOCH='1700000000', PYTHON_COMMAND='python3',
               PATH=f"{tools}/BinWrappers/PosixLike:{tools}/Source/C/bin:{os.environ['PATH']}")
    with (out / 'build.log').open('wb') as log:
        subprocess.run(['build', '-p', 'DarwinBootPkg/DarwinBoot.dsc', '-a', 'AARCH64',
                        '-b', 'RELEASE', '-t', 'CLANGPDB', '-n', '6'], cwd=work, env=env,
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    pe = (work / 'build/DarwinBoot/RELEASE_CLANGPDB/AARCH64/DarwinBoot.efi').read_bytes()
    if 'NX769J ADSP RAM'.encode('utf-16le') not in pe:
        raise ValueError('Missing RAM reader')
    (out / 'DarwinBoot.efi').write_bytes(pe)
    return pe


def repack(core, mu, base, pe, out, stock=None, donor=None):
    sys.path.insert(0, str(core / 'scripts'))
    from unixnu import boot_template as bt
    tool = mu / 'BaseTools/Source/C/bin/LzmaCompress'
    if hashlib.sha256(tool.read_bytes()).hexdigest() != COMPRESSOR:
        raise ValueError('Unexpected Mu LzmaCompress')

    def compress(blob, **kwargs):
        (out / 'expanded.bin').write_bytes(blob)
        subprocess.run([tool, '-e', '-o', 'encoded.bin', 'expanded.bin'], cwd=out, check=True)
        return (out / 'encoded.bin').read_bytes()

    with patch.object(bt.lzma, 'compress', compress):
        fd, report = bt.replace_loader(base, pe, LOADER)
    if stock:
        from owner.ram_config import include_config
        fd, config = include_config(bt, fd, donor.read_bytes(), stock.read_bytes(), compress)
        print('PIL config', config)
    size = len(bt.compressed_volume(fd)[4]) - 8
    if size > 0x410000 or len(fd) != 0x300000 or report['preserved_modules'] < 39:
        raise ValueError(f'Unexpected firmware layout, expanded bytes {size:#x}')
    print(report, 'expanded', hex(size), 'FD', hashlib.sha256(fd).hexdigest())
    (out / 'normal.fd').write_bytes(fd)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('core', 'mu', 'base', 'out'):
        parser.add_argument('--' + option, required=True, type=Path)
    parser.add_argument('--stock', type=Path, help='HyperOS4 uefi.img for the late provider build')
    parser.add_argument('--donor', type=Path, help='matching donor for the Freeform config')
    parser.add_argument('--wifi-kernel', type=Path, help='pin the uncompressed kernel for the sparse WCN7850 payload')
    parser.add_argument('--adsp-inspect-only', action='store_true',
                        help='run normal preflight without starting the vendor providers')
    args = parser.parse_args()
    if bool(args.donor) != bool(args.stock):
        parser.error('Specify both --stock and --donor for late provider support')
    if args.wifi_kernel and not args.stock:
        parser.error('The wireless payload requires the late provider build')
    if args.adsp_inspect_only and not args.wifi_kernel:
        parser.error('ADSP inspection requires the combined kernel')
    base = args.base.read_bytes()
    if hashlib.sha256(base).hexdigest() != R24:
        parser.error('Expected the R24 normal FD')
    out, core, mu = args.out.resolve(), args.core.resolve(), args.mu.resolve()
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='nx769j-ram-') as scratch:
        work = Path(scratch)
        stage(core, mu, work, base, bool(args.stock), args.wifi_kernel, args.adsp_inspect_only)
        pe = build(core, mu, work, out)
        if args.adsp_inspect_only:
            if ('NX769J ADSP inspect only started=0'.encode('utf-16le') not in pe or
                    'NX769J ADSP FULL_ADSP submitted'.encode('utf-16le') in pe):
                raise ValueError('Unexpected provider dispatch in inspection loader')
        repack(core, mu, base, pe, out, args.stock, args.donor)
