#!/usr/bin/env python3
"""Request EDL from the NX769J CDC console and verify a fresh Qualcomm USB attachment.

The exchange is the same in the panic console and in the normal worker; the
normal worker accepts nx769j-panic-edl=1, nx769j-edl-request=1 or nx769j-cdc-wd=1.
The normal exchange ends after five idle seconds or thirty seconds total.
"""
import argparse
import re
import sys
import time

import serial
from serial.tools import list_ports

from nx769j_console_port import CDC, EdlHandshake, identity, is_console, paired_ports

EDL = (0x05C6, 0x9008)
ERROR = re.compile(rb'NX769J EDL ERROR ([A-Z0-9 ]+)\r')
TRACE = re.compile(rb'NX769J EDL (CALL|SMC) ([0-9a-f]{16}) ([0-9a-f]{16})\r')
STOPPING = re.compile(rb'NX769J EDL STOPPING ([0-9a-f]{16})\r')
QUIESCED = re.compile(rb'NX769J EDL QUIESCED ([0-9a-f]{16}) ([0-9a-f]{16})\r')


def stop_receipt(status):
    """Decode Nx769jEarlyConsole and Nx769jUfsShutdown. No remount claim."""
    mode = status & 0x0c
    if status & ~0xb3fff or not status & 0x10000 or mode not in (4, 8):
        raise RuntimeError(f'Malformed shutdown receipt {status:#x}')
    # No busy BSD buffers. UFS was admitted, drained and idle.
    # Physical writes additionally need a sync after the last write.
    healthy = status & 0xe03 == 0xe03 and not status & 0x221a0
    if mode == 8 and status & 0x10:
        healthy &= status & 0x1040 == 0x1040
    elif status & 0x1000:
        raise RuntimeError(f'Invalid persistence flag {status:#x}')
    return 'shadow' if mode == 4 else 'physical', bool(healthy)


def location(port):
    # pyserial can append a configuration/interface suffix to a USB port path.
    return (port.location or '').split(':', 1)[0]


def request_edl(port_name=None, timeout=45, *, orderly=False):
    ports = paired_ports(list_ports.comports())
    consoles = [p for p in ports if is_console(p)
                and (not port_name or p.device.casefold() == port_name.casefold())]
    if len(consoles) != 1:
        raise RuntimeError('Expected one NX769J CDC console (316d or 316e MI_00).')
    target = consoles[0]
    existing = {p.device for p in ports if identity(p) == EDL}
    cable = location(target)
    if not cable:
        raise RuntimeError(f"Cannot identify the USB location of {target.device}.")
    deadline = time.monotonic() + timeout
    link = serial.Serial(baudrate=115200, timeout=0.15, write_timeout=2)
    link.port = target.device
    link.dtr = False
    link.open()
    try:
        link.dtr = True
        request = EdlHandshake(link, orderly=orderly)
        request.poll(b'')
        while time.monotonic() < deadline:
            if request.poll(link.read(min(max(link.in_waiting, 1), 4096))):
                break
        else:
            raise RuntimeError('No EDL handshake before timeout. Check the boot arguments and serial port owner.')
        print(f'{target.device} accepted the handshake. Waiting for 05c6:9008 at USB {cable}.', flush=True)
        received = b''
        readable = True
        acknowledged = False
        stopping = False
        receipt = None
        fan_cutoff = False
        detached = False
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if readable:
                try:
                    chunk = link.read(min(max(link.in_waiting, 1), 4096))
                except serial.SerialException:
                    readable = False
                    chunk = b''
                lines = (received + chunk).split(b'\n')
                received = lines.pop()[-8192:]
                for line in lines:
                    if orderly and (offer := STOPPING.fullmatch(line)):
                        if stopping or offer[1] != request.token:
                            raise RuntimeError('Out-of-order shutdown request')
                        stopping = True
                        print('XNU shutdown requested.', flush=True)
                    if orderly and (done := QUIESCED.fullmatch(line)):
                        if not stopping or acknowledged or receipt is not None or done[1] != request.token:
                            raise RuntimeError('Unexpected or stale shutdown receipt')
                        flags = int(done[2], 16)
                        receipt = stop_receipt(flags)
                        print(f'XNU quiesced flags={flags:#x} gpu_parked={int(bool(flags & 0x80000))} mode={receipt[0]} '
                              f'transport_ok={int(receipt[1])}', flush=True)
                    if not acknowledged and line == b'NX769J EDL REQUESTED\r':
                        print('Received NX769J EDL REQUESTED from the handset.', flush=True)
                        acknowledged = True
                    if acknowledged and not fan_cutoff and line == b'NX769J FAN observer cutoff=1\r':
                        print('NX769J FAN observer cutoff=1', flush=True)
                        fan_cutoff = True
                    trace = TRACE.fullmatch(line)
                    if trace:
                        label = 'arg1' if trace[1] == b'CALL' else 'returned'
                        print(f'{trace[1].decode()} {trace[2].decode()} {label} {trace[3].decode()}', flush=True)
                    error = ERROR.fullmatch(line)
                    if error:
                        raise RuntimeError('Handset reported ' + error[1].decode('ascii'))
                # Unmount can span many read timeouts. A Windows PnP query
                # during one such pause can block until the CDC interface is
                # gone. Keep reading until REQUESTED or actual disconnect.
                # The outer deadline still limits a silent console.
                if chunk or (orderly and readable and not acknowledged):
                    continue
            ports = paired_ports(list_ports.comports())
            new = [p for p in ports if identity(p) == EDL and p.device not in existing]
            same = [p for p in new if location(p) == cable]
            consoles = [p for p in ports if is_console(p)]
            present = any(location(p) == cable or p.device == target.device for p in consoles)
            if not present and len(same) == 1:
                print(f'{same[0].device} 05c6:9008 appeared at USB {cable} after the NX769J console detached.', flush=True)
                if orderly and (not acknowledged or not receipt or not receipt[1]):
                    raise RuntimeError('EDL reached without a verified XNU and UFS shutdown receipt')
                return
            if detached and any(location(p) == cable for p in consoles):
                raise RuntimeError(f'The NX769J console reappeared at USB {cable} after detaching. EDL entry failed.')
            if not present:
                detached = True
            if not readable:
                time.sleep(0.15)
        raise RuntimeError('EDL request sent, but a new matching 05c6:9008 attachment was not observed.')
    finally:
        link.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', help='restrict the NX769J console to this COM port')
    parser.add_argument('--orderly', action='store_true',
                        help='require native XNU shutdown and a matching UFS receipt before accepting EDL')
    args = parser.parse_args()
    try:
        request_edl(args.port, timeout=120 if args.orderly else 45, orderly=args.orderly)
    except (OSError, RuntimeError) as error:
        sys.exit(str(error))
