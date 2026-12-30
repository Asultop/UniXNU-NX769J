"""Read-only Calendar timeline and single-boot evidence checks."""
from datetime import datetime
from pathlib import Path
import plistlib
import runpy
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
module = runpy.run_path(str(Path(__file__).with_name('nx769j_display_calendar.py')))
abi = runpy.run_path(str(Path(__file__).with_name('nx769j_display_clock_abi.py')))
parent = runpy.run_path(str(Path(__file__).with_name('nx769j_display_calendar_parent.py')))
compare = module['compare']
CLOCK = b'[  36.1]: NX769J CLOCK apid=51 status=0 raw=123 efi=4 zone=0 source=pmic-offset utc=1735689600'
ONE = b'[  36.2]: NX769J WALL n=1 seconds=1735689600 usec=100'
TWO = b'[  41.2]: NX769J WALL n=2 seconds=1735689605 usec=200'
PLAIN = b'[  90.4]: NX769J CLOCK SpringBoard plain=1 argc=3'


def archive(kind=None, bundle=None, dates=None):
    def plist(value):
        return plistlib.dumps(value, fmt=plistlib.FMT_BINARY)
    created = datetime(2024, 12, 31, 23)
    extension = dict(extensionBundleIdentifier=bundle or module['BUNDLE'],
                     containerBundleIdentifier='com.apple.mobilecal')
    widget = {'$top': {'root': plistlib.UID(1)},
              '$objects': ['$null', {'kind': plistlib.UID(2)}, kind or module['KIND']]}
    metadata = plist(dict(archiveVersion=1, creationDate=created, widget=plist(widget),
                          extensionBundle=dict(identifier=extension),
                          entryMetadata=[dict(date=d) for d in dates or [created]]))
    body, table = bytearray(16), bytearray()
    for data in [b'unknown', metadata, b'other']:
        table.extend(struct.pack('<QQ', len(body), len(data)))
        body.extend(data)
        body.extend(bytes(-len(body) % 8))
    return bytes(body + table + struct.pack('<II', 3, 0xd1561a71))


class CalendarEvidence(unittest.TestCase):
    def test_only_the_expected_launchd_difference_is_accepted(self):
        path = '/System/Library/LaunchDaemons/com.apple.spaceattributiond.plist'
        saved = {key: {'Label': key} for key in parent['JOBS']}
        saved[path] = {'Label': 'com.apple.spaceattributiond'}
        stock = {**saved, path: {**saved[path], '_LimitLoadToDeviceTree': ['filesystems:e-apfs']}}
        check = parent['verify_jobs']
        launch = dict(LaunchDaemons=stock)
        self.assertEqual(check(launch, dict(LaunchDaemons=saved), {})['job_count'], 5)
        with self.assertRaises(ValueError):
            check(launch, dict(LaunchDaemons=saved), {'com.apple.lsd': True})
        with self.assertRaises(ValueError):
            check(launch, dict(LaunchDaemons=saved, other=True), {})
        with self.assertRaises(ValueError):
            check(launch, dict(LaunchDaemons={**saved, 'com.apple.chronod': {}}), {})

    def test_widget_registration_rejects_wrong_record_count(self):
        cache = object.__new__(abi['Cache'])
        cache.read = lambda addr, size: struct.pack('<I', 0x52800043)  # mov w3, #2
        with self.assertRaisesRegex(ValueError, '0x186f86184'):
            cache.widget_registration()

    def test_store_unit_boundaries_and_tombstones(self):
        blob = bytearray(2048)
        blob[:4] = b'bdsl'
        struct.pack_into('<I', blob, 12, 1024)  # padding is outside the used region
        struct.pack_into('<I', blob, 0x14 + 0x4c, 128)
        struct.pack_into('<III', blob, 128, 1, 2, 160)
        struct.pack_into('<IIII', blob, 160, 4, 256, 8, 0xffffffff)  # deleted nonzero ID
        struct.pack_into('<II', blob, 256, 0xc0000001, 0xec)

        def units(data):
            return parent['Store'](data).units(0x14, 0xec)

        self.assertEqual(units(blob), {4: 264})
        for offset, value in ((0, 0), (12, 2049), (128, 0), (128, 1000), (132, 0),
                              (136, 1016), (160, 12), (164, 257), (164, 1024),
                              (260, 0xed), (260, 0x10000)):
            bad = blob[:]
            struct.pack_into('<I', bad, offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                units(bad)
        struct.pack_into('<II', blob, 168, 4, 256)
        with self.assertRaisesRegex(ValueError, 'unit ID'):
            units(blob)

    def test_count_app_extensions_without_requiring_framework_parents(self):
        blob = bytearray(2048)
        blob[:4] = b'bdsl'
        struct.pack_into('<I', blob, 12, len(blob))
        store = parent['Store'](blob)
        aliases = {}
        rows = {4: b'/A.app/', 8: b'/A.app/PlugIns/W.appex/', 12: b'/F.framework/PlugIns/F.appex/',
                16: b'/B.app/', 20: b'/B.app/PlugIns/W.appex/'}
        for unit, name in rows.items():
            pos = aliases[unit] = 40 + unit * 12
            struct.pack_into('<I', blob, pos - 4, len(name))
            blob[pos:pos + len(name)] = name
        bundles = {40: 320, 44: 520}
        plugins = {80: 720, 84: 960, 88: 1200, 92: 1440}
        for offset, alias in zip([*bundles.values(), *plugins.values()], [4, 16, 8, 8, 12, 20]):
            struct.pack_into('<I', blob, offset, alias)
        struct.pack_into('<I', blob, 320 + 0xa8, 2)
        struct.pack_into('<I', blob, 520 + 0xa8, 14)
        struct.pack_into('<I', blob, 720 + 0xe0, 40)
        self.assertEqual(store.app_matches(aliases, bundles, plugins),
                         dict(app_paths=3, type2_matches=2, distinct_hosts=1, zero_parent=1))

    def test_store_extents_trim_and_verify(self):
        func = parent['pinned']
        value = b'a' * 4096 + b'b'
        spec = (7, len(value), ((1, 1), (3, 1)), module['sha256'](value).hexdigest())
        parts = {(4096, 4096): value[:-1], (12288, 1): b'b'}
        with patch.dict(func.__globals__, read_slice=lambda _, pos, size: parts[pos, size]):
            self.assertEqual(func(None, spec), value)
            parts[12288, 1] = b'c'
            with self.assertRaisesRegex(ValueError, 'Different R291b file 7'):
                func(None, spec)

    def test_refresh_flags_are_specific_to_up_next(self):
        ref = plistlib.UID
        objects = [
            '$null', {'$classname': 'CHSMutableConfiguredWidgetDescriptor'},
            {'$classname': 'CHSWidget'}, {'$classname': 'CHSExtensionIdentity'},
            {'$classname': '_CHSSimpleWidgetRefreshStrategy'},
            module['KIND'], module['BUNDLE'], 'com.apple.mobilecal',
            {'$class': ref(3), 'extensionBundleIdentifier': ref(6), 'containerBundleIdentifier': ref(7)},
            {'$class': ref(2), 'kind': ref(5), 'extensionIdentity': ref(8)},
            {'$class': ref(4), 'isDefaultStrategy': True, 'isDisabledStrategy': False,
             'isOnceStrategy': False, 'extra': 'unrelated'},
            {'$class': ref(1), 'widget': ref(9), 'refreshStrategy': ref(10)},
            'other', {'$class': ref(2), 'kind': ref(12)},
            {'$class': ref(1), 'widget': ref(13)},
        ]

        def flags():
            blob = plistlib.dumps({'$objects': objects}, fmt=plistlib.FMT_BINARY)
            return module['refresh_flags'](blob)

        expected = dict(isDefaultStrategy=True, isDisabledStrategy=False, isOnceStrategy=False)
        self.assertEqual(flags(), [expected])
        objects.append(objects[11])
        self.assertEqual(flags(), [expected, expected])
        for index, replacement in ((5, 'wrong kind'), (6, 'other bundle'), (7, 'other container'),
                                   (4, {'$classname': 'other'}), (9, {'$class': ref(1000)}),
                                   (10, {**objects[10], 'isDisabledStrategy': 0})):
            old, objects[index] = objects[index], replacement
            with self.subTest(index=index), self.assertRaises(ValueError):
                flags()
            objects[index] = old

    def test_pinned_host_record_is_optional_and_verified_before_parsing(self):
        self.assertEqual(sum(size for _, size in module['HOST_SEGMENTS']), 31089)
        func = module['saved_metadata']
        clock = plistlib.dumps(dict(lastKnownTimes=dict(world=123, timeZoneSecondsFromGMT=0)))
        slices = {'chronod': (10, len(clock), module['sha256'](clock).hexdigest()),
                  'timeline': (20, 1, module['sha256'](b'T').hexdigest())}
        with patch.dict(func.__globals__, SLICES=slices, HOST_SEGMENTS=((30, 1),),
                        read_slice=lambda _, offset, size: {10: clock, 20: b'T', 30: b'?'}[offset]):
            self.assertNotIn('up_next_refresh_flags', func(None)[1])
            with self.assertRaisesRegex(ValueError, 'Different R291b HostConfigs record'):
                func(None, True)

    def test_clock_versus_entry(self):
        evidence = compare(archive(), [CLOCK, ONE, ONE.split(b': ', 1)[1], PLAIN, TWO])
        self.assertTrue(evidence['newer_than_all_saved_entries'])
        self.assertAlmostEqual(evidence['seconds_after_last_entry'], 3600.0001)
        self.assertEqual(evidence['clock']['plain_clock_argv_counts'], [3])
        self.assertEqual(evidence['clock']['samples'], 2)
        current = compare(archive(dates=[datetime(2025, 1, 2)]), [CLOCK, ONE, TWO])
        self.assertFalse(current['newer_than_all_saved_entries'])

    def test_reject_other_widget_and_bad_segment_table(self):
        good = archive()
        for raw in (archive(kind='com.apple.CalendarWidget.CalendarDateWidget'),
                    archive(bundle='other'), good[:-1], b'x' * 24,
                    archive(dates=[datetime(2025, 1, 2), datetime(2025, 1, 1)]),
                    good[:-40] + struct.pack('<Q', 16) + good[-32:],
                    good[:-40] + struct.pack('<Q', len(good)) + good[-32:]):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                compare(raw, [CLOCK, ONE, TWO])

    def test_reject_mixed_and_uncalibrated_capture(self):
        for rows in ([CLOCK, ONE, TWO, CLOCK], [ONE, TWO], [CLOCK, ONE],
                     [CLOCK, TWO, ONE], [CLOCK, ONE, ONE], [CLOCK, ONE, TWO, ONE],
                     [CLOCK, ONE, TWO.replace(b'usec=200', b'usec=1000000')],
                     [CLOCK.replace(b'pmic-offset', b'uncalibrated'), ONE, TWO]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                compare(archive(), rows)

    def test_unprefixed_argument_echo_after_launchd(self):
        marker = PLAIN.split(b': ', 1)[1]
        for prefix in (b'launchd:1 so_qlimit: 0', b''):
            report = compare(archive(), [CLOCK, ONE, prefix + marker, marker, TWO])
            self.assertEqual(report['clock']['plain_clock_argv_counts'], [3])

    def test_wrong_rollback_is_never_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'backup-00'
            directory.mkdir()
            bad = directory / 'data.bin'
            bad.write_bytes(b'unrelated')
            with self.assertRaises(ValueError):
                module['saved_metadata'](Path(tmp))
            self.assertEqual(bad.read_bytes(), b'unrelated')

    def test_wrong_abi_inputs_are_rejected(self):
        with self.assertRaises(ValueError):
            abi['calendar_launch'](b'wrong image')
        with tempfile.TemporaryDirectory() as path:
            (Path(path) / 'dyld_shared_cache_arm64e.13').write_bytes(bytes(64))
            with self.assertRaises(ValueError):
                abi['Cache'](Path(path))

    def test_abi_references(self):
        # Synthetic forward and backward references, with a wrong-register
        # pair and a branch of the wrong kind to exercise fail-closed checks.
        def read(offset, length):
            self.assertEqual(length, 8)
            return struct.pack('<II', 0x90000001, 0x91000021 | 12 << 10)
        self.assertEqual(abi['ref'](read, 0x2ffc, 1), 0x200c)
        with self.assertRaises(ValueError):
            abi['ref'](read, 0x2ffc, 2)
        def backward(offset, length):
            self.assertEqual(length, 4)
            return struct.pack('<I', 0x97ffffff)
        self.assertEqual(abi['branch'](backward, 0x2010), 0x200c)
        with self.assertRaises(ValueError):
            abi['branch'](backward, 0x2010, tail=True)


if __name__ == '__main__':
    unittest.main()
