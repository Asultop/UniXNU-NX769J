"""Guard the writable GPU globals required by D94AP static initialization."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class GpuLayoutTests(unittest.TestCase):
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
