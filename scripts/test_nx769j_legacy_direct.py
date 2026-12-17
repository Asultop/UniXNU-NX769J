"""Host regression for the NX769J GopFramebuffer direct-scanout adaptation."""
from pathlib import Path
import hashlib
import importlib.util
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("nx769j_legacy_direct", ROOT / "scripts/nx769j_legacy_direct.py")
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)
REFERENCE = ROOT / "out/ufs-r20/r22/NativeLegacyDisplay.cpp"


class LegacyDirectTests(unittest.TestCase):
    def test_pinned_reference_is_patched_once(self):
        if not REFERENCE.is_file():
            self.skipTest("pinned NativeLegacyDisplay source is not present")
        raw = REFERENCE.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         "59b4473102808d2ccf8e946d35e813e251f94c0de42fba6de97859c4b9641643")
        patched = MODULE.patch(raw.decode("utf-8"))
        self.assertIn("kVig[2]={0x5000,0x7000},kCtlFlush=0x16018", patched)
        self.assertIn("kBootIova=0xe3940000U,kBootStride=0x1170", patched)
        self.assertIn("mdp[kCtlFlush/4]=1u;", patched)
        self.assertNotIn("for(uint32_t vig:kVig){mdp[(vig+0x14)/4]=iova", patched)
        self.assertEqual(patched.count("void flip(uint32_t iova,uint32_t stride)"), 1)
        self.assertEqual(patched.count('unsigned mode=2;PE_parse_boot_argn("fb-half"'), 2)
        self.assertNotIn('unsigned mode=1;PE_parse_boot_argn("fb-half"', patched)

    def test_default_stays_gated_by_display_smmu(self):
        source = (MODULE.OLD_CONSTANTS + "\n" + MODULE.OLD_FLIP + "\n" + MODULE.OLD_START +
                  "\nif(mode<2 || !&native_ufs_dpu_map || !&native_ufs_dpu_state) return;"
                  "\n" + MODULE.OLD_HALF_MODE + "\n" + MODULE.OLD_HALF_MODE)
        patched = MODULE.patch(source)
        self.assertIn("unsigned mode=2;PE_parse_boot_argn(\"dpu-scanout\"", patched)
        self.assertIn("!&native_ufs_dpu_map", patched)

    def test_anchor_drift_fails_closed(self):
        with self.assertRaises(ValueError):
            MODULE.patch(MODULE.OLD_CONSTANTS.replace("0x15018", "0x15019") + "\n" +
                         MODULE.OLD_FLIP + "\n" + MODULE.OLD_START)


if __name__ == "__main__":
    unittest.main()
