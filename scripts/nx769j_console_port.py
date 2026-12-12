"""Identify the NX769J developer console; never match EDL by port name."""
import sys

CDC = (0x1209, 0x316D)


def identity(port):
    return port.vid, port.pid


def is_console(port):
    if identity(port) != CDC:
        return False
    if port.serial_number == 'NX769J-20F66':
        return True
    if sys.platform == 'win32' and not port.serial_number:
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
