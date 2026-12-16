"""Exercise the Sheng-aligned accelerator grant and map/unmap exception."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/xnu-12377/nx769j-gpu-app-grants.patch'


class ShengGpuGrantTests(unittest.TestCase):
    def test_wildcard_is_explicit_and_service_scoped(self):
        text = PATCH.read_text(encoding='utf-8')
        added = '\n'.join(line[1:] for line in text.splitlines()
                          if line.startswith('+') and not line.startswith('+++'))
        self.assertIn('list->isEqualTo("*")', added)
        self.assertNotIn('@ios-apps', added)
        self.assertNotIn('nx769j_gpu_app_path', added)
        self.assertNotIn('app_open', added)

    def test_connect_map_grant_is_class_and_selector_scoped(self):
        text = PATCH.read_text(encoding='utf-8')
        added = '\n'.join(line[1:] for line in text.splitlines()
                          if line.startswith('+') and not line.startswith('+++'))
        self.assertIn('native_adreno_connect_granted', added)
        self.assertIn('AGXDeviceUserClient', added)
        self.assertIn('msgh_id != 2863 && msgh_id != 2864', added)
        self.assertIn('ip_type(port) != IKOT_IOKIT_CONNECT', added)
        self.assertIn('iokit_remove_connect_reference(obj)', added)


if __name__ == '__main__':
    unittest.main()