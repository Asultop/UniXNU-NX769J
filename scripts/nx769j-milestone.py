#!/usr/bin/env python3
"""One boot capture, one verdict per porting milestone.

The capture report prints what the capture contains; this script says what that
means for the order the port is being brought up in, so a boot either advances a
milestone or names the reason it did not.

Usage: nx769j-milestone.py CAPTURE   |   --selftest
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

from nx769j_cdc_panic import PanicDetector

HERE = Path(__file__).resolve().parent
RING_POINTERS = re.compile(r"rptr/wptr ([0-9a-f]+)/([0-9a-f]+) shadow ([0-9a-f]+)")
GAUGE_AUTO = re.compile(r"ppid ([0-9a-f]+) r ([0-9a-f]+)")
# The pair a live scan identified on this board: PON-class ppid 0x0060, register 0xa0.
GAUGE_PPID = "0060"
GAUGE_REGISTER = "a0"
SHOT_FRAME = re.compile(r"NX769J SHOT1 ")
SHOT_REFUSED = re.compile(r"NX769J SHOT \S+ (?:request refused|no frame)")
POWERUP_COUNT = re.compile(r"pwrup list: (\d+) registers")
RING_BASE = re.compile(r"cp ring: base ([0-9a-fA-F]{8})")


def report_module():
    path = HERE / "nx769j-capture-report.py"
    spec = importlib.util.spec_from_file_location("capture_report", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verdicts(text):
    report = report_module()
    out = []

    # The first milestone is the one every later row assumes: a kernel that hands the
    # boot to userland and stays up. A panic anywhere outranks a UI that appeared before
    # it, so the panic is read first.
    detector = PanicDetector()
    detector.observe(text.encode('utf-8'))
    panic = detector.reason()
    userland = text.count("memorystatus_update") + text.count("/System/Library/")
    if panic:
        out.append(("first light", "FAIL", "the boot panicked: " + panic))
    elif userland:
        out.append(("first light", "PASS",
                    "kernel handed over and userland ran (%d userland line(s))" % userland))
    elif "Darwin Kernel Version" in text:
        out.append(("first light", "PARTIAL", "the kernel banner printed and nothing after it"))
    else:
        out.append(("first light", "FAIL", "no kernel output in the capture"))
    frames = len(SHOT_FRAME.findall(text))
    refused = len(SHOT_REFUSED.findall(text))
    if frames and not refused:
        out.append(("cdc frames", "PASS", "%d frame(s), no refusal" % frames))
    elif frames:
        out.append(("cdc frames", "PARTIAL", "%d frame(s) and %d refusal(s)" % (frames, refused)))
    elif refused:
        out.append(("cdc frames", "FAIL", "%d refusal(s) and no frame" % refused))
    else:
        out.append(("cdc frames", "FAIL", "no SHOT traffic in the capture"))

    keys = "\n".join(report.keys_section(text))
    base = report.keys_baseline_module().verdicts(text)
    wrong = [(name, why) for name, state, why in base if state == "INCONSISTENT"]
    phantom = [(name, why) for name, state, why in base if state == "PRESSED"]
    clean = base and all(state == "RELAXED" for _n, state, _w in base)
    parked = re.search(r'KEYS parked after (\d+) faults', text)
    if wrong:
        # A field that disagrees with its own raw bytes means the line cannot be
        # read as evidence for anything, so it is settled before the rest.
        out.append(("side keys", "FAIL",
                    "the baseline line contradicts itself: %s %s" % wrong[0]))
    elif phantom:
        out.append(("side keys", "FAIL",
                    "%s reads pressed at boot: that line's sense is wrong or floats" % phantom[0][0]))
    elif parked:
        # Parking is the sampler's last-line defence: it stops polling, so a
        # delivered self test edge no longer means a press can be delivered.
        out.append(("side keys", "FAIL", "the sampler parked after %s faults" % parked.group(1)))
    elif "presses:" in keys and "none in this capture" not in keys:
        # The keys section now opens with the boot baseline, so the press line has to be
        # selected by name: taking the first line would report the baseline as a press.
        press = next((line for line in keys.splitlines() if line.startswith("presses: ")), "")
        out.append(("side keys", "PASS", press.replace("presses: ", "")))
    elif clean:
        # The bus answered and every line read relaxed at boot. That is the state a
        # press has to change, so it is progress without being the milestone.
        out.append(("side keys", "PARTIAL",
                    "the sampler answered and every line read relaxed at boot"))
    elif "the delivery path works" in keys:
        out.append(("side keys", "PARTIAL", "the boot self test was delivered and nothing was pressed"))
    elif "refused the edge" in keys:
        out.append(("side keys", "FAIL", "the button service refused the self test edge"))
    else:
        out.append(("side keys", "FAIL", "no key line in the capture"))

    scan = [line for line in text.splitlines() if "BATT scan:" in line]
    if not scan:
        out.append(("gauge scan", "FAIL", "no scan line in the capture"))
    elif any("candidate(s) from" in line for line in scan):
        summary = scan[-1].split("NX769J BATT scan: ", 1)[-1]
        if " 0 candidate" in scan[-1]:
            out.append(("gauge scan", "PARTIAL", "the range was read and no window ranks: " + summary))
        else:
            out.append(("gauge scan", "PASS", summary))
    else:
        out.append(("gauge scan", "PARTIAL", "the scan stopped after " + scan[-1].split("NX769J BATT scan: ", 1)[-1]))

    auto = [line for line in text.splitlines() if "BATT auto:" in line]
    if not auto:
        out.append(("gauge auto", "FAIL", "no automatic reading line in the capture"))
    else:
        # The pair was identified on this board by a live scan, so a capture that reports a
        # different one is not progress: either the identification was wrong or the phone
        # changed. Reading any ppid as success is what made this row toothless.
        pair = GAUGE_AUTO.search(auto[-1])
        said = auto[-1].split("NX769J BATT auto: ", 1)[-1]
        if pair and pair.group(1) != GAUGE_PPID:
            out.append(("gauge auto", "FAIL",
                        "reads ppid %s r %s, the identified pair is %s/%s"
                        % (pair.group(1), pair.group(2), GAUGE_PPID, GAUGE_REGISTER)))
        elif any("report(s)" in line and "reject(s)" in line for line in auto):
            out.append(("gauge auto", "PASS", said))
        else:
            out.append(("gauge auto", "PARTIAL", said))

    gauge = "\n".join(report.gauge_section(text, 1))
    sweep = "\n".join(report.sweep_section(text))
    if "gauge candidate: ppid" in gauge and "gauge candidate: none" not in gauge:
        out.append(("power gauge", "PASS", gauge.splitlines()[-1].replace("gauge candidate: ", "")))
    elif "gaps:" in sweep:
        out.append(("power gauge", "FAIL", "incomplete sweep: " + sweep.split("gaps: ", 1)[1]))
    else:
        out.append(("power gauge", "FAIL", "the sweep covered the bus and no window ranks as the gauge"))

    blit, air, xproc, stream, quartz = report.metal_verdicts(text, include_quartz=True)
    for name, (state, reason) in [('gpu Vulkan', report.vulkan_verdict(text)),
                                  ('gpu Metal blit', blit), ('gpu Metal AIR', air),
                                  ('gpu Metal xproc', xproc), ('gpu Metal streams', stream),
                                  ('gpu QuartzCore', quartz)]:
        out.append((name, 'PARTIAL' if state == 'INCOMPLETE' else state, reason))

    gpu = "\n".join(report.gpu_section(text))
    ring = "\n".join(report.ring_decode(text, None))
    refused_init = re.search(r'cp init: refused ([0-9a-f]+)', text)
    # Any progress counts, so the furthest read pointer in the capture is the one to judge:
    # a later sample can read zero because the ring went quiet after the first burst.
    seen = [(int(r, 16), int(w, 16), int(s, 16)) for r, w, s in RING_POINTERS.findall(text)]
    rptr, wptr, shadow = max(seen) if seen else (None, None, None)
    # A sampled packet does not prove that the CP advanced or that a draw completed.
    consumed = rptr is not None and (rptr > 0 or shadow > 0)
    if refused_init:
        out.append(("gpu stream", "FAIL", "CP_INIT refused with %s: no command stream started" %
                    refused_init.group(1)))
    elif "desync at" in ring:
        out.append(("gpu stream", "FAIL", "lost alignment: " + ring.split("desync at ", 1)[1].splitlines()[0]))
    elif "overruns the window" in ring:
        out.append(("gpu stream", "PARTIAL", "window too short: " +
                    ring.split("overruns the window", 1)[1].splitlines()[0].strip()))
    elif consumed:
        out.append(("gpu stream", "PASS", "CP progress only (rptr %x, wptr %x, shadow %x)"
                    % (rptr, wptr, shadow)))
    elif rptr is not None and "opcode error" in gpu and "type 7 opcode" in ring:
        out.append(("gpu stream", "PARTIAL",
                    "the CP read none of the %d published words; the sampled opcode is only a candidate" % wptr))
    elif rptr is not None:
        out.append(("gpu stream", "FAIL",
                    "the ring was published and the CP read none of it (rptr 0, shadow %x)" % shadow))
    elif "no NX769J GPU exec line" in gpu:
        out.append(("gpu stream", "FAIL", "no execution line: the GPU path reached no ring"))
    else:
        out.append(("gpu stream", "PARTIAL", "no ring window in the capture"))
    packed = POWERUP_COUNT.search(text)
    if not packed:
        out.append(("gpu power-up list", "PARTIAL", "no power-up line: the CP path did not run"))
    elif int(packed.group(1)) == 17:
        out.append(("gpu power-up list", "PASS", "17 registers reached CP_ME_INIT"))
    else:
        out.append(("gpu power-up list", "FAIL",
                    "the CP got %s registers and the pinned list has 17" % packed.group(1)))

    base = RING_BASE.search(text)
    if not base:
        out.append(("gpu ring base", "PARTIAL", "no ring line: the ring was never attached"))
    elif int(base.group(1), 16) == 0:
        out.append(("gpu ring base", "FAIL", "CP_RB_BASE reads 0: the CP has no ring"))
    else:
        out.append(("gpu ring base", "PASS", "CP_RB_BASE %s" % base.group(1)))
    return out


def render(rows):
    width = max(len(name) for name, _state, _why in rows)
    lines = []
    for name, state, why in rows:
        lines.append("  %s  %-7s %s" % (name.ljust(width), state, why))
    counts = {}
    for _name, state, _why in rows:
        counts[state] = counts.get(state, 0) + 1
    lines.append("summary: " + ", ".join("%d %s" % (n, s.lower()) for s, n in sorted(counts.items())))
    return "\n".join(lines)


FULL = ("NX769J SHOT1 00000010\n"
        "NX769J KEYS power down\n"
        "NX769J KEYS pon 00 gpio 01 events 2 faults 0 worst 101 ms delivered 2 refused 0\n"
        "NX769J SPMI api 533 ppid 0013 owner 0\n"
        "NX769J SPMI api 559 ppid 0060 owner 0\n"
        "NX769J SPMI sweep slave 0 first 00 count 32: 2 mapped peripherals\n"
        "NX769J SPMI sweep slave 0 first a0 count 32: 2 mapped peripherals\n"
        "NX769J SPMI p 0060 r a0: 00 40 00 00 00 00 00 40 00 00 00 00 00 00\n"
        "NX769J GPU exec: RBBM_STATUS 00000003 INT 00000001 cp-int 00005 protect 00000824 "
        "opcode 00000067 rptr/wptr 00000120/00000140 shadow 00000000 fence 00000001 smmu-fsr 00000000\n"
        "NX769J GPU pm4 header 70660001 word 00000000\n"
        "pwrup list: 17 registers\n"
        "cp ring: base 03050000 cntl 0000020a\n"
        "NX769J GPU ring base 11c words 8: "
        + " ".join(["00000000"] * 4 + ["70670000"] + ["00000000"] * 3) + "\n")


def selftest():

    # A baseline decides nothing by itself, so its three states are separate rows:
    # relaxed is progress, phantom is a polarity or floating-line fault, and a field
    # that disagrees with its own bytes cannot be evidence at all.
    relaxed = "NX769J KEYS baseline pon 00 gpio 01 -> power 0 volume-down 0 volume-up 0"
    phantom = "NX769J KEYS baseline pon 80 gpio 01 -> power 1 volume-down 0 volume-up 0"
    lying = "NX769J KEYS baseline pon 00 gpio 01 -> power 0 volume-down 0 volume-up 1"
    rows = {name: state for name, state, _why in verdicts(relaxed)}
    assert rows["side keys"] == "PARTIAL", rows
    rows = {name: state for name, state, _why in verdicts(phantom)}
    assert rows["side keys"] == "FAIL", rows
    rows = {name: state for name, state, _why in verdicts(lying)}
    assert rows["side keys"] == "FAIL", rows
    pressed = relaxed + chr(10) + "NX769J KEYS volume up down"
    rows = {name: state for name, state, _why in verdicts(pressed)}
    assert rows["side keys"] == "PASS", rows
    why = [w for name, state, w in verdicts(pressed) if name == "side keys"][0]
    assert "volume up" in why and "RELAXED" not in why, why
    rows = {name: state for name, state, _why in verdicts("NX769J panic: cdc=0x906" + chr(10) + "memorystatus_update")}
    assert rows["first light"] == "FAIL", rows
    why = [w for name, state, w in verdicts("NX769J panic: cdc=0x906") if name == "first light"][0]
    assert "cdc=0x906" in why, why
    rows = {name: state for name, state, _why in verdicts("memorystatus_update: x")}
    assert rows["first light"] == "PASS", rows
    rows = {name: state for name, state, _why in verdicts("Darwin Kernel Version 22.4.0")}
    assert rows["first light"] == "PARTIAL", rows
    rows = {name: state for name, state, _why in verdicts("nothing")}
    assert rows["first light"] == "FAIL", rows
    named = "NX769J panic: cdc=0x906" + chr(10) + chr(10) + '"AMFI: No PMGR?\n" @ConfigurationSettings.cpp:152'
    why = [w for name, state, w in verdicts(named) if name == "first light"][0]
    assert "PMGR latch" in why, why
    native = 'panic(cpu 7 caller 0xffff): "AMFI: No PMGR?"'
    for header in (native, ''.join(c * 2 for c in native)):
        _, state, why = verdicts('memorystatus_update\n' + header)[0]
        assert state == 'FAIL' and 'No PMGR?' in why, (state, why)
    rows = {name: state for name, state, _why in verdicts(FULL)}
    assert rows["gpu Vulkan"] == "PARTIAL", rows
    assert rows["gpu Metal blit"] == "PARTIAL", rows
    assert rows["gpu Metal AIR"] == "PARTIAL", rows
    assert rows["gpu Metal xproc"] == "PARTIAL", rows
    assert rows["gpu Metal streams"] == "PARTIAL", rows
    assert rows["gpu QuartzCore"] == "PARTIAL", rows
    blit = report_module().blit_sample()
    assert dict((n, s) for n, s, _ in verdicts(FULL + blit))['gpu Metal blit'] == 'PASS'
    assert dict((n, s) for n, s, _ in verdicts(blit.replace('spawn 0', 'spawn 2')))['gpu Metal blit'] == 'FAIL'
    vk_pass = report_module().vulkan_sample()
    assert dict((n, state) for n, state, _ in verdicts(FULL + vk_pass))["gpu Vulkan"] == "PASS"
    failed = FULL + vk_pass.replace('guard_changed 0', 'guard_changed 12')
    assert dict((n, state) for n, state, _ in verdicts(failed))["gpu Vulkan"] == "FAIL"
    assert rows["cdc frames"] == "PASS", rows
    assert rows["side keys"] == "PASS", rows
    assert rows["power gauge"] == "PASS", rows
    assert rows["gpu stream"] == "PASS", rows
    stalled = FULL.replace('00000120/00000140 shadow 00000000', '00000000/00000140 shadow 00000000')
    rows = {name: (state, why) for name, state, why in verdicts(stalled)}
    assert rows["gpu stream"][0] == "PARTIAL", rows
    assert "read none of the 320" in rows["gpu stream"][1], rows
    quiet_ring = stalled.replace("cp-int 00005", "cp-int 00000")
    rows = {name: state for name, state, _why in verdicts(quiet_ring)}
    assert rows["gpu stream"] == "FAIL", rows
    plain = "\n".join(line for line in FULL.splitlines() if "BATT scan:" not in line)
    rows = {name: state for name, state, _why in verdicts(plain)}
    assert rows["gauge scan"] == "FAIL", rows
    scanned = FULL + "NX769J BATT scan: 1 candidate(s) from 4 window(s)\n"
    rows = {name: state for name, state, _why in verdicts(scanned)}
    assert rows["gauge scan"] == "PASS", rows
    empty = FULL + "NX769J BATT scan: 0 candidate(s) from 4 window(s)\n"
    rows = {name: state for name, state, _why in verdicts(empty)}
    assert rows["gauge scan"] == "PARTIAL", rows
    assert rows["gauge auto"] == "FAIL", rows
    arming = FULL + "NX769J BATT auto: ppid 0060 r 0a every 2000 ms\n"
    rows = {name: state for name, state, _why in verdicts(arming)}
    assert rows["gauge auto"] == "PARTIAL", rows
    wrong = FULL + "NX769J BATT auto: ppid 0034 r a0 every 2000 ms\n"
    rows = {name: state for name, state, _why in verdicts(wrong)}
    assert rows["gauge auto"] == "FAIL", rows
    why = [w for n, _s, w in verdicts(wrong) if n == "gauge auto"][0]
    assert "0034" in why and "0060/a0" in why, why
    reading = arming + "NX769J BATT auto: 78% 4008 mV, 1 report(s), 0 reject(s)\n"
    rows = {name: state for name, state, _why in verdicts(reading)}
    assert rows["gauge auto"] == "PASS", rows
    parked = FULL + "NX769J KEYS parked after 5 faults\n"
    rows = {name: state for name, state, _why in verdicts(parked)}
    assert rows["side keys"] == "FAIL", rows
    refused = FULL + "NX769J GPU cp init: refused e00002bc\n"
    rows = {name: state for name, state, _why in verdicts(refused)}
    assert rows["gpu stream"] == "FAIL", rows
    quiet = FULL.replace("NX769J SHOT1 00000010\n", "")
    rows = {name: state for name, state, _why in verdicts(quiet)}
    assert rows["cdc frames"] == "FAIL", rows
    lost = FULL.replace(" ".join(["00000000"] * 4 + ["70670000"] + ["00000000"] * 3),
                        " ".join(["00000000"] * 4 + ["70660001", "12345678", "deadbeef", "00000000"]))
    rows = {name: (state, why) for name, state, why in verdicts(lost)}
    assert rows["gpu stream"][0] == "FAIL" and "[6]" in rows["gpu stream"][1], rows
    short = FULL.replace("pwrup list: 17 registers", "pwrup list: 16 registers")
    rows = {name: state for name, state, _why in verdicts(short)}
    assert rows["gpu power-up list"] == "FAIL", rows
    unringed = FULL.replace("cp ring: base 03050000", "cp ring: base 00000000")
    rows = {name: state for name, state, _why in verdicts(unringed)}
    assert rows["gpu ring base"] == "FAIL", rows
    print("selftest ok")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("capture", nargs="?", type=Path)
    cli.add_argument("--selftest", action="store_true")
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    text = args.capture.read_text(errors="replace") if args.capture else sys.stdin.read()
    print(render(verdicts(text)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
