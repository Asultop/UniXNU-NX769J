#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compile the NX769J firmware parser and feed it synthetic RAM copies only."""
import ctypes as ct
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest

OWNER = Path(__file__).resolve().parents[1]
ROOT = OWNER.parents[2]
SIZE = 0x20000
FIRST = 144 + 24


def board_keys():
    wifi = (ROOT / "package/Nx769jWifiBoard.h").read_text(encoding="utf-8")
    camera = (ROOT / "package/camera/PadCamera.cpp").read_text(encoding="utf-8")
    keys = []
    for source, declaration, count in ((wifi, r"supplies\[\]", 8), (camera, r"kLdoNames\[3\]\[9\]", 3)):
        matches = re.findall(declaration + r"\s*=\s*\{([^;]+)\};", source)
        if len(matches) != 1:
            raise ValueError(f"Expected one {declaration} table")
        names = re.findall(r'"(\w+)"', matches[0])
        if len(names) != count or len(set(names)) != count:
            raise ValueError(f"Unexpected {declaration} keys")
        keys.extend(names)
    return keys


class RailDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = ROOT / "out/r33-rails"
        out.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=out)
        cls.addClassCleanup(temp.cleanup)
        work = Path(temp.name)
        (work / "Uefi.h").write_text("""
#include <stdint.h>
#include <stddef.h>
typedef uint8_t UINT8, BOOLEAN;
typedef uint32_t UINT32;
typedef size_t UINTN;
#define STATIC static
#define CONST const
#define TRUE 1
#define FALSE 0
""")
        (work / "fixture.c").write_text("""
#include "NxRailCommandDb.h"
#ifdef _WIN32
__declspec(dllexport)
#endif
BOOLEAN parse(const UINT8 *p, UINTN n, UINT32 *out, UINTN count) {
  return NxRailCommandDb(p, n, out, count);
}
""")
        lib = work / ("rail.dll" if os.name == "nt" else "rail.so")
        cc = os.getenv("CC") or shutil.which("cc") or "gcc"
        subprocess.run([cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-shared",
                        *([] if os.name == "nt" else ["-fPIC"]), f"-I{work}", f"-I{OWNER}",
                        "fixture.c", "-o", lib], cwd=work, check=True,
                       env=dict(os.environ, TMP=str(work), TEMP=str(work), TMPDIR=str(work)))
        dll = ct.CDLL(str(lib))
        if os.name == "nt":
            import _ctypes
            cls.addClassCleanup(_ctypes.FreeLibrary, dll._handle)
        cls.parse = dll.parse
        cls.parse.argtypes = [ct.c_void_p, ct.c_size_t, ct.POINTER(ct.c_uint32), ct.c_size_t]
        cls.parse.restype = ct.c_uint8

    def setUp(self):
        keys = board_keys()
        self.assertEqual(len(keys), 11)
        self.data = bytearray(SIZE)
        struct.pack_into("<I", self.data, 4, 0x0c0330db)
        struct.pack_into("<4H", self.data, 8, 3, 0, 0, 1)
        struct.pack_into("<4H", self.data, 24, 4, 24, 0, len(keys))
        struct.pack_into("<8s8xI", self.data, 144, b"cx.lvl", 0x30000)
        self.expected = []
        for i, key in enumerate(keys):
            # Deliberately synthetic addresses and reversed enumeration.
            base = 0x4fff0 - 16 * i
            self.expected.extend((base, base + 4))
            struct.pack_into("<8s8xI", self.data, FIRST + 24 * (10 - i), key.encode(), base)

    def check(self, valid=False, size=SIZE, count=22):
        # An unaligned input catches accidental alignment requirements.
        source = ct.create_string_buffer(b"!" + self.data)
        output = (ct.c_uint32 * 23)(*([0xabababab] * 23))
        before = list(output)
        self.assertEqual(self.parse(ct.byref(source, 1), size, output, count), valid)
        self.assertEqual(list(output), self.expected + before[22:] if valid else before)
        self.assertEqual(source.raw[1:-1], self.data)

    def test_order(self):
        self.check(True)

    def test_arguments(self):
        self.assertFalse(self.parse(None, SIZE, (ct.c_uint32 * 22)(), 22))
        self.assertFalse(self.parse(ct.create_string_buffer(bytes(self.data)), SIZE, None, 22))
        for size in (0, 143, SIZE - 1, SIZE + 1):
            self.check(size=size)
        for count in (0, 11, 21, 23):
            self.check(count=count)

    def test_corruption(self):
        original = self.data[:]
        for offset, fmt, value in (
            (4, "I", 0), (24, "H", 5), (26, "H", 23), (26, "H", 0),
            (30, "H", 65535), (30, "H", 10), (56, "H", 4),
            (144, "8s", b"ldom1"), (FIRST, "8s", b"ldom1"),
            (FIRST + 7, "B", 1), (FIRST + 16, "I", 0x4fff0),
            (FIRST + 16, "I", 0x40004), (FIRST + 16, "I", 0x40001),
            (FIRST + 16, "I", 0), (FIRST + 16, "I", 0x50000),
            (FIRST + 16, "I", 0x10040000),
        ):
            with self.subTest(offset=offset, value=value):
                self.data[:] = original
                struct.pack_into("<" + fmt, self.data, offset, value)
                self.check()

    def test_duplicate_after_complete_set(self):
        self.data[FIRST + 264:FIRST + 288] = self.data[FIRST:FIRST + 24]
        struct.pack_into("<H", self.data, 30, 12)
        self.check()

    def test_exact_end(self):
        entries = (SIZE - FIRST) // 24
        start = SIZE - entries * 24
        self.data[-264:] = self.data[FIRST:FIRST + 264]
        self.data[FIRST:FIRST + 264] = bytes(264)
        struct.pack_into("<4H", self.data, 24, 4, start - 144, 0, entries)
        self.check(True)
        struct.pack_into("<H", self.data, 30, entries + 1)
        self.check()


if __name__ == "__main__":
    unittest.main()
