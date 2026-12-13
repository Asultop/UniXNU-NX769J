"""Identify the NX769J developer console; never match EDL by port name."""
import sys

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
