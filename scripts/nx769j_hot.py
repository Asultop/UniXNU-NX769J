"""NX769J HOT1 control for the second ACM port. No file or command execution."""
import argparse
import json
from pathlib import Path
import secrets
import struct
import sys
import time
import zlib

if __package__:
    from .nx769j_console_port import dual_interface, paired_ports
else:
    from nx769j_console_port import dual_interface, paired_ports

PROFILES = ('base', 'touch', 'desktop', 'both', 'hold')
PING, STATUS, SET = 1, 0x7690, 0x7691


def select(ports, location):
    ports = [p for p in paired_ports(ports) if (p.location or '').split(':')[0] == location]
    console = [p.device for p in ports if dual_interface(p) == 0]
    hot = [p.device for p in ports if dual_interface(p) == 2]
    if len(hot) != 1 or len(console) != 1 or hot[0] == console[0]:
        raise RuntimeError('Expected one NX769J console and HOT port on ' + location)
    return hot[0]


def request(link, op, seq, payload=b''):
    frame = struct.pack('<4sIIII', b'HOT1', op, seq, len(payload), zlib.crc32(payload)) + payload
    if link.write(frame) != len(frame):
        raise OSError('Short HOT1 write')
    buf = bytearray()
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline and len(buf) < 36:
        buf.extend(link.read(36 - len(buf)))
    if len(buf) != 36:
        raise TimeoutError('Missing HOTR response')
    magic, status, sequence, size, crc, board, ready, applied, value = struct.unpack('<4s8I', buf)
    if (magic != b'HOTR' or sequence != seq or size != 16 or crc != zlib.crc32(buf[20:])
            or board != 0x76900001 or ready > 1 or value >= len(PROFILES)):
        raise ValueError('Invalid or stale HOTR response')
    if status:
        raise RuntimeError(f'Board rejected update with status {status}')
    return dict(ready=bool(ready), applied=applied, profile=PROFILES[value])


def control(link, name):
    seq = secrets.randbelow(0xffffff00) + 1
    if name in ('ping', 'status'):
        return request(link, PING if name == 'ping' else STATUS, seq)
    expected = PROFILES.index(name)
    request(link, SET, seq, struct.pack('<I', expected))
    for i in range(1, 31):
        time.sleep(0.01)
        result = request(link, STATUS, seq + i)
        if result['ready'] and result['applied'] == seq and result['profile'] == name:
            return result
    raise TimeoutError('No matching XNU acknowledgement')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('ping', 'status', *PROFILES))
    parser.add_argument('--location', default='1-2.2')
    args = parser.parse_args()
    import serial
    from serial.tools.list_ports import comports
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
    from nx769j_pipeline import device_operation_lock, load_config
    with device_operation_lock(load_config(), 'hot'):
        port = select(comports(), args.location)
        with serial.Serial(port, 115200, timeout=0.08, write_timeout=1) as link:
            link.reset_input_buffer()
            result = control(link, args.action)
            print(json.dumps(dict(port=port, **result)))


if __name__ == '__main__':
    main()
