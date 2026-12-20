"""Exercise the actual kern_exec.c SDR hunk with a bounded exec string buffer."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1] / "patches/xnu-12377/nx769j-bgra-env.patch"

PRELUDE = r"""
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define EXECUTABLE_KEY "executable_path="
#define BB EXECUTABLE_KEY "/usr/libexec/backboardd"
#define TRUE 1
#define UIO_SYSSPACE 2
#define CAST_USER_ADDR_T(p) ((uintptr_t)(p))

struct image_params {
    const char *ip_strings;
    int ip_argspace, ip_envc;
    char strings[512];
    size_t used;
};
static int selected_mode, parsed, fail_index;

static int PE_parse_boot_argn(const char *name, uint32_t *value, size_t size) {
    assert(!strcmp(name, "dpu-scanout") && size == sizeof(*value));
    ++parsed;
    if (selected_mode < 0) return 0;
    *value = selected_mode;
    return 1;
}

static int exec_add_user_string(struct image_params *imgp, uintptr_t addr, int seg, int charge) {
    const char *s = (const char *)addr;
    int bytes = (int)strlen(s) + 1;
    assert(seg == UIO_SYSSPACE && charge);
    if (imgp->ip_envc == fail_index) return EFAULT;
    if (bytes > imgp->ip_argspace) return E2BIG;
    assert(imgp->used + bytes <= sizeof(imgp->strings));
    memcpy(imgp->strings + imgp->used, s, bytes);
    imgp->ip_argspace -= bytes;
    imgp->used += bytes;
    return 0;
}

static int inject(struct image_params *imgp, int new_ptr_size) {
    int error = 0;
"""

POSTLUDE = r"""
bad:
    return error;
}

int main(void) {
    static const char options[] = "CA_DISABLE_FRAMEBUFFER_COMPRESSION=1\0"
        "CA_DISPLAY_EDR_HEADROOM=1\0CA_FRAMEBUFFER_EDR_HEADROOM=1\0"
        "CA_FP16_MIN_HEADROOM=1e30\0CA_ALLOW_EDR_MIRRORING=0\0"
        "CA_USE_IOMFB_EDRFACTOR=0\0CA_FORCE_FP16_FRAMEBUFFER=0";
    const char *paths[] = {NULL, "", EXECUTABLE_KEY "/tmp/backboardd",
        BB "Helper", EXECUTABLE_KEY "/System/Library/CoreServices/SpringBoard.app/SpringBoard",
        EXECUTABLE_KEY "/usr/libexec/iconservicesagent"};
    fail_index = -1;
    selected_mode = 2;
    for (size_t i = 0; i < sizeof(paths) / sizeof(paths[0]); ++i) {
        struct image_params p = {.ip_strings = paths[i], .ip_argspace = 512};
        assert(inject(&p, 8) == 0 && !parsed && p.ip_argspace == 512 && !p.ip_envc && !p.used);
    }
    for (selected_mode = -1; selected_mode <= 3; ++selected_mode) {
        if (selected_mode == 2) continue;
        struct image_params p = {.ip_strings = BB, .ip_argspace = 512};
        assert(inject(&p, 8) == 0 && p.ip_argspace == 512 && !p.ip_envc && !p.used);
    }
    assert(parsed == 4);
    selected_mode = 2;
    for (int width = 4; width <= 8; width += 4) {
        const int needed = (int)sizeof(options) + 7 * width;
        struct image_params p = {.ip_strings = BB, .ip_argspace = needed};
        assert(inject(&p, width) == 0 && p.ip_argspace == 0 && p.ip_envc == 7);
        assert(p.used == sizeof(options) && !memcmp(p.strings, options, sizeof(options)));
        for (int n = 0; n < needed; ++n) {
            struct image_params short_args = {.ip_strings = BB, .ip_argspace = n};
            assert(inject(&short_args, width) == E2BIG);
            assert(short_args.ip_argspace >= 0 && short_args.ip_envc < 7);
        }
    }
    for (fail_index = 0; fail_index < 7; ++fail_index) {
        struct image_params p = {.ip_strings = BB, .ip_argspace = 512};
        assert(inject(&p, 8) == EFAULT && p.ip_envc == fail_index);
    }
    return 0;
}
"""


class BackboardEnvironment(unittest.TestCase):
    def test_before_inherited_environment(self):
        patch = PATCH.read_text(encoding="utf-8")
        self.assertEqual(patch.count("@@ -"), 1)
        self.assertIn("ip_envc = 0;", patch)
        self.assertLess(patch.index("ip_envc = 0;"), patch.index("CA_FORCE_FP16_FRAMEBUFFER"))
        self.assertLess(patch.index("CA_FORCE_FP16_FRAMEBUFFER"), patch.index("while (envv != 0LL)"))
        self.assertFalse(any(line.startswith("-") and not line.startswith("--- ")
                             for line in patch.splitlines()))

    def test_kernel_hunk(self):
        compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not compiler:
            self.skipTest("host C compiler required")
        code = "\n".join(line[1:] for line in PATCH.read_text(encoding="utf-8").splitlines()
                         if line.startswith("+") and not line.startswith("+++"))
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp) / "exec.c", Path(tmp) / "exec-test.exe"
            src.write_text(PRELUDE + code + POSTLUDE, encoding="utf-8")
            subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
                            str(src), "-o", str(exe)], check=True)
            result = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
            self.assertEqual(result.stdout.count("backboardd SDR environment requested"), 2)


if __name__ == "__main__":
    unittest.main()
