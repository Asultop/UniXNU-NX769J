#!/usr/bin/env python3
"""Check native AppleKeyStoreState integration and the historical board patch."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / "package/KeyStoreBoard.cpp"
PATCH = ROOT / "patches/drivers/AppleKeyStoreState/nx769j-ios-user-bag.patch"
SELECTORS = ROOT / "patches/drivers/AppleKeyStoreState/nx769j-ios-aks-selectors.patch"
BUILDER = ROOT / "scripts/build-nx769j-keystore.py"
DESKTOP = ROOT / "patches/xnu-12377/nx769j-resident-desktop.patch"
LEGACY = Path(r"D:\Unixnu-build\out\ios27\core\out\nx769j\ios-27.0.1-24A446\nx769j_ios27\tree\drivers\AppleKeyStoreState\NativeKeyStoreEvents.cpp")
TREE = os.environ.get("NX769J_AKS_TREE")
CURRENT = Path(os.environ.get("NX769J_AKS_SOURCE",
               str(Path(TREE)/"drivers/AppleKeyStoreState/NativeKeyStoreEvents.cpp") if TREE else str(LEGACY)))
PINNED = Path(os.environ.get("NX769J_AKS_LEGACY_SOURCE", str(LEGACY)))


class KeyStoreBoardTests(unittest.TestCase):
    def test_board_supplies_wrapping_identity(self):
        text = BOARD.read_text(encoding="utf-8")
        self.assertIn('unique-chip-id', text)
        self.assertIn("native_aks_device_id(uint8_t *out, size_t capacity)", text)
        self.assertNotIn("size_t native_aks_device_id(uint8_t *, size_t) { return 0; }", text)
        self.assertIn("{'N', 'X', '7', '6', '9', 'J', 'A', 'K'}", text)

    def test_builder_rebuilds_patched_state_object(self):
        text = BUILDER.read_text(encoding="utf-8")
        self.assertIn("nx769j-ios-user-bag.patch", text)
        self.assertIn("nx769j-ios-aks-selectors.patch", text)
        self.assertIn("rebuild_state_object", text)
        self.assertIn("NativeKeyStoreEvents.o", text)
        self.assertIn("-Wno-missing-designated-field-initializers", text)

    @unittest.skipUnless(TREE, "provide the prepared 24A446 tree with NX769J_AKS_TREE")
    def test_current_catalog_is_used_without_patches(self):
        # Load only the builder functions. Never run the archive writer in the live tree.
        check = r'''
import json, runpy, sys, tempfile
from pathlib import Path
tree, builder = map(Path, sys.argv[1:])
sys.path.insert(0, str(tree/'scripts'))
m = runpy.run_path(str(builder))
select = m['state_object']
component = tree/'drivers/AppleKeyStoreState/NativeKeyStoreEvents.cpp'
obj = tree/'build/apple-key-store-state/NativeKeyStoreEvents.o'
assert m['state_revision'](component) == '2051df32'
with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp)
    select.__globals__.update(OUT=out, STATE_SOURCE_CANDIDATES=(component,))
    assert select({}, obj) == obj
    assert 'no overlays' in (out/'aks-patch.log').read_text()
    assert not (out/'apple-key-store-state').exists()
    stale = out/'NativeKeyStoreEvents.o'
    (out/'compile-command.json').write_text('[]')
    try:
        select({}, stale)
    except SystemExit as exc:
        assert 'compilation mismatch' in str(exc)
    else:
        raise AssertionError('accepted unrelated compile recipe')
    changed = out/'NativeKeyStoreEvents.cpp'
    changed.write_bytes(component.read_bytes() + b'\n')
    try:
        m['state_revision'](changed)
    except SystemExit as exc:
        assert 'Unreviewed' in str(exc)
    else:
        raise AssertionError('accepted changed source')
'''
        env = dict(os.environ, UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0')
        subprocess.run([sys.executable, '-B', '-c', check, Path(TREE).resolve(), BUILDER],
                       env=env, check=True)

    def test_native_optional_hooks_defer_to_platform_defaults(self):
        compiler = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not compiler or not CURRENT.is_file():
            self.skipTest('provide the merged AppleKeyStoreState source and a C++ compiler')
        src = CURRENT.read_text(encoding='utf-8')
        if 'kSelChangeSecretEpilogueIos' not in src:
            self.skipTest('provide the merged AppleKeyStoreState source with NX769J_AKS_SOURCE')
        for token in ('kSelRemotePeerGetState = 57', 'kSelSeSupportInRmIsSet = 107',
                      'kSelGetConfiguration = 31', 'kSelLockDeviceNow = 32'):
            self.assertIn(token, src)
        hooks = BOARD.read_text(encoding='utf-8').split('#if defined(NX769J_AKS_CATALOG_HOOKS)\n', 1)[1]
        hooks = hooks.split('#endif', 1)[0]
        self.assertIn('native_aks_call_detail(uint32_t, uint32_t, uint64_t, int32_t) {}', hooks)
        decisions = []
        for name in ('perUserNotFoundEnabled', 'softScreenLockEnabled'):
            decision = re.search(r'^bool ' + name + r'\(\) \{.*?^\}', src, re.M | re.S)
            self.assertIsNotNone(decision)
            decisions.append(decision.group())
        code = '#include <cstdint>\nextern "C" {\n' + hooks + '}\n' + '\n'.join(decisions) + r'''
int main() {
    if (native_aks_per_user_not_found() != -1 || native_aks_soft_screen_lock() != -1) return 1;
    return perUserNotFoundEnabled() != bool(XNU_TARGET_OS_OSX) ||
           softScreenLockEnabled() != bool(XNU_TARGET_OS_OSX);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'defaults.exe'
            for desktop in (0, 1):
                subprocess.run([compiler, '-std=c++17', '-x', 'c++', '-',
                                f'-DXNU_TARGET_OS_OSX={desktop}', '-o', exe],
                               input=code, text=True, check=True)
                subprocess.run([exe], check=True)

    def test_user_bag_patch_returns_device_state(self):
        patch = PATCH.read_text(encoding="utf-8")
        self.assertIn("iOS user bags use negative uid handles such as -501", patch)
        added = "\n".join(line[1:] for line in patch.splitlines()
                         if line.startswith("+") and not line.startswith("+++"))
        self.assertNotIn("kAksNotFound", added)
        if not PINNED.is_file() or not (shutil.which("git") or shutil.which("patch")):
            self.skipTest("pinned AppleKeyStoreState source or a patch tool is unavailable")
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            source = work / "NativeKeyStoreEvents.cpp"
            source.write_bytes(PINNED.read_bytes().replace(b"\r\n", b"\n"))
            applied = subprocess.run(["git", "apply", str(PATCH)],
                                     cwd=work, capture_output=True, text=True)
            if applied.returncode:
                applied = subprocess.run(["patch", "--batch", "--forward", "-p1", "-i", str(PATCH)],
                                         cwd=work, capture_output=True, text=True)
            self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
            patched = source.read_text(encoding="utf-8")
            self.assertNotIn("(int32_t)args->scalarInput[0] < -3", patched)
            self.assertIn("unlocked device-state DER", patched)
            applied = subprocess.run(["git", "apply", str(SELECTORS)],
                                     cwd=work, capture_output=True, text=True)
            if applied.returncode:
                applied = subprocess.run(["patch", "--batch", "--forward", "-p1", "-i", str(SELECTORS)],
                                         cwd=work, capture_output=True, text=True)
            self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
            patched = source.read_text(encoding="utf-8")
            self.assertIn("kSelSepSupportIsSet = 107", patched)
            self.assertIn("native_aks_encode_configuration", patched)
            self.assertIn("kSelRemotePeer", patched)
            self.assertIn("kIOReturnNotReady", patched)

            compiler = shutil.which("c++") or shutil.which("clang++")
            if compiler:
                start = patched.index("IOReturn writeOutput(")
                end = patched.index("IOReturn wrapKey(", start)
                fixture = r'''
#include <cstdint>
#include <cstddef>
#include <cassert>
using IOReturn = int;
using IOByteCount = size_t;
enum { kIOReturnSuccess, kIOReturnNoSpace, kIOReturnIOError, kIODirectionIn };
struct Output {
    int begin=0, finish=0, wired=0, calls=0;
    size_t written=4;
    size_t getLength(){return 4;}
    int prepare(int d){assert(d==kIODirectionIn && !wired); wired=!begin;return begin;}
    size_t writeBytes(int,const void*,size_t){assert(wired);++calls;return written;}
    int complete(int d){assert(wired && d==kIODirectionIn);wired=0;return finish;}
};
struct IOExternalMethodArguments {
    Output *structureOutputDescriptor;
    unsigned structureOutputDescriptorSize;
    void *structureOutput;
    unsigned structureOutputSize;
};
''' + patched[start:end] + r'''
int main(){
    Output o;
    IOExternalMethodArguments a{&o, 0, nullptr, 0};
    uint8_t b[5]={};
    assert(writeOutput(&a,b,5)==kIOReturnNoSpace && !o.calls);
    o.begin=7;
    assert(writeOutput(&a,b,4)==7 && !o.calls && !o.wired);
    o.begin=0; o.written=3;
    assert(writeOutput(&a,b,4)==kIOReturnIOError && !o.wired);
    o.written=4; o.finish=8;
    assert(writeOutput(&a,b,4)==8 && !o.wired && !a.structureOutputDescriptorSize);
    o.finish=0;
    assert(writeOutput(&a,b,4)==0 && !o.wired && a.structureOutputDescriptorSize==4);
}
'''
                exe = work / "descriptor.exe"
                subprocess.run([compiler, "-std=c++17", "-x", "c++", "-", "-o", str(exe)],
                               input=fixture, text=True, check=True)
                subprocess.run([str(exe)], check=True)

    def test_resident_disabled_jobs_and_log_newline(self):
        text = DESKTOP.read_text(encoding="utf-8")
        for label in (
            "com.apple.driverkitd",
            "com.apple.locationd",
            "com.apple.geod",
            "com.apple.fileindexerd",
            "com.apple.CommCenter",
            "com.apple.nfcd",
        ):
            self.assertIn(label, text)
        self.assertIn('printf("NX769J disabled.plist error=%d\\n",disabled_error);', text)
        self.assertNotIn('error=%d\\\\n', text)
        self.assertNotIn("com.apple.securityd", text)
        self.assertNotIn("ClockPosterExtension", text)


if __name__ == "__main__":
    unittest.main()
