#!/usr/bin/env python3
"""Request EDL from the panic console and verify a fresh Qualcomm USB attachment."""
import argparse
import re
import sys
import time

import serial
from serial.tools import list_ports

CDC = (0x1209, 0x316D)
EDL = (0x05C6, 0x9008)
READY = re.compile(rb'(?:^|\n)NX769J EDL READY ([0-9a-f]{16})\r\n')
ERROR = re.compile(rb'NX769J EDL ERROR ([A-Z0-9 ]+)\r')
TRACE = re.compile(rb'NX769J EDL (CALL|SMC) ([0-9a-f]{16}) ([0-9a-f]{16})\r')


def identity(port):
    return port.vid, port.pid


def is_console(port):
    if identity(port) != CDC:
        return False
    if port.serial_number == 'NX769J-20F66':
        return True
    if sys.platform == 'win32':
        # pyserial can discard USB serial strings containing a hyphen. Match
        # the PnP instance's PortName to the currently present CDC port.
        import winreg
        path = r'SYSTEM\CurrentControlSet\Enum\USB\VID_1209&PID_316D\NX769J-20F66\Device Parameters'
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                name, _ = winreg.QueryValueEx(key, 'PortName')
            return name.casefold() == port.device.casefold()
        except OSError:
            return False
    return False


def location(port):
    # pyserial can append a configuration/interface suffix to a USB port path.
    return (port.location or '').split(':', 1)[0]


def request_edl(port_name=None, timeout=45):
    ports = list_ports.comports()
    consoles = [p for p in ports if is_console(p)
                and (not port_name or p.device.casefold() == port_name.casefold())]
    if len(consoles) != 1:
        raise RuntimeError('Expected one NX769J-20F66 panic console (1209:316d).')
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
        received = b''
        next_query = 0
        while time.monotonic() < deadline:
            now = time.monotonic()
            if now >= next_query:
                link.write(b'NX769J EDL PREPARE\n')
                next_query = now + 2
            received = (received + link.read(min(max(link.in_waiting, 1), 4096)))[-8192:]
            offer = READY.search(received)
            if offer:
                break
        else:
            raise RuntimeError('No panic EDL handshake before timeout. Check the image and release any capture handle.')
        link.write(b'NX769J EDL GO ' + offer[1] + b'\n')
        print(f'{target.device} accepted the handshake. Waiting for 05c6:9008 at USB {cable}.', flush=True)
        received = b''
        readable = True
        acknowledged = False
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
                    if not acknowledged and line == b'NX769J EDL REQUESTED\r':
                        print('Received NX769J EDL REQUESTED from the handset.', flush=True)
                        acknowledged = True
                    trace = TRACE.fullmatch(line)
                    if trace:
                        label = 'arg1' if trace[1] == b'CALL' else 'returned'
                        print(f'{trace[1].decode()} {trace[2].decode()} {label} {trace[3].decode()}', flush=True)
                    error = ERROR.fullmatch(line)
                    if error:
                        raise RuntimeError('Handset reported ' + error[1].decode('ascii'))
                # Enumeration on Windows can outlast the entire burst before a
                # reset. Drain available CDC bytes before asking PnP for ports.
                if chunk:
                    continue
            ports = list_ports.comports()
            new = [p for p in ports if identity(p) == EDL and p.device not in existing]
            same = [p for p in new if location(p) == cable]
            consoles = [p for p in ports if is_console(p)]
            present = any(location(p) == cable or p.device == target.device for p in consoles)
            if not present and len(same) == 1:
                print(f'{same[0].device} 05c6:9008 appeared at USB {cable} after the NX769J console detached.', flush=True)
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
    args = parser.parse_args()
    try:
        request_edl(args.port)
    except (OSError, RuntimeError) as error:
        sys.exit(str(error))
