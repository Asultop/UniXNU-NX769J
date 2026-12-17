#!/usr/bin/env python3
"""Rehearse the whole bring-up capture before the hardware is available.

Two things can go wrong when the console finally answers: the transcript can be
read wrongly, or the kernel can print a line the analysis no longer matches. This
covers both without a phone.

--selftest  checks independent milestones from the transcript, then
            truncates it where bring-up actually stopped and requires the failure
            to be reported against the right milestone and nothing else to regress.
--kernel P  requires the format strings the analysis depends on to exist in the
            built kernel binary, so renaming a log line fails here instead of in
            the dark.

The pairs below are the contract: the left side is the literal in package/ and the
right side is what the capture shows when that literal runs.
"""
import argparse
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

CONTRACT = [
    ("pwrup list: %u registers", "pwrup list: 17 registers"),
    ("cp ring: base %08x", "cp ring: base 03050000"),
    ("NX769J GPU exec: RBBM_STATUS %08x INT %08x", "NX769J GPU exec: RBBM_STATUS"),
    ("NX769J SHOT1 ", "NX769J SHOT1 00000010"),
    ("NX769J SPMI sweep slave %u first %02x count %u", "NX769J SPMI sweep slave 0 first 00 count 32"),
    ("NX769J BATT scan:", "NX769J BATT scan: 1 candidate(s) from 4 window(s)"),
]

CAPTURE = """NX769J USB start
NX769J DISPLAY panel 1080x2400
NX769J SHOT1 00000010
Darwin Kernel Version 22.4.0
memorystatus_update: init: limit on pid 1 (6MB NF)
NX769J SHOT1 00000020
NX769J KEYS selftest volume up down delivered volume up
NX769J KEYS power down
NX769J KEYS pon 00 gpio 01 events 2 faults 0 worst 101 ms delivered 2 refused 0
NX769J SPMI api 533 ppid 0013 owner 0
NX769J SPMI api 559 ppid 0060 owner 0
NX769J SPMI sweep slave 0 first 00 count 32: 2 mapped peripherals
NX769J SPMI sweep slave 0 first a0 count 32: 2 mapped peripherals
NX769J SPMI p 0060 r a0: 00 40 00 00 00 00 00 40 00 00 00 00 00 00
NX769J BATT auto: ppid 0060 r a0 every 2000 ms
NX769J BATT auto: 78% 4008 mV, 1 report(s), 0 reject(s)
NX769J BATT auto: 78% 4008 mV, 15 report(s), 0 reject(s)
NX769J BATT scan: 1 candidate(s) from 4 window(s)
NX769J GPU hw init
pwrup list: 17 registers
cp ring: base 03050000 cntl 00140000
NX769J GPU exec: RBBM_STATUS 00000003 INT 00000001 cp-int 00005 protect 00000824 opcode 00000067 rptr/wptr 00000120/00000140 shadow 00000000 fence 00000001 smmu-fsr 00000000
NX769J GPU pm4 header 70660001 word 00000000
NX769J GPU ring base 11c words 8: 00000000 00000000 00000000 00000000 70670000 00000000 00000000 00000000
"""


def milestone_module():
    spec = importlib.util.spec_from_file_location("milestone", HERE / "nx769j-milestone.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rows_of(text):
    return {name: state for name, state, _why in milestone_module().verdicts(text)}


def selftest():
    report = milestone_module().report_module()
    probe = report.vulkan_sample() + report.blit_sample(quartz=True)
    assert rows_of(report.blit_sample(stream=True))['gpu QuartzCore'] == 'PARTIAL'
    missing = rows_of(probe.replace('pixels 4096 transparent 0 blue 0', 'pixels 3104 transparent 0 blue 992'))
    assert missing['gpu Metal streams'] == 'PASS' and missing['gpu QuartzCore'] == 'FAIL', missing
    assert rows_of(report.blit_sample(xproc=True))['gpu Metal streams'] == 'PARTIAL'
    frozen = rows_of(probe.replace('red fefdfc', 'red fefefe'))
    assert frozen['gpu Metal xproc'] == 'PASS' and frozen['gpu Metal streams'] == 'FAIL', frozen
    stale = rows_of(CAPTURE + probe.replace('bgra ffff0000', 'bgra ff0000ff'))
    assert stale['gpu Metal AIR'] == 'PASS' and stale['gpu Metal xproc'] == 'FAIL', stale
    assert rows_of(report.blit_sample(air=True))['gpu Metal xproc'] == 'PARTIAL'
    blit = rows_of(CAPTURE + probe.replace('copy_wrong 0 guard_changed 0', 'copy_wrong 0 guard_changed 1'))
    assert blit['gpu Vulkan'] == 'PASS' and blit['gpu Metal blit'] == 'FAIL', blit
    surface = rows_of(CAPTURE + probe.replace('2738484 wrong 0 padding_changed 0', '2738484 wrong 0 padding_changed 1'))
    assert surface['gpu Metal blit'] == 'PASS' and surface['gpu Metal AIR'] == 'FAIL', surface
    fragment = rows_of(CAPTURE + probe.replace('0 clearly wrong', ''))
    assert fragment['gpu stream'] == 'PASS' and fragment['gpu Vulkan'] == 'PARTIAL', fragment
    rows = rows_of(CAPTURE + probe)
    # Console text alone proves neither a binary frame nor compositor presentation.
    partial = {'cdc frames', 'gpu system compositor', 'side keys'}
    assert partial <= rows.keys()
    for name, state in rows.items():
        assert state == ('PARTIAL' if name in partial else 'PASS'), (name, state, rows)

    # The failure the hardware actually showed: the CP refuses init, so no stream.
    refused = CAPTURE.replace("pwrup list: 17 registers", "cp init: refused e00002bc")
    rows = rows_of(refused)
    assert rows["gpu stream"] == "FAIL", rows
    assert rows["cdc frames"] == "PARTIAL" and rows["side keys"] == "PARTIAL", rows
    assert rows["power gauge"] == "PASS", rows

    # A short power-up list has to fail on its own milestone, not on the stream.
    short = CAPTURE.replace("pwrup list: 17 registers", "pwrup list: 16 registers")
    rows = rows_of(short)
    assert rows["gpu power-up list"] == "FAIL", rows
    assert rows["gpu stream"] == "PASS", rows

    # A ring base of zero means the CP has no ring; the stream may look fine.
    base = CAPTURE.replace("cp ring: base 03050000", "cp ring: base 00000000")
    rows = rows_of(base)
    assert rows["gpu ring base"] == "FAIL", rows
    print("selftest ok: %d milestones, %d contract pairs" % (len(rows), len(CONTRACT)))


def kernel_check(path):
    blob = Path(path).read_bytes()
    missing = []
    for literal, _rendered in CONTRACT:
        head = literal.split("%")[0].encode()
        if head not in blob:
            missing.append(literal)
    for literal in missing:
        print("missing in kernel: %r" % literal)
    print("contract pairs: %d, present: %d" % (len(CONTRACT), len(CONTRACT) - len(missing)))
    return 1 if missing else 0


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--kernel")
    cli.add_argument("--selftest", action="store_true")
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not args.kernel:
        cli.error("--kernel or --selftest is required")
    return kernel_check(args.kernel)


if __name__ == "__main__":
    sys.exit(main())
