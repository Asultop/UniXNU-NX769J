"""Guard the writable GPU globals required by D94AP static initialization."""
from pathlib import Path
import unittest
import os
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


class GpuLayoutTests(unittest.TestCase):
    def test_isolated_build_never_cleans_external_tree_or_reuses_output(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            scripts = root / 'scripts'
            scripts.mkdir()
            (scripts / 'kernel_target.py').write_text(
                "IOS_VERSION='27.0'\nTRIPLE='test'\ndef check_object(*args): pass\n")
            original = root / 'build/nx769j-gpu/adreno740'
            original.mkdir(parents=True)
            (original / 'keep').write_text('prior')
            target = root / 'prior'
            target.mkdir()
            (target / 'keep').write_text('user')
            # Only the external tree and output path are exercised here.
            source = ("import runpy,sys; b=runpy.run_path(sys.argv[1]); "
                      "b['main'].__globals__['check_inputs']=lambda: {}; b['main']()")
            for out, cause in [('', 'Set NX769J_GPU_OUT'), (str(target), 'FileExistsError')]:
                env = dict(os.environ, NX769J_GPU_TREE=str(root), NX769J_GPU_OUT=out,
                           UNIXNU_DEVICE=str(ROOT))
                result = subprocess.run([sys.executable, '-B', '-c', source,
                                         ROOT / 'scripts/build-nx769j-gpu.py'],
                                        capture_output=True, text=True, env=env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(cause, result.stderr)
                self.assertEqual((original / 'keep').read_text(), 'prior')
                self.assertEqual((target / 'keep').read_text(), 'user')
                self.assertFalse((target / 'gen').exists())

    def test_all_gpu_data_uses_permanent_mappings(self):
        source = (ROOT / 'scripts/build-nx769j-gpu.py').read_text(encoding='utf-8')
        self.assertIn("'__DATA', '__const', '__DATA', '__gpu_const'", source)
        self.assertNotIn("'__KLDDATA'", source)

    def test_large_runtime_objects_are_allocated_after_startup(self):
        power = (ROOT / 'package/gpu/GpuPower.cpp').read_text(encoding='utf-8')
        publish = (ROOT / 'package/gpu/GpuPublish.cpp').read_text(encoding='utf-8')
        self.assertIn('char (*gLines)[kWidth];', power)
        self.assertIn('IOMallocZero(kLines * kWidth)', power)
        self.assertLess(power.index('IOMallocZero(kLines * kWidth)'),
                        power.index('kernel_thread_start(worker'))
        for name, cls in [('gSubmit', 'NativeAdrenoSubmit'), ('gProbe', 'NativeAdrenoUserClient')]:
            self.assertIn(f'{cls} *{name};', publish)
            self.assertIn(f'{name} = new {cls};', publish)
            self.assertNotIn(f'&{name},', publish)
        self.assertIn('PE_parse_boot_argn("nx769j-gpu-heartbeat"', power)
        self.assertIn('if (heartbeat) {', power)
        self.assertIn('if (!gSubmit)', publish)
        self.assertIn('if (!gProbe || !gProbeRequest)', publish)
        self.assertIn('IOMallocZero(sizeof(*gProbeRequest))', publish)
        self.assertIn('native_adreno_publish(vm, gSubmit,', publish)

    def test_shared_a750_facts_and_sheng_grant_path(self):
        header = (ROOT / 'drivers/Unixnu-sm8650-common/kits/Sm8650Platform/Sm8650Gpu.h').read_text(encoding='utf-8')
        publish = (ROOT / 'package/gpu/GpuPublish.cpp').read_text(encoding='utf-8')
        grant = (ROOT / 'patches/xnu-12377/nx769j-gpu-app-grants.patch').read_text(encoding='utf-8')
        self.assertIn('#include "Sm8650Gpu.h"', publish)
        for constant in ('Sm8650GpuChipId = 0x43051401u', 'Sm8650GpuGmemBytes = 3u << 20',
                         'Sm8650GpuUbwcHighestBankBit = 16u', 'Sm8650GpuUbwcSwizzle = 6u'):
            self.assertIn(constant, header)
        self.assertIn('NativeSandboxGrantProcess", "*"', publish)
        self.assertIn('list->isEqualTo("*")', grant)
        self.assertIn('native_adreno_connect_granted', grant)
        self.assertIn('native_kobj_map_grant', grant)
        self.assertIn('IOGLBundleName", "AppleMetalOpenGLRenderer"', publish)
        self.assertIn('native_adreno_published_service', publish)


if __name__ == '__main__':
    unittest.main()
