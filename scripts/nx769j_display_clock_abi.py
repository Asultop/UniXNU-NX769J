#!/usr/bin/env python3
"""Read-only 24A446 check of the CoverSheet clock and MobileCal reload paths."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

from nx769j_display_calendar import BUNDLE, KIND, require

MOBILECAL = '2100cb734729e54918717d71f1e6a0e0b068a05e327e3e3990459e8b963fb944'


def ref(read, pc, reg, *, load=False):
    """Resolve a single known two-instruction reference at its unslid address."""
    first, second = struct.unpack('<II', read(pc, 8))
    require(first & 0x9f00001f == 0x90000000 | reg, 'Expected ADRP')
    delta = ((first >> 29) & 3) | (((first >> 5) & 0x7ffff) << 2)
    if delta & 0x100000:
        delta -= 0x200000
    opcode = 0xf9400000 if load else 0x91000000
    require(second & 0xffc003ff == opcode | reg << 5 | reg, 'Expected matching reference')
    return (pc & ~4095) + delta * 4096 + ((second >> 10) & 4095) * (8 if load else 1)


def branch(read, pc, *, tail=False):
    ins, = struct.unpack('<I', read(pc, 4))
    require(ins >> 26 == (5 if tail else 37), 'Wrong branch type')
    delta = ins & 0x03ffffff
    return pc + 4 * (delta - 0x04000000 if delta & 0x02000000 else delta)


def calendar_launch(image):
    require(hashlib.sha256(image).hexdigest() == MOBILECAL, 'Expected the 24A446 MobileCal executable')

    def read(off, size):
        require(0 <= off <= len(image) - size, 'MobileCal offset')
        return image[off:off + size]

    paths = {}
    for name, start in (('_extendedLaunchCompletedByView:', 0x1bc48),
                        ('_mobilecalDidBecomeActive', 0x135288)):
        selectors = []
        for index, expected in enumerate(('refreshEventWidgets', 'refreshDateWidgets')):
            stub = branch(read, start + 8 * index)
            offset, = struct.unpack('<I', read(ref(read, stub, 1, load=True), 4))
            require(read(offset, len(expected) + 1) == expected.encode() + b'\0', 'MobileCal selector')
            selectors.append(expected)
        paths[name] = selectors
    return paths


class Cache:
    """Use the same local 24A446 subcaches and .a2s index as the board ABI checks."""
    def __init__(self, directory, *, widget_parent=False):
        self.maps = []
        self.index = directory / 'dyld_shared_cache_arm64e.a2s'
        suffixes = ('13', '17', '25.dylddata', '26.dyldreadonly')
        if widget_parent:
            suffixes += ('01', '11', '38', '39')
        for suffix in suffixes:
            part = directory / ('dyld_shared_cache_arm64e.' + suffix)
            with part.open('rb') as f:
                require(f.read(16).rstrip(b'\0 ') == b'dyld_v1  arm64e', 'Wrong subcache')
                offset, count = struct.unpack('<II', f.read(8))
                require(0 < count <= 32, 'Unexpected mapping count')
                f.seek(offset)
                for _ in range(count):
                    address, size, pos, _, _ = struct.unpack('<QQQII', f.read(32))
                    self.maps.append((address, size, pos, part))

    def read(self, addr, length):
        require(0 < length <= 512, 'Invalid read length')
        for start, size, offset, part in self.maps:
            if start <= addr <= start + size - length:
                with part.open('rb') as f:
                    f.seek(offset + addr - start)
                    data = f.read(length)
                require(len(data) == length, 'Truncated shared cache')
                return data
        raise ValueError('Unmapped cache address')

    def method(self, index, addr, name):
        with self.index.open('rb') as f:
            require(f.read(4) == b'A2S\x02', 'Wrong symbol index')
            count, = struct.unpack('<I', f.read(4))
            require(index < count, 'Symbol index too small')
            f.seek(12 + index * 12)
            value, pos = struct.unpack('<QI', f.read(12))
            f.seek(12 + 12 * count + pos)
            require(value == addr and f.read(len(name) + 1) == name.encode() + b'\0', 'Symbol mismatch')
        return addr

    def pointer(self, addr):
        return 0x180000000 + struct.unpack('<I', self.read(addr, 4))[0]

    def string(self, addr):
        return self.read(addr, 112).split(b'\0', 1)[0].decode('ascii')

    def selector(self, pc, target, *, tail=False):
        stub = branch(self.read, pc, tail=tail)
        require(self.string(ref(self.read, stub, 1)) == target, 'Unexpected selector')

    def kinds(self, pc, count):
        array = ref(self.read, pc + 0x20, 10)
        require(struct.unpack('<Q', self.read(array + 8, 8))[0] == count, 'Unexpected kind count')
        entries = self.pointer(array + 16)
        return [self.string(self.pointer(self.pointer(entries + 8*i) + 16)) for i in range(count)]

    def widget_registration(self):
        """Check persisted unit offsets against both LS registration paths."""
        def words(pc, *expected):
            require(self.read(pc, 4 * len(expected)) == struct.pack(f'<{len(expected)}I', *expected),
                    f'Unexpected LS instruction at {pc:#x}')

        def call(pc, index, destination, symbol):
            require(branch(self.read, pc) == self.method(index, destination, symbol),
                    f'Unexpected LS call at {pc:#x}')

        # The built-in scan delivers the main record and then each extension
        # to a callback that constructs a one-element array for LSInstallInfo.
        words(0x186f86184, 0x52800023)  # mov w3, #1
        self.selector(0x186f86028, 'enumerateBuiltInSystemContentWithBlock:error:')
        self.method(2667911, 0x1ab0c7800,
                    '___61-[ICLWorkspace enumerateBuiltInSystemContentWithBlock:error:]_block_invoke_3')
        for pc in (0x1ab0c78ac, 0x1ab0c7914):
            words(pc, 0xd73f0928)
        self.selector(0x186f86188, 'arrayWithObjects:count:')
        self.selector(0x186f8619c, 'initWithICLBundleRecordsInferringPersonas:')
        call(0x186e7fdfc, 405577, 0x186e65edc, '__registerMIPluginWithInstallInfo')
        call(0x186e7fe30, 406047, 0x186e7ff54, '_registerApplicationWithICLRecord')

        # Grouped records can provide a plugin dictionary at app registration.
        self.selector(0x186f4262c, 'extensionBundleRecords')
        self.selector(0x186f42638, 'count')
        words(0x186f4263c, 0xb4000b20)
        for pc, reg in ((0x186f427dc, 1), (0x186ea1fec, 2)):
            require(self.string(self.pointer(ref(self.read, pc, reg) + 16)) == '_LSBundlePlugins',
                    'Wrong registration dictionary')
        words(0x186ea6330, 0xb901f120)  # str w0, [x9, #0x1f0]
        call(0x186ea7d9c, 409324, 0x186f3c010, '__LSRegisterPlugins')

        # The individual plugin path can reuse an existing parent or look up
        # the final .app/ prefix. The parent travels in w2 then w7.
        words(0x186f3f3c0, 0xb940e008)
        require(self.string(self.pointer(ref(self.read, 0x186f3f488, 1) + 16)) == '.app/',
                'Wrong application path component')
        call(0x186f3f4e8, 404906, 0x186e49ee8, '_FSNodeCreateWithURL')
        call(0x186f3f4fc, 402971, 0x186dea878, '__LSBundleFindWithNode')
        words(0x186f3f500, 0xb94067e2)
        words(0x186f3f508, 0x52800002)
        call(0x186f3f534, 409324, 0x186f3c010, '__LSRegisterPlugins')
        words(0x186f3c040, 0xb900d7e2)
        words(0x186f3d000, 0xb940d7e7)
        call(0x186f3d004, 409351, 0x186f3ff34, '__ZL17_LSRegisterPluginP11_LSDatabaseP13LSInstallInfo'
             'RK12LSPluginInfoPK14__CFDictionaryPK10__CFStringSB_S8_jPj')
        words(0x186f3ff58, 0xb9002fe7)
        words(0x186f40834, 0x910a03f8)
        words(0x186f408dc, 0xb9402fe8, 0xb90363e8)  # sp+0x360, payload at sp+0x280
        words(0x186f40c40, 0x3ccdc300, 0x910343e8, 0x3c8dc100)  # copy payload[0xdc:0xec]
        words(0x186f40c7c, 0x910343e1)
        call(0x186f40c84, 408757, 0x186f1d814, '__LSPluginAdd')
        words(0x186f1d878, 0x52801d82)
        call(0x186f1d880, 488723, 0x18815dab0, '_CSStoreAllocUnitWithData_stub')
        words(0x186f40d20, 0xb941f2a8)
        words(0x186f40dbc, 0x52803e03, 0x52800084)
        call(0x186f40dc4, 488815, 0x18815e070, '__CSStoreWriteToUnit_stub')

        # Both system-content export callbacks inspect +0x90. Their shared
        # four-byte null write is distinct from either relationship field.
        for pc in (0x186ebedc0, 0x186ebee6c):
            words(pc, 0xb8490e81)
        words(0x186dd6494, 0x52801203, 0x52800084)
        require(branch(self.read, 0x186dd64ac, tail=True) == 0x18815e070, 'Wrong export write')
        self.selector(0x186e7b840, 'enumerateBuiltInSystemContentWithBlock:error:')
        require(self.pointer(ref(self.read, 0x186e7b834, 2) + 16) == 0x186e7b87c,
                'Wrong container update callback')
        words(0x186e7b87c, 0x52800020, 0xd65f03c0)  # return true

        # These private workspace entry points have side effects. Inspect
        # existing bytes only. Never issue a registration or an XPC request.
        call(0x186f85c8c, 408157, 0x186f01030, '_LSRegisterURL')
        call(0x186f85cfc, 405746, 0x186e6f240, '__LSUnregisterPluginsAtURL')
        words(0x186f85d04, 0xd2800001, 0x52800002)
        call(0x186f85d0c, 405747, 0x186e6f530, '__LSRegisterPluginWithInfo')
        self.selector(0x186e6d838, 'isSecuredSystemContent')
        words(0x186e6d83c, 0x34001080)
        self.selector(0x186e6d928, 'initWithICLBundleRecords:personasWithAttributes:')
        self.selector(0x186e6da24, 'registerBuiltinApplication:operationUUID:reply:')
        self.selector(0x186ee8020, 'clientIsEntitledForEmbeddedRegistrationOperations')
        words(0x186ee8024, 0x34000420)
        return dict(built_in_records_per_callback=1, app_plugin_key='_LSBundlePlugins',
                    parent_search='0x186f3f4fc', plugin_parent_offset=0xe0, bundle_list_offset=0x1f0,
                    plugin_record_size=0xec, system_export_null_write_offset=0x90,
                    register_plugin_unregisters_first=True, builtin_registration_checks_entitlement=True)

    def widget_parent(self):
        """Validate the static label path and guards. No runtime result is inferred."""
        display = self.method(4403090, 0x1c505e9d8, '-[SBHWidget displayName]')
        lookup = self.method(4403091, 0x1c505eacc, '_SBHContainingBundleRecordForWidgetWithBundleIdentifier')
        self.selector(self.method(4403107, 0x1c505f0fc, '-[SBHWidget icon:displayNameForLocation:]'),
                      'displayName', tail=True)
        self.selector(display + 0x20, 'extensionBundleIdentifier')
        require(branch(self.read, display + 0x2c) == lookup, 'Wrong widget lookup')
        require(self.read(lookup + 0x10, 8) == struct.pack('<II', 0xd00d8468, 0xf942d913),
                'Wrong extension class reference')
        require(self.pointer(0x1e00ec5b0) == self.method(6819145, 0x1e6f20618, 'LSApplicationExtensionRecord'),
                'Wrong extension class')
        self.selector(lookup + 0x30, 'initWithBundleIdentifier:error:')
        self.selector(lookup + 0x40, 'containingBundleRecord')
        # MOV x20, x0 then CBZ x20 to the localized fallback. Successful
        # lookups copy the name into the widget. Waiting skips this store.
        require(self.read(display + 0x34, 4) == struct.pack('<I', 0xaa0003f4) and
                self.read(display + 0x3c, 4) == struct.pack('<I', 0xb4000114), 'Wrong nil-parent branch')
        self.selector(display + 0x44, 'localizedName')
        self.selector(display + 0x98, 'localizedShortName')
        label = self.string(self.pointer(ref(self.read, display + 0x68, 2) + 16))
        require(label == 'WAITING_ICON_LABEL', 'Wrong widget label')
        self.selector(display + 0x80, 'localizedStringForKey:value:table:')
        require(branch(self.read, display + 0x90, tail=True) == display + 0xd0 and
                self.read(display + 0xb4, 4) == struct.pack('<I', 0xf9000a60), 'Wrong label cache path')
        resolver = self.method(403141, 0x186df2154,
                               '-[LSApplicationExtensionRecord _containingBundleRecordWithContext:tableID:unitID:unitBytes:]')
        require(self.read(resolver + 0x60, 4) == struct.pack('<I', 0xb940e281) and
                branch(self.read, resolver + 0x64) == self.method(402295, 0x186dd36c8, '__LSBundleGet'),
                'Wrong parent unit lookup')
        require(self.read(resolver + 0x70, 12) == struct.pack('<III', 0xb940a808, 0x7100091f, 0x54fffe01),
                'Wrong parent type check')
        self.selector(resolver + 0x98, '_initWithContext:bundleID:bundleData:error:')
        state = self.method(12131457, 0x2300e77f0,
                            '_$s14ChronoServices19KeybagStateProviderP20hasUnlockedSinceBootSbvgTj_stub')
        for pc in (0x22b29299c, 0x22b2a0718):
            require(branch(self.read, pc) == state and
                    struct.unpack('<I', self.read(pc + 4, 4))[0] & 0xfff8001f == 0x36000000,
                    'Wrong first-unlock query')
        return dict(label=label, display=hex(display), parent_lookup=hex(lookup),
                    plugin_parent_offset=0xe0, parent_type_offset=0xa8, required_type=2,
                    first_unlock_queries=['0x22b29299c', '0x22b2a0718'],
                    registration=self.widget_registration())

    def inspect(self):
        display = self.method(3247754, 0x1b3bf3860, '-[CSProminentDisplayViewController _allowsGlassAppearance]')
        time = self.method(3247901, 0x1b3bffa24, '-[CSProminentTimeView _attemptTimeMaterialUpdate]')
        for base, offset in ((display, 0x24), (time, 0x50)):
            self.selector(base + offset - 12, 'standardUserDefaults')
            key = self.string(self.pointer(ref(self.read, base + offset, 2) + 16))
            require(key == 'SBDisallowGlassTime', 'Clock key changed')
            self.selector(base + offset + 8, 'boolForKey:')
        self.selector(time + 0x10c, 'setUsesGlassMaterial:')
        date = self.method(4145329, 0x1c0c56d24, '___36+[CalWidgetUtils refreshDateWidgets]_block_invoke')
        event = self.method(4145332, 0x1c0c56e84, '___37+[CalWidgetUtils refreshEventWidgets]_block_invoke')
        date_kinds, event_kinds = self.kinds(date, 2), self.kinds(event, 3)
        require(KIND in event_kinds and KIND not in date_kinds, 'Unexpected Up Next refresh route')
        self.selector(0x1c0c56dd8 + 0x14, '_reloadTimelinesForWidgetKinds:reason:', tail=True)
        self.selector(0x1c0c56f50 + 0x28, '_reloadTimelinesForWidgetKinds:reason:')
        reload = self.method(4145334, 0x1c0c56fa4, '+[CalWidgetUtils _reloadTimelinesForWidgetKinds:reason:]')
        self.selector(reload + 0x17c, 'initWithExtensionBundleIdentifier:kind:')
        self.selector(reload + 0x188, 'reloadTimelineWithReason:')
        bundle = self.method(4145337, 0x1c0c57568, '+[CalWidgetUtils _widgetBundleIdentifier]')
        require(self.string(self.pointer(ref(self.read, bundle, 0) + 16)) == BUNDLE, 'Wrong extension')
        return dict(clock_default=key, extension=BUNDLE, date_kinds=date_kinds, event_kinds=event_kinds)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cache', type=Path, help='24A446 owner-symbols/cache directory')
    parser.add_argument('--mobilecal', type=Path, help='Extracted executable, or - for stdin')
    parser.add_argument('--widget-parent', action='store_true',
                        help='Check SpringBoardHome, LS parent registration and ChronoCore first-unlock sites')
    options = parser.parse_args()
    try:
        cache = Cache(options.cache, widget_parent=options.widget_parent)
        evidence = cache.inspect()
        if options.widget_parent:
            evidence['widget_parent'] = cache.widget_parent()
        if options.mobilecal is not None:
            if str(options.mobilecal) == '-':
                image = sys.stdin.buffer.read(2794017)
            else:
                require(options.mobilecal.is_file() and options.mobilecal.stat().st_size == 2794016,
                        'Wrong MobileCal size')
                image = options.mobilecal.read_bytes()
            evidence['mobilecal'] = calendar_launch(image)
        print(json.dumps(evidence, indent=2))
    except (OSError, ValueError, struct.error) as error:
        parser.error(str(error))
