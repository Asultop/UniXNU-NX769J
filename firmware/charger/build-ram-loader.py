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


def stage(core, mu, work):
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
    checked_replace(inf, '[Sources]', '[Sources]\n  ' + '\n  '.join(files) +
                    '\n  LzmaDecompress.c\n  Sdk/C/LzmaDec.c')
    checked_replace(inf, '[Packages]', '[Packages]\n  MdeModulePkg/MdeModulePkg.dec\n  CryptoPkg/CryptoPkg.dec')
    checked_replace(inf, '[Protocols]', '[Protocols]\n  gEfiPartitionInfoProtocolGuid')
    checked_replace(driver / 'DarwinBoot.c', '#include "Launch.h"', '#include "Launch.h"\n#include "NxAdspRam.h"')
    anchor = '  Status = ReadBootVideo (Video);'
    checked_replace(driver / 'DarwinBoot.c', anchor, (HERE / 'RamHandoff.inc').read_text() + '\n' + anchor)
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


def repack(core, mu, base, pe, out):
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
    size = len(bt.compressed_volume(fd)[4]) - 8
    if size > 0x410000 or len(fd) != 0x300000 or report['preserved_modules'] < 39:
        raise ValueError(f'Unexpected firmware layout, expanded bytes {size:#x}')
    print(report, 'expanded', hex(size), 'FD', hashlib.sha256(fd).hexdigest())
    (out / 'normal.fd').write_bytes(fd)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('core', 'mu', 'base', 'out'):
        parser.add_argument('--' + option, required=True, type=Path)
    args = parser.parse_args()
    base = args.base.read_bytes()
    if hashlib.sha256(base).hexdigest() != R24:
        parser.error('Expected the R24 normal FD')
    out, core, mu = args.out.resolve(), args.core.resolve(), args.mu.resolve()
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='nx769j-ram-') as scratch:
        work = Path(scratch)
        stage(core, mu, work)
        repack(core, mu, base, build(core, mu, work, out), out)
