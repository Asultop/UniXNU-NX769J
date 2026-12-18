#!/usr/bin/env python3
"""Build a private RTBuddy metric sender and compare D94AP queue calls in Unicorn."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import struct
import subprocess
import sys

from unicorn import Uc, UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM
from unicorn.arm64_const import (UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X0,
                                 UC_ARM64_REG_LR, UC_CPU_ARM64_MAX)

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
LOG = runpy.run_path(str(HERE / "LogCoprocessor.py"))
require = LOG["require"]
SYMBOL = "_nx769j_log_rtb_metric"
SENDER = 0xb298e34
SEND_SHA = "15b0b83580ee3579a4638ef5f4fbd6e47d6999b23caa6499354daff58f11ffc5"


def build(tree, out):
    require(not out.is_relative_to(tree), "Use a private output directory")
    # First apply and compile the existing coprocessor compatibility change.
    previous = LOG["build"](tree, out / "coprocessor")
    source = tree / ".cache/xnu-work/libkern/os/log.c"
    record = tree / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/libkern/DEVELOPMENT/log.o.json"
    recipe = json.loads(record.read_text().strip().rstrip(","))
    args = recipe["arguments"]
    require(args[2:5] == [str(source), "-o", "log.o"], "Unexpected compile recipe")
    patched = out / "log.c"
    subprocess.run(["patch", "--batch", "-F0", "-o", patched, previous.with_suffix(".c"),
                    HERE / "Metric.patch"], cwd=out, check=True)
    obj = out / "log.o"
    cmd = args[:2] + [str(patched), "-o", str(obj)] + args[5:] + ["-iquote", str(source.parent)]
    result = subprocess.run(cmd, cwd=recipe["directory"], stderr=subprocess.PIPE, text=True)
    (out / "log.warnings").write_text(result.stderr)
    require(result.returncode == 0, result.stderr[-2000:])
    before = previous.with_suffix(".warnings").read_text()
    warnings = re.findall("warning: (.*)", result.stderr)
    baseline = re.findall("warning: (.*)", before)
    require(warnings[:len(baseline)] == baseline, "Baseline diagnostics changed")
    additional = warnings[len(baseline):]
    print("Metric diagnostics", additional)
    require(len(additional) <= 2 and
            all(w == "unsafe buffer access [-Wunsafe-buffer-usage]" for w in additional),
            "Unexpected metric diagnostics")
    runpy.run_path(str(tree / "scripts/kernel_target.py"))["check_object"](obj.read_bytes(), "log")
    require(SYMBOL in subprocess.check_output(["llvm-nm", "-g", obj], text=True),
            "Missing metric export")
    return obj

def stock(tree):
    image = runpy.run_path(str(tree / "kits/XnuPrelink/kc_image.py"))["Image"]
    meta = json.loads((tree.parent / "kernel/kernel.json").read_text())
    blob = Path(meta["kernelcache"]).read_bytes()
    require(hashlib.sha256(blob).hexdigest() == LOG["KC_SHA"], "Different D94AP collection")
    outer = image(blob)
    kernel = image(blob, outer.entries["com.apple.kernel"][1])
    base = 0xfffffff000000000
    sender = kernel.read(base + SENDER, 1096)
    require(hashlib.sha256(sender).hexdigest() == SEND_SHA, "Different metric.c")
    # Include the donor's real metric encoder, format parser, string and copy routines.
    ranges = [(0xb296000, 0x4000), (0xad05000, 4096), (0xab4d000, 4096),
              (0xb420000, 0xe70), (0x70cd000, 4096), (0x70c3000, 4096)]
    pages = {a: kernel.read(base + a, length) for a, length in ranges}
    return SENDER, pages, {}, {0xb2991c8: ("bl", "_log_queue_log")}


def native(obj):
    _, _, syms, refs = LOG["native"](obj)
    data = obj.read_bytes()
    at = 32
    for _ in range(struct.unpack_from("<I", data, 16)[0]):
        kind, size = struct.unpack_from("<II", data, at)
        if kind == 0x19:
            sec = at + 72
            require(data[sec:sec + 7] == b"__text\0", "Expected text section")
            addr, length, offset = struct.unpack_from("<QQI", data, sec + 32)
            require(not addr and length and offset + length <= len(data), "Bad text extent")
            return syms[SYMBOL], {LOG["BASE"]: data[offset:offset + length]}, syms, refs
        at += size
    raise ValueError("Missing text")


def replay(driver, sid=1, shape=0, bins=0, typ=0, stream=True, name=b"\x03\0abc",
           tags=(), accept=True, disabled=False, safe=True, off=False, null=None,
           bad_kind=False, bad_count=False, bad_length=False):
    entry, pages, syms, refs = driver
    reference = entry == SENDER
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
    for start, data in pages.items():
        cpu.mem_map(start, (len(data) + 4095) & ~4095)
        cpu.mem_write(start, data)
    cpu.mem_map(0x20000, 0x10000)

    def put(addr, fmt, *args):
        cpu.mem_write(addr, struct.pack("<" + fmt, *args))

    # x2 is deliberately unaligned, like SP+0x81 at the RTBuddy call site.
    put(0x20000, "H", sid)
    put(0x20100, "BBBBBB10s", int(bool(bins) and not bad_kind) * 2, typ, shape, 11, 31,
        bins, bytes(range(10)))
    cpu.mem_write(0x20201, bytes(range(256)) * 4)
    put(0x20700, "QQQQ", 0x20800 if name else 0, 2**64 - 1 if bad_length else len(name), 0, 0)
    cpu.mem_write(0x20800, name)
    put(0x21000, "B7xQ", len(tags), 0 if bad_count else 0x21100)
    put(0x21100, "Q", 0x21200)
    for i, tag in enumerate(tags):
        dest = 0x22000 + i * 1024
        put(0x21200 + i * 32, "QQQQ", dest, len(tag), 0, 0)
        cpu.mem_write(dest, tag)
    cpu.mem_write(0x23000, LOG["UUID"])
    args = [0x20000, 0x20100, 0x20201, 0x20700, 0x21000 if tags else 0,
            0x23000, LOG["STAMP"], 1]
    if null is not None:
        args[null] = 0
    for i, arg in enumerate(args):
        cpu.reg_write(UC_ARM64_REG_X0 + i, arg)
    cpu.reg_write(UC_ARM64_REG_SP, 0x2ff00)
    cpu.reg_write(UC_ARM64_REG_LR, 0x2f000)
    put(0x2ff00, "B", stream)
    total, dropped = 0x24100, 0x24200
    variables = {"___stack_chk_guard": 0x24000, "_oslog_disabled": 0x24300,
                 "_os_log_subsystem_id": 0x24400, "_startup_phase": 0x24500,
                 "_oslog_p_coprocessor_total_msgcount": total,
                 "_oslog_p_coprocessor_dropped_msgcount": dropped}
    put(0x24000, "Q", 0x24008)
    put(0x24300, "B", disabled)
    put(0x24400, "H", LOG["SID_LIMIT"])
    put(0x24500, "I", 0xff)
    if reference:
        # The donor inlines policy and the per-CPU drop counter.
        for page in (0xb71a000, 0xb71b000, 0xb72c000, 0xb792000, 0xb70c000,
                     0x7e47000, 0x7e8a000, 0xb819000, 0xb791000):
            cpu.mem_map(page, 4096)
        cpu.mem_map(0, 4096)  # CPU 0, TPIDR_EL1 == 0
        put(0xb71b7c0, "Q", dropped)
        put(0xb71a738, "H", LOG["SID_LIMIT"])
        put(0x7e476f0, "B", disabled)
        put(0xb819ae5, "B", off << 2)
        put(0x7e8ab38, "I", 0 if safe else 0xff)
    records, counts = [], []

    def hook(uc, pc, size, _):
        op, name = refs.get(pc, ("", ""))
        if op in ("", "return"):
            return
        a, b, c = (uc.reg_read(UC_ARM64_REG_X0 + i) for i in range(3))
        if op == "adrp":
            reg, symbol = name.split(", ")
            uc.reg_write(UC_ARM64_REG_X0 + int(reg[1:]), variables[symbol])
        elif name in ("_log_payload_init", "_nx_metric_append"):
            if op == "bl":
                uc.reg_write(UC_ARM64_REG_LR, pc + 4)
            uc.reg_write(UC_ARM64_REG_PC, syms[name])
            return
        elif name == "__Z11counter_incPPy":
            counts.append(a)
        elif name == "_oslog_is_safe":
            uc.reg_write(UC_ARM64_REG_X0, int(safe))
        elif name == "_atm_get_diagnostic_config":
            uc.reg_write(UC_ARM64_REG_X0, int(off) << 10)
        elif name in ("_memcpy", "_memmove"):
            require(0x28000 <= a and a + c <= 0x2ff00 and c <= 1000, "Invalid output copy")
            uc.mem_write(a, bytes(uc.mem_read(b, c)))
        elif name == "_log_queue_log":
            payload = struct.unpack("<QQHHB", uc.mem_read(a, 21))
            require(payload[2] == payload[3] <= 1041, "Invalid public payload length")
            records.append((payload, bytes(uc.mem_read(b, payload[2])), c))
            uc.reg_write(UC_ARM64_REG_X0, int(accept))
        else:
            raise ValueError(f"Unexpected reference {name}")
        uc.reg_write(UC_ARM64_REG_PC, pc + 4)

    cpu.hook_add(UC_HOOK_CODE, hook)
    cpu.emu_start(entry, 0x2f000, count=50000)
    require(cpu.reg_read(UC_ARM64_REG_PC) == 0x2f000, "No return")
    rc = cpu.reg_read(UC_ARM64_REG_X0)
    if reference:
        require(struct.unpack("<Q", cpu.mem_read(dropped, 8))[0] == rc, "Donor accounting")
    else:
        require(counts == [total] + ([dropped] if rc else []), "Counter mismatch")
    return rc, records


def compare(ref, test):
    cases = 0

    def check(**kw):
        nonlocal cases
        expected = replay(ref, **kw)
        actual = replay(test, **kw)
        require(actual == expected, f"Queue mismatch {kw}")
        cases += 1
        return actual

    for sid in (0, 1, LOG["SID_LIMIT"], LOG["SID_LIMIT"] + 1):
        for shape in (0, 1, 2):
            for typ in (0, 1):
                for stream in (False, True):
                    rc, records = check(sid=sid, shape=shape, typ=typ, stream=stream,
                                        bins=shape * 2, name=b"" if not shape else b"\x03\0abc")
                    require(rc == 0 and len(records) == 1, "Unexpected drop")
    check(tags=(b"one", b"two"))
    rc, records = check(accept=False)
    require(rc == 1 and len(records) == 1, "Queue refusal")
    for control in (dict(disabled=True), dict(safe=False), dict(off=True), dict(name=bytes(977))):
        require(check(**control) == (1, []), "Missed policy or size gate")
    # The source uses a fixed envelope, so no logmem allocator is required at the limit.
    rc, records = replay(test, name=bytes(976))
    require(rc == 0 and len(records[0][1]) == 1041, "Maximum context")
    bad = [dict(null=i) for i in (0, 1, 2, 3, 5)] + [
        dict(shape=3), dict(bins=1, bad_kind=True), dict(bins=255), dict(bad_length=True),
        dict(tags=(b"a",), bad_count=True), dict(tags=(bytes(976),))]
    for kw in bad:
        require(replay(test, **kw) == (1, []), "Invalid input accepted")
    print(f"PASS {cases} D94AP comparisons, {len(bad)} malformed inputs and 1000-byte context limit")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    tree, out = args.tree.resolve(), args.out.resolve()
    obj = build(tree, out)
    compare(stock(tree), native(obj))
