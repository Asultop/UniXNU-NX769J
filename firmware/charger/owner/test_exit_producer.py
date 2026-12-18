#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay the R25 v2 UFSDxe exit producer in RAM. Never invoke transport."""
import hashlib
from pathlib import Path
import runpy
import struct
import unittest
from uuid import UUID

from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm64_const import (UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP,
                               UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                               UC_ARM64_REG_X4, UC_ARM64_REG_X21)

ROOT = Path(__file__).resolve().parents[3]
STOCK = Path("/mnt/d/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/uefi.img")
FD = ROOT / "out/r25-pil-v2/offline-only.fd"
STOCK_SHA = "862c3c1af2a19364213d11070ee72b371e55d2f2d5c073859599273a1900e804"
FD_SHA = "99288356d259136a16277d56090cb2d2ea304ac841f8c8f873bbf501c6e94e0c"
PE_SHA = "41b46bbea1bb6a3531306d9125b3849e311ff87c0c37e4561f97e826a921b2b7"
EXIT = UUID("27abf055-b1b8-4c26-8048-748f37baa2df")


def extract(path, digest):
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != digest:
        raise ValueError(f"Unreviewed image {path}")
    ffs = runpy.run_path(str(ROOT / "scripts/extract-uefi-drivers.py"))
    row, = (r for r in ffs["flatten"](ffs["collect"](blob)) if r["name"] == "UFSDxe")
    pe = row["payload"]
    if row["type"] != 7 or row["depex"] != b"\x06\x08" or hashlib.sha256(pe).hexdigest() != PE_SHA:
        raise ValueError(f"Unexpected UFSDxe in {path}")
    return pe


class ExitProducer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pe = extract(FD, FD_SHA)
        if cls.pe != extract(STOCK, STOCK_SHA):
            raise ValueError("Different UFSDxe payloads")

    def replay(self, luns, fail=None, os_type=b""):
        # In this pinned PE only, ImageBase is zero and every raw section
        # offset equals its RVA. Keep page zero and all MMIO unmapped.
        cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        cpu.mem_map(0x1000, 0x22000)
        cpu.mem_write(0x1000, self.pe[0x1000:])
        cpu.mem_map(0x30000, 0x10000)  # synthetic Boot Services, handles, stack

        def put(addr, value):
            cpu.mem_write(addr, struct.pack("<Q", value))

        put(0x203d8, 0x30000)  # gBS
        put(0x30050, 0x31000)  # CreateEvent
        put(0x30170, 0x31004)  # CreateEventEx
        cpu.reg_write(UC_ARM64_REG_X21, 0x20000)  # ADRP at 0x4240
        cpu.reg_write(UC_ARM64_REG_SP, 0x40000)
        put(0x1f5b0, 0x32800)
        cpu.mem_write(0x32800, struct.pack("<QBxBxI", 0x33000, 0xf0, 0xd0, 0x105189ab))
        for lun in luns:
            handle = 0x32000 + lun * 0x100
            media = handle + 0x40
            put(0x1e430 + lun * 0x230, handle)
            put(0x1e440 + lun * 0x230, media)
            put(media + 0x18, 0x1ff)  # LastBlock
            cpu.mem_write(handle, struct.pack("<QBxBxI", 0x33000, 0xf0, lun, 0x105189ab))

        events, sleep, commands, errors = [], [], [], []

        def intercept(uc, pc, size, _):
            x0, x1 = uc.reg_read(UC_ARM64_REG_X0), uc.reg_read(UC_ARM64_REG_X1)
            result = 0
            if pc in (0x31000, 0x31004):
                group = None
                if pc == 0x31004:
                    group = UUID(bytes_le=bytes(uc.mem_read(uc.reg_read(UC_ARM64_REG_X4), 16)))
                events.append((x0, x1, uc.reg_read(UC_ARM64_REG_X2), group))
            elif pc == 0x8530:
                sleep.append(x0)
            elif pc == 0x6984:
                self.assertEqual(bytes(uc.mem_read(x0, 13)), b"OsTypeString\0")
                uc.mem_write(x1, os_type + b"\0")
            elif pc == 0xe4a8:  # transport boundary, never run its first instruction
                lun = uc.mem_read(x0 + 8, 1)[0]
                commands.append((lun, bytes(uc.mem_read(x1, 16))))
                if lun == fail:
                    result = -5
            elif pc == 0x6e70 and x1 == 0x19df9:  # sync error log
                errors.append(uc.reg_read(UC_ARM64_REG_X2))
            # Queue initialization (0x5b1c) and event registration succeed.
            uc.reg_write(UC_ARM64_REG_X0, result)
            uc.reg_write(UC_ARM64_REG_PC, uc.reg_read(UC_ARM64_REG_LR))

        for pc in (0x31000, 0x31004, 0x8530, 0xe4a8, 0x6e70, 0x5b1c, 0x6984):
            cpu.hook_add(UC_HOOK_CODE, intercept, begin=pc, end=pc)

        def run(start, end):
            cpu.emu_start(start, end, count=20000)
            self.assertEqual(cpu.reg_read(UC_ARM64_REG_PC), end)

        run(0x454c, 0x4658)  # registration fragment only
        self.assertEqual(events, [(0x80000200, 8, 0x590c, None),
                                  (0x80000200, 8, 0x4678, None),
                                  (0x200, 8, 0x3a78, EXIT)])
        self.assertEqual(sleep, [0x4758])
        self.assertEqual(commands, [])
        cpu.reg_write(UC_ARM64_REG_LR, 0x31008)
        run(events[-1][2], 0x31008)
        sync = bytes.fromhex("35 00 00 00 00 00 00 02 00 00").ljust(16, b"\0")
        expected = [(lun, sync) for lun in luns]
        if os_type != b"WP":
            expected.append((0xd0, bytes.fromhex("1b 00 00 00 30 00").ljust(16, b"\0")))
        self.assertEqual(commands, expected)
        self.assertEqual(errors, [] if fail is None else [fail])

    def test_empty_slots(self):
        self.replay([])

    def test_loader_luns(self):
        self.replay([1, 4])

    def test_all_slots(self):
        self.replay(range(8))

    def test_wp_still_syncs(self):
        self.replay([1, 4], os_type=b"WP")

    def test_sync_failure_does_not_stop_next_lun(self):
        self.replay([1, 4], fail=1)


if __name__ == "__main__":
    unittest.main()
