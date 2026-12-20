"""NX769J HOT1 on the second ACM port. Profiles are volatile and reset at boot."""
import argparse
import json
import math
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
CAPS = 0x7692
PUT_BEGIN, PUT_CHUNK, PUT_FINISH, GET, BENCH_RX, BENCH_TX = 2, 3, 4, 5, 11, 12
HEADER = struct.Struct('<4sIIII')
PROFILE_NAME = b'nx769j/ui.profile\0'
LIMIT = 512 * 1024
BLOCK = 4096


def select(ports, location):
    ports = [p for p in paired_ports(ports) if (p.location or '').split(':')[0] == location]
    console = [p.device for p in ports if dual_interface(p) == 0]
    hot = [p.device for p in ports if dual_interface(p) == 2]
    if len(hot) != 1 or len(console) != 1 or hot[0] == console[0]:
        raise RuntimeError('Expected one NX769J console and HOT port on ' + location)
    return hot[0]


def _read_exact(link, size, deadline):
    buf = bytearray()
    while len(buf) < size:
        if time.monotonic() >= deadline:
            raise TimeoutError(f'HOTR read timed out at {len(buf)}/{size} bytes')
        count = min(65536, size - len(buf))
        chunk = link.read(count)
        if len(chunk) > count:
            raise OSError('Excess HOTR read')
        buf.extend(chunk)
    if time.monotonic() >= deadline:
        raise TimeoutError('Late HOTR response')
    return bytes(buf)


def exchange(link, op, seq, payload=b'', *, timeout=1.5):
    """Exchange one frame on a link with finite read and write timeouts.

    Close the link after a transport failure. Never replay a partial update.
    """
    payload = memoryview(payload).cast('B')
    if len(payload) > LIMIT:
        raise ValueError('HOT1 payload exceeds 512 KiB')
    if not math.isfinite(timeout):
        raise ValueError('HOT1 requires a finite timeout')
    deadline = time.monotonic() + timeout
    frame = HEADER.pack(b'HOT1', op, seq, len(payload), zlib.crc32(payload)) + payload
    # ACM hides the negotiated speed. Cover both FS (64) and HS (512)
    # packet boundaries with one optional NUL outside the length and CRC.
    if len(frame) % 64 == 0:
        frame += b'\0'
    pending = memoryview(frame)
    while pending:
        if time.monotonic() >= deadline:
            raise TimeoutError('HOT1 write timed out')
        count = link.write(pending)
        if not isinstance(count, int) or not 0 < count <= len(pending):
            raise OSError('Invalid HOT1 write count')
        pending = pending[count:]
    magic, status, sequence, size, crc = HEADER.unpack(_read_exact(link, HEADER.size, deadline))
    if magic != b'HOTR' or sequence != seq or size > LIMIT:
        raise ValueError('Invalid or stale HOTR header')
    data = _read_exact(link, size, deadline)
    if zlib.crc32(data) != crc:
        raise ValueError('HOTR CRC mismatch')
    if status:
        raise RuntimeError(f'Board rejected HOT1 op {op:#x} with status {status}')
    return data


def request(link, op, seq, payload=b''):
    if op not in (PING, STATUS, SET) or memoryview(payload).nbytes != (4 if op == SET else 0):
        raise ValueError('Invalid HOT1 control request')
    data = exchange(link, op, seq, payload)
    if len(data) != 16:
        raise ValueError('Invalid HOTR control length')
    board, ready, applied, value = struct.unpack('<4I', data)
    if board != 0x76900001 or ready > 1 or value >= len(PROFILES):
        raise ValueError('Invalid HOTR control response')
    return dict(ready=bool(ready), applied=applied, profile=PROFILES[value])


def _sequence():
    # Leave room for the transaction and its status polls.
    return secrets.randbelow(0xffffff00) + 1


def _wait_applied(link, seq, name):
    for i in range(1, 31):
        time.sleep(0.01)
        result = request(link, STATUS, seq + i)
        if result['ready'] and result['applied'] == seq and result['profile'] == name:
            return result
    raise TimeoutError('No matching XNU acknowledgement')


def control(link, name):
    seq = _sequence()
    if name in ('ping', 'status'):
        return request(link, PING if name == 'ping' else STATUS, seq)
    request(link, SET, seq, struct.pack('<I', PROFILES.index(name)))
    return _wait_applied(link, seq, name)


def capabilities(link, seq=None):
    # R86 can reject this empty request without consuming a long payload.
    data = exchange(link, CAPS, _sequence() if seq is None else seq)
    if len(data) != 16:
        raise ValueError('Invalid HOTR capabilities length')
    version, ready, limit, block = struct.unpack('<4I', data)
    if version != 0x76900002 or ready > 1 or limit != LIMIT or block != BLOCK:
        raise ValueError('Unsupported NX769J HOT1 stream capabilities')
    return dict(ready=bool(ready), limit=limit, block=block)


def _stream_sequence(link):
    seq = _sequence()
    if not capabilities(link, seq)['ready']:
        raise RuntimeError('NX769J HOT1 stream is not ready')
    return seq + 1


def put_profile(link, name):
    data = struct.pack('<I', PROFILES.index(name))
    seq = _stream_sequence(link)
    current = request(link, STATUS, seq)
    if not current['ready']:
        raise RuntimeError('XNU profile worker is not ready')
    begin = struct.pack('<IQ', 0, len(data)) + PROFILE_NAME
    if exchange(link, PUT_BEGIN, seq + 1, begin):
        raise ValueError('Unexpected PUT_BEGIN response')
    if exchange(link, PUT_CHUNK, seq + 2, data) != struct.pack('<I', len(data)):
        raise ValueError('Invalid PUT_CHUNK byte count')
    finish = seq + 3
    if finish == current['applied']:
        finish += 1
    if exchange(link, PUT_FINISH, finish, struct.pack('<I', zlib.crc32(data))):
        raise ValueError('Unexpected PUT_FINISH response')
    return _wait_applied(link, finish, name)


def get_profile(link):
    seq = _stream_sequence(link)
    data = exchange(link, GET, seq, struct.pack('<QI', 0, 4) + PROFILE_NAME)
    if len(data) != 12:
        raise ValueError('Invalid GET profile length')
    size, value = struct.unpack('<QI', data)
    if size != 4 or value >= len(PROFILES):
        raise ValueError('Invalid GET profile')
    status = request(link, STATUS, seq + 1)
    if not status['ready'] or status['profile'] != PROFILES[value]:
        raise ValueError('GET does not match the applied XNU profile')
    return dict(profile=PROFILES[value])


def benchmark(link, direction, size):
    """Measure one verified transaction. RX and TX are relative to the board."""
    if direction not in ('rx', 'tx') or type(size) is not int or not 1 <= size <= LIMIT:
        raise ValueError('Expected rx or tx and 1 to 524288 bytes')
    seq = _stream_sequence(link)
    pattern = (bytes(range(256)) * ((size + 255) // 256))[:size]
    count = struct.pack('<I', size)
    op, payload, expected = ((BENCH_RX, pattern, count) if direction == 'rx'
                             else (BENCH_TX, count, pattern))
    start = time.perf_counter()
    data = exchange(link, op, seq, payload, timeout=5.0)
    elapsed = time.perf_counter() - start
    if data != expected:
        raise ValueError(f'Invalid HOTR benchmark {direction} count or pattern')
    if elapsed <= 0:
        raise RuntimeError('No measurable HOT1 elapsed time')
    return dict(direction=direction, bytes=size, crc32=zlib.crc32(pattern),
                elapsed_s=elapsed, mib_s=size / (1024 * 1024) / elapsed)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False,
        epilog='bench-rx sends data to the board. bench-tx receives data from the board.')
    streams = ('put-profile', 'get-profile', 'bench-rx', 'bench-tx')
    parser.add_argument('action', choices=('ping', 'status', *PROFILES, *streams))
    parser.add_argument('profile', nargs='?', choices=PROFILES, help='profile for put-profile')
    parser.add_argument('--stream', action='store_true',
                        help='required for R87 put-profile, get-profile, bench-rx and bench-tx')
    parser.add_argument('--size', type=int, help='benchmark bytes (1..524288, default 262144)')
    parser.add_argument('--location', default='1-2.2')
    args = parser.parse_intermixed_args()
    if args.action in streams and not args.stream:
        parser.error(f'{args.action} requires --stream and R87 firmware')
    if (args.action == 'put-profile') != (args.profile is not None):
        parser.error('only put-profile takes a required profile name')
    if args.size is not None and (not args.action.startswith('bench-') or not 1 <= args.size <= LIMIT):
        parser.error('--size requires a benchmark and 1 to 524288 bytes')
    import serial
    from serial.tools.list_ports import comports
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
    from nx769j_pipeline import device_operation_lock, load_config
    with device_operation_lock(load_config(), 'hot'):
        port = select(comports(), args.location)
        with serial.Serial(port, 115200, timeout=0.08, write_timeout=1) as link:
            if sys.platform == 'win32' and args.action.startswith('bench-'):
                link.set_buffer_size(rx_size=LIMIT + BLOCK)
            link.reset_input_buffer()
            if args.action == 'put-profile':
                result = put_profile(link, args.profile)
            elif args.action == 'get-profile':
                result = get_profile(link)
            elif args.action.startswith('bench-'):
                result = benchmark(link, args.action[6:], args.size or 256 * 1024)
            else:
                result = control(link, args.action)
            print(json.dumps(dict(port=port, **result)))


if __name__ == '__main__':
    main()
