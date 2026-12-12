#!/usr/bin/env python3
"""Read and write partitions over firehose.

The session starts after the Sahara programmer handshake, but this tool can also be
pointed at a port that already speaks firehose. Partition geometry comes from the GPT
of the requested LUN, so a name is enough and sector arguments are never typed by hand.
"""
import argparse
import json
import struct
import sys
import time

SECTOR = 4096
ACK = '<?xml version="1.0" ?><response value="ACK" rawmode="true" /></response>'


def xml(body):
    return '<?xml version="1.0" ?><data>' + body + '</data>'


def read_exact(link, count):
    out = b''
    while len(out) < count:
        chunk = link.read(count - len(out))
        if not chunk:
            break
        out += chunk
    return out


def read_response(link, timeout=10.0):
    buf = b''
    end = time.time() + timeout
    while time.time() < end and b'</response>' not in buf:
        chunk = link.read(256)
        if chunk:
            buf += chunk
    return buf.decode('utf-8', 'replace')


def send_xml(link, body, timeout=10.0):
    link.write(xml(body).encode())
    return read_response(link, timeout)


def acked(response):
    return 'ACK' in response


def read_sectors(link, lun, start, count, sector=SECTOR):
    body = ('<read SECTOR_SIZE_IN_BYTES="%d" num_partition_sectors="%d" '
            'physical_partition_number="%d" start_sector="%d" />') % (sector, count, lun, start)
    response = send_xml(link, body)
    if not acked(response):
        raise RuntimeError('read refused: ' + response[:160])
    return read_exact(link, count * sector)


def gpt(link, lun, sector=SECTOR):
    header = read_sectors(link, lun, 1, 1, sector)
    if header[:8] != b'EFI PART':
        raise RuntimeError('no GPT header on lun %d' % lun)
    entries_lba = struct.unpack('<Q', header[72:80])[0]
    count, size = struct.unpack('<II', header[80:88])
    span = (count * size + sector - 1) // sector
    blob = read_sectors(link, lun, entries_lba, span, sector)
    table = {}
    for index in range(count):
        entry = blob[index * size:(index + 1) * size]
        if len(entry) < 128 or entry[:16] == b'\x00' * 16:
            continue
        first, last = struct.unpack('<QQ', entry[32:48])
        name = entry[56:128].decode('utf-16-le', 'replace').split('\x00')[0]
        if name:
            table[name] = (first, last - first + 1)
    return table


def program_partition(link, lun, first, count, data, sector=SECTOR):
    size = count * sector
    payload = data[:size].ljust(size, b'\x00')
    body = ('<program SECTOR_SIZE_IN_BYTES="%d" num_partition_sectors="%d" '
            'physical_partition_number="%d" start_sector="%d" />') % (sector, count, lun, first)
    response = send_xml(link, body)
    if not acked(response):
        raise RuntimeError('program refused: ' + response[:160])
    offset = 0
    while offset < len(payload):
        chunk = payload[offset:offset + 1048576]
        link.write(chunk)
        offset += len(chunk)
    return read_response(link, 30.0)


def devinfo_unlocked(blob):
    if len(blob) < 4:
        return None
    return struct.unpack('<I', blob[:4])[0]


class Fake:
    def __init__(self, table, sector=SECTOR):
        self.sector = sector
        self.table = table
        self.text = b''
        self.pending = b''
        self.outbox = b''
        self.reads = []
        self.programs = []
        self.collect = None

    def gpt_bytes(self):
        entries = b''
        for name, (first, count) in self.table.items():
            entry = bytearray(128)
            entry[0] = 1
            entry[32:48] = struct.pack('<QQ', first, first + count - 1)
            encoded = name.encode('utf-16-le')
            entry[56:56 + len(encoded)] = encoded
            entries += bytes(entry)
        header = bytearray(self.sector)
        header[0:8] = b'EFI PART'
        header[72:80] = struct.pack('<Q', 2)
        header[80:88] = struct.pack('<II', len(self.table), 128)
        return bytes(header), entries

    def write(self, data):
        if self.collect is not None:
            self.collect += data
            if len(self.collect) >= self.need:
                self.programs.append(self.collect[:self.need])
                self.collect = None
                self.outbox = ACK.encode()
            return
        self.text += data
        if not self.text.endswith(b'</data>'):
            return
        document = self.text.decode('utf-8', 'replace')
        self.text = b''
        if '<read ' in document:
            start = int(document.split('start_sector="')[1].split('"')[0])
            count = int(document.split('num_partition_sectors="')[1].split('"')[0])
            self.reads.append((start, count))
            header, entries = self.gpt_bytes()
            if start == 1:
                self.pending = header
            elif start == 2:
                self.pending = entries.ljust(self.sector * 32, b'\x00')
            else:
                name = next((n for n, (f, _) in self.table.items() if f == start), None)
                self.pending = (name or '?').encode().ljust(count * self.sector, b'\x00')
            self.outbox = ACK.encode()
        elif '<program ' in document:
            self.first = int(document.split('start_sector="')[1].split('"')[0])
            self.need = int(document.split('num_partition_sectors="')[1].split('"')[0]) * self.sector
            self.collect = b''
            self.outbox = ACK.encode()
        else:
            self.outbox = ACK.encode()

    def read(self, count):
        # The acknowledgement always leaves before the payload it announces.
        if self.outbox:
            take, self.outbox = self.outbox[:count], self.outbox[count:]
            return take
        take, self.pending = self.pending[:count], self.pending[count:]
        return take


def selftest():
    table = {'boot_a': (17, 4), 'boot_b': (46, 4), 'devinfo': (3, 1)}
    link = Fake(table)
    parsed = gpt(link, 4)
    assert parsed['boot_b'] == (46, 4), parsed
    assert parsed['devinfo'] == (3, 1), parsed
    blob = read_sectors(link, 4, 46, 4)
    assert blob.startswith(b'boot_b'), blob[:8]
    assert len(blob) == 4 * SECTOR
    response = program_partition(link, 4, 46, 4, b'PATCH' * 16)
    assert acked(response), response
    assert len(link.programs) == 1, link.programs
    assert len(link.programs[0]) == 4 * SECTOR
    assert link.programs[0].startswith(b'PATCH' * 16)
    assert devinfo_unlocked(struct.pack('<I', 1)) == 1
    assert devinfo_unlocked(b'') is None
    print('selftest ok')


def open_link(port, baud=115200):
    import serial
    return serial.Serial(port, baud, timeout=3, write_timeout=30)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', default='COM10')
    ap.add_argument('--lun', type=int, default=4)
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--read')
    ap.add_argument('--program')
    ap.add_argument('--file')
    ap.add_argument('--devinfo', action='store_true')
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    link = open_link(args.port)
    if args.devinfo:
        table = gpt(link, args.lun)
        first, count = table['devinfo']
        blob = read_sectors(link, args.lun, first, count)
        print('devinfo first 16 bytes: %s' % blob[:16].hex())
        print('is_unlocked: %s' % devinfo_unlocked(blob))
        return 0
    if args.list:
        print(json.dumps(gpt(link, args.lun), indent=1, sort_keys=True))
        return 0
    if args.read and args.file:
        table = gpt(link, args.lun)
        first, count = table[args.read]
        blob = read_sectors(link, args.lun, first, count)
        open(args.file, 'wb').write(blob)
        print('read %s: %d byte(s) from sector %d' % (args.read, len(blob), first))
        return 0
    if args.program and args.file:
        table = gpt(link, args.lun)
        first, count = table[args.program]
        data = open(args.file, 'rb').read()
        response = program_partition(link, args.lun, first, count, data)
        print('program %s: %d byte(s) into %d sector(s) at %d' % (args.program, len(data), count, first))
        print('  ' + response.strip()[:120])
        return 0
    print('nothing to do')
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
