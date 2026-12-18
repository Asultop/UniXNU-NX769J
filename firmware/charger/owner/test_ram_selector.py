#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay the HyperOS4 PILDxe GUID selector and file-open path in Unicorn.

Only Boot Services and file protocol methods are simulated. Use the pinned
RAM disk directory for file lookup. No DXE dispatch, disk I/O or DSP launch.
"""
import hashlib
from pathlib import Path
import runpy
import struct
import sys
import unittest
from uuid import UUID

from unicorn import Uc, UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM
from unicorn.arm64_const import UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X0

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
import nx769j_adsp_ram as ram

INPUTS = ROOT / "out/r27/charger"
STOCK = Path("/mnt/d/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/uefi.img")
STOCK_SHA = "862c3c1af2a19364213d11070ee72b371e55d2f2d5c073859599273a1900e804"
PE_SHA = "22f621add8f144480157eb4edb541f21b3be54493fbda253ebb0b7e71340d40f"
FAT_SHA = "e49ffb5c4dc1ea14246ab066ebf55378dc2b625e4968ad3033203610a547fc0b"

TYPE = UUID("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7")
PARTITION = UUID("dfbb1dfc-dcd8-4a68-987b-22cda6641279")
VENDOR = UUID("99c38ab1-d620-4ae4-a973-cbfe2ccab896")
BLOCK = UUID("964e5b21-6459-11d2-8e39-00a0c969723b")
SFS = UUID("964e5b22-6459-11d2-8e39-00a0c969723b")
PATH = UUID("09576e91-6d3f-11d2-8e39-00a0c969723b")
INFO = UUID("8cf2f62c-bc9b-4821-808d-ec9ec421a1a0")
FALLBACK = UUID("6848de61-eb61-4def-9a8e-3817cbeb8f1c")
SELECT, OPEN = 0x7a9c, 0x7cc4
ERROR = 1 << 63
LOAD_ERROR, UNSUPPORTED, NO_MEDIA, NOT_FOUND = (ERROR | i for i in (1, 3, 12, 14))


def checked(data, digest):
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Expected SHA-256 {digest}")
    return data


def driver():
    fd = checked(STOCK.read_bytes(), STOCK_SHA)
    ffs = runpy.run_path(str(ROOT / "scripts/extract-uefi-drivers.py"))
    row, = (r for r in ffs["flatten"](ffs["collect"](fd)) if r["name"] == "PILDxe")
    return checked(row["payload"], PE_SHA)


class RamSelector(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pe = driver()
        fat = checked(ram.verify((INPUTS / "adsp.lzm").read_bytes()), FAT_SHA)
        # Fixed FAT16 geometry from scripts/nx769j_adsp_ram.py. The pinned
        # IMAGE directory fits in cluster 2. Exclude "." and "..".
        cls.files = set()
        for offset in range(129 * 512 + 64, 129 * 512 + 2048, 32):
            entry = fat[offset:offset + 32]
            if not entry[0]:
                break
            name = entry[:8].rstrip() + b"." + entry[8:11]
            cls.files.add("\\image\\" + name.decode("ascii").lower())

    def replay(self, entry, expected, *, volumes=1, marker=TYPE, sfs=True,
               removable=False, gpt=True, filename=r"\image\adsp.mdt"):
        cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        # ImageBase 0, raw offsets equal RVAs. No page zero or MMIO.
        cpu.mem_map(0x1000, 0x1e000)
        cpu.mem_write(0x1000, self.pe[0x1000:])
        cpu.mem_map(0x30000, 0x10000)
        bs, handles, guid, path, out = 0x30000, 0x30200, 0x30300, 0x30400, 0x30500
        locate, protocol, free, connect, volume, file_open, close, stop = range(0x31000, 0x31020, 4)
        fs, root, file = 0x32000, 0x32100, 0x32200

        def write(address, fmt, *values):
            cpu.mem_write(address, struct.pack("<" + fmt, *values))

        def uuid(pointer):
            return UUID(bytes_le=bytes(cpu.mem_read(pointer, 16)))

        write(0x1d288, "Q", bs)
        for offset, callback in ((0x138, locate), (0x98, protocol), (0x48, free), (0x108, connect)):
            write(bs + offset, "Q", callback)
        write(fs, "QQ", 0x10000, volume)
        write(root, "QQQ", 0x10000, file_open, close)
        write(file, "Q", 0x10000)
        cpu.mem_write(guid, TYPE.bytes_le)
        name = (filename + "\0").encode("utf-16-le")
        cpu.mem_write(path, name)
        if entry == OPEN and filename not in self.files:
            write(out, "Q", 0xdeadbeef)  # Failed File.Open must clear the output.
        interfaces = {}
        sectors = (24 << 20) // 512
        for i in range(volumes):
            handle = 0x33000 + i * 0x1000
            disk, media, device, info = (handle + off for off in (0x100, 0x200, 0x300, 0x400))
            write(handles + 8 * i, "Q", handle)
            write(disk, "QQ", 0x10000, media)
            # MediaId, RemovableMedia, MediaPresent, LogicalPartition,
            # ReadOnly, WriteCaching, BlockSize, IoAlign and LastBlock.
            write(media, "I5B3xII4xQ", 1, removable, 1, 1, 1, 0, 512, 1, sectors - 1)
            write(device, "BBH16s", 1, 4, 20, VENDOR.bytes_le)
            write(device + 20, "BBHIQQ16sBB", 4, 1, 42, 1, 0, sectors,
                  PARTITION.bytes_le, 2 if gpt else 1, 2)
            write(device + 62, "BBH", 0x7f, 0xff, 4)
            write(info, "II8x16s16sQQQ72s", 0x1000, 2, TYPE.bytes_le, PARTITION.bytes_le,
                  0, sectors - 1, 1 << 60, "nx_adsp_ram".encode("utf-16-le"))
            # InstallMultipleProtocolInterfaces publishes &mType with NULL
            # interface. A successful lookup need not return a data pointer.
            protocols = {BLOCK: disk, PATH: device, INFO: info, marker: 0}
            if sfs:
                protocols[SFS] = fs
            interfaces[handle] = protocols
        trace = []
        matches = []
        returned = 0x7b28 if entry == SELECT else 0x7d68

        def service(uc, pc, size, unused):
            a, b, c, d, e = (uc.reg_read(UC_ARM64_REG_X0 + i) for i in range(5))
            status = 0
            if pc == 0x7624:  # Observe the stock filter, then execute it.
                self.assertEqual((a, uuid(struct.unpack("<Q", uc.mem_read(b + 8, 8))[0])), (0x16, TYPE))
                self.assertEqual(struct.unpack("<I", uc.mem_read(d, 4))[0], 2)
                matches.append((d, c))
                return
            if pc == returned:
                self.assertEqual(a, 0)
                (count_ptr, records), = matches
                count, = struct.unpack("<I", uc.mem_read(count_ptr, 4))
                self.assertEqual(count, volumes if marker == TYPE and not removable and gpt else 0)
                for i in range(count):
                    handle = 0x33000 + i * 0x1000
                    self.assertEqual(struct.unpack("<3Q", uc.mem_read(records + 24 * i, 24)),
                                     (handle, handle + 0x100, handle + 0x300 + 20))
                matches.append(count)
                return
            if pc == locate:
                self.assertEqual((a, uuid(b), c), (2, BLOCK, 0))  # ByProtocol
                write(d, "Q", volumes)  # UINTN *
                write(e, "Q", handles)  # EFI_HANDLE **
            elif pc == protocol:
                key = uuid(b)
                trace.append((a, key))
                if key not in interfaces[a]:
                    status = UNSUPPORTED
                else:
                    write(c, "Q", interfaces[a][key])
            elif pc == free:
                self.assertEqual(a, handles)
            elif pc == connect:
                self.assertEqual((a, b, c, d), (0x33000, 0, 0, 1))
            elif pc == volume:
                self.assertEqual(a, fs)
                write(b, "Q", root)
            elif pc == file_open:
                self.assertEqual((a, b, c, d, e), (root, out, path, 1, 0))
                self.assertEqual(bytes(uc.mem_read(c, len(name))), name)
                if filename in self.files:
                    write(b, "Q", file)
                else:
                    status = NOT_FOUND
            elif pc == close:
                self.assertEqual(a, root)
            if pc != protocol:
                trace.append(pc)
            uc.reg_write(UC_ARM64_REG_X0, status)
            uc.reg_write(UC_ARM64_REG_PC, uc.reg_read(UC_ARM64_REG_LR))

        cpu.hook_add(UC_HOOK_CODE, service, begin=locate, end=close)
        cpu.hook_add(UC_HOOK_CODE, service, begin=0x7624, end=0x7624)
        cpu.hook_add(UC_HOOK_CODE, service, begin=returned, end=returned)
        args = (0, guid, 0) if entry == SELECT else (path, 0, guid, 0, 1, 0, 1, out)
        for i, value in enumerate(args):
            cpu.reg_write(UC_ARM64_REG_X0 + i, value)
        cpu.reg_write(UC_ARM64_REG_SP, 0x40000)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.emu_start(entry, stop, count=20000)
        self.assertEqual(cpu.reg_read(UC_ARM64_REG_PC), stop)
        self.assertEqual(cpu.reg_read(UC_ARM64_REG_X0), expected)
        _, count = matches
        self.assertEqual(struct.unpack("<Q", cpu.mem_read(out, 8))[0],
                         file if entry == OPEN and expected == 0 else 0)
        calls = [locate]
        for handle in interfaces:
            calls.append((handle, BLOCK))
            if not removable:
                calls.append((handle, PATH))
                if gpt:
                    calls.append((handle, TYPE))
                    if marker != TYPE:
                        calls.append((handle, FALLBACK))
        calls.append(free)
        if count == 1:
            calls.append((0x33000, SFS))
            if entry == SELECT and not sfs:
                calls.extend([connect, (0x33000, SFS)])
            if entry == OPEN and sfs:
                calls.extend([volume, file_open, close])
        self.assertEqual(trace, calls)

    def test_ram_volume(self):
        self.replay(SELECT, 0)

    def test_split_files(self):
        self.assertEqual(len(self.files), 60)
        for name in sorted(self.files):
            with self.subTest(filename=name):
                self.replay(OPEN, 0, filename=name)

    def test_missing_file(self):
        self.replay(OPEN, NOT_FOUND, filename=r"\image\adsp.b25")

    def test_wrong_marker_even_with_partition_info(self):
        self.replay(SELECT, NOT_FOUND, marker=PARTITION)
        self.replay(OPEN, NO_MEDIA, marker=PARTITION)

    def test_ambiguous(self):
        self.replay(SELECT, NOT_FOUND, volumes=2)
        self.replay(OPEN, LOAD_ERROR, volumes=2)

    def test_absent_sfs_after_connect(self):
        self.replay(SELECT, UNSUPPORTED, sfs=False)
        self.replay(OPEN, UNSUPPORTED, sfs=False)

    def test_media_filters(self):
        for args in (dict(removable=True), dict(gpt=False)):
            self.replay(SELECT, NOT_FOUND, **args)
            self.replay(OPEN, NO_MEDIA, **args)


if __name__ == "__main__":
    unittest.main()
