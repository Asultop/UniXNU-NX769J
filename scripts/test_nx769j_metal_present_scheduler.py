"""R52 compositor scheduling and presentation barrier regression."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/m2v-frontend/nx769j-present-scheduler.patch"


def patched_lines():
    return "\n".join(line[1:] for line in PATCH.read_text(encoding="utf-8").splitlines()
                     if line.startswith((" ", "+")) and not line.startswith("+++"))


class PresentScheduler(unittest.TestCase):
    def test_runtime_policy_and_barrier(self):
        compiler = shutil.which("g++") or shutil.which("clang++")
        if not compiler:
            self.skipTest("C++17 compiler required")
        text = patched_lines()
        begin = text.index("static bool nxEncodeThreadEnabled()")
        policy = text[begin:text.index("\n}", begin) + 2]
        begin = text.index(" if(nativeIsRenderServer() && self.nativePresentation)")
        commit = text[begin:text.index("\n}", begin)]
        program = r"""
#include <cassert>
#include <cstring>
#include <cstdlib>
static bool server, force, disable;
static const char *mode;
static int configReads, drains, flushes, waits;
static bool isRenderServer() {return server;}
static bool nativeIsRenderServer() {return server;}
static int fakeAccess(const char *path, int) {
    return (strstr(path, "no-encode") ? disable : force) ? 0 : -1;
}
static const char *fakeEnv(const char *key) {
    assert(strcmp(key, "METAL2VULKAN_INLINE_ENCODE")==0);
    configReads++;
    return mode;
}
#define getenv fakeEnv
#define access fakeAccess
#define F_OK 0
""" + policy + r"""
static void encodeDrain() {assert(!flushes);++drains;}
static void encodeFlush() {assert(!drains);++flushes;}
static void nmb_command_buffer_wait(int handle,int timeout) {
    assert(drains==1 && !flushes && handle && !timeout);
    ++waits;
}
struct CB {bool nativePresentation, failedLocally;};
static void issue(CB self, int _handle) {
""" + commit + r"""
}
int main(int argc,char **argv) {
    assert(argc==6 && !configReads);
    server=argv[1][0]=='1'; disable=argv[2][0]=='1'; force=argv[3][0]=='1';
    mode=argv[4][0]=='-'?nullptr:argv[4];
    const bool threaded=argv[5][0]=='1';
    assert(nxEncodeThreadEnabled()==threaded);
    mode=threaded?"1":"0"; // A late environment change cannot split one batch.
    assert(nxEncodeThreadEnabled()==threaded && configReads==1);
    for(int mask=0; mask<8; ++mask) {
        drains=flushes=waits=0;
        CB c{bool(mask&1),bool(mask&2)};
        issue(c,mask&4);
        bool present=server && c.nativePresentation;
        assert(drains==int(present));
        assert(flushes==int(!present));
        assert(waits==int(present && !c.failedLocally && (mask&4)));
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp) / "policy.cpp", Path(tmp) / "policy.exe"
            src.write_text(program, encoding="utf-8")
            subprocess.run([compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(src), "-o", str(exe)], check=True)
            for args in ("10010", "100-1", "10001", "110-0", "000-0", "001-1", "00110"):
                with self.subTest(args=args):
                    subprocess.run([str(exe), *args], check=True)

    def test_scoped_maintenance_still_requires_turnip(self):
        text = patched_lines()
        self.assertIn('dlsym(h,"tu_darwin_supports_submit_manifest")', text)
        self.assertIn("if(supportsManifest && supportsManifest()!=0)nxManifestEnabled="
                      "nmb_device_set_darwin_submit_manifest(gDevice,true);", text)


if __name__ == "__main__":
    unittest.main()
