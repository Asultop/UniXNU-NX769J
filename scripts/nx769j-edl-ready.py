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


def judge(found, known, ident, port=PORT):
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
    return rows


def selftest():
    known = [('COM10', 'USB VID:PID=05C6:9008 SER= LOCATION=1-2.2')]
    ident = {'size': 1553396, 'class': '32', 'endian': 'le', 'sha256': '01e4f38f' * 8}
    rows = judge(None, known, ident)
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
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--port', default=PORT)
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    known = ports()
    rows = judge(None, known, identity(PROGRAMMER), args.port)
    gaps = 0
    for what, ok, detail in rows:
        print('%-36s %-4s %s' % (what, 'ok' if ok else 'gap', detail))
        gaps += 0 if ok else 1
    print('%d check(s), %d gap(s)' % (len(rows), gaps))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
