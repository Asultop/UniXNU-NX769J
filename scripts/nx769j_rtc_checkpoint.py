#!/usr/bin/env python3
"""Check one closed 24A446 physical boot against its previous clean HFSX header.

The modification date can contradict the boot clock. It supplies neither a
current time nor a calibration. This offline check never opens a device.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import struct

if __package__:
    from . import nx769j_battery_replay as battery
    from . import nx769j_clock as clock
    from . import nx769j_hfs_usage as hfs
else:
    import nx769j_battery_replay as battery
    import nx769j_clock as clock
    import nx769j_hfs_usage as hfs

require = battery.require
IMAGE = 96 << 20
EXPANDED = 0x20000000
MAC_EPOCH = 2082844800
NS = 10**9
STAMP = re.compile(rb'^\[ *(\d+)\.(\d{6})\]: NX769J (.*)\r?$', re.M)
BOOT = re.compile(rb'CLOCK apid=51 status=0 raw=(\d+) efi=[1-4] zone=-?\d+ source=pmic-offset utc=(\d+)')
WALL = re.compile(rb'WALL n=(\d+) seconds=(\d+) usec=(\d+)')


def digest(blob):
    return sha256(blob).hexdigest()


def checkpoint(run, expected):
    """Use the existing six-page receipt, geometry, header and journal checks."""
    folder = run / 'handset/metadata'
    summary, _ = hfs.metadata(run)
    reads = hfs.document(folder / 'reads.json')
    require(summary['sha256'] == expected == reads['sha256'], 'Wrong physical checkpoint')
    headers = []
    for i in (0, -1):
        offset, count = hfs.RANGES[i]
        raw = hfs.read(folder / str(offset) / 'data.bin', count * hfs.PAGE)
        require(digest(raw) == reads['reads'][i]['sha256'], 'Header changed during verification')
        headers.append(raw[1024:1536] if i == 0 else raw[-1024:-512])
    primary, alternate = headers
    # The alternate copy can lag in both its counters and its clean flag.
    flags, modified = struct.unpack_from('>I12xI', primary, 4)
    expanded = bool(flags & EXPANDED)
    require(expanded == bool(struct.unpack_from('>I', alternate, 4)[0] & EXPANDED), 'Conflicting HFSX time formats')
    require(modified == summary['modified_hfs'], 'Wrong HFSX modification date')
    seconds = modified if expanded else modified - MAC_EPOCH
    require(clock.START <= seconds < clock.END, 'Missing or implausible HFSX modification date')
    return dict(sha256=expected, free=summary['free'], modified_hfs=modified,
                expanded=expanded, previous_modify_utc=seconds, write_count=summary['write_count'],
                journal_sequence=summary['journal_sequence'])


def clock_slot(tree):
    """Read the unique /chosen slot without mounting a payload or importing FAT tools."""
    def node(pos, depth):
        require(depth <= 32 and pos + 8 <= len(tree), 'Bad ADT node')
        n, children = struct.unpack_from('<II', tree, pos)
        pos += 8
        props, chosen = {}, []
        for _ in range(n):
            require(pos + 36 <= len(tree), 'Truncated ADT key')
            name, size = struct.unpack_from('<32sI', tree, pos)
            name, size = name.split(b'\0', 1)[0], size & 0x7fffffff
            pos += 36
            require(name and name not in props and pos + size <= len(tree), 'Invalid ADT property')
            props[name] = tree[pos:pos + size]
            pos += (size + 3) & ~3
        if depth == 0:
            require(props.get(b'name') == b'device-tree\0', 'Wrong ADT root')
        if depth == 1 and props.get(b'name') == b'chosen\0':
            chosen.append(props[clock.NAME.encode()])
        for _ in range(children):
            pos, more = node(pos, depth + 1)
            chosen.extend(more)
        return pos, chosen

    end, values = node(0, 0)
    require(end == len(tree) and len(values) == 1, 'Expected one ADT clock slot')
    return values[0]


def payload(image, manifest, kernel_sha):
    """Bind the reference to XNUP bytes in the installed vendor_boot_a readback."""
    vendor, inputs = manifest['vendor_boot_a'], manifest['inputs']
    magic, version, page = struct.unpack_from('<8sII', image)
    require((magic, version, page) == (b'VNDRBOOT', 4, 4096) and
            manifest['carrier'] == vendor['carrier'] == 'vendor_boot_a', 'Wrong carrier')
    magic, length = struct.unpack_from('<4sI', image, page)
    blob = memoryview(image)[page:page + 8 + length]
    require(magic == b'XNUP' and len(blob) == length + 8 == vendor['xnup_bytes'] and
            digest(blob) == vendor['xnup_sha256'] == manifest['xnup_sha256'], 'Wrong XNUP readback')
    pos, fields = 8, {}
    while pos < len(blob):
        require(pos + 24 <= len(blob) and len(fields) < 32, 'Malformed XNUP directory')
        name, size = struct.unpack_from('<16sQ', blob, pos)
        name = name.split(b'\0', 1)[0].decode('ascii')
        pos += 24
        require(name and name not in fields and 0 < size <= len(blob) - pos, 'Invalid XNUP entry')
        fields[name] = blob[pos:pos + size]
        pos += (size + 15) & ~15
    require(pos == len(blob) and digest(fields['kernel']) == kernel_sha == inputs['kernel']['sha256'],
            'Wrong installed kernel')
    command = inputs['command']
    require(fields['cmdline'] == command.encode() + b'\0' and
            [x for x in command.split() if x.startswith('nx769j-pmic-ro=')] == ['nx769j-pmic-ro=1']
            and 'nx-hfs-16=1' in command.split(), 'Wrong clock or storage command')
    props = {clock.NAME: clock_slot(bytes(fields['devicetree']))}
    clock.check(bytes(fields['kernel']), props, inputs, manifest['loader'])


def installation(run, raw):
    folder, capture = run / 'handset', run / 'handset-cdc'
    manifest = hfs.document(run / 'candidate/manifest.json')
    bound_raw = hfs.read(folder / 'bound.json', 1 << 20)
    bound = json.loads(bound_raw)
    record_bytes = hfs.read(capture / 'record.json', 1 << 20)
    record = json.loads(record_bytes)
    require(record['reason'] == 'complete' and record.get('restart', False) is False and
            record['continuous'] is True and record['orderly_receipt'] is True,
            'Expected an uninterrupted first physical boot and orderly receipt')
    first = hfs.document(capture / 'first-normal.json')
    seals = hfs.read(run / 'logs/closed.sha', 1 << 20).decode().splitlines()

    def sealed(relative, data):
        # Do not follow any absolute paths from the host receipt.
        matches = [s[:64] for s in seals if s.replace('\\', '/').endswith('/' + relative)]
        require(matches == [digest(data)], 'Missing or conflicting seal for ' + relative)
        return data

    sealed('handset-cdc/cdc.raw', raw)
    sealed('handset-cdc/record.json', record_bytes)
    install = json.loads(sealed('handset/install-record.json', hfs.read(folder / 'install-record.json', 1 << 20)))
    anchor = battery.binding(manifest, record, install, len(raw))
    require(record['rx']['bytes_read'] == len(raw)
            and all(record[k] is True for k in ('physical16', 'normal_physical', 'data_mounted'))
            and first['physical16'] is True and digest(bound_raw) == first['binding'] == install['binding']
            and first['volume'] == install['checkpoint'] and install['storage_writes'] == []
            and install['reset'] is False, 'Expected a closed first physical boot')
    require(bound['profile'] == manifest['inputs']['target'] == manifest['loader']['target']
            and manifest['loader']['device'] == 'NX769J'
            and install['partition_write'] == ['vendor_boot_a', 'boot_a']
            and digest(hfs.read(run / 'logs/source.sha', 1 << 20)) == bound['source_list'] and
            bound['storage'] == manifest['inputs']['hfs_mode'] == 'persistent-16g' and
            bound['target'] == install['candidate'] and install['readback'] == dict(bound['target'], recovery_a=bound['recovery'])
            and bound['recovery'] == install['backup']['recovery_a']
            and bound['gpt'] == install['gpt-before'] == install['gpt-after'], 'Installation mismatch')
    for key, name in (('boot_a', 'boot.img'), ('vendor_boot_a', 'vendor_boot.img')):
        image = hfs.read(folder / 'readback' / name, IMAGE)
        require(len(image) == IMAGE and digest(image) == bound['target'][key], 'Wrong readback for ' + key)
        if key == 'vendor_boot_a':
            payload(image, manifest, bound['kernel'])
        del image
    return anchor, first, bound['kernel']


def compare(raw, rows, anchor, first_ns, header):
    continuity = clock.continuity(rows, anchor)
    require(type(first_ns) is int and clock.START * NS <= first_ns <= rows[0]['utc_ns'],
            'Invalid host start time')
    marks, events = {}, []
    for match in STAMP.finditer(raw):
        seconds, fraction, body = match.groups()
        when = int(seconds) * 10**6 + int(fraction)
        body = body.rstrip(b'\r')
        require(not body.startswith(b'CLOCK uncalibrated='), 'Uncalibrated clock')
        if body.startswith((b'RTC ', b'WALL ')):
            events.append((when, match[0], body))
            continue
        for label in (b'CLOCK apid=', b'HFSX JIB=', b'HFSX 16GiB admitted ', b'HFSX mounted ',
                      b'HFSX statfs ', b'HFSX Data path='):
            if body.startswith(label):
                require(label not in marks, 'Duplicate boot or mount')
                marks[label] = (when, body)
    require(len(marks) == 6, 'Incomplete boot or mount sequence')
    start, event = marks[b'CLOCK apid=']
    boot = BOOT.fullmatch(event)
    require(boot is not None, 'Missing calibrated PMK8550 clock')
    counter, utc = map(int, boot.groups())
    require(anchor['raw'] <= counter <= rows[0]['raw'] and
            utc == anchor['utc'] + counter - anchor['raw'] and
            clock.START <= utc < clock.END, 'Boot time disagrees with the installed reference')
    require(header['previous_modify_utc'] <= utc, 'Boot time predates the previous clean HFSX modification')
    require((header['previous_modify_utc'] - 2) * NS <= first_ns <= (utc + 2) * NS,
            'Host start conflicts with the previous modification or boot')
    jib, journal = marks[b'HFSX JIB=']
    admitted, geometry = marks[b'HFSX 16GiB admitted ']
    mounted, mount = marks[b'HFSX mounted ']
    stat, statfs = marks[b'HFSX statfs ']
    stage, result = marks[b'HFSX Data path=']
    free = header['free']
    require(journal == b'HFSX JIB=25 journal=26 blocks=2048 sector=4096 dirty=0' and
            re.fullmatch(rb'HFSX 16GiB admitted first=119807744 end=124002048(?: aligned=1)?', geometry)
            and re.fullmatch(rb'HFSX mounted dev=\d+ flags=0x[0-9a-f]+ journal=1', mount)
            and statfs == f'HFSX statfs bsize=4096 blocks=4194304 free={free} avail={free}'.encode()
            and result == b'HFSX Data path=/private/var stage=4 status=0', 'Wrong HFSX mount')
    require(len(events) == 2 * len(rows) and [r['index'] for r in rows[:2]] == [1, 2],
            'Incomplete device clock samples')
    horizon, walls, offsets = start, [], []
    for i, row in enumerate(rows):
        stamp, line, _ = events[2*i]
        stamp_wall, _, body = events[2*i+1]
        wall = WALL.fullmatch(body)
        require(clock.sample(line, row['utc_ns'], row['monotonic_ns']) == row and row['apid'] == 51 and
                wall and int(wall[1]) == row['index'] and int(wall[3]) < 10**6, 'RTC or WALL sample mismatch')
        require(horizon < stamp <= stamp_wall < stamp + 10000 and
                abs(stamp * row['hz'] - row['ticks'] * 10**6) < 10000 * row['hz'] and
                abs((row['raw'] - counter) * 10**6 - (stamp - start)) <= 1050000,
                'Counter timing mismatch')
        calendar_us = int(wall[2]) * 10**6 + int(wall[3])
        offset = row['utc_ns'] - calendar_us * 1000
        require(abs(offset) < 2 * NS and abs(calendar_us - utc * 10**6 - (stamp_wall - start)) < 10000,
                'XNU wall time differs from host or boot')
        offsets.append(offset)
        walls.append((stamp_wall, calendar_us))
        horizon = stamp_wall
    require(walls[0][0] < jib <= admitted < mounted <= stat <= stage < walls[1][0],
            'Expected the first two WALL samples to bracket the physical mount')
    return dict(status='consistent', checkpoint=header, source='pmic-offset', boot_raw=counter,
                boot_utc=utc, boot_minus_previous_modify_s=utc - header['previous_modify_utc'],
                mount_trace_us=mounted, mount_wall_bracket_us=[walls[0][1], walls[1][1]],
                host_minus_xnu_max_abs_ms=round(max(map(abs, offsets))/10**6, 3), continuity=continuity,
                coverage='Previous clean modification only. No time setting or proof of retention across power loss.')


def analyze(run):
    raw = hfs.read(run / 'handset-cdc/cdc.raw', 256 << 20)
    anchor, first, kernel = installation(run, raw)
    header = checkpoint(run, first['volume'])
    timings = hfs.read(run / 'handset-cdc/rtc.jsonl', 1 << 20)
    rows = [json.loads(line) for line in timings.splitlines()]
    report = compare(raw, rows, anchor, first['time_ns'], header)
    return dict(report, run=run.name, binding=first['binding'], kernel_sha256=kernel,
                cdc_sha256=digest(raw), observations_sha256=digest(timings))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path, help='Closed first-boot directory with installed image readbacks')
    try:
        print(json.dumps(analyze(parser.parse_args().run), indent=2))
    except (KeyError, ValueError, TypeError, IndexError, OSError, struct.error) as error:
        parser.exit(1, f'RTC checkpoint rejected ({error})\n')
