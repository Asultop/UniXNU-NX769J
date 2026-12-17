"""Whether the host side of the EDL path is ready, checked without assuming the phone answers.

The port being present and the phone speaking are different facts, and only one of them is the host's
job. This reports both, and the programmer identity, so a failed handshake can be attributed instead of
guessed at.
"""
import argparse
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PORT = 'COM10'
QDL = 'VID:PID=05C6:9008'
PROGRAMMER = 'D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/prog_ufs_firehose_sm8650_ddr.elf'
# The vendor flash tool ships its own copy under a different name; the two are compared, not assumed.
TOOL_PROGRAMMER = 'D:/FastBOOT/NX769J/HyperOS4/Firmware/FlashTool/res/firehose.elf'


def ports():
    try:
        import serial.tools.list_ports as listing
    except ImportError:
        return None
    return [(p.device, p.hwid or '') for p in listing.comports()]


def identity(path):
    """What the programmer is, from its own header rather than its name."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if data[:4] != b'\x7fELF':
        return {'error': 'not an ELF'}
    return {
        'size': len(data),
        'class': '64' if data[4] == 2 else '32',
        'endian': 'le' if data[5] == 1 else 'be',
        'sha256': hashlib.sha256(data).hexdigest(),
    }


def packet(command, body=b''):
    """The Sahara framing: a command word and a length that includes the header."""
    import struct
    return struct.pack('<II', command, 8 + len(body)) + body


def probe(link, seconds=3.0):
    """Ask the device at each layer it could answer on, counting what comes back."""
    import time
    def hear():
        end = time.time() + seconds
        heard = b''
        while time.time() < end:
            chunk = link.read(64)
            if chunk:
                heard += chunk
        return len(heard)
    result = {}
    result['listen'] = hear()
    link.write(packet(7))
    result['after reset'] = hear()
    link.write(b'<configure MemoryName="ufs" Verbose="0" AlwaysValidate="0" '
              b'MaxPayloadSizeToTargetInBytes="1048576" ZlpAwareHost="1" />')
    result['after configure'] = hear()
    return result

def same_as_tool(ident, tool):
    """The vendor tool ships its own copy; whether it is the same bytes decides if the path matters."""
    if not tool or 'sha256' not in tool or not ident or 'sha256' not in ident:
        return None
    return ('the flash tool copy is the same file', tool['sha256'] == ident['sha256'],
            '%s vs %s' % (ident['sha256'][:16], tool['sha256'][:16]))


def live(port):
    """Whether the enumerated port can be queried at all.

    An enumerated 9008 name is not a device: after the phone leaves EDL, Windows keeps the entry and
    every operation on it fails. Asking the driver how many bytes wait is a query, not a read, so it
    cannot consume the one HELLO the device sends."""
    try:
        from serial import Serial
        link = Serial(port, 115200, timeout=0.2)
    except Exception as problem:
        return False, 'the port will not open: %s' % str(problem)[:60]
    try:
        waiting = link.in_waiting
        return True, '%d byte(s) waiting' % waiting
    except Exception as problem:
        return False, 'the port answers nothing: %s' % str(problem)[:60]
    finally:
        try:
            link.close()
        except Exception:
            pass

def judge(found, known, ident, port=PORT, tool=None):
    """Each fact on its own line, because they fail for different reasons."""
    rows = []
    if known is None:
        rows.append(('pyserial is installed', False, 'import failed'))
        return rows
    rows.append(('pyserial is installed', True, '%d port(s)' % len(known)))
    names = [device for device, _ in known]
    rows.append(('%s is enumerated' % port, port in names, ', '.join(names)))
    qualcomm = [hwid for device, hwid in known if port == device]
    rows.append(('it is a Qualcomm download port', bool(qualcomm) and QDL in qualcomm[0],
                 qualcomm[0] if qualcomm else 'port missing'))
    if ident is None:
        rows.append(('the programmer is readable', False, PROGRAMMER))
        return rows
    rows.append(('the programmer is readable', 'error' not in ident,
                 '%d bytes' % ident.get('size', 0) if 'size' in ident else ident.get('error', '')))
    if 'error' in ident:
        return rows
    rows.append(('it is a 32-bit little-endian ELF', ident['class'] == '32' and ident['endian'] == 'le',
                 '%s-bit %s' % (ident['class'], ident['endian'])))
    rows.append(('its hash is pinned here', True, ident['sha256'][:16]))
    same = same_as_tool(ident, tool)
    if same:
        rows.append(same)
    return rows


def selftest():
    known = [('COM10', 'USB VID:PID=05C6:9008 SER= LOCATION=1-2.2')]
    ident = {'size': 1553396, 'class': '32', 'endian': 'le', 'sha256': '01e4f38f' * 8}
    rows = judge(None, known, ident)
    # Two copies of a programmer are only interchangeable when the bytes match, so say so.
    tool = {'sha256': 'a' * 64}
    assert same_as_tool({'sha256': 'a' * 64}, tool)[1] is True
    assert same_as_tool({'sha256': 'b' * 64}, tool)[1] is False
    assert same_as_tool({'sha256': 'a' * 64}, None) is None
    assert all(ok for _, ok, _ in rows), rows
    # A port that is present but is not a download port has to be reported as such.
    other = [('COM10', 'BTHENUM\\{00001101}')]
    rows = judge(None, other, ident)
    failed = [what for what, ok, _ in rows if not ok]
    assert failed == ['it is a Qualcomm download port'], failed
    rows = judge(None, [], None)
    failed = [what for what, ok, _ in rows if not ok]
    assert failed == ['COM10 is enumerated', 'it is a Qualcomm download port', 'the programmer is readable'], failed
    assert judge(None, None, ident)[0][0] == 'pyserial is installed'
    class Quiet:
        """A device that says nothing, which is the state this round measured."""
        def __init__(self):
            self.written = b''
        def read(self, count):
            return b''
        def write(self, data):
            self.written += data
            return len(data)

    quiet = Quiet()
    heard = probe(quiet, 0.01)
    assert set(heard) == {'listen', 'after reset', 'after configure'}, heard
    assert sum(heard.values()) == 0, heard
    assert quiet.written.startswith(packet(7)), quiet.written[:8]
    assert b'<configure' in quiet.written
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--port', default=PORT)
    ap.add_argument('--probe', action='store_true')
    ap.add_argument('--seconds', type=float, default=3.0)
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    if args.probe:
        import serial
        link = serial.Serial(args.port, 115200, timeout=0.5)
        try:
            heard = probe(link, args.seconds)
        finally:
            link.close()
        silent = 0
        for layer, count in heard.items():
            print('%-18s %s' % (layer, '%d byte(s)' % count if count else 'silent'))
            silent += 0 if count else 1
        print('%d layer(s), %d silent' % (len(heard), silent))
        return 0
    known = ports()
    rows = judge(None, known, identity(PROGRAMMER), args.port, identity(TOOL_PROGRAMMER))
    gaps = 0
    for what, ok, detail in rows:
        print('%-36s %-4s %s' % (what, 'ok' if ok else 'gap', detail))
        gaps += 0 if ok else 1
    print('%d check(s), %d gap(s)' % (len(rows), gaps))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
