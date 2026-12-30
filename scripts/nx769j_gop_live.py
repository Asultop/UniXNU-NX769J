#!/usr/bin/env python3
"""Follow an existing CDC capture without opening a port. Use --replay for saved logs."""
import argparse
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import time
import zlib

import nx769j_gop_preview as gop


CLOCK = re.compile(rb'^\[ *(\d{1,10}\.\d{1,7})\]:')
MINI = re.compile(rb'NX769J MINI V1 ([1-9]\d{0,9}) ([1-9]\d{0,9}) (0|[1-9]\d{0,19}) '
                  rb'(0|[1-9]\d{0,2}) ([0-9a-f]{8}) ([0-9a-f]{576})\r?')
MINI_WIDTH, MINI_HEIGHT = 144, 320


class Mini:
    """An independent staging preview. A missing or corrupt row leaves a hole until retransmitted."""

    def __init__(self, publish):
        self.publish = publish
        self.current = self.pending = None
        self.rows = {}
        self.sequence = self.bad_rows = self.dropped = 0
        self.last_row = None

    def discard(self):
        if self.pending:
            self.dropped += 1
            self.pending = None
            self.rows.clear()

    def row(self, line):
        match = MINI.fullmatch(line)
        if not match:
            self.bad_rows += 1
            return
        seq, copy, us, y = map(int, match.group(1, 2, 3, 4))
        if seq > 0xffffffff or copy > 0xffffffff or us > 0xffffffffffffffff or y >= MINI_HEIGHT:
            self.bad_rows += 1
            return
        raw = bytes.fromhex(match[6].decode('ascii'))
        header = struct.pack('<IIQIIII', seq, copy, us, y, 1, MINI_WIDTH, MINI_HEIGHT)
        if zlib.crc32(header + raw) != int(match[5], 16):
            self.bad_rows += 1
            return
        if seq > self.sequence:
            self.discard()
            self.sequence = seq
            self.pending = (seq, copy, us)
        if seq < self.sequence or self.pending is None:
            return
        if self.pending != (seq, copy, us) or (y in self.rows and self.rows[y] != raw):
            self.bad_rows += 1
            self.discard()
            return
        self.rows[y] = raw
        self.last_row = time.monotonic()
        if len(self.rows) == MINI_HEIGHT:
            pixels = b''.join(self.rows[i] for i in range(MINI_HEIGHT))
            name = self.publish(gop.Frame(seq, copy, us, MINI_WIDTH, MINI_HEIGHT, pixels))
            self.current = dict(source='staging', version=1, seq=seq, copy=copy, sample_us=us,
                                sample=us/1e6, width=MINI_WIDTH, height=MINI_HEIGHT, file=name)
            self.pending = None
            self.rows.clear()

    def status(self, latest, finished):
        if not self.current:
            return None
        sample = self.current['sample']
        age = round(latest - sample, 2) if latest is not None and latest >= sample else None
        incoming = None
        if self.pending:
            seq, copy, us = self.pending
            incoming = dict(seq=seq, copy=copy, sample_us=us, sample=us/1e6,
                            rows=len(self.rows), height=MINI_HEIGHT)
        return dict(self.current, latest_ts=latest, age=age, finished=finished, incoming=incoming,
                    usb_sending=bool(incoming and time.monotonic() - self.last_row < 2),
                    bad_rows=self.bad_rows, dropped=self.dropped)


def timed_row(line):
    """Read transport progress only. The offline decoder checks all CRCs before publication."""
    match = gop.TIMED_ROW.fullmatch(line)
    if not match:
        raise ValueError('Malformed timed GOP row')
    version = int(line.split(b' ', 3)[2][1:])
    seq, copy, us, y, count = map(int, match.groups()[:5])
    height = gop.GEOMETRY[version][1]
    if y + count > height:
        raise ValueError('GOP row out of range')
    return version, seq, copy, us, y, count, height


class Stream:
    """One boot, one in-flight frame. Keep transport progress separate from validated pixels."""

    def __init__(self, publish, *, row_info=timed_row, decode=gop.console_captures, mini_publish=None):
        self.publish, self.row_info, self.decode = publish, row_info, decode
        self.mini = Mini(mini_publish) if mini_publish else None
        self.console = gop.ObserverText()
        self.armed = self.finished = False
        self.prefix = self.tail = b''
        self.current = self.latest = self.version = None
        self.incoming = None
        self.rows = {}
        self.incomplete = []
        self.last_row = None

    def feed(self, data):
        if self.finished:
            raise ValueError('Capture already closed')
        # Search for a split lease without delaying the current console bytes.
        wire = self.prefix + data
        self.prefix = wire[1 - len(gop.BOOT_LEASE):]
        if gop.BOOT_LEASE in wire:
            if self.armed or wire.count(gop.BOOT_LEASE) != 1:
                raise ValueError('Multiple boot leases')
            self.armed = True
            data = wire.split(gop.BOOT_LEASE, 1)[1]
        if self.armed:
            self._lines(self.console.console(data))

    def _lines(self, text):
        lines = (self.tail + text).split(b'\n')
        self.tail = lines.pop()
        if len(self.tail) > 65536:
            raise ValueError('Unterminated console line')
        for line in lines:
            clock = CLOCK.match(line)
            if clock:
                self.latest = max(self.latest or 0, float(clock[1]))
            if line.startswith(b'NX769J FB '):
                self._row(line.removesuffix(b'\r'))
            elif self.mini and line.startswith(b'NX769J MINI '):
                self.mini.row(line)

    def _row(self, line):
        version, seq, copy, us, y, count, height = self.row_info(line)
        if self.version is not None and self.version != version:
            raise ValueError('Mixed GOP protocols')
        self.version = version
        previous = self.incoming or self.current
        if previous and seq != previous['seq']:
            if seq < previous['seq'] or copy <= previous['copy'] or us < previous['sample_us']:
                raise ValueError('Non-monotonic GOP captures')
            if self.incoming:
                self._close_frame()
            self.rows.clear()
        if previous and seq == previous['seq']:
            if (copy, us) != (previous['copy'], previous['sample_us']):
                raise ValueError('Conflicting GOP metadata')
        if y in self.rows:
            if self.rows[y] != line:
                raise ValueError('Conflicting GOP row')
            return
        if not self.incoming:
            if self.current and seq == self.current['seq']:
                raise ValueError('Unexpected row after completed GOP frame')
            self.incoming = dict(seq=seq, copy=copy, sample_us=us, sample=us/1e6,
                                 rows=0, height=height)
        self.rows[y] = line
        self.last_row = time.monotonic()
        self.incoming['rows'] += count
        if self.incoming['rows'] >= height:
            self._close_frame()

    def _close_frame(self):
        # Reuse the strict CRC, run, geometry and overlap checks, even for a partial frame.
        frames = list(self.decode(b'\n'.join(self.rows.values()), on_incomplete=lambda _: None))
        if frames:
            frame, = frames
            name = self.publish(frame)
            self.current = dict(seq=frame.sequence, copy=frame.copy, sample_us=frame.us,
                                sample=frame.us/1e6, file=name)
        else:
            self.incomplete.append(self.incoming['seq'])
        self.incoming = None

    def finish(self):
        if not self.armed:
            raise ValueError('Missing 24A446 boot lease')
        if not self.finished:
            self._lines(self.console.pending + b'\n')
            if self.incoming:
                self._close_frame()
            if self.mini:
                self.mini.discard()
            self.finished = True

    def status(self):
        """usb_sending means a partial frame received a row in the last two host seconds."""
        info = dict(self.current or {})
        # Both times are device timestamps. Host receipt is not a sampling event.
        age = None
        if self.current and self.latest is not None and self.latest >= self.current['sample']:
            age = round(self.latest - self.current['sample'], 2)
        sending = bool(self.incoming and time.monotonic() - self.last_row < 2)
        info.update(latest_ts=self.latest, age=age, finished=self.finished,
                    usb_sending=sending, incoming=dict(self.incoming) if self.incoming else None,
                    incomplete=list(self.incomplete), version=self.version)
        return info


def atomic(path, data):
    """Readers on Windows can briefly hold the previous index open."""
    out = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(out.name)
    try:
        with out:
            out.write(data)
        for attempt in range(20):
            try:
                os.replace(temp, path)
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(.05)
    finally:
        temp.unlink(missing_ok=True)


def thumbnail(frame, dest):
    import io
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError('PNG previews require Pillow') from exc
    image = Image.frombytes('RGB', (frame.width, frame.height), frame.pixels, 'raw', 'BGR;16')
    image.thumbnail((279, 620))
    name = f'{frame.sequence:02d}-{frame.us//1000}ms.png'
    buf = io.BytesIO()
    image.save(buf, format='PNG')
    atomic(dest / name, buf.getvalue())
    label = 'MINI staging' if dest.name == 'mini' and frame.width == MINI_WIDTH else 'GOP'
    print(f'{label} seq={frame.sequence} sample_us={frame.us} copy={frame.copy} file={name}', flush=True)
    return name


def follow(directory, *, out=None, replay=False, timeout=850, poll=.35,
           stream_factory=Stream, render=thumbnail):
    raw = directory / 'cdc.raw'
    # The collector exclusively creates its capture directory after
    # verifying both partitions. A viewer may already be waiting for it.
    deadline = time.monotonic() + timeout
    while not raw.is_file():
        if replay or (directory / 'record.json').exists() or time.monotonic() >= deadline:
            raise FileNotFoundError(raw)
        time.sleep(poll)
    dest = out or directory / 'live'
    dest.mkdir(parents=True, exist_ok=True)
    small = dest / 'mini'

    def emit_mini(frame):
        small.mkdir(exist_ok=True)
        return render(frame, small)

    stream = stream_factory(lambda frame: render(frame, dest))
    stream.mini = Mini(emit_mini)
    previous = previous_mini = None

    def update(error=None):
        nonlocal previous, previous_mini
        info = stream.status()
        if error:
            info.update(error=str(error), usb_sending=False)
        if info != previous:
            atomic(dest / 'index.json', json.dumps(info).encode())
            previous = info
        mini = stream.mini.status(stream.latest, stream.finished)
        if mini and mini != previous_mini:
            atomic(small / 'index.json', json.dumps(mini).encode())
            previous_mini = mini

    try:
        with raw.open('rb') as src:
            while True:
                # Check the completion marker before reading to drain the last appended bytes.
                done = replay or (directory / 'record.json').is_file()
                data = src.read(256 * 1024)
                if data:
                    stream.feed(data)
                    if not replay and (not previous or previous.get('seq') != (stream.current or {}).get('seq')
                                       or stream.mini.sequence != (previous_mini or {}).get('seq', 0)):
                        update()
                    continue
                if raw.stat().st_size < src.tell():
                    raise ValueError('CDC capture truncated')
                if done:
                    stream.finish()
                    if not stream.current:
                        raise ValueError('No complete GOP previews')
                    update()
                    return previous
                if time.monotonic() >= deadline:
                    raise TimeoutError('CDC capture is still open')
                update()
                time.sleep(poll)
    except (OSError, ValueError) as exc:
        update(exc)
        raise


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('directory', type=Path, help='Directory containing cdc.raw and record.json')
    cli.add_argument('--out', type=Path, help='Defaults to DIRECTORY/live')
    cli.add_argument('--replay', action='store_true', help='Read to EOF immediately')
    cli.add_argument('--timeout', type=float, default=850)
    args = cli.parse_args()
    try:
        result = follow(args.directory, out=args.out, replay=args.replay, timeout=args.timeout)
    except (OSError, ValueError) as exc:
        cli.error(str(exc))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
