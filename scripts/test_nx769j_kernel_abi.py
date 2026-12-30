#!/usr/bin/env python3
"""Focused host checks for the NX789J-derived NX769J kernel ABI fixes."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SERIES = ROOT / "patches/xnu-12377/series"
EXEC = ROOT / "patches/xnu-12377/nx769j-exec-inject.patch"
UBC = ROOT / "patches/xnu-12377/nx769j-ubc-pac-null.patch"
DEFAULT = ROOT / "patches/xnu-12377/nx769j-exec-inject-default.patch"
UI_RENDERER = ROOT / "patches/xnu-12377/nx769j-ui-renderer-env.patch"
BGRA = SERIES.with_name("nx769j-bgra-env.patch")


def device_series():
    return [SERIES.with_name(line.strip()) for line in SERIES.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


class KernelAbiPatchTests(unittest.TestCase):
    def test_swift_assertion_line_is_bounded_to_known_24a446_sites(self):
        cc = shutil.which("clang") or shutil.which("cc")
        if not cc:
            self.skipTest("host C compiler missing")
        patch = SERIES.with_name("nx769j-boot-exit.patch").read_text(encoding="utf-8")
        code = "\n".join(s[1:] for s in patch.splitlines() if s.startswith("+"))
        helper = code[code.index("static unsigned\nnx769j_assert_line"):].split("\n#endif", 1)[0]
        stub = r"""
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
struct user64_dyld_all_image_infos { uint64_t sharedCacheSlide, sharedCacheBaseAddress; };
struct arm_saved_state { uint64_t fp; int valid; };
static struct arm_saved_state state = {0x10000, 1};
static unsigned reads, fail, absent;
static uint64_t input;
#define current_thread() 0
static struct arm_saved_state *get_user_regs(int t) { (void)t; return absent ? NULL : &state; }
#define get_saved_state_fp(s) ((s)->fp)
#define is_saved_state64(s) ((s)->valid)
static int copyin(uint64_t address, uint64_t *value, size_t size) {
    assert(address == 0x10010 && size == 8);
    ++reads;
    *value = input;
    return fail;
}
"""
        main = r"""
int main(void) {
    struct user64_dyld_all_image_infos info = {0x10000, 0x180010000ULL};
    uintptr_t frames[] = {0x181eeaf54ULL, 0x1d2c89048ULL};
#define SAMPLE(ui) nx769j_assert_line(ui, frames, 2, &info, 0)
    input = 124;
    assert(!nx769j_assert_line(64, frames, 1, &info, 0));
    assert(!nx769j_assert_line(64, frames, 2, &info, 1));
    assert(!SAMPLE(128) && !SAMPLE(1));
    ++frames[0]; assert(!SAMPLE(64)); --frames[0];
    ++info.sharedCacheBaseAddress; assert(!SAMPLE(64)); --info.sharedCacheBaseAddress;
    absent = 1; assert(!SAMPLE(64)); absent = 0;
    state.valid = 0; assert(!SAMPLE(64)); state.valid = 1;
    state.fp = 0; assert(!SAMPLE(64));
    state.fp = 0x10008; assert(!SAMPLE(64));
    state.fp = UINT64_MAX - 15; assert(!SAMPLE(64));
    assert(reads == 0);
    state.fp = 0x10000;
    fail = 1; assert(!SAMPLE(64)); fail = 0;
    assert(SAMPLE(64) == 124);
    input += 1ULL << 32; assert(!SAMPLE(64));
    frames[1] = 0x187070490ULL;
    for (input = 0; input <= 200; ++input) {
        int known = input == 88 || input == 108 || input == 139 || input == 147;
        assert(SAMPLE(128) == (known ? input : 0));
    }
    assert(reads == 204);
}
"""
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "assertion.exe"
            subprocess.run([cc, "-std=c11", "-Wall", "-Werror", "-x", "c", "-", "-o", str(exe)],
                           input=(stub + helper + main).encode(), check=True)
            subprocess.run([str(exe)], check=True)

    def test_device_series_order_is_preserved(self):
        entries = [patch.name for patch in device_series()]
        self.assertEqual(entries.count(UBC.name), 1)
        self.assertEqual(entries.count(EXEC.name), 1)
        self.assertEqual(entries.count(DEFAULT.name), 1)
        self.assertEqual(entries.count(UI_RENDERER.name), 1)
        self.assertLess(entries.index(UBC.name), entries.index(EXEC.name))
        self.assertEqual(entries.index(DEFAULT.name), entries.index(EXEC.name) + 1)
        self.assertEqual(entries.index(UI_RENDERER.name), entries.index(DEFAULT.name) + 1)
        self.assertEqual(entries.index(BGRA.name), entries.index(UI_RENDERER.name) + 1)

    def test_every_device_patch_parses(self):
        patches = device_series()
        self.assertEqual(len(set(patches)), len(patches))
        for patch in patches:
            with self.subTest(patch=patch.name):
                result = subprocess.run(
                    ["git", "apply", "--numstat", "-"], cwd=ROOT,
                    input=patch.read_bytes().replace(b"\r\n", b"\n"), capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
                self.assertTrue(result.stdout.strip(), "empty patch")

    def test_exec_inject_patch_is_minimal(self):
        text = EXEC.read_text(encoding="utf-8")
        for marker in (
            "static char exec_inject_conf[1024];",
            "SYSCTL_STRING(_kern, OID_AUTO, exec_inject, CTLFLAG_RW | CTLFLAG_LOCKED",
            '"kern.exec_inject: LIBRARY NAME... [; LIBRARY NAME...]',
            '"DYLD_INSERT_LIBRARIES="',
            "ip_ndp->ni_cnd.cn_nameptr",
            "if (size == 0 || *cursor == '\\0' || imgp->ip_ndp == NULL)",
            "ch == ' ' || ch == '\\t' || ch == '\\r' || ch == '\\n'",
            "exec_add_user_string(imgp, CAST_USER_ADDR_T(inject_env)",
            "imgp->ip_argspace -= new_ptr_size;",
            "imgp->ip_envc++;",
        ):
            self.assertIn(marker, text)
        env_entry = "imgp->ip_argspace -= new_ptr_size; /* to hold envv[] entry */"
        self.assertLess(text.index(env_entry),
                        text.index("if (exec_inject_env(imgp, inject_env"))
        for forbidden in (
            "exec_deny",
            "exec_env=",
            "loader_log_line",
            "MiniIOMobileFramebuffer",
            "Hakios",
            "redwood_",
            "XNU_PTRAUTH_DATA_PTRS_PLAIN",
        ):
            self.assertNotIn(forbidden, text)

    def test_exec_inject_default_is_wired(self):
        text = DEFAULT.read_text(encoding="utf-8")
        path = "/private/var/nx769j-settings/libnx769j_settings_compat.dylib"
        self.assertIn("static char exec_inject_conf[1024] =", text)
        self.assertIn(path, text)
        self.assertIn("Preferences", text)
        self.assertIn("kern.exec_inject remains writable", text)
        self.assertNotIn("/etc/inject.conf", text)

    def test_ui_renderer_environment_is_scoped_and_compiles(self):
        text = UI_RENDERER.read_text(encoding="utf-8")
        for marker in (
            'static const char value[] = "FORCE_SOFTWARE_RENDERER=1";',
            'sizeof("iconservicesagent") - 1',
            "if (exec_ui_renderer_env(imgp, inject_env, sizeof(inject_env)))",
            "imgp->ip_envc++;",
        ):
            self.assertIn(marker, text)
        self.assertNotIn('sizeof("SpringBoard") - 1', text)
        added = "\n".join(line[1:] for line in text.splitlines()
                           if line.startswith("+") and not line.startswith("+++"))
        start = added.index("static bool\nexec_ui_renderer_env")
        finish = added.index("\n\treturn true;", added.index("\n\tmemcpy(env, value", start))
        finish = added.index(";", finish) + 1
        function = added[start:finish] + "\n}"
        source = r'''
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
struct component { const char *cn_nameptr; uint32_t cn_namelen; };
struct nameidata { struct component ni_cnd; };
struct image_params { struct nameidata *ip_ndp; };
''' + function + r'''
static int check(const char *name, bool expected) {
    struct nameidata nd = { .ni_cnd = { name, (uint32_t)strlen(name) } };
    struct image_params image = { .ip_ndp = &nd };
    char env[64] = {0};
    bool actual = exec_ui_renderer_env(&image, env, sizeof(env));
    if (actual != expected) return 1;
    if (actual && strcmp(env, "FORCE_SOFTWARE_RENDERER=1") != 0) return 2;
    return 0;
}
int main(void) {
    if (check("SpringBoard", false)) return 10;
    if (check("iconservicesagent", true)) return 11;
    if (check("Preferences", false)) return 12;
    if (check("SpringBoard2", false)) return 13;
    struct nameidata nd = { .ni_cnd = { "iconservicesagent", 17 } };
    struct image_params image = { .ip_ndp = &nd };
    char tiny[sizeof("FORCE_SOFTWARE_RENDERER=1") - 1] = {0};
    if (exec_ui_renderer_env(&image, tiny, sizeof(tiny))) return 14;
    return 0;
}
'''
        compiler = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
        if compiler:
            with tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / ("ui-renderer.exe" if os.name == "nt" else "ui-renderer")
                subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-", "-o", str(output)],
                               input=source, text=True, check=True)
                subprocess.run([str(output)], check=True, timeout=10)
            return
        wsl = shutil.which("wsl")
        if not wsl:
            self.skipTest("Requires a host C compiler or WSL")
        output = f"/tmp/nx769j-ui-renderer-env-{os.getpid()}"
        subprocess.run([wsl, "--exec", "cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-x", "c", "-", "-o", output], input=source, text=True, check=True)
        try:
            subprocess.run([wsl, "--exec", output], check=True, timeout=10)
        finally:
            subprocess.run([wsl, "--exec", "rm", "-f", output], check=False)

    @staticmethod
    def _inject_libraries(config, program):
        cursor = 0
        libraries = []
        while cursor < len(config):
            while cursor < len(config) and config[cursor].isspace() or config[cursor] == ";":
                cursor += 1
            start = cursor
            while cursor < len(config) and not config[cursor].isspace() and config[cursor] != ";":
                cursor += 1
            library = config[start:cursor]
            matched = False
            while cursor < len(config) and config[cursor].isspace():
                cursor += 1
                start = cursor
                while cursor < len(config) and not config[cursor].isspace() and config[cursor] != ";":
                    cursor += 1
                if not matched and library and config[start:cursor] == program:
                    matched = True
            if matched:
                libraries.append(library)
        return ":".join(libraries)

    def test_exec_inject_parser_contract(self):
        config = ("; /private/var/nx769j-settings/libnx769j_settings_compat.dylib "
                  "Preferences")
        target = "/private/var/nx769j-settings/libnx769j_settings_compat.dylib"
        self.assertEqual(self._inject_libraries(config, "Preferences"), target)
        self.assertEqual(self._inject_libraries(config + "\r\n", "Preferences"), target)
        self.assertEqual(self._inject_libraries(config, "Preferences2"), "")
        self.assertEqual(self._inject_libraries(config, "SpringBoard"), "")
        self.assertEqual(self._inject_libraries("", "Preferences"), "")
        self.assertEqual(
            self._inject_libraries("; /a.dylib Preferences ; /b.dylib Preferences", "Preferences"),
            "/a.dylib:/b.dylib")

    def test_ubc_pac_null_guards(self):
        text = UBC.read_text(encoding="utf-8")
        self.assertEqual(text.count("tmp_blob.csb_csm_obj == NULL"), 1)
        self.assertEqual(text.count("tmp_blob.csb_entitlements == NULL"), 1)
        self.assertEqual(text.count("? NULL :\n+\t    ptrauth_sign_unauthenticated("), 2)
        self.assertNotIn("XNU_PTRAUTH_DATA_PTRS_PLAIN", text)

    def test_patches_apply_or_are_already_applied(self):
        tree = os.environ.get("UNIXNU_TREE")
        if not tree:
            self.skipTest("Set UNIXNU_TREE to the staged patched XNU tree")
        tree_path = Path(tree)
        if not (tree_path / "bsd/kern/kern_exec.c").is_file():
            self.fail(f"UNIXNU_TREE is not a prepared XNU tree: {tree_path}")
        # Later patches edit lines added by earlier ones. Check the complete
        # stack in a scratch directory and require an exact byte round trip.
        patches = [p for p in device_series() if p in (UBC, EXEC, DEFAULT, UI_RENDERER, BGRA)]
        originals = {name: (tree_path / "bsd/kern" / name).read_bytes()
                     for name in ("kern_exec.c", "ubc_subr.c")}
        failures = []
        for undo_first in (True, False):
            with tempfile.TemporaryDirectory() as tmp:
                kernel = Path(tmp) / "bsd/kern"
                kernel.mkdir(parents=True)
                for name, data in originals.items():
                    (kernel / name).write_bytes(data)
                try:
                    for undo in (undo_first, not undo_first):
                        for patch in (reversed(patches) if undo else patches):
                            cmd = ["git", "apply"] + (["--reverse"] if undo else [])
                            subprocess.run(cmd + ["-"], cwd=tmp, check=True, capture_output=True,
                                           input=patch.read_bytes().replace(b"\r\n", b"\n"))
                except subprocess.CalledProcessError as exc:
                    failures.append(f"{'undo' if undo else 'apply'} {patch.name}: "
                                    + exc.stderr.decode(errors="replace"))
                    continue
                for name, data in originals.items():
                    self.assertEqual((kernel / name).read_bytes(), data, name)
                return
        self.fail("ABI patch stack is neither clean nor fully applied\n" + "\n".join(failures))


if __name__ == "__main__":
    unittest.main()
