"""Identify the NX769J developer console; never match EDL by port name."""
import re
import sys
import time

CDC = (0x1209, 0x316D)
BUILDS = ('20F66', '24A446')


def identity(port):
    return port.vid, port.pid


def console_build(port):
    if identity(port) != CDC:
        return None
    if port.serial_number:
        return next((build for build in BUILDS if port.serial_number == f'NX769J-{build}'), None)
    if sys.platform == 'win32':
        # pyserial can discard USB serial strings containing a hyphen. Refuse
        # ambiguous PortName records when Windows has reused a COM number.
        import winreg
        matches = []
        for build in BUILDS:
            path = rf'SYSTEM\CurrentControlSet\Enum\USB\VID_1209&PID_316D\NX769J-{build}\Device Parameters'
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                    name, _ = winreg.QueryValueEx(key, 'PortName')
            except OSError:
                continue
            if name.casefold() == port.device.casefold():
                matches.append(build)
        if len(matches) == 1:
            return matches[0]
    return None


def is_console(port):
    return console_build(port) is not None


class EdlHandshake:
    """Exchange a fresh challenge on a single, already identified CDC handle."""
    ready = re.compile(rb'(?:^|\n)NX769J EDL READY ([0-9a-f]{16})\r\n')

    def __init__(self, link):
        self.link = link
        self.buffer = b''
        self.next_query = None
        self.go_attempt = self.sent = None

    def _write(self, message):
        if self.link.write(message) != len(message):
            raise OSError('Incomplete CDC-EDL command')

    def poll(self, data):
        if self.sent is not None:
            return True
        now = time.monotonic()
        if self.next_query is not None:
            self.buffer = (self.buffer + data)[-32768:]
            offer = self.ready.search(self.buffer)
            if offer:
                self.go_attempt = now
                self._write(b'NX769J EDL GO ' + offer[1] + b'\n')
                self.sent = now
                return True
        if self.next_query is None or now >= self.next_query:
            self._write(b'NX769J EDL PREPARE\n')
            self.next_query = now + 2
        return False
