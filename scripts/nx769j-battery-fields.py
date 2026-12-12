"""Whether every reading the gauge hands over reaches the service iOS reads.

A field that is decoded and dropped is invisible in a boot: the battery appears, the percentage is right,
and one number is simply never published. This lists the struct against what the publisher does with it.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HEADER = ROOT / 'package/battery/Nx769jBattery.h'
SOURCE = ROOT / 'package/battery/Nx769jBattery.cpp'

FIELD = re.compile(r'^\s*int32_t\s+(\w+)\s*[,;]', re.M)
# Every call that puts a value into the service, in the order the publisher uses them.
PUBLISH = ('number(', 'number64(', 'flag(', 'setPSProperty(', 'setObject(', 'setVoltage(', 'setName(',
           'setMaxCapacity(', 'setIsCharging(', 'setExternalConnected(', 'setExternalChargeCapable(',
           'setCycleCount(', 'setCurrentCapacity(', 'setBatteryInstalled(', 'dict_set_')


def fields(path):
    """The struct members, in declaration order, without the size word."""
    block = re.search(r'struct nx769j_battery_state\s*\{([^}]*)\}', Path(path).read_text(encoding='utf-8'))
    if not block:
        return []
    return [name for name in FIELD.findall(block.group(1)) if name != 'size']


def publisher(text):
    """The function that publishes, by name and then by brace counting; the whole text if unnamed."""
    bodies = []
    # The report method does the publishing; the extern C entry point only unwraps the state.
    for named in re.finditer(r'(?:Nx769jBattery::report|Nx769jBatteryReport)\s*\([^)]*\)\s*\{', text):
        start = named.start()
        depth = 0
        for index in range(start, len(text)):
            if text[index] == '{':
                depth += 1
            elif text[index] == '}':
                depth -= 1
                if depth == 0 and index > start:
                    bodies.append(text[start:index + 1])
                    break
    if bodies:
        return max(bodies, key=len)
    # Without a named publisher no body is reliable, so the whole text is the honest answer.
    return text


def call_spans(body):
    """Character ranges covered by a publish call, so an argument on the next line still counts."""
    spans = []
    for marker in PUBLISH:
        for found in re.finditer(re.escape(marker), body):
            depth = 0
            start = found.start()
            for index in range(found.end() - 1, len(body)):
                if body[index] == '(':
                    depth += 1
                elif body[index] == ')':
                    depth -= 1
                    if depth == 0:
                        spans.append((start, index))
                        break
    return spans

def locals_for(name, body):
    """Names assigned from the field, since the publisher reads it once and passes the local on."""
    return set(re.findall(r'\b([A-Za-z_]\w*)\s*=[^;=]*?b->%s\b' % re.escape(name), body, re.S))


def judge(names, text):
    body = publisher(text)
    spans = call_spans(body)
    lines = body.splitlines()
    rows = []
    for name in names:
        aliases = locals_for(name, body) | {name}
        hits = [line for line in lines if re.search(r'\b%s\b' % re.escape(name), line)]
        published = 0
        for alias in aliases:
            for match in re.finditer(r'\b%s\b' % re.escape(alias), body):
                if any(start <= match.start() <= end for start, end in spans):
                    published += 1
        elsewhere = len(re.findall(r'\b%s\b' % re.escape(name), text)) - len(hits)
        if published:
            state = 'published'
        elif hits or elsewhere > 0:
            state = 'in a helper'
        else:
            state = 'never read'
        rows.append((name, len(hits), published, state))
    return rows


def selftest():
    header = 'struct nx769j_battery_state {\n    uint32_t size;\n    int32_t percent;\n    int32_t cycles;\n    int32_t spare;\n};'
    body = ('void f() {' + chr(10) +
            '    number(kIOPMPSAmperageKey, b->percent);' + chr(10) +
            '    setCycleCount(b->cycles);' + chr(10) +
            '    if (b->percent > 0) log();' + chr(10) +
            '}')
    names = fields_in(header)
    assert names == ['percent', 'cycles', 'spare'], names
    rows = dict((name, state) for name, _, _, state in judge(names, body))
    assert rows['percent'] == 'published', rows
    assert rows['cycles'] == 'published', rows
    assert rows['spare'] == 'never read', rows
    # Through a local, which is what the real publisher does: read once, clamp, publish the local.
    viaLocal = ('void h() {' + chr(10) +
                '    int p = b->percent > 0 ? b->percent : 0;' + chr(10) +
                '    setCurrentCapacity((unsigned) p);' + chr(10) +
                '}')
    rows = dict((name, state) for name, _, _, state in judge(names, viaLocal))
    assert rows['percent'] == 'published', rows
    assert rows['spare'] == 'never read', rows
    print('selftest ok')


def fields_in(text):
    block = re.search(r'struct nx769j_battery_state\s*\{([^}]*)\}', text)
    if not block:
        return []
    return [name for name in FIELD.findall(block.group(1)) if name != 'size']


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    names = fields(HEADER)
    rows = judge(names, SOURCE.read_text(encoding='utf-8', errors='replace'))
    dead = 0
    for name, hits, published, state in rows:
        print('%-22s %2d use(s)  %2d publish(es)  %s' % (name, hits, published, state))
        dead += 1 if state == 'never read' else 0
    helper = [name for name, _, _, state in rows if state == 'in a helper']
    text = SOURCE.read_text(encoding='utf-8', errors='replace')
    if helper:
        feeds = 'compute_adapter_rating(' in text and 'kIOPMPSAdapterDetailsKey' in text
        print('%d field(s) reach a publish call, %d reach one through a helper that publishes a rating'
              % (len(rows) - len(helper), len(helper) if feeds else 0))
    print('%d field(s), %d never read' % (len(rows), dead))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
