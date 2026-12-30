#!/usr/bin/env python3
"""Host tests for the NX769J Preferences compatibility contract."""
from __future__ import annotations

import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT / "scripts/build-nx769j-settings-compat.py"))
CORE = ROOT / "package/userland/Nx769jSettingsCompatCore.h"
SOURCE = ROOT / "package/userland/Nx769jSettingsCompat.mm"


def compiler():
    for candidate in ("clang++", "g++", "c++"):
        found = shutil.which(candidate)
        if found:
            return [found]
    wsl = shutil.which("wsl")
    if wsl:
        for candidate in ("clang++", "g++"):
            probe = subprocess.run([wsl, "--exec", "sh", "-lc", f"command -v {candidate}"],
                                   capture_output=True, text=True)
            if probe.returncode == 0:
                return [wsl, "--exec", candidate]
    return None


def thin_macho():
    markers = [
        BUILD["INSTALL_NAME"].encode(),
        b"SASupport",
        b"STStorageDiskMonitor",
        b"STStorageSpace",
        b"PSGAboutDataSource",
        b"fileURLWithPath:isDirectory:",
    ]
    return (b"\xcf\xfa\xed\xfe" +
            struct.pack("<II", BUILD["CPU_TYPE_ARM64"], BUILD["CPU_SUBTYPE_ARM64E"]) +
            bytes(24) + b"\0".join(markers))


class SettingsCoreTests(unittest.TestCase):
    def test_disk_statistics_are_nonnegative_and_consistent(self):
        command = compiler()
        if command is None:
            self.skipTest("C++ compiler required")
        harness = r'''
#include "Nx769jSettingsCompatCore.h"
#include <assert.h>
#include <limits.h>
int main(void) {
  Nx769jDiskStats stats = {};
  uint64_t total = 0, available = 0;
  assert(Nx769jVolumeBytes(1048576, 512, 4096, &total, &available));
  assert(total == 4294967296ULL && available == 2097152);
  assert(!Nx769jVolumeBytes(1048576, UINT64_MAX, 4096, &total, &available));
  assert(!Nx769jVolumeBytes(UINT64_MAX, 0, 4096, &total, &available));
  assert(!Nx769jVolumeBytes(100, 10, 0, &total, &available));
  assert(Nx769jIsWritableDataFS("apfs"));
  assert(Nx769jIsWritableDataFS("hfs"));
  assert(!Nx769jIsWritableDataFS("ramfs"));
  assert(!Nx769jIsWritableDataFS(""));
  assert(!Nx769jIsWritableDataFS(NULL));
  assert(Nx769jComputeDiskStats(100, 40, 50, 20, &stats));
  assert(stats.total_bytes == 150 && stats.free_bytes == 60 &&
         stats.used_bytes == 90 && stats.system_used_bytes == 60 &&
         stats.var_used_bytes == 30);
  assert(Nx769jComputeDiskStats(100, 120, 50, 20, &stats));
  assert(stats.total_bytes == 150 && stats.free_bytes == 120 &&
         stats.used_bytes == 30);
  assert(Nx769jComputeDiskStats(0, 0, 50, 20, &stats));
  assert(!Nx769jComputeDiskStats(0, 0, 0, 0, &stats));
  assert(Nx769jSaturatingAddU64(UINT64_MAX, 2) == UINT64_MAX);
  assert(Nx769jIsMissingCapacityText(NULL));
  assert(Nx769jIsMissingCapacityText(""));
  assert(Nx769jIsMissingCapacityText("  -- "));
  assert(Nx769jIsMissingCapacityText("Zero KB"));
  assert(Nx769jIsMissingCapacityText("0 GB"));
  assert(!Nx769jIsMissingCapacityText("512 GB"));
  return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix="nx769j-settings-core-") as name:
            room = Path(name)
            source = room / "core.cpp"
            binary = room / ("core.exe" if os.name == "nt" else "core")
            source.write_text(harness, encoding="ascii")
            subprocess.run([*command, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I", str(CORE.parent), str(source), "-o", str(binary)],
                           check=True)
            subprocess.run([str(binary)], check=True, timeout=10)

    def test_storage_hooks_prefer_native_space_attribution(self):
        source = SOURCE.read_text(encoding="utf-8")
        self.assertIn('objc_getClass("SAVolumeSizer")', source)
        self.assertIn('objc_getClass("SAAppSizer")', source)
        self.assertIn("NxDispatchVolumeCompletion", source)
        self.assertIn("NxDispatchAppSizerCompletion", source)
        self.assertNotIn("bootstrap_look_up", source)
        self.assertNotIn('"com.apple.spaceattributiond"', source)
        self.assertNotIn("NxSpaceAttributionAvailable", source)
        for wrapper, fallback in (("NxSaVolumeOptions", "NxDispatchVolumeCompletion"),
                                  ("NxSaVolumeSimple", "NxDispatchVolumeCompletion"),
                                  ("NxSaSizerOptions", "NxDispatchAppSizerCompletion"),
                                  ("NxSaSizerSimple", "NxDispatchAppSizerCompletion")):
            body = source.split("static void " + wrapper + "(", 1)[1].split("}", 1)[0]
            self.assertIn(fallback, body)

    def test_runtime_source_is_preferences_only_and_bounded(self):
        source = SOURCE.read_text(encoding="utf-8")
        for marker in (
            'strcmp(Name, "Preferences") == 0',
            "class_getClassMethod",
            "class_getInstanceMethod",
            '"getDiskCapacity"',
            '"getDiskUsed"',
            '"deviceSize"',
            '"storageSpace"',
            '"SAVolumeSizer"',
            '"SAAppSizer"',
            '"SAAppSizerResults"',
            '"SAVolumeSizeInfo"',
            '"setDiskCapacity:"',
            '"setDiskUsed:"',
            '"setMountedOn:"',
            '"ramfs"',
            '"deviceName:"',
            "Nx769jComputeDiskStats",
            "instancesRespondToSelector:InitSelector",
            "memcmp(&Root.f_fsid, &Var.f_fsid",
        ):
            self.assertIn(marker, source)
        self.assertNotIn('strcmp(Name, "SpringBoard")', source)
        self.assertLess(len(source.encode()), 65536)


class SettingsBuildTests(unittest.TestCase):
    def test_macho_validation_accepts_arm64e_and_universal(self):
        thin = thin_macho()
        with tempfile.TemporaryDirectory() as name:
            room = Path(name)
            slim = room / "slim.dylib"
            slim.write_bytes(thin)
            cpu, subtype = BUILD["macho_cpu"](slim)
            self.assertEqual((cpu, subtype),
                             (BUILD["CPU_TYPE_ARM64"], BUILD["CPU_SUBTYPE_ARM64E"]))
            report = BUILD["validate_dylib"](slim)
            self.assertEqual(report["cpusubtype"], 2)

            offset = 4096
            fat = (b"\xca\xfe\xba\xbe" +
                   struct.pack(">I", 1) +
                   struct.pack(">IIIII", BUILD["CPU_TYPE_ARM64"],
                               BUILD["CPU_SUBTYPE_ARM64E"], offset, len(thin), 14) +
                   bytes(offset - 24) + thin)
            universal = room / "universal.dylib"
            universal.write_bytes(fat)
            self.assertEqual(BUILD["macho_cpu"](universal),
                             (BUILD["CPU_TYPE_ARM64"], BUILD["CPU_SUBTYPE_ARM64E"]))

    def test_plan_and_inject_contract(self):
        with tempfile.TemporaryDirectory() as name:
            room = Path(name)
            output = room / "libnx769j_settings_compat.dylib"
            recipe = BUILD["plan"](type("Args", (), {
                "source": SOURCE, "out_dylib": output,
                "sdk": "iphoneos", "deployment_target": "17.0",
            }))
            self.assertTrue(recipe["requires_kernel_exec_inject"])
            self.assertIn("-arch", recipe["command"])
            self.assertIn("arm64e", recipe["command"])
            self.assertEqual(recipe["inject_line"],
                             "; /private/var/nx769j-settings/libnx769j_settings_compat.dylib Preferences")
            self.assertEqual(recipe["data_path"], BUILD["INSTALL_NAME"])
            self.assertEqual(recipe["inject_config"], "/private/var/nx769j-settings/inject.conf")
            self.assertFalse(recipe["loading_verified"])

            inject = room / "inject.conf"
            BUILD["write_inject"](inject)
            self.assertEqual(inject.read_text(encoding="ascii"), recipe["inject_line"] + "\n")
            with self.assertRaises(ValueError):
                BUILD["write_inject"](inject)

    def test_kernel_loader_probe_requires_the_runtime_markers(self):
        with tempfile.TemporaryDirectory() as name:
            room = Path(name)
            supported = room / "kernel.macho"
            supported.write_bytes(bytes(32) + b"kern.exec_inject\0LIBRARY NAME")
            report = BUILD["validate_kernel_loader"](supported)
            self.assertEqual(report["sysctl"], "kern.exec_inject")
            self.assertEqual(report["inject_config"], "/private/var/nx769j-settings/inject.conf")

            unsupported = room / "unsupported.macho"
            unsupported.write_bytes(bytes(64))
            with self.assertRaisesRegex(ValueError, "does not expose kern.exec_inject"):
                BUILD["validate_kernel_loader"](unsupported)


if __name__ == "__main__":
    unittest.main()
