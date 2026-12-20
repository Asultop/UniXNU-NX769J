"""Test the NativeMetal R60 scheduling policy using the patch's own C++."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


PATCH = (Path(__file__).resolve().parents[1] / "patches/nativemetal/ios27" /
         "0019-nx769j-display-scheduler.patch")


def text():
    return "\n".join(line[1:] for line in PATCH.read_text(encoding="utf-8").splitlines()
                     if line.startswith((" ", "+")) and not line.startswith("+++"))


class NativeDisplayScheduler(unittest.TestCase):
    def test_eligibility_and_process_scope(self):
        compiler = shutil.which("g++") or shutil.which("clang++")
        if not compiler:
            self.skipTest("C++17 compiler required")
        hunk = text()
        policy = hunk[hunk.index("static inline bool nx_display_scheduler()"):
                      hunk.index("static BOOL nm_v2_use_realtime_executors")]
        program = r"""
#include <cassert>
#include <cstring>
#include <cstdlib>
#define TARGET_OS_IPHONE 1
static const char *testProcess;
#define getprogname() testProcess
""" + policy + r"""
int main(int argc, char **argv) {
    assert(argc == 3);
    testProcess = argv[1][0] == '-' ? nullptr : argv[1];
    assert(nx_display_scheduler() == (argv[2][0] == '1'));
    for (unsigned flags = 0; flags < 128; ++flags) {
        const bool inlineWait = nx_inline_conversion(flags & 1, flags & 2, flags & 4, flags & 8,
                                                    flags & 16, flags & 32, flags & 64);
        // Only a dedicated, successfully submitted conversion with no other
        // dependency and no active submission-queue context qualifies.
        assert(inlineWait == (flags == (1 | 32)));
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp) / "schedule.cpp", Path(tmp) / "schedule.exe"
            src.write_text(program, encoding="utf-8")
            subprocess.run([compiler, "-O2", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            str(src), "-o", str(exe)], check=True)
            for name, override, expected in [
                    ("backboardd", None, "1"), ("backboardd", "0", "0"),
                    ("backboardd", "1", "1"), ("backboardd-helper", "1", "0"),
                    ("WindowServer", None, "0"), ("SpringBoard", None, "0"), ("-", None, "0")]:
                env = os.environ.copy()
                key = "NX769J_NATIVE_DISPLAY_SCHEDULER"
                if override is None:
                    env.pop(key, None)
                else:
                    env[key] = override
                with self.subTest(name=name, override=override):
                    subprocess.run([str(exe), name, expected], check=True, env=env)

    def test_conversion_still_waits_for_retirement(self):
        hunk = text()
        self.assertIn("submittedFence != 0 && st && st->_dev", hunk)
        self.assertIn("const bool nxInline = _nxConversionOnly &&", hunk)
        self.assertIn("st->_completionQueue && !nxInline", hunk)
        self.assertIn("nm_v2_wait_fence(st->_dev, submittedFence, remainingWaitNs())", hunk)
        self.assertIn("const BOOL tailRetired = (wrc == NM_V2_OK);", hunk)
        self.assertLess(hunk.index("->_nxConversionOnly = YES"), hunk.index("[cb commit]"))
        self.assertLess(hunk.index("[cb commit]"), hunk.index("[cb waitUntilCompleted]"))
        removed = [line for line in PATCH.read_text(encoding="utf-8").splitlines()
                   if line.startswith("-") and not line.startswith("---")]
        for line in removed:
            self.assertNotIn("wait_fence", line)
            self.assertNotIn("waitUntilCompleted", line)
            self.assertNotIn("fenceRetired", line)
            self.assertNotIn("_completedHandlersDone", line)


if __name__ == "__main__":
    unittest.main()
