"""Host regression for the NX769J GopFramebuffer direct-scanout adaptation."""
from pathlib import Path
import hashlib
import importlib.util
import shutil
import subprocess
import tempfile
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
        self.assertIn("nx769j_display_dpu_map", patched)
        self.assertIn("nx769j_display_dpu_state", patched)
        self.assertNotIn("native_ufs_dpu_map", patched)
        self.assertNotIn("native_ufs_dpu_state", patched)
        self.assertIn("withRange(0xae00000,0x84000)", patched)
        self.assertNotIn("withRange(0xae01000", patched)
        self.assertIn("pending=(flush&1u)!=0", patched)
        self.assertIn("if(!nxReleaseSlot(unsigned(pick)))return -1;", patched)
        self.assertIn("if(!nxIdle(k))continue;", patched)
        self.assertIn("if(!gpuWrote(request,nullptr,&pendingE1))", patched)
        self.assertIn("if(nxPresentHalf(request,memory,sourceStride,width,height))return;", patched)
        self.assertIn("const bool useE1Query=false;", patched)
        self.assertNotIn('PE_parse_boot_argn("vsync",', patched)
        self.assertIn("!&nx769j_display_dpu_map", patched)

    def test_live_slot_is_never_recycled(self):
        compiler = shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("C++ compiler required")
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'scanout.exe'
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            str(ROOT / 'package/tests/Nx769jScanout.cpp'), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=15)

    def test_anchor_drift_fails_closed(self):
        with self.assertRaises(ValueError):
            MODULE.patch(MODULE.OLD_CONSTANTS.replace("0x15018", "0x15019") + "\n" +
                         MODULE.OLD_FLIP + "\n" + MODULE.OLD_START)


if __name__ == "__main__":
    unittest.main()
