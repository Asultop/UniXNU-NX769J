#!/usr/bin/env python3
"""Audit saved widget parents in the R295 rollback of R291b, iOS 24A446.

Reads only pinned ranges. Does not mount, replay the journal, query a live
device or register anything. Output is limited to aggregate counts and
known system bundles. A later volatile session can have different records.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import plistlib
import struct
import sys

from nx769j_display_calendar import BUNDLE, SLICES, read_slice, require


# HFSX file ID, logical size, ordered extents in 4096-byte blocks, SHA256.
STORES = (
    (53739, 11726848, ((367733, 2863),), 'cde1bde478f1fa4445d12f96e4e4952911654cc3215f25115da9be708011c5fc'),
    (43754, 11152876, ((682626, 1537), (684925, 1186)),
     '2243912e92a7c08bb08bd49bc7cb13470b0cabab1ddd4c7e348125c2e663ddec'),
    (30721, 10080256, ((426310, 2461),), 'a52c3ec0807b324dbeedab9c7e3ee984bbc187f83014cc3c985ec293ae63042e'),
    (39172, 10080256, ((591977, 2461),), '8b2cb00187fd25a3b65222f8da242d218ba8bdbab8684bb020759e246457e08d'),
)
MCM = (9309, 772, ((271352, 1),), 'aa2ff07583065983a8d3cf37194eebe4ec9012d476f40da3707897fa6220a9e6')
LAUNCHD = (546, 1359985, ((47134, 333),), 'ace2f9da4e309126d7c9ad31e4d55df97bb17c7f6d89ce63527994bf3f4dc1b0')
DISABLED = (559, 1390, ((263319, 1),), '90de790eebc23f9e92330cd7223c97da1c592b607b2317d4e06b70d5de873a88')
STOCK_SHA = '81561bec7c7caa78c9bb1764085786e298dd49d549ec465a3af39ec97f24880b'
JOBS = ('com.apple.lsd', 'com.apple.chronod', 'com.apple.containermanagerd', 'com.apple.mobile.installd')
APPS = {b'com.apple.mobilecal': 'MobileCal', b'com.apple.weather': 'Weather'}
PLUGINS = {
    BUNDLE.encode(): 'MobileCal.app/PlugIns/CalendarWidgetExtension.appex/',
    b'com.apple.mobilecal.FacetimeExtension': 'MobileCal.app/PlugIns/FacetimeExtension.appex/',
    b'com.apple.mobilecal.CalendarIntentsExtension': 'MobileCal.app/Extensions/CalendarIntentsExtension.appex/',
    b'com.apple.weather.widget': 'Weather.app/PlugIns/WeatherWidget.appex/',
}


def pinned(folder, spec):
    file_id, size, extents, expected = spec
    parts = []
    left = size
    for block, count in extents:
        take = min(left, count * 4096)
        parts.append(read_slice(folder, block * 4096, take))
        left -= take
    blob = b''.join(parts)
    require(len(blob) == size and sha256(blob).hexdigest() == expected,
            f'Different R291b file {file_id}')
    return blob


class Store:
    """Read the mapped units of the saved 24A446 CSStore format only."""
    def __init__(self, data):
        require(len(data) >= 0x64 and data[:4] == b'bdsl', 'Bad CSStore header')
        used, = struct.unpack_from('<I', data, 12)
        require(0x64 <= used <= len(data), 'Bad CSStore length')
        self.data = memoryview(data)[:used]

    def word(self, pos):
        require(0 <= pos <= len(self.data) - 4 and pos % 4 == 0, 'Invalid CSStore offset')
        return struct.unpack_from('<I', self.data, pos)[0]

    def units(self, table, size=None):
        """Return payload offsets, omitting all deleted map entries."""
        base = self.word(table + 0x4c)
        buckets = self.word(base)
        require(0 < buckets <= min(200000, (len(self.data) - base - 4) // 8), 'Invalid map size')
        units = {}
        for i in range(buckets):
            count, start = struct.unpack_from('<II', self.data, base + 4 + i * 8)
            if count == 0:
                continue
            require(start % 4 == 0 and count <= min(1000, (len(self.data) - start) // 8),
                    'Invalid map bucket')
            for j in range(count):
                unit, pos = struct.unpack_from('<II', self.data, start + j * 8)
                if pos == 0xffffffff:
                    continue
                require(unit and unit not in units and (self.word(pos) << 2) & 0xffffffff == unit,
                        'Invalid CSStore unit ID')
                length = self.word(pos + 4)
                require(0 < length <= len(self.data) - pos - 8 and (size is None or length == size),
                        'Invalid CSStore unit length')
                units[unit] = pos + 8
        require(units, 'Empty CSStore map')
        return units

    def value(self, units, key):
        require(key in units, 'Missing CSStore value')
        pos = units[key]
        return bytes(self.data[pos:pos + self.word(pos - 4)]).rstrip(b'\0')

    def app_matches(self, aliases, bundles, plugins):
        """Count app-hosted paths separately. Frameworks can have no app."""
        apps = {}
        for unit, pos in bundles.items():
            if self.word(pos + 0xa8) == 2:
                path = self.value(aliases, self.word(pos))
                require(path not in apps, 'Duplicate application path')
                apps[path] = unit
        hosts = set()
        paths = matched = missing = 0
        for pos in plugins.values():
            prefix, suffix, _ = self.value(aliases, self.word(pos)).rpartition(b'.app/')
            if not suffix:
                continue
            paths += 1
            app = apps.get(prefix + suffix)
            if app:
                hosts.add(app)
                matched += 1
                missing += self.word(pos + 0xe0) == 0
        return dict(app_paths=paths, type2_matches=matched, distinct_hosts=len(hosts), zero_parent=missing)

    def inspect(self):
        tables = {}
        for pos in self.units(0x14).values():
            require(self.word(pos - 4) >= 72, 'Truncated CSStore table')
            name = bytes(self.data[pos:pos + 64]).split(b'\0', 1)[0]
            require(name and name not in tables, 'Ambiguous CSStore table')
            tables[name] = pos - 8
        strings = self.units(tables[b'<string>'])
        aliases = self.units(tables[b'Alias'])
        plugins = self.units(tables[b'Plugin'], 0xec)
        bundles = self.units(tables[b'Bundle'], 0x250)
        containers = self.units(tables[b'Container'], 20)
        selected = []
        for records, names in ((bundles, APPS), (plugins, PLUGINS)):
            for unit, pos in sorted(records.items()):
                identifier = self.value(strings, self.word(pos + 12))
                if identifier not in names:
                    continue
                record = dict(unit=hex(unit), identifier=identifier.decode('ascii'))
                container = self.word(pos + 4)
                require(container in containers, 'Missing widget volume')
                volume = containers[container]
                record.update(container=hex(container), state=self.data[volume + 2],
                              device=hex(struct.unpack_from('<Q', self.data, volume + 4)[0]))
                if records is plugins:
                    path = '/Applications/' + names[identifier]
                    record['parent'] = hex(self.word(pos + 0xe0))
                else:
                    kind = self.word(pos + 0xa8)
                    directory = {2: '/Applications/', 14: '/System/Library/AppPlaceholders/'}[kind]
                    path = directory + names[identifier] + '.app/'
                    record.update(type=kind, plugin_list=hex(self.word(pos + 0x1f0)))
                require(self.value(aliases, self.word(pos)) == path.encode(), 'Unexpected widget path')
                selected.append(dict(path=path, **record))
        return dict(plugins=len(plugins), zero_parent=sum(self.word(p + 0xe0) == 0 for p in plugins.values()),
                    bundles=len(bundles), zero_list=sum(self.word(p + 0x1f0) == 0 for p in bundles.values()),
                    app_hosted=self.app_matches(aliases, bundles, plugins), records=selected)


def verify_jobs(original, saved, disabled):
    def excluding(items, key):
        return {k: v for k, v in items.items() if k != key}

    label = 'com.apple.spaceattributiond'
    exception = '/System/Library/LaunchDaemons/' + label + '.plist'
    gate = '_LimitLoadToDeviceTree'
    stock, current = original['LaunchDaemons'], saved['LaunchDaemons']
    require(excluding(original, 'LaunchDaemons') == excluding(saved, 'LaunchDaemons')
            and excluding(stock, exception) == excluding(current, exception)
            and stock[exception].get(gate) == ['filesystems:e-apfs']
            and excluding(stock[exception], gate) == current[exception], 'Unexpected launchd change')
    for name in JOBS:
        found = [job for job in current.values() if job.get('Label') == name]
        require(len(found) == 1 and gate not in found[0] and not found[0].get('Disabled')
                and not disabled.get(name), 'Missing or disabled job ' + name)
    return dict(job_count=len(current), only_changed_label=label, removed_key=gate,
                preserved_jobs=JOBS, disabled_override_count=len(disabled))


def audit(folder, stock=None):
    start, size, expected = SLICES['header']
    require(sha256(read_slice(folder, start, size)).hexdigest() == expected, 'Different R291b header')
    metadata = plistlib.loads(pinned(folder, MCM))
    parent = metadata['MCMMetadataInfo']['com.apple.MobileInstallation.ParentBundleID']
    require(metadata['MCMMetadataIdentifier'] == BUNDLE and metadata['MCMMetadataContentClass'] == 4
            and parent == 'com.apple.mobilecal', 'Different widget metadata')
    stores = [dict(file_id=spec[0], sha256=spec[3], **Store(pinned(folder, spec)).inspect()) for spec in STORES]
    result = dict(profile='ios-27.0.1-24A446', source='R295 rollback of R291b', journal_replayed=False,
                  widget_container=dict(file_id=MCM[0], extension=BUNDLE, parent=parent, content_class=4),
                  stores=stores)
    if stock is not None:
        require(sha256(stock).hexdigest() == STOCK_SHA, 'Expected the 24A446 stock launchd cache')
        result['launchd'] = verify_jobs(plistlib.loads(stock), plistlib.loads(pinned(folder, LAUNCHD)),
                                        plistlib.loads(pinned(folder, DISABLED)))
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--rollback', type=Path, default=Path('D:/Unixnu-build/out/r295-reader/rollback'))
    cli.add_argument('--stock-launchd', type=Path, help='Compare System/Library/xpc/launchd.plist, or - for stdin')
    args = cli.parse_args()
    try:
        stock = None
        if args.stock_launchd is not None:
            if str(args.stock_launchd) == '-':
                stock = sys.stdin.buffer.read(2480486)
            else:
                require(args.stock_launchd.is_file() and args.stock_launchd.stat().st_size == 2480485,
                        'Unexpected launchd cache size')
                stock = args.stock_launchd.read_bytes()
        print(json.dumps(audit(args.rollback, stock), indent=2))
    except (ValueError, OSError, KeyError, TypeError, struct.error, plistlib.InvalidFileException) as error:
        cli.error(str(error))
