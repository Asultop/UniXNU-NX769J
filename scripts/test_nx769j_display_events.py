"""Run the production 24A446 shared event broker against host IOKit mocks."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DISPLAY = ROOT / "package/display"
FIXTURE = ROOT / "package/tests/Nx769jSurfaceEvents.cpp"


class SurfaceEvents(unittest.TestCase):
    def test_resident_routes(self):
        src = (DISPLAY / "SweetSurface.cpp").read_text(encoding="utf-8")
        self.assertIn('#include "Nx769jSurfaceEvents.inc"', src)
        self.assertIn("fEvents.open(owningTask)", src)
        for method in ("free()", "clientClose(void)"):
            body = src.split("IOSurfaceRootUserClient::" + method, 1)[1].split("\n}", 1)[0]
            self.assertIn("fEvents.close()", body)
        dispatch = src.split("IOSurfaceRootUserClient::externalMethod(", 1)[1]
        self.assertIn("selector >= 36 && selector <= 41", dispatch)
        self.assertLess(dispatch.index("fEvents.call(selector"), dispatch.index("switch (selector)"))
        for trap, name in ((6, "Wait"), (7, "Signal")):
            self.assertRegex(src, rf"\[{trap}\][^\n]*IOSurfaceRootUserClient::trapEvent{name}\b")
            self.assertIn("fEvents." + name.lower() + "(", src)
        self.assertIn("sendAsyncResult64WithOptions(", src)
        self.assertIn("kIOUserNotifyOptionCanDrop", src)

    def test_shared_event_lifetime(self):
        compiler = os.environ.get("CXX") or shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("host C++17 compiler required")
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "host.exe"
            subprocess.run([compiler, "-std=c++17", "-O2", "-pthread",
                            "-Wall", "-Wextra", "-Werror", *shlex.split(os.environ.get("CXXFLAGS", "")),
                            "-UNDEBUG", str(FIXTURE), "-o", str(exe)], cwd=tmp, check=True)
            subprocess.run([str(exe)], cwd=tmp, check=True, timeout=60)


if __name__ == "__main__":
    unittest.main()
