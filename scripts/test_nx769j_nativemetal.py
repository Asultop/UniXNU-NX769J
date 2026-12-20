#!/usr/bin/env python3
"""Host regressions for the pinned iOS 27 NativeMetal build and addon path."""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

DEVICE = Path(__file__).resolve().parents[1]
SCRIPTS = DEVICE / "scripts"
PINS = SCRIPTS / "data/nx769j-nativemetal.json"


def load(name):
    path = SCRIPTS / name
    spec = importlib.util.spec_from_file_location(name.replace("-", "_").replace(".py", ""), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestPinsAndPatchSeries(unittest.TestCase):
    def test_partial_series_and_modified_stamp_do_not_silently_skip(self):
        fetch = load("fetch-nx769j-nativemetal.py")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tree, patches = root / "source", root / "patches"
            tree.mkdir()
            patches.mkdir()
            subprocess.run(["git", "init", "-q", str(tree)], check=True)
            (tree / "a.txt").write_text("one\n", encoding="utf-8")
            (tree / "b.txt").write_text("two\n", encoding="utf-8")
            for number, name, old, new in [(1, "a.txt", "one", "ONE"), (2, "b.txt", "two", "TWO")]:
                (patches / f"{number}.patch").write_text(
                    f"--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-{old}\n+{new}\n", encoding="utf-8")
            (patches / "series").write_text("1.patch\n2.patch\n", encoding="utf-8")
            subprocess.run(["git", "apply", str(patches / "1.patch")], cwd=tree, check=True)
            self.assertEqual(fetch.apply_series(tree, patches), (["2.patch"], ["1.patch"]))
            self.assertEqual(fetch.apply_series(tree, patches), ([], ["1.patch", "2.patch"]))
            (tree / "a.txt").write_text("locally changed\n", encoding="utf-8")
            with self.assertRaises(subprocess.CalledProcessError):
                fetch.apply_series(tree, patches)
            self.assertEqual((tree / "a.txt").read_text(), "locally changed\n")

    def test_pins_match_device_experiment(self):
        pins = json.loads(PINS.read_text(encoding="utf-8"))
        self.assertEqual(pins["nativemetal"]["commit"], "aaaa1f9b3eea57bfb38d30433fcd37c8b524a5e9")
        self.assertEqual(pins["mesa"]["commit"], "85fda3b36405bcaea8bffc64aa4f2651dc90770d")
        self.assertEqual(pins["target"], {
            "platform": "iphoneos", "architecture": "arm64e",
            "deployment_target": "26.5", "minimum_os": "26.5"})
        self.assertEqual(pins["pac_rewriter"]["commit"], "0ae5817064e64896e2bdb1b73ec5bbce6d7d68ff")
        self.assertEqual(pins["pac_rewriter"]["sha256"],
                         "80e375d50fc85c5c07b0cd69c91d9d7bee99829e678752309445985703c6a9f9")
        self.assertEqual(len(pins["mesa_archives"]), 9)

    def test_complete_ordered_series_applies_to_pristine_source(self):
        pin = "aaaa1f9b3eea57bfb38d30433fcd37c8b524a5e9"
        source = Path(os.environ.get("NX769J_NATIVEMETAL_SOURCE",
                                    DEVICE / ".cache/nativemetal-review" / f"NativeMetal-{pin}"))
        if not source.is_dir() or not shutil.which("git"):
            self.skipTest("provide pristine NativeMetal through NX769J_NATIVEMETAL_SOURCE")
        fetch = load("fetch-nx769j-nativemetal.py")
        directory = DEVICE / "patches/nativemetal/ios27"
        patches = fetch.read_series(directory)
        names = {
            "tools/nm-gpubench/nm_gpubench.mm",
            "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm",
            "rust/backend-xnu-adreno/src/transport.rs",
            "rust/native-metal-v2-ffi/src/lib.rs",
        }
        generated = set()
        for item in patches:
            diff = item.read_text(encoding="utf-8")
            names.update(set(re.findall(r"^--- a/(.+)$", diff, re.M)) - generated)
            generated.update(re.findall(r"^--- /dev/null\n\+\+\+ b/(.+)$", diff, re.M))
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            for name in names:
                destination = root / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / name, destination)
            for item in patches:
                subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--check", str(item)],
                               cwd=root, check=True)
                subprocess.run(["git", "-c", "core.autocrlf=false", "apply", str(item)],
                               cwd=root, check=True)
            probe = (root / "tools/nm-gpubench/nm_gpubench.mm").read_text(encoding="utf-8")
            plugin = (root / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm").read_text(encoding="utf-8")
            self.assertIn("MTLCreateSystemDefaultDevice()", probe)
            self.assertIn("nxClaimBoot()", probe)
            self.assertIn("nxMemlimit()", probe)
            self.assertNotIn("NXNM_FACTORY", probe)
            self.assertNotIn("loadAndReturnError", probe)
            self.assertIn("if (!nx_client_enabled()) return nil;", plugin)
            self.assertTrue('strcmp(name, "@ios-apps") != 0' in plugin, "Missing opt-in application selector")
            self.assertIn('strstr(path + length, ".app/")', plugin)
            self.assertIn("WebContentExtension.appex", plugin)
            # Verify the real composed series, whose later patches change the
            # reverse context of early probe patches.
            # First invocation records an already patched snapshot if needed.
            # Rebuild in a second fixture through the production entry point.
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            for name in names:
                destination = root / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / name, destination)
            applied, skipped = fetch.apply_series(root, directory)
            self.assertEqual(len(applied), len(patches))
            self.assertEqual(skipped, [])
            before = {name: (root / name).read_bytes() for name in names | generated}
            applied, skipped = fetch.apply_series(root, directory)
            self.assertEqual(applied, [])
            self.assertEqual(len(skipped), len(patches))
            self.assertEqual(before, {name: (root / name).read_bytes() for name in names | generated})

    def test_patches_target_expected_upstream_paths(self):
        fetch = load("fetch-nx769j-nativemetal.py")
        patches = fetch.read_series(DEVICE / "patches/nativemetal/ios27")
        paths = [p.name for p in patches]
        self.assertEqual(paths[:15], [
            "0001-ios27-arm64-adaptation.patch",
            "0002-probe-console-output.patch",
            "0003-ios-xnu-backend.patch",
            "0004-ios27-metal-validation.patch",
            "0005-ios27-metal-clients.patch",
            "0006-ios27-app-clients.patch",
            "0007-ios27-metal-compute.patch",
            "0008-ios27-system-apps.patch",
            "0009-ios27-settings-smoke.patch",
            "0010-ios27-settings-result.patch",
            "0011-ios27-surface-validation.patch",
            "0012-ios27-exact-linear-store.patch",
            "0013-ios27-surface-before-ui.patch",
            "0014-ios27-settings-timing.patch",
            "0015-ios27-system-archives.patch",
        ])
        self.assertEqual([name[:4] for name in paths], [f"{i:04d}" for i in range(1, len(paths)+1)])
        self.assertIn("/dev/console", patches[1].read_text(encoding="utf-8"))
        self.assertIn("nx_client_enabled", patches[4].read_text(encoding="utf-8"))
        self.assertIn('strcmp(name, "@ios-apps")', patches[5].read_text(encoding="utf-8"))
        self.assertIn('kernel void nx_fill', patches[6].read_text(encoding="utf-8"))
        settings_timing = patches[13].read_text(encoding="utf-8")
        self.assertIn("ui-stage=sbs-return", settings_timing)
        self.assertIn("ui-monitor second=", settings_timing)
        self.assertIn("for (int second=0; second<30; ++second)", settings_timing)


class TestNativeMetalBuildAndPackaging(unittest.TestCase):
    def test_surface_readback_catches_pixels_row_padding_and_tail(self):
        text = (DEVICE / "patches/nativemetal/ios27/0011-ios27-surface-validation.patch").read_text()
        added = "\n".join(line[1:] for line in text.splitlines()
                          if line.startswith("+") and not line.startswith("+++"))
        begin = added.index("    unsigned wrong=0,padding=0;")
        end = added.index("    IOSurfaceRef looked=", begin)
        checks = added[begin:end]
        compiler = shutil.which("clang++") or shutil.which("c++")
        if not compiler:
            self.skipTest("C++ compiler is unavailable")
        source = r'''
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <utility>
constexpr size_t width=63,height=47,stride=320,allocation=16384;
constexpr uint32_t poison=0xa5a5a5a5u,expected=0xff4080bfu;
constexpr unsigned kIOSurfaceLockReadOnly=1;
uint32_t data[allocation/4];
void *surface=nullptr;
int IOSurfaceLock(void *,unsigned,void *) { return 0; }
void *IOSurfaceGetBaseAddress(void *) { return data; }
int IOSurfaceUnlock(void *,unsigned,void *) { return 0; }
void fail(const char *) { assert(false); }
std::pair<unsigned,unsigned> check() {
    uint32_t *base=nullptr;
''' + checks + r'''
    return {wrong,padding};
}
int main() {
    std::fill(data,data+allocation/4,poison);
    for(size_t y=0;y<height;++y) for(size_t x=0;x<width;++x) data[y*stride/4+x]=expected;
    assert((check()==std::pair<unsigned,unsigned>(0,0)));
    data[0]^=1;
    assert((check()==std::pair<unsigned,unsigned>(1,0)));
    data[width]^=1;
    assert((check()==std::pair<unsigned,unsigned>(1,1)));
    data[allocation/4-1]^=1;
    assert((check()==std::pair<unsigned,unsigned>(1,2)));
}
'''
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "surface-check.exe"
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Werror", "-x", "c++", "-", "-o", str(binary)],
                           input=source, text=True, check=True)
            subprocess.run([str(binary)], check=True)

    def test_settings_marker_and_launch_flag_are_opt_in(self):
        import plistlib
        import struct
        import zlib
        packer = load("make-nx769j-gpu-addon.py")
        entitlements = plistlib.loads((DEVICE / "patches/nativemetal/ios27/nmgpubench.entitlements").read_bytes())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "NativeAdrenoMetal.bundle"
            (bundle / "_CodeSignature").mkdir(parents=True)
            (bundle / "NativeAdrenoMetal").write_bytes(b"plugin")
            (bundle / "_CodeSignature/CodeResources").write_bytes(b"seal")
            (root / "vktest").write_bytes(b"probe")
            (bundle / "Info.plist").write_bytes(plistlib.dumps(dict(
                CFBundleName="NativeAdrenoMetal", CFBundleExecutable="NativeAdrenoMetal",
                NSPrincipalClass="NativeAdrenoMetalDevice", MetalPluginClassName="NativeAdrenoMetalDevice")))

            def packed(open_settings):
                with patch.object(packer.subprocess, "run"), patch.object(packer, "verify_packed_files"), \
                        patch.object(packer.subprocess, "check_output", side_effect=[
                            "arm64e", "arm64e", plistlib.dumps(entitlements)]):
                    body, count, _ = packer.native_metal_v2_files(root, open_settings=open_settings)
                entries = {}
                offset = 0
                for _ in range(count):
                    length, mode, size, compressed = struct.unpack_from("<IIQQ", body, offset)
                    offset += 24
                    name = body[offset:offset + length - 1].decode()
                    offset += (length + 7) & ~7
                    entries[name] = zlib.decompress(body[offset:offset + compressed])
                    offset += (compressed + 7) & ~7
                return entries

            default, enabled = packed(False), packed(True)
            marker = "addons/NativeAdrenoMetal.ui-test"
            job = "daemons/org.unixnu.nx769j.vktest.plist"
            self.assertNotIn(marker, default)
            self.assertEqual(enabled[marker], b"Settings\n")
            self.assertNotIn("NXNM_OPEN_SETTINGS", plistlib.loads(default[job])["EnvironmentVariables"])
            self.assertEqual(plistlib.loads(enabled[job])["EnvironmentVariables"]["NXNM_OPEN_SETTINGS"], "1")
            entitlements.pop("com.apple.springboard.launchapplications")
            with self.assertRaisesRegex(SystemExit, "missing application-launch entitlement"):
                packed(True)

    def test_binary_audit_requires_real_backend_imports_and_exports(self):
        build = load("build-nx769j-nativemetal-ios27.py")
        imports = "U _IOServiceOpen\nU _IOConnectCallStructMethod\n"
        exports = "T _nm_v2_device_create\nT _nm_pm4_a740_emit_batch_inprocess_borrowed\n"
        with patch.object(build.subprocess, "check_output", side_effect=[imports, exports]):
            self.assertEqual(len(build.audit_plugin_binary(Path("plugin"))["iokit_imports"]), 2)
        for missing in ("_IOServiceOpen", "_IOConnectCallStructMethod", "_nm_v2_device_create",
                        "_nm_pm4_a740_emit_batch_inprocess_borrowed"):
            with self.subTest(missing=missing):
                # A longer symbol containing the required name is insufficient.
                with patch.object(build.subprocess, "check_output", side_effect=[
                        imports.replace(missing, missing + "_mock"),
                        exports.replace(missing, missing + "_mock")]):
                    with self.assertRaisesRegex(SystemExit, "missing hardware backend symbols"):
                        build.audit_plugin_binary(Path("plugin"))

    def test_arm64e_targets_pac_and_architecture_checks(self):
        build = load("build-nx769j-nativemetal-ios27.py")
        target = {"architecture": "arm64e", "platform": "iphoneos", "deployment_target": "26.5"}
        self.assertEqual(build.rust_target_triple(target), "arm64e-apple-ios")
        self.assertEqual(build.target_triple(target), "arm64e-apple-ios26.5")
        with self.assertRaises(SystemExit):
            build.rust_target_triple(dict(target, architecture="x86_64"))
        self.assertEqual(build.PAC_RENAMES["_pthread_create"], "_nmb_pac_pthread_create")
        self.assertEqual(build.PAC_RENAMES["_dlsym"], "_nmb_pac_dlsym")
        with patch.object(build.subprocess, "check_output", return_value="arm64"):
            with self.assertRaisesRegex(SystemExit, "expected arm64e"):
                build.audit_architecture(Path("/fake/arm64.a"), target)
        with patch.object(build.subprocess, "check_output", return_value="arm64e"):
            build.audit_architecture(Path("/fake/arm64e.a"), target)

    def test_native_client_lists_are_bounded_and_exact(self):
        packer = load("make-nx769j-gpu-addon.py")
        self.assertEqual(packer.native_metal_clients(), ["vktest"])
        self.assertEqual(packer.native_metal_clients("Foo,Bar,vktest,Foo"), ["vktest", "Foo", "Bar"])
        self.assertEqual(packer.native_metal_clients("@ios-apps"), ["vktest", "@ios-apps"])
        self.assertEqual(packer.native_metal_clients("*"), ["*"])
        clients_patch = (DEVICE / "patches/nativemetal/ios27/0006-ios27-app-clients.patch").read_text(encoding="utf-8")
        self.assertIn('strcmp(name, "*") == 0', clients_patch)
        self.assertEqual(packer.native_metal_clients(
            "backboardd,SpringBoard,WidgetRenderer_Default,WidgetRenderer_Home,@ios-apps"),
            ["vktest", "backboardd", "SpringBoard", "WidgetRenderer_Default",
             "WidgetRenderer_Home", "@ios-apps"])
        for bad in ("", "one,,two", "Foo/Bar", "foo\nbar", " "):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                packer.native_metal_clients(bad)
        with self.assertRaises(ValueError):
            packer.native_metal_clients(",".join("x" + str(i) * 254 for i in range(5)))

    def test_probe_budget_is_process_local_and_fatal(self):
        import plistlib
        directory = DEVICE / "patches/nativemetal/ios27"
        entitlements = plistlib.loads((directory / "nmgpubench.entitlements").read_bytes())
        self.assertTrue(entitlements["com.apple.private.memorystatus"])
        self.assertNotIn("com.apple.private.security.no-sandbox", entitlements)
        patch = (directory / "0004-ios27-metal-validation.patch").read_text(encoding="utf-8")
        self.assertIn("setLimits = 7, getLimits = 8", patch)
        self.assertIn("control(setLimits, getpid(), 0, &wanted, sizeof(wanted))", patch)
        self.assertIn("control(getLimits, getpid(), 0, &after, sizeof(after))", patch)
        self.assertIn("wanted{budget, fatal, budget, fatal}", patch)
        self.assertIn("O_EXCL | O_NOFOLLOW", patch)
        self.assertNotIn("sandbox_extension", patch)

    def test_link_and_probe_flags_are_iokit_only_on_bundle(self):
        build = load("build-nx769j-nativemetal-ios27.py")
        target = {"architecture": "arm64e", "deployment_target": "26.5", "minimum_os": "26.5"}
        probe = build.probe_command("clang++", "/sdk", target, Path("/src/probe.mm"), Path("/out/vktest"))
        self.assertNotIn("IOKit", probe)
        self.assertIn("IOSurface", probe)
        mesa = [Path("/mesa/libnir.a")]
        link = build.link_command("clang++", "/sdk", target, Path("/obj/plugin.o"),
                                  Path("/obj/rust.a"), Path("/obj/pm4.a"), Path("/obj/air.a"),
                                  mesa, Path("/bundle/plugin"), Path("/obj/pac.o"), Path("/obj/link.map"))
        self.assertIn("IOKit", link)
        self.assertIn("-Wl,-map," + str(Path("/obj/link.map")), link)
        for framework in ("Foundation", "Metal", "IOSurface"):
            self.assertIn(framework, link)


if __name__ == "__main__":
    unittest.main()
