#!/usr/bin/env python3
"""Read one NX769J console capture and report what it proves.

Two questions decide the next move on this board, and both answers are already
in a captured console: where the fuel gauge answers, and where the command
processor stopped. The gauge section reuses scripts/nx769j-batt-decode.py so the
ranking rules exist once; the GPU section decodes CP_INTERRUPT_STATUS 0x823 the
way its bit assignment reads (0 opcode error, 1 ucode error, 2 hardware fault,
4 register protection with 0x824 holding the register).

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
    r"protect ([0-9a-f]+) (?:stat ([0-9a-f]+) )?opcode ([0-9a-f]+) rptr/wptr ([0-9a-f]+)/([0-9a-f]+) "
    r"shadow ([0-9a-f]+) fence ([0-9a-f]+)(?: rptraddr ([0-9a-f]+))?(?: sqe ([0-9a-f]+))? smmu-fsr ([0-9a-f]+)")
GPU_STAGE = re.compile(r"NX769J GPU mode (\d+) stage ([0-9a-f]+)")
GPU_LINE = re.compile(r"NX769J GPU (?!exec:|mode )(.+)")

# Bit positions from A6XX_CP_INT in the pinned a6xx.xml (CP_INTERRUPT_STATUS 0x823):
# 0 opcode, 1 ucode, 2 hardware fault, 4 register protection, 5 AHB, 6 VSD parity,
# 7 illegal instruction. Bit 3 is not assigned, so a value with only bit 3 set names
# nothing and is reported as an unknown bit rather than as a protection error.
# 8..12 repeat the four classes for LPAC and 13..17 for BV, the preemption ring the
# board submits through, so a BV stop is named instead of falling through to the
# unnamed mask.
CP_BITS = ((0, 'opcode error'), (1, 'ucode error'), (2, 'hardware fault'),
           (4, 'register protection'), (5, 'AHB error'), (6, 'VSD parity error'),
           (7, 'illegal instruction'),
           (8, 'LPAC opcode error'), (9, 'LPAC ucode error'), (10, 'LPAC hardware fault'),
           (11, 'LPAC register protection'), (12, 'LPAC illegal instruction'),
           (13, 'BV opcode error'), (14, 'BV ucode error'), (15, 'BV hardware fault'),
           (16, 'BV register protection'), (17, 'BV illegal instruction'))


# RBBM_STATUS (0x0210) from the same XML. The two low bits are AHB masters and
# bit 2 is the CP core, so 00000003 reads as both AHB masters waiting with the CP
# core idle - a transaction in flight that is not the CP computing.
RBBM_BITS = ((0, 'CX AHB master busy'), (1, 'CP AHB master busy'), (2, 'CP busy'),
             (3, 'GFX DBGC busy'), (4, 'VBIF busy'), (5, 'TSE busy'), (6, 'RAS busy'),
             (7, 'RB busy'), (8, 'CCU busy'), (9, 'A2D busy'), (10, 'LRZ busy'),
             (11, 'COM/DCOM busy'), (12, 'PC dcall busy'), (13, 'PC/VSD busy'),
             (14, 'tessellator busy'), (15, 'VFD busy'), (16, 'VPC busy'),
             (17, 'UCHE busy'), (18, 'SP busy'), (19, 'TPL1 busy'), (20, 'VSC busy'),
             (21, 'HLSQ busy'), (22, 'GPU busy ignoring CP AHB'), (23, 'GPU busy ignoring AHB'))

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



RING_LINE = re.compile(r"NX769J cp ring: base ([0-9a-fA-F]{8}) cntl ([0-9a-fA-F]{8})")


def ring_size_decode(cntl):
    """(ring_bytes, block_bytes) under the ring component formula, or None."""
    value = int(cntl, 16) if isinstance(cntl, str) else cntl
    if value == 0:
        return None
    bufsz, blksz = value & 0x3f, (value >> 8) & 0x3f
    return (1 << bufsz) * 8, (1 << blksz) * 8


def ring_section(text):
    """What the readback of CP_RB_BASE/CP_RB_CNTL says about the ring."""
    found = RING_LINE.search(text)
    if not found:
        return []
    base, cntl = found.group(1), found.group(2)
    out = ["cp ring base %s cntl %s" % (base, cntl)]
    if base == "00000000":
        out.append("  base reads 0: the CP has no ring address")
    sizes = ring_size_decode(cntl)
    if sizes is None:
        out.append("  CP_RB_CNTL reads 0: the ring has no size and no block size")
        return out
    ring_bytes, block_bytes = sizes
    out.append("  ring %d B, block %d B" % (ring_bytes, block_bytes))
    if ring_bytes < 8192:
        out.append("  %d B is smaller than one 8 KiB ring, so the size field cannot be read at face value" % ring_bytes)
    return out

SQE_LINE = re.compile(r"NX769J GPU sqe: base ([0-9a-f]+) first ([0-9a-f]+)")


def sqe_decode(text):
    """What the microcode buffer and its base say together."""
    found = SQE_LINE.search(text)
    if not found:
        return []
    base, first = found.group(1), found.group(2)
    out = ["sqe image: base %s first %s" % (base, first)]
    if int(base, 16) == 0:
        out.append("  the buffer that holds the microcode has no iova")
    if int(first, 16) == 0:
        out.append("  the buffer starts with a zero word: the copy into it did not run or did not land")
    return out


WPTR_FENCE = re.compile(r"wptr (\d+)/(\d+)/(\d+)/(\d+)(?: fencepolls (\d+))?")


def wptr_decode(text):
    """What the write-pointer counters say about telling the CP there is work."""
    found = WPTR_FENCE.findall(text)
    if not found:
        return []
    writes, dropped, repeated, stuck, polls = (int(v or 0) for v in found[-1])
    out = ["doorbell: %d write(s), %d answered only after a drop, %d repeat(s), %d given up"
           % (writes, dropped, repeated, stuck)]
    if writes == 0:
        out.append("  the ring never rang the doorbell: the CP was never told there was work")
    elif stuck:
        out.append("  the last write was still dropped after 200 tries and success was returned")
    elif dropped or repeated:
        out.append("  the GMU dropped a write while the GPU domain was not ready, and the ring gave it again")
    elif polls:
        out.append("  the first write was taken and the fence hook was read %d time(s)" % polls)
    else:
        out.append("  no drop and no repeat with no poll: the ring's fence hook was never reached, so a"
                   " dropped write would read the same way")
    return out


DOORBELL_REG = re.compile(r"rptr/wptr ([0-9a-f]+)/([0-9a-f]+)")
DOORBELL_SHADOW = re.compile(r"shadow ([0-9a-f]+)")


def landed_decode(text):
    """Whether the doorbell reached the CP, from the register, the shadow and the counters.

    Each field alone is ambiguous. A zero write pointer is either a write that did not land
    or one that was never made, and a zero read pointer is either an idle CP or a CP that was
    never told anything, so the three are read together instead of one at a time.
    """
    # Keep all fields in one heartbeat. Retain standalone legacy snippets.
    if 'NX769J GPU exec:' in text:
        text = text.rsplit('NX769J GPU exec:', 1)[1].split('\n', 1)[0]
    counters = WPTR_FENCE.findall(text)
    pair = DOORBELL_REG.findall(text)
    shadow = DOORBELL_SHADOW.findall(text)
    if not counters or not pair:
        return []
    writes, stuck = int(counters[-1][0]), int(counters[-1][3])
    rptr, wptr = (int(value, 16) for value in pair[-1])
    shadow_words = int(shadow[-1], 16) if shadow else None
    out = []
    if writes == 0:
        out.append("  land: the ring never wrote a pointer, so there is nothing for the CP to read")
    elif wptr == 0 and stuck:
        out.append("  land: the ring wrote a pointer %d time(s) and every one was still dropped"
                   " after the last try, so the register reads zero" % writes)
    elif wptr == 0:
        out.append("  land: the ring wrote a pointer and the register still reads zero")
    elif rptr == 0 and not shadow_words:
        out.append("  land: the register holds wptr %x and the read pointer is still zero"
                   " - the CP was told and has not read" % wptr)
    else:
        out.append("  land: %d words pending, rptr %x wptr %x"
                   % ((wptr - rptr) % RING_WORDS, rptr, wptr))
    return out


# GpuCommand.cpp allocates a 32 KiB ring. Both pointers count dwords.
RING_WORDS = 32768 // 4


def gpu_samples(text):
    """Bind each fault and the final state to their own CDC windows."""
    samples = list(GPU_EXEC.finditer(text))
    for i, sample in enumerate(samples):
        following = samples[i + 1] if i + 1 < len(samples) else None
        end = following.start() if following else len(text)
        if following and sample[0] == following[0] and text.count('\n', sample.end(), end) <= 1:
            continue  # Consecutive raw and timestamped copies precede one ring dump.
        if int(sample[3], 16) or int(sample[2], 16) & (1 << 23) or not following:
            yield sample.groups(), text[sample.end():end]


def gpu_section(text):
    out = []
    stage = GPU_STAGE.findall(text)
    if stage:
        mode, state = stage[-1]
        out.append('mode %s last stage %s' % (mode, state))
    for line in [s for s in GPU_LINE.findall(text) if not s.startswith('ring')][-6:]:
        out.append('  ' + line.strip())
    execs = list(gpu_samples(text))
    layout = pm4_layout(text)
    for fields, window in execs:
        rbbm, int0, cp, protect, statword, opcode, rptr, wptr, shadow, fence, rptraddr, sqebase, fsr = fields
        selector = statword or None
        bits = int(cp, 16)
        named = [name for bit, name in CP_BITS if bits & (1 << bit)]
        r, w = int(rptr, 16), int(wptr, 16)
        unnamed = bits & ~sum(1 << bit for bit, _name in CP_BITS) & 0xfffff
        if named:
            said = ', '.join(named)
        elif bits:
            said = 'unnamed bit(s) %05x' % unnamed
        else:
            said = 'no bit set'
        out.append('RBBM_STATUS %s INT %s cp-int %s -> %s' % (rbbm, int0, cp, said))
        rbbm_bits = int(rbbm, 16)
        busy = [name for bit, name in RBBM_BITS if rbbm_bits & (1 << bit)]
        out.append('  RBBM_STATUS %s -> %s' % (rbbm, ', '.join(busy) or 'no busy bit set'))
        if not (rbbm_bits & 4) and (rbbm_bits & 3):
            out.append('  the CP core is idle while its AHB masters are busy: '
                       'a transaction is in flight, so this is not the CP computing')
        if bits & 1:
            if selector is None:
                out.append('  SQE stat word %s: the capture carries no selector, so the word is not proven to be '
                           'the offending opcode' % opcode)
            elif selector == '1':
                out.append('  CP_SQE_STAT_DATA %s with selector 1: a possible offending opcode' % opcode)
                if int(opcode, 16) == 0x48:
                    out.append('  0x48 is also the opcode of the CP_ME_INIT packet this port sends,'
                               ' so the word names either that packet or a coincidence')
            else:
                out.append('  SQE stat word %s with selector %s, not 1: the word is not the offending opcode'
                           % (opcode, selector))
        if bits & 0x10:
            out.append('  protected register %s was written (CP_PROTECT_STATUS)' % protect)
        elif protect != '00000000':
            out.append('  CP_PROTECT_STATUS %s is not this stop: the protection bit is clear' % protect)
        out.append('  ring rptr %x wptr %x (%d words pending) shadow %s fence %s smmu-fsr %s'
                   % (r, w, (w - r) % RING_WORDS, shadow, fence, fsr))
        if not rptraddr:
            out.append('  the capture carries no CP_RB_RPTR_ADDR, so the shadow above is this port' + chr(39) + 's page and not proof the CP wrote it')
        elif int(rptraddr, 16) == 0:
            out.append('  CP_RB_RPTR_ADDR reads 0: the CP has nowhere to write the read pointer shadow')
        else:
            out.append('  CP_RB_RPTR_ADDR %s: the CP writes the read pointer shadow there' % rptraddr)
        if sqebase:
            if int(sqebase, 16) == 0:
                out.append('  CP_SQE_INSTR_BASE reads 0: the CP has no microcode address')
            else:
                out.append('  CP_SQE_INSTR_BASE %s: the CP is pointed there for its microcode' % sqebase)
        else:
            out.append('  the capture carries no CP_SQE_INSTR_BASE field')
        if bits:
            candidate = int(opcode, 16) if selector == '1' and bits & 1 else None
            decoded = ring_decode(window, candidate, r, layout)
            out.extend('  ' + line for line in (decoded or ['no ring window for this fault']))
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
KEYS_INJECT = re.compile(r"NX769J KEYS inject (\d) (down|up)(?: (delivered|refused))?")
KEYS_SELFTEST = re.compile(r"NX769J KEYS selftest volume up down (delivered|refused) up (delivered|refused)")
KEYS_STATE = re.compile(r"NX769J KEYS (?:polls (\d+) )?(?:pon [0-9a-f]{2} gpio [0-9a-f]{2} )?"
                        r"events (\d+) faults (\d+) worst (\d+) ms"
                        r"(?: delivered (\d+) refused (\d+))?")


def keys_baseline_module():
    """The sibling decoder for the boot baseline line, loaded by path: the file name
    has a dash, so it cannot be imported by name."""
    path = Path(__file__).resolve().parent / "nx769j-keys-baseline.py"
    spec = importlib.util.spec_from_file_location("keys_baseline", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
    base = keys_baseline_module().verdicts(joined)
    out = []
    for name, state, why in base:
        if state != "MISSING":
            out.append("baseline %s: %s (%s)" % (name, state, why))
    if not states and not edges and all(state == "MISSING" for _n, state, _w in base):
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
        accepted = [edge for edge in injects if edge[2] != "refused"]
        out.append("synthetic: %d edge(s), %d accepted: %s" % (
            len(injects), len(accepted),
            ", ".join("key %s %s %s" % tuple(edge) for edge in injects)))
    # A boot self-test proves the delivery path without a press: the same entry
    # point a button uses, called once by the sampler, and its answer recorded.
    selftest = KEYS_SELFTEST.search(joined)
    if selftest:
        out.append("selftest: volume up down %s, up %s" % selftest.groups())
    if states:
        _polls, events, faults, worst = states[-1][:4]
        counters = states[-1][4:]
        park = ", parked" if "parked" in joined else ""
        tail = ""
        if counters[0] is not None:
            tail = ", delivered %s refused %s" % counters
        out.append("sampler: %s events, %s faults, worst %s ms%s%s"
                   % (events, faults, worst, park, tail))
        if int(events) == 0 and not edges:
            if selftest and "delivered" in selftest.groups():
                out.append("verdict: the delivery path works and nothing was pressed, so this "
                           "capture tests HID delivery rather than the bus")
            elif selftest:
                out.append("verdict: the button service refused the edge, so the press never "
                           "reached HID")
            else:
                out.append("verdict: the bus answered and nothing was pressed, so this capture "
                           "cannot show a button working")
    return out

RING = re.compile(r"NX769J GPU ring base ([0-9a-f]+) words (\d+):((?: [0-9a-f]{8})+)")
RING_OLD = re.compile(r"NX769J GPU ring@([0-9a-f]+) window (\d+):((?: [0-9a-f]{8})+)")
PM4 = re.compile(r"NX769J GPU pm4 header ([0-9a-f]{8}) word ([0-9a-f]{8})")


def pm4_layout(text):
    """Which bits of a header word carry the opcode, taken from the device.

    The port writes one packet of its own, CP_SET_SECURE_MODE with a one-word
    payload, and the log carries that header. Matching opcode 0x66 and count 1
    against it fixes the two fields by construction instead of by memory, which
    matters because a stop-point capture is read exactly once.
    """
    match = PM4.search(text)
    if not match:
        return None
    header = int(match.group(1), 16)
    for shift in (16, 8):
        if (header >> shift) & 0x7F == 0x66 and header & (0x3fff if shift == 16 else 0xff) == 1:
            return {"type": header >> 28, "shift": shift, "header": header}
    return None


def ring_decode(text, opcode, rptr=None, layout=None):
    """Decode one window. RPTR is a position, not proof of a bad packet."""
    match = RING.search(text) or RING_OLD.search(text)
    if not match:
        return []
    words = [int(word, 16) for word in match.group(3).split()]
    declared = int(match[2])
    if len(words) == 2 * declared and words[::2] == words[1::2]:
        words = words[::2]
    if len(words) != declared:
        return ['ring base %s: declared %d words, received %d; ambiguous capture' %
                (match[1], declared, len(words))]
    offset = (rptr - int(match[1], 16)) % RING_WORDS if rptr is not None else 4
    layout = layout or pm4_layout(text)
    if layout:
        head = "ring base %s, %d words captured, calibrated from the builder: type %x, opcode bits %d:%d" % (
            match.group(1), len(words), layout["type"], layout["shift"] + 6, layout["shift"])
    else:
        head = "ring base %s, %d words captured, layout uncalibrated: no pm4 header line" % (
            match.group(1), len(words))
    out = [head]

    def header(word):
        """(type, opcode or register, count), excluding parity bits."""
        if word >> 28 == 4:
            return 4, (word >> 8) & 0x7ffff, word & 0x7f
        if layout and layout['shift'] == 8 and word >> 28 == layout['type']:
            return layout['type'], (word >> 8) & 0x7f, word & 0xff
        if word >> 28 == 7 or (not layout and word >> 29 == 6):
            return 7, (word >> 16) & 0x7f, word & 0x3fff
        return None

    # Walk the window the way the CP does: a header says how many words follow
    # it, so a word that is not a header where one is due means the stream lost
    # its alignment earlier, not that the CP stopped for an unknown reason.
    index, packets, desync = 0, 0, None
    # Unused ring space is zero, and the window starts before the read pointer, so
    # leading zeros are padding rather than a desync.
    while index < len(words) and words[index] == 0:
        index += 1
    if index:
        out.append("  %d leading zero word(s): unused ring space" % index)
    while index < len(words):
        parsed = header(words[index])
        if parsed is None:
            if not any(words[index:]):
                out.append("  %d trailing zero word(s): unused ring space" % (len(words) - index))
                index = len(words)
                break
            desync = index
            out.append("  desync at [%d] word %08x: no header where packet %d expected one"
                       % (index, words[index], packets))
            break
        kind, found, count = parsed
        where = " [rptr]" if index == offset else ""
        field = 'register %05x' % found if kind == 4 else 'opcode %02x' % found
        note = ' (opcode match)' if kind == 7 and found == opcode else ''
        if kind == 7 and found == 0x3f and count == 3 and index + 3 < len(words):
            lo, hi, size = words[index + 1:index + 4]
            note += ' CP_INDIRECT_BUFFER iova 0x%x dwords %d' % (hi << 32 | lo, size & 0xfffff)
        out.append('  [%d]%s type %x %s payload %d%s' % (index, where, kind, field, count, note))
        packets += 1
        index += 1 + count
    if packets and desync is None and index > len(words):
        out.append("  walk overruns the window by %d words: the last packet is truncated" % (index - len(words)))
    elif packets and desync is None:
        out.append("  walk: %d packet(s), aligned to the end of the window" % packets)
    if packets == 0 and desync is None:
        out.append("  no packet header in the window: the stop point is outside it")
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


# The console can insert a container-cache message in the middle of "other".
# Remove only this known shape. Never include arbitrary console text in a verdict.
CONTAINER_LOG = re.compile(r"(?:\[ *\d+\.\d+\]: )?ustate: caching container path \{[^{}\r\n]*\}")
VK_CALL = re.compile(r'part (\d+): (vk\w+)(?: \([^)]*\))? -> (-?\d+)\b')
VK_GUARD = re.compile(r'part ([24]) readback: correct (\d+) untouched (\d+) wrong (\d+) guard_changed (\d+)\b')
VK_CLEAR = re.compile(r'part 3: pixels [a-f0-9]+ [a-f0-9]+ \.\.\. [a-f0-9]+, (\d+) of 4096 wrong\b')
VK_DRAW = re.compile(r'part 5: pixel \(8,8\) ([a-f0-9]{8}) \(56,56\) ([a-f0-9]{8}); '
                     r'green (\d+) black (\d+) other (\d+); (\d+) clearly wrong\b')


def vulkan_attempt(lines):
    """Require the board probe's ordered checkpoints, not just a successful submit."""
    required = ['start', 'vkCreateInstance', 'vkEnumeratePhysicalDevices', 'Adreno 750', 'vkCreateDevice']
    for n in range(2, 6):
        if n in (2, 4):
            required.append(f'{n}:vkFlushMappedMemoryRanges')
        required.extend(f'{n}:{call}' for call in ('vkQueueSubmit', 'vkWaitForFences', 'vkInvalidateMappedMemoryRanges'))
        required.append(f'{n}:readback')
    required.append('PASS (0 failures)')
    seen, errors = [], []
    for line in lines:
        if m := VK_CALL.match(line):
            part, call, result = m.groups()
            if int(result):
                errors.append(f'part {part} {call} returned {result}')
            seen.append(call if part == '1' else f'{part}:{call}')
        elif m := VK_GUARD.match(line):
            part, correct, untouched, wrong, guard = map(int, m.groups())
            if correct != (4100 if part == 2 else 4096) or untouched or wrong or guard:
                errors.append(f'part {part} correct {correct} untouched {untouched} wrong {wrong} guard_changed {guard}')
            seen.append(f'{part}:readback')
        elif m := VK_CLEAR.match(line):
            if int(m[1]):
                errors.append(f'clear: {m[1]} wrong pixels')
            seen.append('3:readback')
        elif m := VK_DRAW.match(line):
            if m.groups() != ('ff00ff00', 'ff000000', '2016', '2080', '0', '0'):
                errors.append(f'draw: green {m[3]} black {m[4]} other {m[5]} wrong {m[6]}')
            seen.append('5:readback')
        elif m := re.match(r'(PASS|FAIL) \((\d+) failures\)', line):
            if m[1] != 'PASS' or int(m[2]):
                errors.append(m[0])
            seen.append(m[0])
        elif line.startswith('start'):
            seen.append('start')
        elif re.match(r"device 'Turnip Adreno \(TM\) 750\b", line):
            seen.append('Adreno 750')
        elif m := re.match(r'part (\d+) first mismatch at byte (\d+)', line):
            errors.append(f'part {m[1]} mismatch at byte {m[2]}')
        elif re.search(r'\bFAIL\b', line):
            errors.append('client reported FAIL')
    if errors:
        return 'FAIL', '; '.join(dict.fromkeys(errors))
    # A second terminal without a start, or evidence arriving after the terminal,
    # cannot complete an earlier fragment.
    actual = [item for item in seen if item in required]
    if actual != required:
        missing = next((item for item in required if item not in actual), None)
        return 'INCOMPLETE', ('missing ' + missing if missing else 'ambiguous checkpoint order')
    return 'PASS', 'five stages, guarded readbacks and 2016 green / 2080 black pixels'


def vulkan_verdict(text):
    """Keep attempts separate. A good retry cannot erase a failed or truncated run."""
    records = [CONTAINER_LOG.sub('', m[1]) for m in re.finditer(r'VKTEST: ([^\r\n]*)', text)]
    if not records:
        return 'INCOMPLETE', 'no VKTEST records'
    runs = []
    for record in records:
        if record.startswith('TU_DEBUG='):
            continue
        if not runs or re.match(r'start\b', record):
            runs.append([])
        runs[-1].append(record)
    verdicts = [vulkan_attempt(run) for run in runs]
    for status in ('FAIL', 'INCOMPLETE'):
        for number, (state, reason) in enumerate(verdicts, 1):
            if state == status:
                return state, f'attempt {number}: {reason}'
    if not verdicts:
        return 'INCOMPLETE', 'no VKTEST start record'
    return 'PASS', f'{len(runs)} complete attempt(s); {verdicts[-1][1]}'


def vulkan_sample():
    """Synthetic positive control for the CDC report and the capture rehearsal."""
    rows = ['start', 'part 1: vkCreateInstance -> 0', 'part 1: vkEnumeratePhysicalDevices -> 0',
            "device 'Turnip Adreno (TM) 750'", 'part 1: vkCreateDevice -> 0']
    for n, result in enumerate((
            'readback: correct 4100 untouched 0 wrong 0 guard_changed 0',
            ': pixels ffbf8040 ffbf8040 ... ffbf8040, 0 of 4096 wrong',
            'readback: correct 4096 untouched 0 wrong 0 guard_changed 0',
            ': pixel (8,8) ff00ff00 (56,56) ff000000; green 2016 black 2080 other 0; 0 clearly wrong'), 2):
        if n in (2, 4):
            rows.append(f'part {n}: vkFlushMappedMemoryRanges -> 0')
        rows.extend(f'part {n}: {name} -> 0' for name in ('vkQueueSubmit', 'vkWaitForFences', 'vkInvalidateMappedMemoryRanges'))
        rows.append(f'part {n}' + ('' if result.startswith(':') else ' ') + result)
    rows.append('PASS (0 failures)')
    return ''.join('VKTEST: ' + row + '\n' for row in rows)


METAL_CHILD = 'VKTEST: /private/var/ngpu/bin/mtltest -> '
BLIT_ROWS = (
    'start', 'device Turnip Adreno (TM) 750 (raytracing disabled) class NativeBridgeMetalDevice',
    'queue ready', 'commit fill+copy',
    'PASS completed bytes 16384 fill_wrong 0 copy_wrong 0 guard_changed 0',
)
AIR_ROWS = (
    'start', 'fixture bytes 7536 loader 1',
    'commit compute', 'compute 4096 wrong 0 guard_changed 0',
    'commit private', 'private 64x64 stride 256 green 2016 black 2080 wrong 0 padding_changed 0',
    'commit surface', 'surface 1125x2436 stride 4608 green 2016 black 2738484 wrong 0 padding_changed 0',
    'PASS compute private surface',
)
# The kernel can interrupt a console write between two characters. Only join
# the observed enter/init pair for the same process, never arbitrary log lines.
METAL_MEMORY_LOG = re.compile(
    r'(?<=\w)(?:\[ *\d+\.\d+\]: )?/System/Library/[\w./-]+/(?P<proc>[\w.-]+)'
    r'\[(?P<pid>\d+)\] ==> (?:\(apply-protobox\)|(?P=proc))'
    r'memorystatus_update\(enter\): pid (?P=pid), priority \d+, dirty=0x[0-9a-f]+, '
    r'Active\(-?\d+MB [A-Z ]+\), Inactive\(-?\d+MB, [A-Z ]+\)\r?\n'
    r'\[ *\d+\.\d+\]: memorystatus_update: init: limit on pid (?P=pid) \(-?\d+MB [A-Z ]+\) '
    r'targeting priority\(\d+\) dirty\?=0x[0-9a-f]+ *\r?\n(?=\w)')
# A duplicate APFS flush and a timestamped cache record interrupted the last
# word in a frame report. Require the same flush twice and retain the error count.
METAL_FLUSH_LOG = re.compile(
    r'(?<=paddin)(?P<flush>tx_flush:1241: disk1 xid \d+ tx stats: # \d+ finish \d+ enter \d+ '
    r'wait \d+ \d+us close \d+us flush \d+us)\r?\n\[ *\d+\.\d+\]: (?P=flush)\r?\n'
    r"\[ *\d+\.\d+\]: ustate: caching container path \{'[\w.-]+' : '/[\w./-]+'\}"
    r'ktrace: changing state from 0 to 2, owned by tailspind\[\d+\](?=g \d+\r?\n)')
# An exit print and its timestamped copy can straddle the final byte of a
# stream row. Preserve the actual byte even when it fails pixel comparison.
METAL_EXIT_LOG = re.compile(
    r'(?P<head>MTLSTREAM: (?:mach|id) red [0-9a-f]{62})'
    r'(?P<exit>NX769J exit pid \d+ [\w.-]+: status )'
    r'(?P<detail>0x[0-9a-f]+ reason \d+/0x[0-9a-f]+ csflags 0x[0-9a-f]+ *)\r?\n'
    r'\[ *\d+\.\d+\]: (?P=exit)(?P<byte>[0-9a-f]{2})\r?\n(?P=detail)(?=\r?\n)')
METAL_RECORD = re.compile(r'(MTLBLIT|MTLAIR|MTLXPROC|MTLSTREAM|MTLQC): ([^\r\n]*)|' + re.escape(METAL_CHILD) +
                          r'([^\r\n]*)|NX769J WD armed boot=|VKTEST: start\b')


def blit_sample(air=False, xproc=False, stream=False, quartz=False):
    stream = stream or quartz
    xproc = xproc or stream
    rows = ''.join('MTLBLIT: ' + row + '\n' for row in BLIT_ROWS)
    if air or xproc:
        rows += ''.join('MTLAIR: ' + row + '\n' for row in AIR_ROWS)
    if xproc:
        rows += ('MTLXPROC: start pid 157 id 3 seed 1\n'
                 'MTLXPROC: ready pid 176 id 3 A750 1125x2436 stride 4608 imports 1\n')
        for n, color in enumerate(('ff0000ff', 'ffff0000', 'ff00ff00'), 1):
            rows += f'MTLXPROC: frame {n} pid 176 id 3 seed 1 bgra {color} shader 0 blit 0 cpu 0 padding 0\n'
        rows += 'MTLXPROC: reader pid 176 status 0\nMTLXPROC: PASS frames 3 imports 1\n'
    if stream:
        for mode, pid in [('id', 187), ('mach', 191)]:
            tag = f'MTLSTREAM: {mode} '
            rows += tag + 'start pid 157 id 3 seed 1\n'
            if mode == 'mach':
                rows += tag + 'lookup slots 3 cleared 1 released 1 surface 1\n'
            rows += tag + f'ready pid {pid} id 3 A750 1125x2436 stride 4608 imports 1\n'
            rows += tag + 'red fefdfcfbfaf9f8f7f6f5f4f3f2f1f0efeeedecebeae9e8e7e6e5e4e3e2e1e0df\n'
            rows += tag + f'read pid {pid} id 3 seed 1 changes 0 frames 32 pixels 131072 wrong 0\n'
            rows += tag + f'reader pid {pid} status 0\n'
            rows += tag + 'PASS pid 157 id 3 seed 1 changes 0 frames 32 imports 1\n'
    if quartz:
        rows += ('MTLQC: start bytes 1014208\n'
                 'MTLQC: functions 141 fixed_vert_lph_spc fixed_frag_lph_cph\n')
        for mode, bgra in [('red', '0000ffff'), ('black', '000000ff'), ('astc', '0000ffff')]:
            rows += (f'MTLQC: {mode} constants 4 58\nMTLQC: {mode} submit\n'
                     f'MTLQC: {mode} bgra {bgra} pixels 4096 transparent 0 blue 0\n')
        rows += 'MTLQC: PASS draws 3 pixels 12288\n'
    return rows + METAL_CHILD + 'spawn 0, exit status 0\n'


def metal_runs(text):
    """Keep each launcher wait status with its own blit, AIR and reader records."""
    runs = []
    current = None
    text = METAL_EXIT_LOG.sub(r'\g<head>\g<byte>', text)
    text = METAL_FLUSH_LOG.sub('', text)
    for m in METAL_RECORD.finditer(METAL_MEMORY_LOG.sub('', text)):
        if m[1] is None and m[3] is None:
            current = None
            continue
        tag = m[1] or 'child'
        line = CONTAINER_LOG.sub('', m[3] if tag == 'child' else m[2]).strip()
        if current is None or (tag == 'MTLBLIT' and line == 'start'):
            current = []
            runs.append(current)
        current.append((tag, line))
        if tag == 'child':
            current = None
    return runs


def metal_attempt(run, air):
    expected = [('MTLBLIT', row) for row in BLIT_ROWS]
    if air:
        expected.extend(('MTLAIR', row) for row in AIR_ROWS)
    expected.append(('child', 'spawn 0, exit status 0'))
    actual = []
    for tag, line in run:
        if tag in ('MTLXPROC', 'MTLSTREAM'):
            continue
        if tag == 'child':
            status = re.fullmatch(r'spawn (-?\d+), exit status (0x[0-9a-f]+|\d+)', line)
            if status and (int(status[1]) or int(status[2], 16)):
                detail = 'blit readback matched; ' if not air and actual == expected[:-1] else ''
                return 'FAIL', detail + 'mtltest ' + status[0]
        elif tag == 'MTLAIR':
            if not air:
                continue
            if line.startswith('FAIL'):
                stage = next((s for s in ('fixture', 'compute', 'render', 'private', 'surface')
                              if line.startswith('FAIL ' + s)), 'probe')
                return 'FAIL', 'AIR ' + stage + ' failed'
            # LLVM versions can produce different lengths for the same fixture.
            if re.fullmatch(r'fixture bytes [1-9]\d* loader 1', line):
                line = AIR_ROWS[1]
            elif line.startswith(('compute ', 'private ', 'surface ', 'fixture ')) and line not in AIR_ROWS:
                return 'FAIL', 'unexpected AIR ' + line.split()[0] + ' result'
        elif line.startswith('FAIL'):
            return 'FAIL', 'blit client reported failure'
        elif line.startswith('device ') and ' class ' in line and line != BLIT_ROWS[1]:
            return 'FAIL', 'unexpected Metal device or class'
        elif re.fullmatch(r'PASS completed bytes \d+ fill_wrong \d+ copy_wrong \d+ guard_changed \d+', line) and line != BLIT_ROWS[-1]:
            return 'FAIL', 'wrong blit size, data or guards'
        actual.append((tag, line))
    if actual != expected:
        missing = next((row for row in expected if row not in actual), None)
        return 'INCOMPLETE', ('missing %s: %s' % missing if missing else 'ambiguous checkpoint order')
    return 'PASS', ('4096 floats, private and padded IOSurface pixels, intact guards and clean exit' if air
                    else 'A750 bridge, 16384 bytes, intact guards and clean exit')


def xproc_attempt(run):
    run = [(tag, line) for tag, line in run if tag != 'MTLSTREAM']
    rows = [line for tag, line in run if tag == 'MTLXPROC']
    failure = next((row for row in rows if row.startswith('FAIL')), None)
    if failure:
        return 'FAIL', failure
    state, why = metal_attempt(run, True)
    if state != 'PASS':
        return state, why
    if len(rows) != 7 or [tag for tag, _ in run[-8:]] != ['MTLXPROC'] * 7 + ['child']:
        return 'INCOMPLETE', 'expected seven reader checkpoints after AIR and before exit'
    start = re.fullmatch(r'start pid ([1-9]\d*) id ([1-9]\d*) seed (\d+)', rows[0])
    ready = re.fullmatch(r'ready pid ([1-9]\d*) id ([1-9]\d*) A750 1125x2436 stride 4608 imports 1', rows[1])
    if not start or not ready or start[1] == ready[1] or start[2] != ready[2]:
        return 'FAIL', 'invalid writer, reader or surface identity'
    pid, sid, seed = ready[1], start[2], start[3]
    for n, color in enumerate(('ff0000ff', 'ffff0000', 'ff00ff00'), 1):
        expected = f'frame {n} pid {pid} id {sid} seed {seed} bgra {color} shader 0 blit 0 cpu 0 padding 0'
        if rows[n + 1] != expected:
            return 'FAIL', f'expected {expected}, got {rows[n + 1]}'
    if rows[-2:] != [f'reader pid {pid} status 0', 'PASS frames 3 imports 1']:
        return 'FAIL', 'reader exit or completion mismatch'
    return 'PASS', f'writer {start[1]}, reader {pid}, surface {sid}, seed {seed}, three shader/blit/CPU matches'


def stream_attempt(run):
    rows = [line for tag, line in run if tag == 'MTLSTREAM']
    failure = next((row for row in rows if 'FAIL' in row), None)
    if failure:
        return 'FAIL', failure
    state, why = xproc_attempt(run)
    if state != 'PASS':
        return state, why
    if len(rows) != 13 or [tag for tag, _ in run[-14:]] != ['MTLSTREAM'] * 13 + ['child']:
        return 'INCOMPLETE', 'expected ID and Mach streams after the three-frame control'
    control = [line for tag, line in run if tag == 'MTLXPROC']
    start = control[0]
    writer, sid, seed = start.split()[2::2]
    readers = [control[1].split()[2]]
    red = bytes(range(254, 222, -1)).hex()
    for mode, block in [('id', rows[:6]), ('mach', rows[6:])]:
        ready = re.fullmatch(mode + r' ready pid ([1-9]\d*) id ' + sid +
                             r' A750 1125x2436 stride 4608 imports 1', block[-5])
        if not ready or ready[1] in [writer, *readers]:
            return 'FAIL', f'{mode}: invalid reader, import or surface identity'
        pid = ready[1]
        readers.append(pid)
        expected = [f'{mode} {start}']
        if mode == 'mach':
            expected.append('mach lookup slots 3 cleared 1 released 1 surface 1')
        expected.extend([ready[0], f'{mode} red {red}',
                         f'{mode} read pid {pid} id {sid} seed {seed} changes 0 frames 32 pixels 131072 wrong 0',
                         f'{mode} reader pid {pid} status 0',
                         f'{mode} PASS pid {writer} id {sid} seed {seed} changes 0 frames 32 imports 1'])
        for got, want in zip(block, expected):
            if got != want:
                return 'FAIL', f'expected {want}, got {got}'
    return 'PASS', (f'writer {writer}, ID reader {readers[1]}, Mach reader {readers[2]}, '
                    f'surface {sid}, seed {seed}, 2 x 32 shader reads, 262144 pixels')


def quartz_attempt(run):
    rows = [line for tag, line in run if tag == 'MTLQC']
    for line in rows:
        if line.startswith('FAIL'):
            return 'FAIL', line
    state, why = stream_attempt([(tag, line) for tag, line in run if tag != 'MTLQC'])
    if state != 'PASS':
        return state, why
    if len(rows) != 12 or [tag for tag, _ in run[-13:]] != ['MTLQC'] * 12 + ['child']:
        return 'INCOMPLETE', 'expected three QuartzCore draws after streams and before exit'
    if rows[:2] != ['start bytes 1014208', 'functions 141 fixed_vert_lph_spc fixed_frag_lph_cph']:
        return 'FAIL', 'unexpected 20F66 library size or function list'
    for offset, mode, target in ((2, 'red', '0000ffff'), (5, 'black', '000000ff'), (8, 'astc', '0000ffff')):
        if rows[offset:offset + 2] != [f'{mode} constants 4 58', f'{mode} submit']:
            return 'FAIL', f'{mode} specialization or submit mismatch'
        pixel = re.fullmatch(mode + r' bgra ([0-9a-f]{8}) pixels 4096 transparent 0 blue 0', rows[offset + 2])
        if not pixel or any(abs(a - b) > 3 for a, b in zip(bytes.fromhex(pixel[1]), bytes.fromhex(target))):
            return 'FAIL', f'{mode} pixel mismatch: {rows[offset + 2]}'
    if rows[-1] != 'PASS draws 3 pixels 12288':
        return 'FAIL', 'incomplete QuartzCore draw count'
    return 'PASS', '20F66 QuartzCore, 141 functions, red/black/ASTC, 12288 matching pixels and clean exit'


def metal_verdicts(text, *, include_xproc=False, include_stream=False, include_quartz=False):
    runs = metal_runs(text)
    stages = [('MTLBLIT', lambda run: metal_attempt(run, False)), ('MTLAIR', lambda run: metal_attempt(run, True))]
    if include_xproc or include_stream or include_quartz:
        stages.append(('MTLXPROC', xproc_attempt))
    if include_stream or include_quartz:
        stages.append(('MTLSTREAM', stream_attempt))
    controls = [[(k, v) for k, v in run if k != 'MTLQC'] for run in runs]
    if include_quartz:
        stages.append(('MTLQC', quartz_attempt))
    for tag, grade in stages:
        if not any(t == tag for run in runs for t, _ in run):
            yield 'INCOMPLETE', 'no ' + tag + ' records'
            continue
        results = [grade(run) for run in (runs if tag == 'MTLQC' else controls)]
        failure = next(((i, state, why) for target in ('FAIL', 'INCOMPLETE')
                        for i, (state, why) in enumerate(results, 1) if state == target), None)
        if failure:
            i, state, why = failure
            yield state, f'attempt {i}: {why}'
        else:
            yield 'PASS', f'{len(runs)} complete attempt(s); {results[-1][1]}'


def blit_verdict(text):
    return next(metal_verdicts(text))


def report(text, limit):
    blit, air, xproc, stream, quartz = metal_verdicts(text, include_quartz=True)
    sections = [('GPU', gpu_section(text) + sqe_decode(text) + wptr_decode(text) + landed_decode(text)),
                ('Vulkan', [': '.join(vulkan_verdict(text))]), ('Blit', [': '.join(blit)]), ('AIR', [': '.join(air)]),
                ('XProc', [': '.join(xproc)]), ('Streams', [': '.join(stream)]),
                ('QuartzCore', [': '.join(quartz)]), ('ring', ring_section(text)),
                ('regs', regs_section(text)),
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
    # CP_RB_CNTL carries ilog2(bytes/8) in bits 0..5 and ilog2(block/8) in 8..13,
    # so an 8 KiB ring with a 32-byte block reads 0x020a and 0x00140000 is not a ring.
    assert ring_size_decode('0000020a') == (8192, 32), ring_size_decode('0000020a')
    assert ring_size_decode('00000000') is None
    assert ring_size_decode('00140000') == (8, 8), ring_size_decode('00140000')
    # Two sibling ports pin the encoding: nx789j writes G8_CP_RB_CNTL = 12 | 2 << 8
    # (MSM_GPU_RB_CNTL_DEFAULT, 2^12 units of 8 B, 32-byte blocks) and redwood adds
    # bit 27. 0x020c therefore has to decode to a 32 KiB ring and a 32-byte block.
    assert ring_size_decode('0000020c') == (32768, 32), ring_size_decode('0000020c')
    small = '\n'.join(ring_section('NX769J cp ring: base 03050000 cntl 00140000'))
    assert 'smaller than one 8 KiB ring' in small, small
    empty = '\n'.join(ring_section('NX769J cp ring: base 00000000 cntl 00000000'))
    assert 'reads 0' in empty and 'no ring address' in empty, empty
    good = '\n'.join(ring_section('NX769J cp ring: base 03050000 cntl 0000020a'))
    assert 'ring 8192 B, block 32 B' in good, good
    for base, first, expect in (("03050000", "00000000", "did not run or did not land"),
                           ("00000000", "f0d1f003", "has no iova"),
                           ("03050000", "f0d1f003", None)):
        said = chr(10).join(sqe_decode("NX769J GPU sqe: base %s first %s" % (base, first)))
        if expect:
            assert expect in said, said
        else:
            assert "did not run" not in said and "no iova" not in said, said
    assert sqe_decode("nothing here") == []
    said = chr(10).join(wptr_decode("wptr 4/0/0/0 fencepolls 4"))
    assert 'hook was read 4 time' in said, said
    said = chr(10).join(wptr_decode("wptr 4/0/0/0"))
    assert 'never reached' in said, said
    said = chr(10).join(wptr_decode("wptr 4/1/3/0"))
    assert 'gave it again' in said, said
    said = chr(10).join(wptr_decode("wptr 2/0/0/1"))
    assert 'given up' in said and '200 tries' in said, said
    said = chr(10).join(wptr_decode("wptr 0/0/0/0"))
    assert 'never rang' in said, said
    assert wptr_decode("nothing") == []
    said = chr(10).join(landed_decode("wptr 0/0/0/0 rptr/wptr 00000000/00000000 shadow 0"))
    assert "never wrote a pointer" in said, said
    said = chr(10).join(landed_decode("wptr 3/1/200/1 rptr/wptr 00000000/00000000 shadow 0"))
    assert "every one was still dropped" in said, said
    said = chr(10).join(landed_decode("wptr 3/0/0/0 rptr/wptr 00000000/00000000 shadow 0"))
    assert "still reads zero" in said, said
    said = chr(10).join(landed_decode("wptr 3/0/0/0 rptr/wptr 00000000/00000040 shadow 0"))
    assert "was told and has not read" in said, said
    said = chr(10).join(landed_decode("wptr 3/0/0/0 rptr/wptr 00000030/00000040 shadow 30"))
    assert "16 words pending" in said, said
    assert landed_decode("nothing") == []
    lines = gpu_section(SAMPLE)
    joined = '\n'.join(lines)
    # RBBM_STATUS bit 2 is the CP core and bits 0/1 are its AHB masters, so the
    # sample's 00000003 is an AHB transaction with the CP core idle, not a busy CP.
    assert 'CX AHB master busy' in joined and 'CP AHB master busy' in joined, joined
    assert 'the CP core is idle while its AHB masters are busy' in joined, joined
    idle = '\n'.join(gpu_section(SAMPLE.replace('RBBM_STATUS 00000003', 'RBBM_STATUS 00000000')))
    assert 'no busy bit set' in idle and 'AHB masters are busy' not in idle, idle
    core = '\n'.join(gpu_section(SAMPLE.replace('RBBM_STATUS 00000003', 'RBBM_STATUS 00000004')))
    assert 'CP busy' in core and 'AHB masters are busy' not in core, core
    assert 'cp-int 00005' in joined and 'opcode error' in joined and 'hardware fault' in joined, joined
    # The word is named as the offending opcode only when the selector says so.
    line = ("NX769J GPU exec: RBBM_STATUS 00000003 INT 00000001 cp-int 00005 protect 00000824 "
            "%sopcode 00000067 rptr/wptr 00000120/00000140 shadow 00000000 fence 00000001 "
            "smmu-fsr 00000000 intmask 00000000 ifh 00000000\n")
    for prefix, expect in (("stat 1 ", "a possible offending opcode"),
                           ("stat 0 ", "with selector 0, not 1: the word is not the offending opcode"),
                           ("", "not proven to be the offending opcode")):
        text = "\n".join(gpu_section(line % prefix))
        assert expect in text, (prefix, text)

    # A6XX_CP_INT assigns bit 4 to register protection and leaves bit 3 unused, so the
    # two fixtures below must not be interchangeable.
    prot = "\n".join(gpu_section(SAMPLE.replace("cp-int 00005", "cp-int 00010")))
    assert "register protection" in prot, prot
    assert "protected register 00000824" in prot, prot
    spare = "\n".join(gpu_section(SAMPLE.replace("cp-int 00005", "cp-int 00008")))
    assert "register protection" not in spare, spare
    assert "CP_PROTECT_STATUS 00000824 is not this stop" in spare, spare
    # A bit the table does not name must not be reported as "no bit set", which
    # would say the interrupt status was zero when it was not.
    assert "unnamed bit(s) 00008" in spare, spare
    # Bit 5 is AHB error, and bits 13..17 carry the BV ring the board submits on.
    ahb = "\n".join(gpu_section(SAMPLE.replace("cp-int 00005", "cp-int 00020")))
    assert "AHB error" in ahb, ahb
    bv = "\n".join(gpu_section(SAMPLE.replace("cp-int 00005", "cp-int 04000")))
    assert "BV ucode error" in bv, bv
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
    # Older captures use the ring@ spelling and a different header layout.
    ring = ("NX769J GPU exec: RBBM_STATUS 00000003 INT 00000001 cp-int 00005 protect 00000824 "
            "opcode 00000067 rptr/wptr 00000120/00000140 shadow 00000000 fence 00000001 smmu-fsr 00000000\n"
            "NX769J GPU ring@120 window 35: 00000000 c0670020 "
            + " ".join(["00000000"] * 32) + " c0000000\n")
    decoded = "\n".join(ring_decode(ring, 0x67))
    assert "layout uncalibrated" in decoded, decoded
    assert "opcode 67 payload 32 (opcode match)" in decoded, decoded
    assert "opcode 00 payload 0" in decoded, decoded
    assert "2 packet(s)" in decoded and "aligned to the end of the window" in decoded, decoded
    # With the builder line the field positions come from the device: a header of
    # 0x70660001 is CP_SET_SECURE_MODE with a one-word payload, so opcode sits at
    # bits 22:16 with a 14-bit count. The window starts four words before rptr.
    columns = " ".join(["00000000"] * 4 + ["70670000"] + ["00000000"] * 27)
    calibrated = ("NX769J GPU pm4 header 70660001 word 00000000" + chr(10) +
                  "NX769J GPU ring base 11c words 32: " + columns + chr(10))
    found = "\n".join(ring_decode(calibrated, 0x67))
    assert "calibrated from the builder: type 7, opcode bits 22:16" in found, found
    assert "[4] [rptr] type 7 opcode 67 payload 0 (opcode match)" in found, found
    # 20F66 repeats each exec line and each printf of one ring word.
    fault = ('NX769J GPU exec: RBBM_STATUS 00800005 INT 00900200 cp-int 02001 protect 00000000 '
             'stat 1 opcode 00000000 rptr/wptr 11a/139 shadow 118 fence 6 rptraddr 300000 sqe 100000 '
             'smmu-fsr 400 intmask 33d283c2 ifh 40cfffff wptr 8/0/0/0 fencepolls 8\n')
    idle = fault.replace('02001', '00000')
    words = '70bf8003 00036000 00000001 00000116 48088501 00000007 70970001 00000001'.split()
    prefix = 'NX769J GPU ring base 116 words 8:'
    doubled = prefix + '[   89.9]: ' + prefix + ''.join((' ' + w) * 2 for w in words) + '\n'
    capture = (idle + calibrated + fault + '[   89.9]: ' + fault + doubled +
               idle.replace('11a/139', '11a/275') + 'NX769J GPU pm4 header 70e60001 word 00000000\n')
    found = '\n'.join(gpu_section(capture))
    assert found.count('cp-int 02001') == 1 and 'cp-int 00000' in found and 'ring base 11c' not in found, found
    assert 'CP_INDIRECT_BUFFER iova 0x100036000 dwords 278' in found, found
    assert '[4] [rptr] type 4 register 00885 payload 1' in found and 'opcode 17 payload 1' in found, found
    assert '347 words pending' in ' '.join(landed_decode(capture)), capture
    assert 'ambiguous' in ring_decode(doubled.replace('70bf8003', '70bf8002', 1), None)[0]
    assert '8 words captured' in ring_decode(prefix + ' 00000000' * 8, None)[0]
    assert 'no ring window' in '\n'.join(gpu_section(fault + idle + doubled))
    # A payload word that is not a header where the next packet is due means the
    # stream lost alignment; the walk names the word and how far it got.
    lost = ("NX769J GPU pm4 header 70660001 word 00000000" + chr(10) +
            "NX769J GPU ring base 11c words 8: " + " ".join(["00000000"] * 4 + ["70660001", "12345678",
                                                                              "deadbeef", "00000000"]) + chr(10))
    broke = "\n".join(ring_decode(lost, 0x67))
    assert "desync at [6] word deadbeef" in broke and "packet 1 expected one" in broke, broke
    # A packet whose count runs past the window is truncated, not a desync.
    short = ("NX769J GPU pm4 header 70660001 word 00000000" + chr(10) +
             "NX769J GPU ring base 11c words 8: " + " ".join(["00000000"] * 4 + ["70660009", "00000000",
                                                                               "00000001", "00000002"]) + chr(10))
    clipped = "\n".join(ring_decode(short, 0x67))
    assert "overruns the window by 6 words" in clipped, clipped
    # A boot self-test separates delivery from the bus: the edges were accepted by
    # the button service, so nothing was pressed and the capture still proves the
    # path that a press takes.
    tested = ("NX769J KEYS selftest volume up down delivered up delivered\n"
              "NX769J KEYS pon 00 gpio 01 events 0 faults 0 worst 101 ms delivered 2 refused 0\n")
    keys_tested = "\n".join(keys_section(tested))
    assert "selftest: volume up down delivered, up delivered" in keys_tested, keys_tested
    assert "delivered 2 refused 0" in keys_tested, keys_tested
    assert "the delivery path works and nothing was pressed" in keys_tested, keys_tested
    # A refusal is the other half: the service was missing, so the edge never
    # reached HID and no press could have either.
    refused = ("NX769J KEYS selftest volume up down refused up refused\n"
               "NX769J KEYS pon 00 gpio 01 events 0 faults 0 worst 101 ms delivered 0 refused 2\n")
    keys_refused = "\n".join(keys_section(refused))
    assert "the button service refused the edge" in keys_refused, keys_refused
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
    good = vulkan_sample()
    assert vulkan_verdict(good * 2)[0] == 'PASS'
    for timestamp in ('', '[   83.186274]: '):
        injected = timestamp + "ustate: caching container path {'app' : '/private/var/hidden'}"
        assert vulkan_verdict(good.replace('other', 'oth' + injected + 'er'))[0] == 'PASS'
    for before, after in [('vkWaitForFences -> 0', 'vkWaitForFences -> 2'), ('other 0', 'other 1'),
                          ('guard_changed 0', 'guard_changed 144'), ('0 of 4096 wrong', '1 of 4096 wrong'),
                          ('PASS (0 failures)', 'FAIL (1 failures)')]:
        assert vulkan_verdict(good.replace(before, after) + good)[0] == 'FAIL'
    for marker in ('start', 'vkInvalidateMappedMemoryRanges', 'vkWaitForFences', '0 clearly wrong', 'PASS (0 failures)'):
        assert vulkan_verdict(good.replace(marker, '') + good)[0] == 'INCOMPLETE', marker
    assert vulkan_verdict('no Vulkan output\n')[0] == 'INCOMPLETE'
    failure = vulkan_verdict('VKTEST: start\nVKTEST: dlopen /private/var/hidden FAIL: loader')
    assert failure[0] == 'FAIL' and 'private' not in failure[1]
    blit = blit_sample()
    assert blit_verdict(good)[0] == 'INCOMPLETE'
    assert blit_verdict((good + blit) * 2)[0] == 'PASS'
    assert blit_verdict(blit.replace('fill_wrong', 'fill_' + injected + 'wrong'))[0] == 'PASS'
    for token in ('750', 'NativeBridgeMetalDevice', '16384', 'fill_wrong 0', 'copy_wrong 0',
                  'guard_changed 0', 'spawn 0', 'exit status 0', 'PASS'):
        changed = 'FAIL' if token == 'PASS' else token + '1'
        assert blit_verdict(blit.replace(token, changed) + blit)[0] == 'FAIL', token
    for line in blit.splitlines(True):
        assert blit_verdict(blit.replace(line, '') + blit)[0] == 'INCOMPLETE', line
    assert blit_verdict(blit.replace('MTLBLIT: commit', 'NX769J WD armed boot=45\nMTLBLIT: commit'))[0] == 'INCOMPLETE'
    assert blit_verdict(blit.replace('MTLBLIT: queue ready', 'MTLBLIT: queue ready\nMTLBLIT: queue ready'))[0] == 'INCOMPLETE'
    assert blit_verdict(blit.replace('status 0', 'status 0x100'))[0] == 'FAIL'
    assert blit_verdict(blit.replace(METAL_CHILD, 'MTLBLIT: '))[0] == 'INCOMPLETE'
    air = blit_sample(air=True)
    def air_state(text):
        return tuple(metal_verdicts(text))[1][0]

    assert air_state(blit) == 'INCOMPLETE'
    assert air_state(air * 2) == 'PASS'
    assert air_state(air.replace('7536', '7652')) == 'PASS'
    interrupt = ('[   89.970309]: /System/Library/Test.framework/Agent[172] ==> (apply-protobox)'
                 'memorystatus_update(enter): pid 172, priority 40, dirty=0x0, Active(10MB NF), Inactive(10MB, F )\n'
                 '[   89.970550]: memorystatus_update: init: limit on pid 172 (10MB NF) targeting priority(40) dirty?=0x0 \n')
    mixed = air.replace('NativeBridgeMetalDevice', 'NativeBridgeM' + interrupt + 'etalDevice')
    mixed = mixed.replace('padding_changed', 'padding_c' + injected + 'hanged')
    assert all(state == 'PASS' for state, _ in metal_verdicts(mixed.replace('\n', '\r\n')))
    for bad in (mixed.replace('limit on pid 172', 'limit on pid 173'), mixed.replace('etalDevice', 'etalOther'),
                mixed.replace('etalDevice', ''), mixed.replace('etalDevice', 'MTLAIR: FAIL surface\netalDevice')):
        assert air_state(bad) != 'PASS'
    for token in ('loader 1', '4096 wrong 0', '64x64', '2016', '2738484', '4608', 'padding_changed 0',
                  'guard_changed 0', 'spawn 0', 'exit status 0'):
        assert air_state(air.replace(token, token + '1') + air) == 'FAIL', token
    for line in air.splitlines(True):
        assert air_state(air.replace(line, '') + air) != 'PASS', line
    for boundary in ('NX769J WD armed boot=45 feed=15', 'VKTEST: start', 'MTLAIR: start'):
        assert air_state(air.replace('MTLAIR: commit surface', boundary + '\nMTLAIR: commit surface')) != 'PASS'
    denied = air.split('MTLAIR: commit surface')[0] + 'MTLAIR: FAIL surface\n' + METAL_CHILD + 'spawn 0, exit status 0x100\n'
    failed_blit, failed_air = metal_verdicts(denied + air)
    assert failed_blit[0] == failed_air[0] == 'FAIL' and 'surface' in failed_air[1]
    def xproc_state(text):
        return tuple(metal_verdicts(text, include_xproc=True))[2][0]

    xproc = blit_sample(xproc=True)
    assert xproc_state(air) == 'INCOMPLETE'
    assert xproc_state(xproc * 2) == 'PASS'
    assert xproc_state(xproc.replace('seed 1', 'seed 0')) == 'PASS'
    # The handset interrupted the third padding count with a named executable.
    named = interrupt.replace('[   89.970309]: ', '').replace('(apply-protobox)', 'Agent')
    broken = xproc.replace('cpu 0 padding 0\nMTLXPROC: reader', 'cpu 0 paddin' + named + 'g 0\nMTLXPROC: reader')
    assert xproc_state(broken.replace('\n', '\r\n')) == 'PASS'
    for bad in (broken.replace('==> Agent', '==> Other'), broken.replace('limit on pid 172', 'limit on pid 173')):
        assert xproc_state(bad) != 'PASS'
    for old, new in [('ready pid 176', 'ready pid 157'), ('reader pid 176', 'reader pid 172'),
                     ('frame 2', 'frame 3'), ('frame 3 pid 176', 'frame 3 pid 177'),
                     ('seed 1 bgra ffff0000', 'seed 2 bgra ffff0000'), ('bgra ffff0000', 'bgra ff0000ff'),
                     ('id 3 A750', 'id 4 A750'), ('imports 1', 'imports 2'), ('shader 0', 'shader 1'),
                     ('blit 0', 'blit 1'), ('cpu 0', 'cpu 1'), ('padding 0', 'padding 1'),
                     ('status 0', 'status 9'), ('exit status 0', 'exit status 0x100')]:
        assert xproc_state(xproc.replace(old, new) + xproc) == 'FAIL', old
    for line in xproc.splitlines(True):
        assert xproc_state(xproc.replace(line, '') + xproc) != 'PASS', line
    for boundary in ('NX769J WD armed boot=45', 'VKTEST: start', 'MTLXPROC: FAIL ipc'):
        assert xproc_state(xproc.replace('MTLXPROC: frame 2', boundary + '\nMTLXPROC: frame 2')) != 'PASS'
    assert xproc_state(xproc.replace('MTLXPROC: start', 'MTLXPROC: FAIL lookup\nMTLXPROC: start')) == 'FAIL'
    assert xproc_state(xproc.replace('MTLAIR: PASS compute private surface\n', '').replace(
        'MTLXPROC: reader', 'MTLAIR: PASS compute private surface\nMTLXPROC: reader')) != 'PASS'
    def stream_state(sample):
        return tuple(metal_verdicts(sample, include_stream=True))[-1][0]
    stream = blit_sample(stream=True)
    exit_prefix = 'NX769J exit pid 45 amfid: status '
    detail = '0x9 reason 1/0x4 csflags 0x22002301 '
    split = stream.replace('e1e0df\n', 'e1e0' + exit_prefix + detail + '\n[  247.654548]: ' +
                           exit_prefix + 'df\r\n' + detail + '\n', 1)
    assert split != stream and stream_state(split) == 'PASS'
    for bad in (split.replace('status df', 'status de'), split.replace('pid 45', 'pid 46', 1),
                split.replace('0x22002301', '0x22002300', 1), split.replace('status df', 'status ')):
        assert stream_state(bad) != 'PASS'
    assert stream_state(xproc) == 'INCOMPLETE'
    assert stream_state(stream * 2) == 'PASS' and xproc_state(stream) == 'PASS'
    assert stream_state(stream.replace('seed 1', 'seed 0')) == 'PASS'
    for old, new in [('fefdfc', 'fefefc'), ('changes 0', 'changes 1'), ('pixels 131072', 'pixels 4096'),
                     ('mach ready pid 191', 'mach ready pid 187'), ('id start pid 157', 'id start pid 188'),
                     ('mach read pid 191 id 3', 'mach read pid 191 id 7'), ('released 1', 'released 0'),
                     ('mach reader pid 191 status 0', 'mach reader pid 191 status 9'),
                     ('frames 32 imports 1', 'frames 32 imports 2'), ('exit status 0', 'exit status 0xffffffff'),
                     ('mach red', 'mach FAIL ipc\nMTLSTREAM: mach red')]:
        assert stream_state(stream.replace(old, new) + stream) == 'FAIL', old
    for line in stream.splitlines(True):
        assert stream_state(stream.replace(line, '') + stream) != 'PASS', line
    for boundary in ('NX769J WD armed boot=45', 'VKTEST: start', 'MTLBLIT: start'):
        assert stream_state(stream.replace('MTLSTREAM: mach ready', boundary + '\nMTLSTREAM: mach ready')) != 'PASS'
    def quartz_state(sample):
        return tuple(metal_verdicts(sample, include_quartz=True))[-1][0]
    quartz = blit_sample(quartz=True)
    assert quartz_state(stream) == 'INCOMPLETE'
    assert quartz_state(quartz * 2) == 'PASS' and stream_state(quartz) == 'PASS'
    assert quartz_state(quartz.replace('0000ffff pixels', '0300fcff pixels')) == 'PASS'
    for old, new in [('1014208', '0'), ('141 fixed', '140 fixed'), ('4 58', '4 57'), ('red submit', 'black submit'),
                     ('0000ffff pixels', '0400ffff pixels'), ('000000ff pixels', '0000ffff pixels'),
                     ('pixels 4096 transparent 0 blue 0', 'pixels 3104 transparent 0 blue 992'),
                     ('draws 3', 'draws 2'), ('exit status 0', 'exit status 0x100'), ('released 1', 'released 0'),
                     ('astc submit', 'FAIL astc pipeline')]:
        assert quartz_state(quartz.replace(old, new) + quartz) == 'FAIL', old
    for line in quartz.splitlines(True):
        assert quartz_state(quartz.replace(line, '') + quartz) != 'PASS', line
    for boundary in ('NX769J WD armed boot=45', 'VKTEST: start', 'MTLBLIT: start'):
        assert quartz_state(quartz.replace('MTLQC: red submit', boundary + '\nMTLQC: red submit')) != 'PASS'
    flush = 'tx_flush:1241: disk1 xid 132 tx stats: # 120 finish 118 enter 490 wait 11 2205us close 200us flush 292us\n'
    interleaved = (flush + '[   86.194441]: ' + flush + "[   86.211140]: ustate: caching container path {'com.test' : '/test'}"
                   'ktrace: changing state from 0 to 2, owned by tailspind[161]')
    mixed = quartz.replace('padding 0', 'paddin' + interleaved + 'g 0', 1)
    assert quartz_state(mixed) == quartz_state(mixed.replace('\n', '\r\n')) == 'PASS'
    for bad in (mixed.replace('xid 132', 'xid 133', 1), mixed.replace(']g 0', ']g 1'),
                mixed.replace('ktrace:', 'NX769J WD armed boot=45\nktrace:'), mixed.replace(']g 0', ']g ')):
        assert quartz_state(bad) != 'PASS'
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
