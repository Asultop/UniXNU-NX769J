"""D94AP layout checks independent of IPSW and macOS build inputs."""
from pathlib import Path
import runpy
import struct
from types import SimpleNamespace
import unittest


PRELink = runpy.run_path(str(Path(__file__).with_name('prelink-nx769j-24A446.py')))
fit = PRELink['fit_last_const']
fit_data = PRELink['fit_data']
LAST = '__LASTDATA_CONST'
BASE = 0x100000


class WifiLayoutTests(unittest.TestCase):
    def setUp(self):
        self.place = runpy.run_path(str(Path(__file__).with_name('prelink-nx769j-24A446.py')))['fit_wifi']
        raw = bytearray(144)
        struct.pack_into('<II', raw, 56, 1, 1)
        struct.pack_into('<II', raw, 128, 3, 3)
        self.segments = {
            '__NXWIFI_RO': dict(name='__NXWIFI_RO', size=0x20000, filesize=0x20000, command_offset=0),
            '__NXWIFI_RW': dict(name='__NXWIFI_RW', size=0x4000, filesize=0x4000, command_offset=72),
        }
        self.reserved = [(0x200000, 0x210000)]
        self.layout = SimpleNamespace(
            native=SimpleNamespace(data=raw, segments=list(self.segments.values())),
            cache=SimpleNamespace(data=bytes(raw)), segment=self.segments.__getitem__,
            roots={'__PRELINK_TEXT': dict(command_offset=0), '__DATA': dict(command_offset=72)},
            placements={'__TEXT': 0x100000, '__DATA': 0x300000},
            occupied=self.reserved, end=lambda name: {'__TEXT': 0x180000, '__DATA': 0x380000}[name])
        self.layout.reserve = self.layout.placements.__setitem__

    def test_separate_permissions_and_existing_holes(self):
        def hole(name, size):
            self.assertIn((0x100000, 0x180000), self.layout.occupied)
            self.assertIn((0x300000, 0x380000), self.layout.occupied)
            self.assertIn(self.reserved[0], self.layout.occupied)
            if name == '__PRELINK_TEXT':
                self.assertEqual(size, 0x20000)
                return 0x180000
            self.assertEqual((name, size), ('__DATA', 0x4000))
            self.assertIn((0x180000, 0x1a0000), self.layout.occupied)
            return 0x380000
        self.layout.hole = hole
        self.place(self.layout)
        self.assertEqual(self.layout.placements['__NXWIFI_RW'], 0x380000)
        self.assertIs(self.layout.occupied, self.reserved)

    def test_wrong_protection_and_size(self):
        self.layout.hole = lambda name, size: 0x180000
        for off in (56, 60, 128, 132):
            self.layout.native.data[off] ^= 4
            with self.assertRaisesRegex(ValueError, 'permissions'):
                self.place(self.layout)
            self.layout.native.data[off] ^= 4
            self.assertIs(self.layout.occupied, self.reserved)
        self.segments['__NXWIFI_RO']['filesize'] += 1
        with self.assertRaisesRegex(ValueError, 'span'):
            self.place(self.layout)

    def test_incomplete_and_absent(self):
        self.layout.native.segments.pop()
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            self.place(self.layout)
        self.layout.native.segments.clear()
        self.place(self.layout)
        self.assertEqual(len(self.layout.placements), 2)


class DataLayoutTest(unittest.TestCase):
    def setUp(self):
        self.code_end = 0x900000
        self.root = dict(va=0x940000, size=0x200000, fileoff=0x200000, filesize=0x200000)
        self.layout = SimpleNamespace(
            roots={'__DATA': self.root},
            used=lambda name: 0x17800 if name == '__DATA' else 0,
            occupied=[(0x950000, 0x950100)],
            end=lambda name: self.code_end if name == '__KLD' else 0)

    def test_moves_data_to_the_page_before_retained_data(self):
        fit_data(self.layout)
        self.assertEqual(self.root['va'], 0x938000)
        self.assertEqual(self.root['size'], 0x208000)
        self.assertEqual(self.root['fileoff'], 0x1f8000)
        self.assertEqual(self.root['filesize'], 0x208000)
        self.assertEqual(self.root['fileoff'] + self.root['filesize'], 0x400000)

    def test_existing_room_is_unchanged(self):
        self.layout.occupied = [(0x958000, 0x958100)]
        before = dict(self.root)
        fit_data(self.layout)
        self.assertEqual(self.root, before)

    def test_refuses_code_overlap_and_another_retained_segment(self):
        self.code_end = 0x939000
        with self.assertRaisesRegex(ValueError, 'No room for native __DATA'):
            fit_data(self.layout)
        self.code_end = 0x900000
        self.layout.occupied.append((0x939000, 0x939100))
        with self.assertRaisesRegex(ValueError, 'overlap another retained segment'):
            fit_data(self.layout)

    def test_wrong_root_file_mapping(self):
        self.root['fileoff'] = 0x4000
        with self.assertRaisesRegex(ValueError, 'precedes the root __DATA file mapping'):
            fit_data(self.layout)
        self.root['fileoff'] = 0x200000


class LastConstTest(unittest.TestCase):
    def setUp(self):
        self.seg = dict(name=LAST, va=BASE, size=0x4000, fileoff=0x40, filesize=0x4000)
        self.section = dict(name='__mod_init_func', segment=LAST, va=BASE, size=8)
        self.fixups = {BASE: (0x300000, 1, 0, 0, 0)}
        self.symbols = {BASE: ['init']}
        self.data = bytearray(0x4040)
        self.data[0x40:0x48] = b'init_ptr'
        self.native = SimpleNamespace(data=self.data, sections=[self.section], symbols=lambda: self.symbols,
                                      fixups=lambda: self.fixups)
        self.space = 0x3578
        self.layout = SimpleNamespace(native=self.native, placements={LAST: 0x200000}, mapped={},
                                      room=self.room, segment=lambda name: {LAST: self.seg}[name])

    def room(self, parent, address):
        self.assertEqual((parent, address), ('__DATA_CONST', 0x200000))
        return self.space

    def reject(self):
        with self.assertRaisesRegex(ValueError, 'discarding live bytes'):
            fit(self.layout)
        self.assertEqual(self.layout.mapped, {})

    def test_whole_pages_only(self):
        for self.space in (0x1000, 0x2fff, 0x3578, 0x3fff):
            fit(self.layout)
            self.assertEqual(self.layout.mapped, {LAST: self.space & ~4095})
            self.assertEqual(self.seg['size'], 0x4000)

    def test_full_segment_needs_no_adapter(self):
        self.space = 0x4000
        self.data[-1] = 1
        fit(self.layout)
        self.assertEqual(self.layout.mapped, {})

    def test_unexpected_layout(self):
        self.space = 4095
        self.reject()
        self.space = 0x3578
        self.native.sections.append(dict(self.section, name='extra', va=BASE + 8))
        self.reject()
        self.native.sections.pop()
        self.section['size'] = 16
        self.reject()
        self.section['size'] = 8
        self.data[-1] = 1
        self.reject()
        self.data.pop()
        self.reject()

    def test_missing_or_extra_fixup(self):
        self.fixups[BASE + 0x3000] = self.fixups[BASE]
        self.reject()
        self.fixups.clear()
        self.reject()

    def test_references_to_discarded_tail(self):
        for offset in (0x3000, 0x3fff):
            self.symbols[BASE + offset] = ['tail']
            self.reject()
            self.symbols.pop(BASE + offset)
            self.fixups[0x500000] = (BASE + offset, 0, None, None, None)
            self.reject()
            self.fixups.pop(0x500000)
        self.symbols[BASE + 0x4000] = ['next']
        fit(self.layout)
        self.assertEqual(self.layout.mapped[LAST], 0x3000)


if __name__ == '__main__':
    unittest.main()
