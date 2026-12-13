"""D94AP layout checks independent of IPSW and macOS build inputs."""
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest


fit = runpy.run_path(str(Path(__file__).with_name('prelink-nx769j-24A446.py')))['fit_last_const']
LAST = '__LASTDATA_CONST'
BASE = 0x100000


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
