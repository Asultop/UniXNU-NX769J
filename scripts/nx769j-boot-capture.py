#!/usr/bin/env python3
"""Drive one boot capture through the console and print every verdict it carries.

The identification work needs four console requests in a fixed order: publish a
sample reading so the battery service is proven, identify the gauge candidate the
sweep ranked, dump the window that candidate sits in, and hand the whole
transcript to the two checkers that already exist. This script owns that order so
one command on the next boot replaces a sequence of manual writes.

Usage: nx769j-boot-capture.py [--port COM7] [--replay FILE] [--out FILE] | --selftest

A replay runs the analysis over a saved transcript and never opens the port, so
the verdict path is testable without hardware.
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PUBLISH = 'NX769J BATT pub 55 3900 -600 0 0'
CANDIDATE = re.compile(r'^(?:gauge|single)\s+([0-9a-f]{4})\s+r\s+([0-9a-f]{2})', re.M)


def module(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), HERE / (name + '.py'))
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found


def candidates(text):
    """The addresses the sweep-ranked capture says are worth a second look.

    Read from the scanner's own output so the two cannot disagree about what a
    candidate is; a replay of a capture whose scan found nothing yields none and
    the caller skips the identification step instead of guessing an address.
    """
    scan = module('nx769j-spmi-scan')
    ranked = scan.render(scan.rank(scan.windows(text), scan.decoder()))
    return CANDIDATE.findall(ranked), ranked


def requests_for(text):
    found, _ranked = candidates(text)
    lines = [PUBLISH]
    for ppid, register in found[:2]:
        lines.append('NX769J BATT id %s %s' % (ppid, register))
    return lines


def analyse(text):
    """Every verdict one transcript supports, as printable lines."""
    report = module('nx769j-capture-report')
    scan = module('nx769j-spmi-scan')
    out = []
    found, ranked = candidates(text)
    out.append(report.report(text, 5))
    out.append('')
    out.append(ranked.rstrip())
    out.append('')
    if not found:
        out.append('identify: no candidate ranked, so no address was read')
    else:
        asked = [line for line in requests_for(text) if line.startswith('NX769J BATT id ')]
        answered = [line for line in asked
                    if re.search(r'NX769J BATT id ppid %s r %s' % (line.split()[3], line.split()[4]), text)]
        out.append('identify: %d candidate(s), %d of %d answered' % (len(found), len(answered), len(asked)))
        for line in asked:
            if line not in answered and not re.search(
                    r'NX769J BATT id ppid %s r %s' % (line.split()[3], line.split()[4]), text):
                out.append('  no reply to ' + line)
    if 'AppleSmartBattery published after the first complete reading' in text:
        out.append('publish: AppleSmartBattery registered after a complete reading')
    elif 'NX769J BATT published' in text:
        out.append('publish: the legacy battery probe echoed its properties')
    elif PUBLISH in text:
        out.append('publish: the request is in the transcript but no echo followed')
    else:
        out.append('publish: not requested in this transcript')
    return out


def run_port(port, out):
    import serial

    link = serial.Serial(port, 115200, timeout=0.3)
    transcript = b''
    quiet, seen = 0, 0
    while quiet < 8:
        burst = link.read(4096)
        if burst:
            transcript += burst
            seen += len(burst)
            quiet = 0
        else:
            quiet += 1
    for line in requests_for(transcript.decode('utf-8', 'replace')):
        link.write((line + '\r\n').encode())
        link.flush()
        import time
        time.sleep(0.8)
        transcript += link.read(8192)
    link.close()
    out.write_bytes(transcript)
    return transcript.decode('utf-8', 'replace')


TRANSCRIPT = (
    'NX769J SPMI api 533 ppid 0013 owner 0\n'
    'NX769J SPMI api 559 ppid 0060 owner 0\n'
    'NX769J SPMI sweep slave 0 first 00 count 32: 2 mapped peripherals\n'
    'NX769J SPMI sweep slave 0 first a0 count 32: 2 mapped peripherals\n'
    'NX769J SPMI p 0060 r a0: 00 40 00 00 00 00 00 40\n'
    'NX769J BATT published 55 3900 -600 0 0\n'
)


def selftest():
    lines = analyse(TRANSCRIPT)
    joined = '\n'.join(lines)
    assert 'covers every mapped peripheral' in joined, joined
    assert 'gauge candidate: ppid 0060 r a0' in joined, joined
    assert 'identify: 1 candidate(s), 0 of 1 answered' in joined, joined
    assert 'no reply to NX769J BATT id 0060 a0' in joined, joined
    assert 'publish: the legacy battery probe echoed its properties' in joined, joined
    # With the reply present the same transcript counts as answered.
    replied = TRANSCRIPT + 'NX769J BATT id ppid 0060 r a0 raw 4000 copy 4000 direct 1999994 uV sram 4000006 uV\n'
    again = '\n'.join(analyse(replied))
    assert 'identify: 1 candidate(s), 1 of 1 answered' in again, again
    assert 'no reply to' not in again, again
    registered = TRANSCRIPT + 'Nx769jBattery: AppleSmartBattery published after the first complete reading\n'
    assert 'publish: AppleSmartBattery registered after a complete reading' in '\n'.join(analyse(registered))
    # A capture the scan cannot rank must not invent an address to read.
    empty = TRANSCRIPT.replace('NX769J SPMI p 0060 r a0: 00 40 00 00 00 00 00 40\n', '')
    quiet = '\n'.join(analyse(empty))
    assert 'no candidate ranked' in quiet, quiet
    assert requests_for(empty) == [PUBLISH], requests_for(empty)
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--port', default='COM7')
    cli.add_argument('--replay', type=Path)
    cli.add_argument('--out', type=Path, default=Path('out/cdc-shot-host/boot-capture.log'))
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if args.replay:
        text = args.replay.read_text(errors='replace')
    else:
        text = run_port(args.port, args.out)
        print('capture: %d bytes in %s' % (len(text), args.out))
    print('\n'.join(analyse(text)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
