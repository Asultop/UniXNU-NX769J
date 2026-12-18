#!/usr/bin/env python3
"""Host checks for the NX769J Recovery initrd and TWRP module layer."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
HEADER = ROOT / "firmware/Platforms/ZTE/nx769jPkg/Drivers/Nx769jRecoveryFatDxe/RecoveryInitrd.h"
TWRP_NAME = "TWRPNX769J.img"
TWRP_SHA256 = "cbd81f25fa8b6746e26eb2eaf5deec9a13ab1e08965b18fda867cc601030df6b"
TWRP_SIZE = 100 << 20
TWRP_BYTES = 48_973_166
TWRP_CRC = 0x209F0DD8
TWRP_IMAGE_CANDIDATES = (
    Path(os.environ.get("NX769J_TWRP_IMAGE", "")),
    Path(r"D:\FastBOOT\NX769J\twrp\TWRPNX769J.img"),
    ROOT / "out/ufs-r20/twrp/TWRPNX769J.img",
)
WRONG_RECOVERY = ROOT / "out/twrp-a15-20260101/recovery.img"
TWRP_CPIO_CANDIDATES = (
    ROOT / "out/ufs-r20/twrp/nx/original.cpio",
    ROOT / "out/twrp-original.cpio",
)
GENERIC_MODULES = ROOT / "3rds/recovery_device_tree_NX769J/prebuilt/NX769J/vendor/lib/modules/1.1"
LZ4_MAGIC = b"\x02\x21\x4c\x18"
CPIO_MAGIC = b"070701"
VERSION_RECORD_SIZE = 64


def first_existing(paths):
    for path in paths:
        if path and path.is_file():
            return path
    return None


def first_twrp_image():
    image = first_existing(TWRP_IMAGE_CANDIDATES)
    if image is None:
        return None
    if image.name != TWRP_NAME:
        raise AssertionError(f"TWRP image must be named {TWRP_NAME}: {image}")
    if image.stat().st_size != TWRP_SIZE:
        raise AssertionError(f"wrong TWRP image size: {image.stat().st_size}")
    if hashlib.sha256(image.read_bytes()).hexdigest() != TWRP_SHA256:
        raise AssertionError(f"wrong TWRP image bytes: {image}")
    return image


def parse_header_number(text: str, name: str) -> int:
    match = re.search(rf"#define\s+{re.escape(name)}\s+(0x[0-9A-Fa-f]+|\d+)U?", text)
    if not match:
        raise AssertionError(f"missing {name}")
    return int(match.group(1), 0)


def parse_android_header(blob: bytes) -> dict[str, int]:
    if blob[:8] != b"ANDROID!":
        raise AssertionError("not an Android boot image")
    kernel, ramdisk, os_version, header_size = struct.unpack_from("<4I", blob, 8)
    return {
        "kernel": kernel,
        "ramdisk": ramdisk,
        "os_version": os_version,
        "header_size": header_size,
        "header_version": struct.unpack_from("<I", blob, 40)[0],
    }


def iter_legacy_lz4_blocks(blob: bytes):
    if blob[:4] != LZ4_MAGIC:
        raise AssertionError("not a legacy LZ4 stream")
    offset = 4
    while offset + 4 <= len(blob):
        raw_size = struct.unpack_from("<I", blob, offset)[0]
        offset += 4
        size = raw_size & 0x7FFFFFFF
        if size == 0:
            return
        if size > len(blob) - offset:
            raise AssertionError("truncated LZ4 block")
        yield bool(raw_size & 0x80000000), blob[offset:offset + size]
        offset += size
    if offset != len(blob):
        raise AssertionError("partial LZ4 block")


def parse_newc(blob: bytes) -> dict[str, bytes]:
    entries: dict[str, bytes] = {}
    offset = 0
    while offset + 110 <= len(blob):
        if blob[offset:offset + 6] != CPIO_MAGIC:
            next_offset = blob.find(CPIO_MAGIC, offset + 1)
            if next_offset < 0:
                break
            offset = next_offset
            continue
        fields = []
        try:
            fields = [int(blob[offset + 6 + index * 8:offset + 14 + index * 8], 16)
                      for index in range(13)]
        except ValueError:
            offset += 1
            continue
        name_size, file_size = fields[11], fields[6]
        if not 0 < name_size <= 4096 or file_size < 0 or file_size > len(blob):
            offset += 1
            continue
        name_end = offset + 110 + name_size
        if name_end > len(blob):
            break
        name = blob[offset + 110:name_end - 1].decode("utf-8", "replace")
        data_start = (name_end + 3) & ~3
        data_end = data_start + file_size
        if data_end > len(blob):
            break
        entries[name] = blob[data_start:data_end]
        offset = (data_end + 3) & ~3
        if name == "TRAILER!!!":
            break
    return entries


def elf_versions(blob: bytes) -> dict[str, int]:
    if len(blob) < 64 or blob[:4] != b"\x7fELF" or blob[4] != 2 or blob[5] != 1:
        return {}
    section_offset = struct.unpack_from("<Q", blob, 40)[0]
    section_size, section_count, string_index = struct.unpack_from("<HHH", blob, 58)
    if section_size < 64 or section_count == 0:
        return {}
    if section_offset + section_size * section_count > len(blob):
        return {}

    def section(index: int) -> tuple[int, int, int, int]:
        base = section_offset + index * section_size
        return struct.unpack_from("<IIQQQQIIQQ", blob, base)

    if string_index >= section_count:
        return {}
    _, _, _, _, string_offset, string_size, *_ = section(string_index)
    strings = blob[string_offset:string_offset + string_size]
    for index in range(section_count):
        name_offset, _, _, _, offset, size, *_ = section(index)
        name_end = strings.find(b"\0", name_offset)
        name = strings[name_offset:name_end if name_end >= 0 else len(strings)]
        if name != b"__versions":
            continue
        result = {}
        for at in range(0, size - (size % VERSION_RECORD_SIZE), VERSION_RECORD_SIZE):
            record = blob[offset + at:offset + at + VERSION_RECORD_SIZE]
            crc = struct.unpack_from("<Q", record)[0]
            symbol = record[8:].split(b"\0", 1)[0].decode("ascii", "replace")
            result[symbol] = crc
        return result
    return {}


class RecoveryInitrdTests(unittest.TestCase):
    def test_source_contract(self):
        text = HEADER.read_text(encoding="utf-8")
        self.assertEqual(parse_header_number(text, "NX_TWRP_BYTES"), 48_973_166)
        self.assertEqual(parse_header_number(text, "NX_TWRP_CRC"), 0x209F0DD8)
        self.assertIn("Limit = Bytes - NX_TWRP_BYTES", text)
        self.assertIn("Bytes > 80U * 1024 * 1024", text)
        self.assertIn("TWRPNX769J.img", text)
        self.assertIn("NxAndroidReason", text)
        self.assertEqual(text.count("NX_RECOVERY_BOOT_GUID"), 0)

    def test_real_android_image_and_legacy_stream(self):
        image = first_twrp_image()
        if image is None:
            self.skipTest("NX769J TWRP image is not available")
        blob = image.read_bytes()
        header = parse_android_header(blob)
        self.assertEqual(header["kernel"], 0)
        self.assertEqual(header["header_version"], 4)
        self.assertEqual(header["header_size"], 1584)
        self.assertEqual(header["ramdisk"], TWRP_BYTES)
        ramdisk = blob[4096:4096 + header["ramdisk"]]
        self.assertEqual(ramdisk[:4], LZ4_MAGIC)
        self.assertEqual(zlib.crc32(ramdisk) & 0xFFFFFFFF, TWRP_CRC)
        blocks = list(iter_legacy_lz4_blocks(ramdisk))
        self.assertGreaterEqual(len(blocks), 15)
        self.assertTrue(all(len(block) > 0 for _, block in blocks))

    def test_custom_recovery_menu_cannot_pose_as_twrp(self):
        builder = runpy.run_path(str(ROOT / "scripts/build-recovery-menu-image.py"))
        check = builder["check_output_name"]
        with self.assertRaises(ValueError):
            check(Path(TWRP_NAME))
        with self.assertRaises(ValueError):
            check(Path("recovery.img"))
        check(Path("NX769J-recovery-menu.img"))
        source = (ROOT / "scripts/build-recovery-menu-image.py").read_text(encoding="utf-8")
        self.assertIn("This is not TWRPNX769J.img", source)
        self.assertIn("NX769J-recovery-menu.img", source)

    def test_other_recovery_image_is_not_the_target(self):
        if not WRONG_RECOVERY.is_file():
            self.skipTest("alternate recovery image is not available")
        blob = WRONG_RECOVERY.read_bytes()
        header = parse_android_header(blob)
        self.assertNotEqual(hashlib.sha256(blob).hexdigest(), TWRP_SHA256)
        self.assertNotEqual(header["ramdisk"], TWRP_BYTES)
        self.assertNotEqual(zlib.crc32(blob[4096:4096 + header["ramdisk"]]) & 0xFFFFFFFF,
                            TWRP_CRC)

    def test_twrp_cpio_module_layout(self):
        cpio_path = first_existing(TWRP_CPIO_CANDIDATES)
        if cpio_path is None:
            self.skipTest("decompressed TWRP cpio is not available")
        entries = parse_newc(cpio_path.read_bytes())
        module_prefix = "vendor/lib/modules/1.1/"
        modules = {name.rsplit("/", 1)[-1] for name in entries
                   if name.startswith(module_prefix) and name.endswith(".ko")}
        self.assertEqual(len(modules), 251)
        self.assertIn("msm_kgsl.ko", modules)
        self.assertIn("zte_tpd.ko", modules)
        self.assertIn("qti_battery_charger.ko", modules)
        self.assertNotIn("msm_drm.ko", modules)
        load = entries.get(module_prefix + "modules.load", b"").decode("ascii", "ignore").splitlines()
        self.assertGreaterEqual(len(load), 400)
        self.assertIn("msm_drm.ko", load)
        self.assertTrue((GENERIC_MODULES / "msm_drm.ko").is_file())
        self.assertGreaterEqual(len(set(load) - modules), 20)
        props = b"\0".join(entries.get(name, b"") for name in
                           ("prop.default", "default.prop"))
        for marker in (b"ro.product.system.device=NX769J",
                       b"ro.product.system.model=RedMagic 9 Pro",
                       b"ro.product.system.name=twrp_NX769J"):
            self.assertIn(marker, props)

    def test_shared_module_version_crcs(self):
        cpio_path = first_existing(TWRP_CPIO_CANDIDATES)
        if cpio_path is None or not GENERIC_MODULES.is_dir():
            self.skipTest("TWRP cpio or generic module layer is not available")
        entries = parse_newc(cpio_path.read_bytes())
        wanted = ("msm_kgsl.ko", "zte_tpd.ko", "qti_battery_charger.ko",
                  "aw9620x.ko", "smp2p.ko", "qcom_glink.ko")
        checked = 0
        for name in wanted:
            left = entries.get("vendor/lib/modules/1.1/" + name)
            right = (GENERIC_MODULES / name).read_bytes() if (GENERIC_MODULES / name).is_file() else None
            if left is None or right is None:
                continue
            left_versions = elf_versions(left)
            right_versions = elf_versions(right)
            shared = set(left_versions) & set(right_versions)
            self.assertGreaterEqual(len(shared), 25, name)
            self.assertEqual({key: left_versions[key] for key in shared},
                             {key: right_versions[key] for key in shared}, name)
            checked += 1
        self.assertGreaterEqual(checked, 4)

    def test_recovery_scanner_c_harness(self):
        compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if compiler is None:
            self.skipTest("C compiler required")
        source = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>
#define STATIC static
#define CONST const
#define VOID void
#define UINTN uintptr_t
#define UINT32 uint32_t
#define UINT8 uint8_t
#define BOOLEAN int
#define TRUE 1
#define FALSE 0
#define EFI_ERROR(x) (x)
#define MemoryFence() __sync_synchronize()
static int real_crc(void *buf, UINTN len, UINT32 *value) {
  *value = (UINT32)crc32(0, (const unsigned char *)buf, (uInt)len);
  return 0;
}
static int fake_crc(void *buf, UINTN len, UINT32 *value) {
  (void)buf;
  *value = (len == 48973166U) ? 0x209f0dd8U : 0;
  return 0;
}
static volatile UINT32 core[3072], cfg[1024], rd[8192], wr[4096];
static int ack;
static void stall(UINTN n) {
  (void)n;
  if (ack && wr[1024] == 0x480) { rd[14] = wr[1028]; wr[1026] = 1; }
}
typedef struct { int (*CalculateCrc32)(void *, UINTN, UINT32 *); void (*Stall)(UINTN); } EFI_BOOT_SERVICES;
static EFI_BOOT_SERVICES service;
static EFI_BOOT_SERVICES *gBS = &service;
#include "RecoveryInitrd.h"
int main(int argc, char **argv) {
  if (argc == 2) {
    FILE *fp = fopen(argv[1], "rb");
    assert(fp);
    uint8_t *image = malloc(104857600);
    assert(image && fread(image, 1, 104857600, fp) == 104857600);
    fclose(fp);
    uint32_t ramdisk;
    memcpy(&ramdisk, image + 12, 4);
    assert(ramdisk == NX_TWRP_BYTES);
    uint8_t *stream = image + 4096;
    service.CalculateCrc32 = real_crc;
    service.Stall = stall;
    assert(NxRecoveryPresent(stream, NX_TWRP_BYTES));
    stream[50] ^= 1;
    assert(!NxRecoveryPresent(stream, NX_TWRP_BYTES));
    free(image);
  } else {
    uint8_t *stream = calloc(1, NX_TWRP_BYTES + 16);
    assert(stream);
    stream[13] = 2; stream[14] = 0x21; stream[15] = 0x4c; stream[16] = 0x18;
    service.CalculateCrc32 = fake_crc;
    service.Stall = stall;
    assert(NxRecoveryPresent(stream + 13, NX_TWRP_BYTES));
    assert(!NxRecoveryPresent(stream + 7, NX_TWRP_BYTES));
    assert(NxRecoveryPresent(stream, NX_TWRP_BYTES + 16));
    assert(!NxRecoveryPresent(stream, NX_TWRP_BYTES - 1));
    assert(!NxRecoveryPresent(stream, 81U * 1024U * 1024U));
    free(stream);
  }
  core[0] = 0x70010000; core[1] = 896; core[0x2000 / 4 + 1] = 0x7100;
  rd[10] = 1; rd[14] = 1; cfg[1] = 1;
  service.CalculateCrc32 = real_crc; service.Stall = stall;
  assert(!NxRecoveryReason(core, cfg, rd, wr));
  cfg[1] = 0; core[0x2000 / 4 + 2] = 0x7100;
  assert(!NxRecoveryReason(core, cfg, rd, wr));
  core[0x2000 / 4 + 2] = 0; rd[14] = 4;
  assert(!NxRecoveryReason(core, cfg, rd, wr));
  rd[14] = 1;
  assert(!NxRecoveryReason(core, cfg, rd, wr));
  ack = 1;
  assert(NxRecoveryReason(core, cfg, rd, wr));
  assert(wr[1028] == 3 && rd[14] == 3);
  wr[1026] = 0;
  assert(NxAndroidReason(core, cfg, rd, wr));
  assert(wr[1028] == 1 && rd[14] == 1);
  wr[1026] = 0; rd[14] = 0;
  assert(NxRecoveryReason(core, cfg, rd, wr));
  assert(wr[1028] == 2 && rd[14] == 2);
  wr[1026] = 0;
  assert(NxAndroidReason(core, cfg, rd, wr));
  assert(wr[1028] == 0 && rd[14] == 0);
  rd[14] = 6;
  assert(!NxAndroidReason(core, cfg, rd, wr));
  return 0;
}
'''
        image = first_twrp_image()
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            source_path = work / "recovery-fixture.c"
            binary_path = work / "recovery-fixture"
            source_path.write_text(source, encoding="utf-8")
            compiled = subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
                            "-I", str(HEADER.parent), str(source_path), "-lz",
                            "-o", str(binary_path)],
                           capture_output=True, text=True)
            if compiled.returncode:
                self.fail(compiled.stderr)
            subprocess.run([str(binary_path)], check=True,
                           capture_output=True, text=True, timeout=15)
            if image is not None:
                subprocess.run([str(binary_path), str(image)], check=True,
                               capture_output=True, text=True, timeout=15)


if __name__ == "__main__":
    unittest.main(verbosity=2)
