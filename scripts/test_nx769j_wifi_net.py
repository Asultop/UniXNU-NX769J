"""Host-only tests for the NX769J 24A446 Wi-Fi network adapter."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class WifiNetTests(unittest.TestCase):
    def test_generated_address_detector_tracks_pinned_component(self):
        root = Path(__file__).resolve().parents[1]
        driver = root / "drivers/Ath12kWifi"
        marker = '"wifi: the firmware and the board give no address: a made-up one is used"'
        self.assertIn(f'lx_log(4, {marker})', (driver / "src/nw_wifi.c").read_text(encoding="utf8"))
        self.assertIn('lx_plat->log(level, b)', (driver / "shim/src/lx_rt.c").read_text(encoding="utf8"))
        self.assertIn(marker, (root / "package/WifiNetRequests.h").read_text(encoding="utf8"))
        runtime = (root / "package/WifiRuntime.cpp").read_text(encoding="utf8")
        self.assertIn("net::observeLog(line)", runtime)
        self.assertLess(runtime.index("net::detach()"), runtime.index("nw_wifi_stop()"))

    def test_network_adapter(self):
        root = Path(__file__).resolve().parents[1]
        compiler = shutil.which("c++") or shutil.which("clang++")
        if not compiler:
            self.skipTest("C++ compiler required")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "wifi-net.exe"
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I", str(root / "drivers/Ath12kWifi/include"),
                            str(root / "package/tests/WifiNet.cpp"), "-o", str(output)],
                           check=True)
            subprocess.run([str(output)], check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
