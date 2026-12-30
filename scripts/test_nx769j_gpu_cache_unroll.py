"""Verify Resident cache walk selection, the staged source and arm64e loops."""
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_nx769j_gpu_cache_ranges import BUILDER, ROOT, TARGET, builder


SOURCE = 'NativeAdrenoCpu.cpp'
RANGES = 'nx769j-zzz-ios27-cache-ranges.patch'
UNROLL = ROOT / 'patches/drivers/Adreno740/nx769j-zzz-ios27-cache-unroll.patch'
ORIGINAL = 'b6bb0dc6643a9e580fb0ab8d45d3239827a86f7b576ebadb1fe5fa65b80ee965'
PAGES = 'e9db6837a81c044b8b85898e048e939dec7aaf4e50b3c53526ef30327b508a07'
R351 = 'b608c4113b7a1c85dced5982c17029c02b4ad02710bde3f66ca2a3a219aa05b6'
EIGHT = '314466c83fbda27073db292c47022aabef3743a48204a8e23b6672d8411fc295'


def cross_compile(gpu, src, obj):
    # Use exactly the resolved GPU recipe. The only output is the private object.
    builder = runpy.run_path(str(BUILDER))
    recipe = json.loads(builder['CXX_RECIPE'].read_text().strip().rstrip(','))
    kits = builder['UNIXNU'] / 'kits'
    includes = [gpu / 'gen', builder['PACKAGE'], builder['local_soc_source']() / 'kits/Sm8650Platform',
                kits / 'AdrenoFirmware', kits / 'ArmSmmu4K', kits / 'AdrenoPM4', src.parent]
    command = builder['compile_command'](recipe, src, obj, includes, True)
    if any(arg.startswith(('-MF', '-MJ', '-MD', '-dependency', '-serialize')) for arg in command):
        raise ValueError('Unexpected secondary compiler output')
    subprocess.run(command, cwd=recipe['directory'], check=True, timeout=90)
    builder['check_object'](obj.read_bytes(), src.name)


def arm_loops(obj):
    asm = subprocess.check_output(['llvm-objdump', '-d', '-C', '--no-show-raw-insn', obj], text=True)
    fn = asm.split(' <NativeAdrenoMaintainSpans(', 1)[1].split('\n\n', 1)[0]
    instructions, loops = {}, {}
    for line in fn.splitlines():
        match = re.match(r'\s*([0-9a-f]+):\s+(.+)', line)
        if not match:
            continue
        addr = int(match[1], 16)
        text = ' '.join(match[2].split(' <')[0].split())
        instructions[addr] = text
        if not text.startswith('b.lo 0x'):
            continue
        target = int(text.split()[1], 16)
        if not instructions.get(target, '').startswith('dc '):
            continue
        block = [instructions[i] for i in range(target, addr + 4, 4)]
        op = block[0].split()[1].rstrip(',')
        loops[op] = [len(block), sum(i.startswith('dc ' + op + ',') for i in block)]
    return loops


class CacheWalkIntegration(unittest.TestCase):
    def test_selection_and_order(self):
        apply = builder()['patch_historical_adreno']
        for ios, build, resident, ranges, selected in (
                ('27.0', '24A446', '1', True, True), ('27.0', '24A446', '1', False, False),
                ('27.0', '24A446', '0', True, False), ('27.0', 'other', '1', True, False),
                ('16.5', '20F66', '1', False, False)):
            with self.subTest(ios=ios, build=build, resident=resident, ranges=ranges), \
                    patch.dict(os.environ, UNIXNU_IPSW_BUILD=build, XNU_RESIDENT_IO=resident,
                               NX769J_GPU_BO_PREFIX='0', NX769J_GOP_CLIENT_CLOSE='0'), \
                    patch.dict(apply.__globals__, IOS_VERSION=ios), patch.object(subprocess, 'run') as run:
                self.assertIs(apply(ROOT, False, ranges), selected)
                paths = [Path(c.args[0][-1]).name for c in run.call_args_list]
                self.assertEqual(paths.count(UNROLL.name), int(selected))
                if selected:
                    self.assertLess(paths.index(RANGES), paths.index(UNROLL.name))

    def test_pinned_sources(self):
        if not os.getenv('NX769J_GPU_TREE'):
            self.skipTest('Set NX769J_GPU_TREE to the resolved tree')
        tree = Path(os.environ['NX769J_GPU_TREE'])
        repo = (tree / 'components.toml').resolve().parent / 'drivers/Adreno740'
        pin = json.loads((ROOT / 'scripts/data/nx769j-adreno-inputs.json').read_text())['historical_r272']['adreno740_revision']
        archive = subprocess.check_output(['git', '-C', repo, 'archive', '--format=tar', pin])
        apply = builder()['patch_historical_adreno']
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            for ios, build, enabled, expected in (
                    ('16.5', '20F66', False, ORIGINAL), ('27.0', '24A446', False, PAGES),
                    ('27.0', '24A446', True, EIGHT)):
                path = tmp / expected[:8]
                with tarfile.open(fileobj=io.BytesIO(archive)) as files:
                    files.extractall(path, filter='data')
                env = dict(TARGET, UNIXNU_IPSW_BUILD=build, NX769J_GPU_BO_PREFIX='0',
                           NX769J_GOP_CLIENT_CLOSE='0', NX769J_GPU_CACHE_RANGES=str(int(enabled)))
                with patch.dict(os.environ, env), patch.dict(apply.__globals__, IOS_VERSION=ios):
                    self.assertIs(apply(path, False, enabled), enabled)
                source = path / SOURCE
                self.assertEqual(sha256(source.read_bytes()).hexdigest(), expected)
                print(f'PASS iOS {ios} ranges={enabled} {SOURCE} {expected}')
                if enabled:
                    if gpu := os.getenv('NX769J_GPU_TRIAL_SOURCE'):
                        control = Path(gpu) / 'NativeAdrenoCpu.o'
                        obj = tmp / 'unrolled.o'
                        cross_compile(Path(gpu), source, obj)
                        for file, loop in ((control, [4, 1]), (obj, [18, 8])):
                            self.assertEqual(arm_loops(file), {op: loop for op in ('cvac', 'civac', 'ivac')})
                        print('PASS arm64e CVAC, CIVAC and IVAC loops')
                    subprocess.run(['patch', '--reverse', '--batch', '--quiet', '--fuzz=0',
                                    '-p1', '-d', path, '-i', UNROLL], check=True)
                    self.assertEqual(sha256(source.read_bytes()).hexdigest(), R351)


if __name__ == '__main__':
    unittest.main()
