#!/usr/bin/env python3
"""Compile a private 24A446 log.o and compare its queue records to D94AP.

Run under WSL with the staged --tree and a separate --out directory.
Only the two log entry points and the bounded payload encoder run in Unicorn.
Counters, logging policy, memcpy and firehose enqueueing are modeled.
"""
import argparse
from collections import Counter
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
from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X0

sys.dont_write_bytecode = True
PATCH = Path(__file__).with_suffix(".patch")
KC_SHA = "fa07057bf34f33af1ec26681ad0c87c13e5aaa548a300740eddb0e92876e5f95"
LOG_SHA = "37e7bb34a47cbafcb228452fbc27faed0341c5ba42b530bf9259d2e8d1fb0b93"
LEGACY = "_os_log_coprocessor"
ADAPTER = "_nx769j_os_log_coprocessor_with_log"
INNER = "_nx769j_log_coprocessor_sid"
BASE = 0x100000
SID_LIMIT = 0x102
STAMP, OFFSET = 0x123456789abcdef0, 0xdeadbeef
UUID = bytes(range(16))
DATA = bytes(reversed(range(256)))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def build(tree, out):
    src = tree / ".cache/xnu-work/libkern/os/log.c"
    require(hashlib.sha256(src.read_bytes()).hexdigest() == LOG_SHA, "Different XNU log.c baseline")
    record = tree / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/libkern/DEVELOPMENT/log.o.json"
    recipe = json.loads(record.read_text().strip().rstrip(","))
    args = recipe["arguments"]
    require(args[2:5] == [str(src), "-o", "log.o"] and
            not any(a.startswith(("-M", "--serialize-diagnostics", "-save-temps")) for a in args),
            "Unexpected log.o recipe")
    out.mkdir(parents=True, exist_ok=True)
    os.environ.update(TMPDIR=str(out), UNIXNU_XNU_ARCH="arm64e", UNIXNU_IOS_VERSION="27.0")
    check = runpy.run_path(str(tree / "scripts/kernel_target.py"))["check_object"]
    patched = out / "log.c"
    subprocess.run(["patch", "--batch", "-F0", "-o", patched, src, PATCH], check=True)
    warnings = []
    for source, obj in ((src, out / "baseline.o"), (patched, out / "log.o")):
        cmd = args[:2] + [str(source), "-o", str(obj)] + args[5:]
        if source == patched:
            cmd.extend(["-iquote", str(src.parent)])
        result = subprocess.run(cmd, cwd=recipe["directory"], stderr=subprocess.PIPE, text=True)
        (out / (obj.stem + ".warnings")).write_text(result.stderr)
        require(result.returncode == 0, result.stderr[-1500:])
        check(obj.read_bytes(), obj.stem)
        warnings.append(Counter(re.findall(r"warning: (.*)", result.stderr)))
    print("Clang warnings (original, adapter)", *(sum(w.values()) for w in warnings))
    print("Additional diagnostics", dict(warnings[1] - warnings[0]))
    return out / "log.o"


def native(obj):
    # Resolve only the branch and PAGE relocations in this object. LLVM
    # lists unresolved references by name. PAGEOFF immediates are zero.
    asm = subprocess.check_output(["llvm-objdump", "--macho", "--disassemble", obj], text=True)
    code, syms, refs = {}, {}, {}
    for line in asm.splitlines():
        if line.endswith(":"):
            label = line[:-1]
            continue
        row = re.match(r"^\s*([0-9a-f]+):\s+((?:[0-9a-f]{2} ){3}[0-9a-f]{2})\s+(\w+)\s*(.*)", line)
        if not row:
            continue
        addr, raw, op, operands = row.groups()
        pc = BASE + int(addr, 16)
        syms.setdefault(label, pc)
        code[pc] = bytes.fromhex(raw)
        if op in ("b", "bl") and operands.startswith("_"):
            refs[pc] = op, operands
        elif op == "adrp" and "@" in operands:
            refs[pc] = op, operands.split("@")[0]
        elif op in ("ret", "retab"):
            refs[pc] = "return", ""
    require(all(s in syms for s in (LEGACY, ADAPTER, INNER)), "Missing coprocessor symbol")
    start, end = syms[LEGACY], syms["_os_log_coprocessor_register_with_type"]
    require(start < syms[INNER] < syms[ADAPTER] < end, "Unexpected function layout")
    return start, b"".join(code[pc] for pc in range(start, end, 4)), syms, refs


def stock(tree):
    image = runpy.run_path(str(tree / "kits/XnuPrelink/kc_image.py"))["Image"]
    kernel = json.loads((tree.parent / "kernel/kernel.json").read_text())
    blob = Path(kernel["kernelcache"]).read_bytes()
    require(hashlib.sha256(blob).hexdigest() == KC_SHA, "Different D94AP collection")
    outer = image(blob)
    k = image(blob, outer.entries["com.apple.kernel"][1])
    start = 0xb2966c0
    return start, k.read(0xfffffff000000000 + start, 0xb296900 - start), {
        LEGACY: start, ADAPTER: 0xb2968f4, INNER: 0xb2966e8,
    }, {0xb296880: ("bl", "_memcpy"), 0xb2968e0: ("bl", "_log_queue_log")}


def replay(driver, sid, length, kind, stream, *, accept=True, disabled=False,
           safe=True, null_handle=False, null_uuid=False, null_data=False):
    start, code, syms, refs = driver
    original = start == 0xb2966c0
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.mem_map(start & ~4095, 4096)
    cpu.mem_write(start, code)
    cpu.mem_map(0x20000, 0x10000)
    cpu.reg_write(UC_ARM64_REG_SP, 0x2fe70 if original else 0x30000)
    cpu.mem_write(0x20100, DATA)
    cpu.mem_write(0x20200, UUID)
    cpu.mem_write(0x20300, struct.pack("<HH", sid or 0, 0xaaaa))
    cpu.mem_write(0x20400, struct.pack("<Q", 0x20408))
    cpu.mem_write(0x20500, bytes([disabled]))
    cpu.mem_write(0x20600, struct.pack("<H", SID_LIMIT))
    cpu.mem_write(0x20700, struct.pack("<I", 0xff))
    if original:
        cpu.mem_map(0xb71a000, 4096)
        cpu.mem_write(0xb71a738, struct.pack("<H", SID_LIMIT))
    total, dropped = 0x20800, 0x20900
    globals_ = {"___stack_chk_guard": 0x20400, "_oslog_disabled": 0x20500,
                "_os_log_subsystem_id": 0x20600, "_startup_phase": 0x20700,
                "_oslog_p_coprocessor_total_msgcount": total,
                "_oslog_p_coprocessor_dropped_msgcount": dropped}
    args = [0 if null_data else 0x20100, length, kind, 0 if null_uuid else 0x20200, STAMP, OFFSET, stream]
    if sid is not None:
        args.insert(0, 0 if null_handle else 0x20300)
    for i, value in enumerate(args):
        cpu.reg_write(UC_ARM64_REG_X0 + i, value)
    records, counts, returns = [], [], []

    def hook(uc, pc, size, unused):
        if original and pc == syms[INNER]:
            # Skip per-CPU counters and platform policy. Replay the actual
            # MOV X19,X6, then resume at the subsystem limit load.
            uc.reg_write(UC_ARM64_REG_PC, 0xb296750)
            return
        if original and pc == 0xb296754:
            uc.reg_write(UC_ARM64_REG_PC, 0xb296790)
            return
        op, name = refs.get(pc, ("", ""))
        if op == "return" or (original and pc in (0xb2967c0, 0xb2967d8)):
            returns.append(uc.reg_read(UC_ARM64_REG_X0))
            uc.emu_stop()
            return
        if not op:
            return
        a, b, c = (uc.reg_read(UC_ARM64_REG_X0 + i) for i in range(3))
        if op == "b":
            require(name == INNER, "Unexpected tail call")
            uc.reg_write(UC_ARM64_REG_PC, syms[name])
            return
        if op == "adrp":
            reg, key = name.split(", ")
            uc.reg_write(UC_ARM64_REG_X0 + int(reg[1:]), globals_[key])
        elif name == "__Z11counter_incPPy":
            counts.append(a)
        elif name in ("_atm_get_diagnostic_config", "_oslog_is_safe"):
            uc.reg_write(UC_ARM64_REG_X0, int(name == "_oslog_is_safe" and safe))
        elif name == "_memcpy":
            require(b == 0x20100 and c <= 236, "Invalid copy")
            if c:
                uc.mem_write(a, bytes(uc.mem_read(b, c)))
        elif name == "_log_queue_log":
            header = struct.unpack("<QQHHB", uc.mem_read(a, 21))
            require(header[2] <= 256, "Oversized log")
            records.append((header, bytes(uc.mem_read(b, header[2])), c))
            uc.reg_write(UC_ARM64_REG_X0, int(accept))
        else:
            raise ValueError(f"Unexpected reference {name}")
        uc.reg_write(UC_ARM64_REG_PC, pc + 4)

    cpu.hook_add(UC_HOOK_CODE, hook)
    cpu.emu_start(syms[LEGACY if sid is None else ADAPTER], 0, count=500)
    require(len(returns) == 1 and returns[0] in (0, 1), "Missing Boolean result")
    if not original:
        expected = [] if null_handle else [total] + ([] if returns[0] else [dropped])
        require(counts == expected, f"Counter mismatch {counts}")
    return returns[0], records


def compare(ref, test):
    cases = 0
    for sid in (None, 0, 1, SID_LIMIT, SID_LIMIT + 1, 0xffff):
        active = sid is not None and 1 <= sid <= SID_LIMIT
        prefix = struct.pack("<I", OFFSET) + UUID + (struct.pack("<H", sid) if active else b"")
        for n in (0, 1, 234, 235, 236, 237):
            for kind in (0, 1, 2, 16, 17):
                for stream in (0, 1):
                    args = sid, n, kind, stream
                    flags = 0x20a if active else 0xa
                    tid = OFFSET << 32 | flags << 16 | kind << 8 | 4
                    size = len(prefix) + n
                    header = (tid, STAMP, size, size, 2 if kind in (1, 2) else 0)
                    expected = (1, [(header, prefix + DATA[:n], stream)]) if size <= 256 else (0, [])
                    require(replay(ref, *args) == replay(test, *args) == expected, f"Mismatch {args}")
                    cases += 1
    rejected = replay(ref, 1, 234, 2, 1, accept=False)
    require(rejected == replay(test, 1, 234, 2, 1, accept=False) and
            not rejected[0] and len(rejected[1]) == 1, "Queue refusal")
    for control in (dict(disabled=True), dict(safe=False), dict(null_handle=True),
                    dict(null_uuid=True), dict(null_data=True)):
        require(replay(test, 1, 1, 0, 0, **control) == (0, []), f"Missing guard {control}")
    for sid in (None, 1):
        require(replay(test, sid, 2**64 - 1, 0, 1) == (0, []), "Length wrapped")
    print(f"PASS {cases + 1} stock/adapter comparisons and 7 adapter guards")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    tree, out = args.tree.resolve(), args.out.resolve()
    require(not out.is_relative_to(tree), "Use a separate workspace")
    compare(stock(tree), native(build(tree, out)))
