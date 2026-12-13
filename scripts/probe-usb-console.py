#!/usr/bin/env python3
"""List USB serial ports or capture one attachment of a board debug console."""
import argparse
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import serial
from serial.tools import list_ports

from nx769j_cdc_panic import PanicDetector
from nx769j_cdc_watchdog import HostWatchdog
from nx769j_console_port import BUILDS, CDC, console_build, is_console

EDL = (0x05C6, 0x9008)
XNU_MARKERS = {build: f'NX769J XNU {build} kernel_bootstrap_thread irqs on'.encode('ascii') for build in BUILDS}
XNU_MARKER = XNU_MARKERS['20F66']


def report(message):
    print(f'{datetime.now(timezone.utc).isoformat(timespec="milliseconds")} {message}', flush=True)


def usb_ports():
    return [p for p in list_ports.comports() if p.vid is not None and p.pid is not None]


def capture(identity, port_name, output, seconds, require_xnu_marker=False, watchdog=False, build=None):
    if build is not None:
        if build not in BUILDS or identity != CDC:
            raise ValueError('Select a supported NX769J CDC build')
        require_xnu_marker = True
    if identity == EDL:
        raise ValueError('The Qualcomm 9008 port belongs to EDL. Select the XNU debug function.')
    if watchdog and identity != CDC:
        raise ValueError('Watchdog requires an NX769J console (1209:316d)')
    if output.exists():
        raise FileExistsError(output)
    deadline = time.monotonic() + seconds
    report('Waiting for USB serial function %04x:%04x' % identity)
    open_error = None
    while time.monotonic() < deadline:
        matches = [p for p in usb_ports() if (p.vid, p.pid) == identity
                   and (not watchdog or is_console(p))
                   and (not build or console_build(p) == build)
                   and (port_name is None or p.device.casefold() == port_name.casefold())]
        if len(matches) > 1:
            raise ValueError('Multiple ports match. Select the console interface with --port.')
        if matches:
            port = matches[0].device
            # serialwin32 applies the initial DTR state before purging RX.
            # Keep the board's bulk IN queue gated until open() has finished.
            reader = serial.Serial(baudrate=115200, timeout=0.2, write_timeout=1)
            reader.port = port
            reader.dtr = False
            try:
                reader.open()
                reader.dtr = True
                break
            except serial.SerialException as error:
                reader.close()
                open_error = error
        time.sleep(0.1)
    else:
        if open_error is None:
            report('No matching USB serial function appeared.')
        else:
            report(f'Could not open the matching port: {open_error}')
        return 1

    count = 0
    tail = b''
    markers = [XNU_MARKERS[build]] if build else list(XNU_MARKERS.values())
    keep = max(map(len, markers)) - 1
    found_marker = False
    panic = PanicDetector()
    wd = HostWatchdog(reader, report) if watchdog else None
    with reader, output.open('xb') as log:
        report(f'Opened {port}. Saving bytes to {output}')
        while time.monotonic() < deadline:
            try:
                if wd and (not wd.count or time.monotonic() + 1 < deadline):
                    wd.tick()
                data = reader.read(min(max(reader.in_waiting, 1), 16384))
            except OSError as error:
                report(f'{port} read/write failed: {error}')
                if wd:
                    return 1
                break
            if data:
                log.write(data)
                log.flush()
                if not count:
                    report('Received first bytes.')
                count += len(data)
                if panic.observe(data):
                    report('XNU panic detected. Continuing raw capture until the deadline.')
                if require_xnu_marker and not found_marker:
                    block = tail + data
                    found_marker = next((m for m in markers if m in block), None)
                    tail = block[-keep:]
                    if found_marker:
                        report('Received ' + found_marker.decode('ascii'))
            if wd:
                try:
                    wd.observe(data)
                except TimeoutError as error:
                    report(str(error))
                    return 1
    report(f'Captured {count} bytes from one attachment.')
    if panic.context:
        report(f'Boot failed: {panic.reason()}')
        return 1
    if wd and (not wd.count or wd.pending):
        report('Incomplete watchdog exchange.')
        return 1
    if require_xnu_marker and not found_marker:
        report('The capture ended before the expected XNU bootstrap marker appeared.')
        return 1
    return 0 if count else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--usb-id', metavar='VID:PID', help='capture from this USB serial function in hexadecimal')
    parser.add_argument('--port', help='also match this port name on composite devices')
    parser.add_argument('--out', type=Path, help='new raw log file')
    parser.add_argument('--seconds', type=int, default=90, help='total enumeration and capture time')
    parser.add_argument('--watchdog', action='store_true',
                        help='feed a watchdog build until capture ends; stopping feeds requests EDL after 15 s')
    parser.add_argument('--require-xnu-marker', action='store_true',
                        help='require the NX769J XNU bootstrap marker for a successful capture')
    parser.add_argument('--build', choices=BUILDS,
                        help='require both the USB serial and XNU bootstrap marker for this build')
    args = parser.parse_args()
    if args.usb_id is None:
        if args.out or args.port or args.require_xnu_marker or args.watchdog or args.build:
            parser.error('capture options require --usb-id')
        for p in usb_ports():
            role = ' (EDL)' if (p.vid, p.pid) == EDL else ''
            print(f'{p.device} {p.vid:04x}:{p.pid:04x} {p.description}{role}')
        return 0
    if not re.fullmatch(r'[0-9a-fA-F]{4}:[0-9a-fA-F]{4}', args.usb_id) or not args.out or args.seconds <= 0:
        parser.error('capture requires a four-digit VID:PID, --out and a positive --seconds')
    try:
        return capture(tuple(int(v, 16) for v in args.usb_id.split(':')), args.port, args.out,
                       args.seconds, args.require_xnu_marker, args.watchdog, args.build)
    except (ValueError, OSError) as error:
        parser.exit(2, f'{error}\n')


if __name__ == '__main__':
    sys.exit(main())
