#!/usr/bin/env python3
"""Compare a saved Calendar Up Next timeline with one 24A446 Resident boot.

No mount, replay, preference update or cache invalidation. The original R291b
metadata has a pending HFSX journal. A saved timeline predates the shadow
session. Its age cannot establish which image SpringBoard displayed.
"""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import plistlib
import re
import struct

KIND = 'com.apple.CalendarWidget.CalendarUpNextWidget'
BUNDLE = 'com.apple.mobilecal.CalendarWidgetExtension'
CHUNK = 512 << 20
MAX_BYTES = 16 << 20
# R295 rollback of R291b. The default reads the pinned HFSX header and the
# single-extent calendar timeline and clock metadata.
SLICES = {
    'header': (1024, 512, 'd21676caf0866b5dc2705928ab8f930614be66855151cd7d53e5634e9de3b64c'),
    'timeline': (170263 * 4096, 18744, '2809bb58c4c0d028c1ef0bb96dfcf3176ad4352d351507c0bbfc04e3011080a2'),
    'chronod': (448933 * 4096, 276, 'f83482f5fd741bb7e40519ca35e9e79c60cf911e49ce6e8fa9085976a2d67e3f'),
}
# Optional HostConfigs record in the same snapshot's chrono.sql. Page 73
# ends in a four-byte overflow pointer. Pages 118 down to 112 each start
# with the next pointer. Verify the entire record before parsing any UID.
HOST_SEGMENTS = ((300241 * 4096 + 1647, 2445),) + tuple(
    (block * 4096 + 4, 4092) for block in (327437, 327436, 327435, 327434, 327431, 327430, 327429)
)
HOST_DIGEST = '1489479e17e0408a7aabd76d04c0de32f8f00eab931747446c029c6caa344ca1'
CLOCK = re.compile(rb'^\[\s*\d+\.\d+\]: NX769J CLOCK apid=\d+ status=0 raw=\d+ efi=\d+ '
                   rb'zone=-?\d+ source=pmic-offset utc=(\d+)$')
WALL = re.compile(rb'^\[\s*\d+\.\d+\]: NX769J WALL n=(\d+) seconds=(\d+) usec=(\d+)$')
PLAIN = re.compile(rb'NX769J CLOCK SpringBoard plain=1 argc=(\d{1,6})$')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read_slice(folder, offset, size):
    index, position = divmod(offset, CHUNK)
    path = folder / f'backup-{index:02d}' / 'data.bin'
    require(0 <= index < 6 and 0 < size <= CHUNK - position and path.is_file() and
            not path.is_symlink() and path.stat().st_size == CHUNK, 'Expected the R295 rollback layout')
    with path.open('rb') as source:
        source.seek(position)
        data = source.read(size)
    require(len(data) == size, 'Short rollback read')
    return data


def refresh_flags(blob):
    """Inspect only Up Next's archived strategy. Never instantiate Cocoa objects."""
    objects = plistlib.loads(blob)['$objects']

    def resolve(ref):
        require(isinstance(ref, plistlib.UID) and ref.data < len(objects), 'Bad host reference')
        return objects[ref.data]

    def is_class(obj, name):
        return isinstance(obj, dict) and '$class' in obj and resolve(obj['$class'])['$classname'] == name

    matches = []
    for obj in objects:
        if not is_class(obj, 'CHSMutableConfiguredWidgetDescriptor'):
            continue
        widget = resolve(obj['widget'])
        if not is_class(widget, 'CHSWidget') or resolve(widget['kind']) != KIND:
            continue
        identity = resolve(widget['extensionIdentity'])
        require(is_class(identity, 'CHSExtensionIdentity') and
                resolve(identity['extensionBundleIdentifier']) == BUNDLE and
                resolve(identity['containerBundleIdentifier']) == 'com.apple.mobilecal',
                'Unexpected widget extension')
        strategy = resolve(obj['refreshStrategy'])
        require(is_class(strategy, '_CHSSimpleWidgetRefreshStrategy'), 'Unknown refresh strategy')
        flags = {key: strategy[key] for key in ('isDefaultStrategy', 'isDisabledStrategy', 'isOnceStrategy')}
        require(all(type(v) is bool for v in flags.values()), 'Invalid refresh flags')
        matches.append(flags)
    require(matches, 'No saved Up Next descriptor')
    return matches


def saved_metadata(folder, host_flags=False):
    chunks = {}
    for name, (offset, size, expected) in SLICES.items():
        chunks[name] = read_slice(folder, offset, size)
        require(sha256(chunks[name]).hexdigest() == expected, 'Different R291b slice ' + name)
    times = plistlib.loads(chunks['chronod'])['lastKnownTimes']
    saved = dict(last_known_utc=utc(times['world']), saved_zone_offset=times['timeZoneSecondsFromGMT'],
                 journal_replayed=False)
    if host_flags:
        host = b''.join(read_slice(folder, offset, size) for offset, size in HOST_SEGMENTS)
        require(sha256(host).hexdigest() == HOST_DIGEST, 'Different R291b HostConfigs record')
        saved['up_next_refresh_flags'] = refresh_flags(host)
    return chunks['timeline'], saved


def utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def metadata(blob):
    require(24 <= len(blob) <= MAX_BYTES, 'Invalid timeline length')
    count, marker = struct.unpack_from('<II', blob, len(blob) - 8)
    table = len(blob) - 8 - 16 * count
    require(marker == 0xd1561a71 and 0 < count <= 4096 and table >= 16, 'Invalid timeline trailer')
    previous = 16
    found = None
    for index in range(count):
        start, size = struct.unpack_from('<QQ', blob, table + 16 * index)
        require(start >= previous and start % 8 == 0 and 0 < size <= table - start,
                'Bad or overlapping timeline segment')
        previous = start + size
        if not blob.startswith(b'bplist00', start):
            continue
        value = plistlib.loads(blob[start:previous])
        if not isinstance(value, dict) or 'entryMetadata' not in value:
            continue
        require(found is None, 'Ambiguous timeline metadata')
        found = value
    require(found is not None and found.get('archiveVersion') == 1, 'Expected a version 1 timeline')
    identity = found['extensionBundle']['identifier']
    require(identity['extensionBundleIdentifier'] == BUNDLE and
            identity['containerBundleIdentifier'] == 'com.apple.mobilecal', 'Unexpected extension')
    # Read the kind string only. No NSKeyedUnarchiver or application objects.
    widget = plistlib.loads(found['widget'])
    objects = widget['$objects']
    root = objects[widget['$top']['root'].data]
    require(objects[root['kind'].data] == KIND, 'Unexpected widget kind')
    dates = [v['date'] for v in found['entryMetadata']]
    require(dates and all(type(d) is datetime for d in dates) and dates == sorted(dates)
            and type(found['creationDate']) is datetime, 'Invalid timeline dates')
    return dict(kind=KIND, bundle=BUNDLE, sha256=sha256(blob).hexdigest(),
                created_utc=found['creationDate'].replace(tzinfo=timezone.utc).isoformat(),
                entries_utc=[v.replace(tzinfo=timezone.utc).isoformat() for v in dates])


def wall_clock(lines):
    """Use timestamped wall records. An argument marker may share a launchd line."""
    clock, samples, arguments = None, [], set()
    for line in lines:
        row = line.rstrip(b'\r\n')
        if (match := CLOCK.fullmatch(row)):
            require(clock is None and not samples, 'More than one clock initialization')
            clock = int(match[1])
        elif (match := WALL.fullmatch(row)):
            index, sec, usec = map(int, match.groups())
            require(clock is not None and usec < 1000000 and index > 0, 'Invalid wall sample')
            require((not samples and index == 1 and 0 <= sec - clock <= 1) or
                    (samples and index > samples[-1][0] and (sec, usec) > samples[-1][1:]),
                    'Inconsistent wall samples')
            samples.append((index, sec, usec))
        elif (match := PLAIN.search(row)) and 3 <= int(match[1]) <= 32768:
            arguments.add(int(match[1]))
    require(len(samples) >= 2, 'Need at least two PMIC-backed wall samples')
    return dict(first_utc=utc(samples[0][1] + samples[0][2] / 1e6),
                last_utc=utc(samples[-1][1] + samples[-1][2] / 1e6),
                samples=len(samples), plain_clock_argv_counts=sorted(arguments))


def compare(blob, lines):
    timeline = metadata(blob)
    clock = wall_clock(lines)
    first = datetime.fromisoformat(clock['first_utc'])
    last = datetime.fromisoformat(timeline['entries_utc'][-1])
    return dict(timeline=timeline, clock=clock, seconds_after_last_entry=(first - last).total_seconds(),
                newer_than_all_saved_entries=first > last)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    inputs = cli.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--rollback', type=Path, help='R295 rollback directory')
    inputs.add_argument('--timeline', type=Path, help='An extracted Calendar Up Next .chrono-timeline')
    cli.add_argument('--host-flags', action='store_true', help='Read pinned Up Next refresh flags from --rollback')
    cli.add_argument('--capture', type=Path, required=True, help='One original handset-cdc/cdc.raw')
    args = cli.parse_args()
    try:
        require(not args.host_flags or args.rollback, '--host-flags requires --rollback')
        if args.rollback:
            raw, saved = saved_metadata(args.rollback, args.host_flags)
        else:
            require(args.timeline.is_file() and args.timeline.stat().st_size <= MAX_BYTES, 'Invalid timeline')
            raw, saved = args.timeline.read_bytes(), {}
        require(args.capture.is_file(), 'Expected a capture')
        with args.capture.open('rb') as capture:
            print(json.dumps(dict(saved=saved, **compare(raw, capture)), indent=2))
    except (ValueError, OSError, KeyError, TypeError, IndexError, AttributeError,
            OverflowError, plistlib.InvalidFileException) as error:
        cli.error(str(error))
