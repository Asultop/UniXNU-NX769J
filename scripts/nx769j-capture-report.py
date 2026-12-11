#!/usr/bin/env python3
"""Read one NX769J console capture and report what it proves.

Two questions decide the next move on this board, and both answers are already
in a captured console: where the fuel gauge answers, and where the command
processor stopped. The gauge section reuses scripts/nx769j-batt-decode.py so the
ranking rules exist once; the GPU section decodes CP_INTERRUPT_STATUS 0x823 the
way its bit assignment reads (0 opcode error, 1 ucode error, 2 hardware fault,
3 register protection with 0x824 holding the register).

Usage: nx769j-capture-report.py CAPTURE [-n 5]   |   --selftest
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DECODER = ROOT / 'scripts' / 'nx769j-batt-decode.py'

GPU_EXEC = re.compile(
    r"NX769J GPU exec: RBBM_STATUS ([0-9a-f]+) INT ([0-9a-f]+) cp-int ([0-9a-f]+) "
    r"protect ([0-9a-f]+) opcode ([0-9a-f]+) rptr/wptr ([0-9a-f]+)/([0-9a-f]+) "
    r"shadow ([0-9a-f]+) fence ([0-9a-f]+) smmu-fsr ([0-9a-f]+)")
GPU_STAGE = re.compile(r"NX769J GPU mode (\d+) stage ([0-9a-f]+)")
GPU_LINE = re.compile(r"NX769J GPU (?!exec:|mode )(.+)")

CP_BITS = ((0, 'opcode error'), (1, 'ucode error'), (2, 'hardware fault'), (3, 'register protection'))


def register_names():
    spec = importlib.util.spec_from_file_location('nx769j_gpu_regs', ROOT / 'scripts' / 'nx769j-gpu-regs.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def regs_section(text):
    """The interrupt words with their bit names attached."""
    return register_names().decode_line(text)


def decoder():
    spec = importlib.util.spec_from_file_location('nx769j_batt_decode', DECODER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def gpu_section(text):
    out = []
    stage = GPU_STAGE.findall(text)
    if stage:
        mode, state = stage[-1]
        out.append('mode %s last stage %s' % (mode, state))
    for line in GPU_LINE.findall(text)[-6:]:
        out.append('  ' + line.strip())
    execs = GPU_EXEC.findall(text)
    for (rbbm, int0, cp, protect, opcode, rptr, wptr, shadow, fence, fsr) in execs[-2:]:
        bits = int(cp, 16)
        named = [name for bit, name in CP_BITS if bits & (1 << bit)]
        r, w = int(rptr, 16), int(wptr, 16)
        out.append('RBBM_STATUS %s INT %s cp-int %s -> %s' % (rbbm, int0, cp, ', '.join(named) or 'no bit set'))
        if bits & 1:
            out.append('  offending opcode %s (CP_SQE_STAT_DATA)' % opcode)
        if bits & 8:
            out.append('  protected register %s was written' % protect)
        out.append('  ring rptr %x wptr %x (%d words pending) shadow %s fence %s smmu-fsr %s'
                   % (r, w, (w - r) & 0xfffff, shadow, fence, fsr))
        if bits & 1:
            out.extend('  ' + line for line in ring_decode(text, int(opcode, 16)))
    if not execs:
        out.append('no NX769J GPU exec line: the heartbeat did not reach a submitted ring')
    return out


SWEEP = re.compile(r"NX769J SPMI sweep slave (\d+) first ([0-9a-f]{2}) count (\d+): (\d+) mapped")
ARBITER = re.compile(r"NX769J SPMI api (\d+) ppid ([0-9a-f]{4}) owner (\d+)")

# Read out of the handset device tree: the qcom,spmi-pmic-debug children name every
# PMIC on the bus by slave address. A slave that answers without a name here is
# hardware the device tree does not describe, which is worth knowing before any
# register is interpreted.
PMICS = {
    0x0: "PMK8550", 0x1: "PM8550", 0x2: "PM8550VS", 0x3: "PM8550VS",
    0x4: "PM8550VS", 0x6: "PM8550VS", 0x7: "PM8550B", 0x8: "PM8550VE",
    0xA: "PMR735D", 0xC: "PM8010", 0xD: "PM8010",
}


def sweep_section(text):
    """Whether one boot swept the whole PMIC bus, counting mapped APIDs.

    A PPID can answer on more than one APID, so this counts APIDs the same way
    the sweep header does; unique peripherals are a deduplicated view of the
    same map and are not comparable to a sweep count.

    The arbiter map states how many peripherals each slave has; the sweep states
    what it actually walked. A slave in the map without a 0x00 and a 0xa0 window,
    or with fewer peripherals than the map, leaves the gauge unidentified, and
    that is a capture problem rather than a hardware one.
    """
    mapped, owned = {}, {}
    for _api, ppid, owner in ARBITER.findall(text):
        slave = int(ppid, 16) >> 8
        mapped[slave] = mapped.get(slave, 0) + 1
        if int(owner) != 0:
            owned.setdefault(int(owner), []).append(ppid)
    swept = {}
    for slave, first, declared, walked in SWEEP.findall(text):
        swept[(int(slave), int(first, 16))] = (int(declared), int(walked))
    if not mapped:
        return ["no arbiter map in the capture: run with nx769j-spmi=1"]
    out, gaps = [], []
    for slave in sorted(mapped):
        have = sorted(first for (s, first) in swept if s == slave)
        out.append("slave %d (%s): %d mapped APID(s), swept %s"
                   % (slave, PMICS.get(slave, "undescribed"), mapped[slave],
                   " and ".join("%d at 0x%02x" % (swept[(slave, f)][1], f) for f in have)
                   or "nothing"))
        for first in (0x00, 0xA0):
            if (slave, first) not in swept:
                gaps.append("slave %d has no 0x%02x window" % (slave, first))
            elif swept[(slave, first)][1] != mapped[slave]:
                gaps.append("slave %d walked %d of %d at 0x%02x"
                            % (slave, swept[(slave, first)][1], mapped[slave], first))
    out.append("sweep covers every mapped peripheral" if not gaps
               else "gaps: " + "; ".join(gaps))
    # Owner 0 is the AP's arbiter channel. A block owned elsewhere belongs to
    # another subsystem, so it must not be swept for a driver's own use.
    if owned:
        out.append("owned by another channel: " + ", ".join(
            "owner %d has %d APID(s) starting %s" % (o, len(p), p[0])
            for o, p in sorted(owned.items())))
    else:
        out.append("every mapped APID is owned by the AP channel")
    return out

KEYS_EDGE = re.compile(r"NX769J KEYS (power|volume up|volume down) (down|up)")
KEYS_INJECT = re.compile(r"NX769J KEYS inject (\d) (down|up)")
KEYS_STATE = re.compile(r"NX769J KEYS (?:polls (\d+) )?events (\d+) faults (\d+) worst (\d+) ms")


def keys_section(text):
    """What a capture proves about the side keys.

    Three different things can look like a working button, so they are counted
    apart: a press the sampler saw (an edge line), an edge the console injected
    (which tests delivery rather than the bus), and the sampler state line, which
    says whether the bus answered at all. The kernel log and the console echo print
    each line twice, so consecutive duplicates are folded first.
    """
    seen, previous = [], None
    for line in text.splitlines():
        bare = line.split("]: ", 1)[-1].strip()
        if bare and bare != previous:
            seen.append(bare)
        previous = bare or previous
    joined = "\n".join(seen)
    edges = KEYS_EDGE.findall(joined)
    injects = KEYS_INJECT.findall(joined)
    states = KEYS_STATE.findall(joined)
    out = []
    if not states and not edges:
        return ["no sampler line in the capture: run with nx769j-keys=1"]
    if edges:
        pairs = {}
        for name, direction in edges:
            pairs.setdefault(name, {"down": 0, "up": 0})[direction] += 1
        out.append("presses: " + ", ".join(
            "%s %d down and %d up" % (name, c["down"], c["up"]) for name, c in sorted(pairs.items())))
    else:
        out.append("presses: none in this capture")
    if injects:
        out.append("synthetic: %d edge(s) accepted: %s" % (len(injects), ", ".join(
            "key %s %s" % pair for pair in injects)))
    if states:
        _polls, events, faults, worst = states[-1]
        out.append("sampler: %s events, %s faults, worst %s ms%s"
                   % (events, faults, worst, ", parked" if "parked" in joined else ""))
        if int(events) == 0 and not edges:
            out.append("verdict: the bus answered and nothing was pressed, so this capture "
                       "cannot show a button working")
    return out

RING = re.compile(r"NX769J GPU ring@([0-9a-f]+) window (\d+):((?: [0-9a-f]{8})+)")


def ring_decode(text, opcode):
    """Where the rejected packet sits in the captured ring window.

    A type 7 header has bits 31:30 set to 11 with bit 29 clear, the opcode in bits
    23:16 and the payload count in bits 13:0. The CP stops at the packet it could not
    decode, so if the captured window contains a type 7 header with the recorded
    opcode, that word is the packet and its count says how much of the stream to
    keep next time.
    """
    match = RING.search(text)
    if not match:
        return []
    words = [int(word, 16) for word in match.group(3).split()]
    out = ["ring at %s, %d words captured" % (match.group(1), len(words))]
    for index, word in enumerate(words):
        if (word >> 30) != 3 or (word & 0x20000000):
            continue
        found, payload = (word >> 16) & 0x7F, word & 0x3FFF
        mark = " <- rejected" if found == opcode else ""
        out.append("  [%d] type 7 opcode %02x payload %d%s" % (index, found, payload, mark))
    if len(out) == 1:
        out.append("  no type 7 header in the window: widen the dump before the next run")
    return out

def gauge_section(text, limit):
    found = decoder().analyse(text)
    # The same pair arrives from the register window and from the kernel's own
    # BATT line; keep the first mention so the ranking reads once per address.
    seen, unique = set(), []
    for item in found:
        key = (item['ppid'], item['register'])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    found = unique
    out = ['%d consistent shadow pair(s) in the capture' % len(found)]
    for item in found[:limit]:
        path = ', '.join(item['path']) or 'no decoder'
        out.append('  ppid %04x r %02x raw %04x direct %d uV sram %d uV -> %s'
                   % (item['ppid'], item['register'], item['raw'],
                      item['direct_uv'], item['sram_uv'], path))
    exact = [item for item in found if len(item['path']) == 1]
    if exact:
        out.append('gauge candidate: ppid %04x r %02x, %s decoder' % (exact[0]['ppid'], exact[0]['register'], exact[0]['path'][0]))
    else:
        out.append('gauge candidate: none; no window is plausible under exactly one decoder')
    return out


def report(text, limit):
    sections = [('GPU', gpu_section(text)), ('regs', regs_section(text)),
                ('keys', keys_section(text)), ('sweep', sweep_section(text)),
                ('gauge', gauge_section(text, limit))]
    width = max(len(name) for name, _ in sections)
    lines = []
    for i, (name, body) in enumerate(sections):
        if i:
            lines.append('')
        for j, entry in enumerate(body):
            lines.append((name + ':').ljust(width + 2) + entry if j == 0 else ' ' * (width + 2) + entry)
    return '\n'.join(lines)


# One consistent shadow pair at 0xa0 whose count is the documented trap value
# 0x4000: 1.999994 V through the direct registers, 4.000006 V through the SRAM,
# so exactly one decoder is plausible and the ranking can name the gauge.
SAMPLE = (
    'NX769J SPMI api 533 ppid 0013 owner 0\n'
    'NX769J SPMI api 559 ppid 0060 owner 0\n'
    'NX769J SPMI sweep slave 0 first 00 count 32: 2 mapped peripherals\n'
    'NX769J SPMI sweep slave 0 first a0 count 32: 2 mapped peripherals\n'
    'NX769J SPMI p 0060 r a0: 00 40 00 00 00 00 00 40 00 00 00 00 00 00\n'
    'NX769J SPMI p 0064 r a0: 00 00 00 00 00 00 00 00\n'
    'NX769J BATT p 0060 v 4000 d 1999994 uV s 4000006 uV\n'
    'NX769J GPU mode 11 stage fc\n'
    'NX769J GPU exec: RBBM_STATUS 00000003 INT 00000001 cp-int 00005 protect 00000824 '
    'opcode 00000067 rptr/wptr 00000120/00000140 shadow 00000000 fence 00000001 smmu-fsr 00000000\n'
)


def selftest():
    lines = gpu_section(SAMPLE)
    joined = '\n'.join(lines)
    assert 'cp-int 00005' in joined and 'opcode error' in joined and 'hardware fault' in joined, joined
    assert 'offending opcode 00000067' in joined, joined
    assert '32 words pending' in joined, joined   # 0x140 - 0x120
    gauge = '\n'.join(gauge_section(SAMPLE, 5))
    assert 'gauge candidate: ppid 0060 r a0, sram decoder' in gauge, gauge
    # A window whose value has no shadow copy cannot be ranked.
    torn = 'NX769J SPMI p 0160 r a0: 9a 79 00 30'
    assert 'none' in '\n'.join(gauge_section(torn, 5))
    # One boot is enough only when every mapped slave was walked twice. The map
    # says slave 0 has two peripherals and slave 1 one; the sweep that misses
    # slave 1's function window must be reported as a gap, not as a result.
    partial = ('NX769J SPMI api 533 ppid 0013 owner 0\n'
               'NX769J SPMI api 534 ppid 0014 owner 0\n'
               'NX769J SPMI api 559 ppid 018d owner 0\n'
               'NX769J SPMI sweep slave 0 first 00 count 32: 2 mapped peripherals\n'
               'NX769J SPMI sweep slave 0 first a0 count 32: 2 mapped peripherals\n')
    gaps = '\n'.join(sweep_section(partial))
    assert 'slave 1 has no 0x00 window' in gaps and 'slave 1 has no 0xa0 window' in gaps, gaps
    whole = partial + ('NX769J SPMI sweep slave 1 first 00 count 32: 1 mapped peripherals\n'
                       'NX769J SPMI sweep slave 1 first a0 count 32: 1 mapped peripherals\n')
    covered = '\n'.join(sweep_section(whole))
    assert 'slave 1 (PM8550): 1 mapped APID(s), swept 1 at 0x00 and 1 at 0xa0' in covered, covered
    # A slave the device tree does not describe is named as such rather than guessed.
    strange = 'NX769J SPMI api 900 ppid 0e02 owner 0\n'
    assert 'slave 14 (undescribed)' in '\n'.join(sweep_section(strange))
    # A block owned by another arbiter channel is reported, not swept as ours.
    theirs = ('NX769J SPMI api 533 ppid 0013 owner 0\n'
              'NX769J SPMI api 534 ppid 0712 owner 2\n')
    # A press the sampler saw is what proves the button, and the same line arrives
    # twice (kernel log and console echo), so it must count once.
    pressed = ("[   40.1]: NX769J KEYS power down\n"
               "NX769J KEYS power down\n"
               "[   40.3]: NX769J KEYS power up\n"
               "NX769J KEYS power up\n"
               "[   45.0]: NX769J KEYS polls 40 events 2 faults 0 worst 101 ms down 0 pon 00 gpio 01\n")
    # The ring window is what identifies a rejected packet offline: a type 7
    # header with the recorded opcode is the packet itself, and its payload count
    # says how much of the stream the next capture has to keep.
    ring = ("NX769J GPU exec: RBBM_STATUS 00000003 INT 00000001 cp-int 00005 protect 00000824 "
            "opcode 00000067 rptr/wptr 00000120/00000140 shadow 00000000 fence 00000001 smmu-fsr 00000000\n"
            "NX769J GPU ring@120 window 16: 00000000 c0670020 00000000 00000000 00000000 00000000 "
            "00000000 00000000 c0000034 00000000 00000000 00000000 00000000 00000000 00000000 00000000\n")
    decoded = "\n".join(ring_decode(ring, 0x67))
    assert "type 7 opcode 67 payload 32 <- rejected" in decoded, decoded
    assert "type 7 opcode 00 payload 52" in decoded, decoded
    keys = "\n".join(keys_section(pressed))
    assert "presses: power 1 down and 1 up" in keys, keys
    assert "cannot show a button working" not in keys, keys
    parked = "[   90.0]: NX769J KEYS polls 900 events 0 faults 16 worst 900 ms down 0 pon 10 gpio 01 parked\n"
    stopped = "\n".join(keys_section(parked))
    assert "parked" in stopped and "cannot show a button working" in stopped, stopped
    other = '\n'.join(sweep_section(theirs))
    assert 'owned by another channel: owner 2 has 1 APID(s) starting 0712' in other, other
    assert 'covers every mapped peripheral' in covered, covered
    short = ('NX769J SPMI api 533 ppid 0013 owner 0\n'
             'NX769J SPMI api 534 ppid 0014 owner 0\n'
             'NX769J SPMI sweep slave 0 first 00 count 32: 1 mapped peripherals\n'
             'NX769J SPMI sweep slave 0 first a0 count 32: 2 mapped peripherals\n')
    walked = '\n'.join(sweep_section(short))
    assert 'slave 0 walked 1 of 2 at 0x00' in walked, walked
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('capture', nargs='?', type=Path)
    cli.add_argument('-n', type=int, default=5, help='gauge candidates to print')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    text = args.capture.read_text(errors='replace') if args.capture else sys.stdin.read()
    print(report(text, args.n))
    return 0


if __name__ == '__main__':
    sys.exit(main())