#!/usr/bin/env python3
"""Wait for the console to come back, capture it, and answer the three items.

A boot is the expensive part, so the moment the phone enumerates should produce a capture and
a verdict without anyone typing a second command. This waits for the console gadget the kernel
publishes, records for a fixed window, and then runs the same judges the milestone uses.

Usage: nx769j-after-boot.py [--wait 300] [--seconds 60] [--out capture.log]
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONSOLE = HERE / 'nx769j-console-read.py'
RUNBOOK = HERE / 'nx769j-boot-runbook.py'
MILESTONE = HERE / 'nx769j-milestone.py'
GADGET = '1209'


def ports():
    from serial.tools import list_ports
    return list(list_ports.comports())


def console_port(probes=None):
    """The port carrying the kernel's console gadget, or None."""
    for probe in (probes if probes is not None else ports()):
        if GADGET in probe.hwid.upper():
            return probe.device
    return None


def wait_for_console(seconds):
    deadline = time.time() + seconds
    while time.time() < deadline:
        found = console_port()
        if found:
            return found
        time.sleep(2)
    return None


def selftest():
    class P:
        def __init__(self, device, hwid):
            self.device, self.hwid = device, hwid
    probes = [P('COM10', 'USB VID:PID=05C6:9008'), P('COM7', 'USB VID:PID=1209:316D')]
    assert console_port(probes) == 'COM7', console_port(probes)
    assert console_port([P('COM10', 'USB VID:PID=05C6:9008')]) is None
    assert console_port([]) is None
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--wait', type=float, default=300.0)
    
    cli.add_argument('--seconds', type=float, default=60.0)
    cli.add_argument('--out', default='out/cdc-shot-host/capture-after-boot.log')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    print('waiting up to %d s for the console gadget' % args.wait, flush=True)
    port = wait_for_console(args.wait)
    if not port:
        print('the console never appeared; nothing to capture')
        return 2
    print('console on %s' % port, flush=True)
    recorded = subprocess.run([sys.executable, str(CONSOLE), port, '--seconds', str(args.seconds),
                               '--out', args.out], capture_output=True, text=True)
    print(recorded.stdout.strip() or recorded.stderr.strip()[:200], flush=True)
    if not Path(args.out).exists():
        print('nothing arrived, so there is no table to print')
        return 3
    for tool in (RUNBOOK, MILESTONE):
        shown = subprocess.run([sys.executable, str(tool), args.out], capture_output=True, text=True)
        print(chr(10) + shown.stdout.strip())
    return 0


if __name__ == '__main__':
    sys.exit(main())