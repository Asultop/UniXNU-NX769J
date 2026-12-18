#!/usr/bin/env python3
import hashlib
import json
import os
import subprocess
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/unixnu/linux-xnu-build-compat.patch'
SEED = ROOT / 'scripts/data/nx769j-24A446-prelink-name-seed.json'


class LinuxXnuBuildPatchTests(unittest.TestCase):
    def test_patch_carries_the_linux_build_contract(self):
        text = PATCH.read_text(encoding='utf-8')
        for marker in ('normalize_linux_compile_records', 'patch-linux-ptrauth.py', 'if [ "$(uname -s)" = Linux ]',
                       'patch-macho-kernel-subtype.py', 'linux-profile-stubs.c'):
            self.assertIn(marker, text)
        self.assertLess(text.index('patch-linux-ptrauth.py'), text.index('generated compile record(s)'))
        profile = tomllib.loads((ROOT / 'os-profiles/ios-27.0.1-24A446/profile.toml').read_text('utf8'))
        args = profile['kernel']['prelink']['extra_args']
        self.assertEqual(ROOT / args[args.index('--seed-map') + 1], SEED)

    def test_prelink_name_seed_is_bound_to_the_verified_r22_map(self):
        raw = SEED.read_text(encoding='utf-8').encode('utf-8')
        seed = json.loads(raw)
        self.assertEqual(len(raw), 1_015_552)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         '17575ea2e08aa773cbe0db4cf842d2c867e71d8343b87fda42a4e330ea4bdac8')
        self.assertEqual(len(seed['functions']), 17_173)
        self.assertEqual(len(seed['data']), 1_267)
        self.assertEqual(seed['provenance']['source'], 'out/ufs-r20/r22/kernel.map.json')
        self.assertEqual(seed['provenance']['kernelcache_sha256'],
                         'fa07057bf34f33af1ec26681ad0c87c13e5aaa548a300740eddb0e92876e5f95')

    def test_patch_applies_to_the_bound_core_index(self):
        candidates = [Path(os.environ['UNIXNU_TREE']) if os.environ.get('UNIXNU_TREE') else None,
                      ROOT.parent / 'UniXNU', ROOT / 'out/ios27/core', ROOT / 'plan/refs/core']
        core = next((path for path in candidates if path and (path / '.git').exists()), None)
        if core is None:
            self.skipTest('UniXNU core checkout is unavailable')
        subprocess.run(['git', '-C', str(core), 'apply', '--check', '--cached', str(PATCH)],
                       check=True, timeout=30)


if __name__ == '__main__':
    unittest.main()
