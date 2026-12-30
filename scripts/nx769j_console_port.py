"""Identify the NX769J developer console; never match EDL by port name."""
import re
import sys
import time

CDC = (0x1209, 0x316D)
DUAL = (0x1209, 0x316E)
BUILDS = ('20F66', '24A446')


def identity(port):
    return port.vid, port.pid


def dual_interface(port):
    """Require our board serial as well as the composite interface number."""
    if identity(port) != DUAL or getattr(port, 'serial_number', '') != 'NX769J24A446':
        return None
    match = re.fullmatch(r'[^:]+:(?:x|1)\.([02])', getattr(port, 'location', '') or '')
    return int(match[1]) if match else None


def _windows_parent(device, mi):
    import winreg
    path = rf'SYSTEM\CurrentControlSet\Enum\USB\VID_1209&PID_316E&MI_{mi:02d}'
    matches = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                instance = winreg.EnumKey(root, i)
                try:
                    with winreg.OpenKey(root, instance + r'\Device Parameters') as key:
                        name = winreg.QueryValueEx(key, 'PortName')[0]
                except OSError:
                    continue
                parent, _, suffix = instance.rpartition('&')
                if name.casefold() == device.casefold() and suffix == f'{mi:04d}':
                    matches.append(parent.casefold())
    except OSError:
        return None
    return matches[0] if len(matches) == 1 else None


def paired_ports(ports):
    """Windows sometimes omits the location of MI_00. Require its exact sibling."""
    ports = list(ports)
    pair = [p for p in ports if identity(p) == DUAL and
            getattr(p, 'serial_number', '') == 'NX769J24A446']
    if sys.platform == 'win32' and len(pair) == 2:
        for console, data in (pair, pair[::-1]):
            if console.location or dual_interface(data) != 2:
                continue
            parent = _windows_parent(console.device, 0)
            if parent and parent == _windows_parent(data.device, 2):
                console.location = data.location[:-1] + '0'
    return ports


def console_build(port):
    if dual_interface(port) == 0:
        return '24A446'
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

    def __init__(self, link, *, orderly=False):
        self.link = link
        self.orderly = orderly
        self.token = None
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
                self.token = offer[1]
                verb = b'ORDERLY' if self.orderly else b'GO'
                self._write(b'NX769J EDL ' + verb + b' ' + self.token + b'\n')
                self.sent = now
                return True
        if self.next_query is None or now >= self.next_query:
            self._write(b'NX769J EDL PREPARE\n')
            self.next_query = now + 2
        return False
