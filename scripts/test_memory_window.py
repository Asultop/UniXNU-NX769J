import re
import runpy
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = runpy.run_path(str(ROOT / 'scripts/check-memory-window.py'))


class MemoryWindowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.device = Path(temp.name)
        shutil.copyfile(ROOT / 'board.toml', self.device / 'board.toml')
        (self.device / 'dts').mkdir()
        shutil.copyfile(ROOT / 'dts/nx769j.dts', self.device / 'dts/nx769j.dts')
        map_path = self.device / 'firmware/Platforms/ZTE/nx769jPkg/Library/MemoryMapLib'
        map_path.mkdir(parents=True)
        shutil.copyfile(ROOT / 'firmware/Platforms/ZTE/nx769jPkg/Library/MemoryMapLib/MemoryMapLib.c',
                        map_path / 'MemoryMapLib.c')
        self.envelope = CHECK['DRAM_ENVELOPE']

    def edit_board(self, pattern, replacement):
        path = self.device / 'board.toml'
        path.write_text(re.sub(pattern, replacement, path.read_text(), count=1))

    def edit_dts(self, cells):
        path = self.device / 'dts/nx769j.dts'
        path.write_text(re.sub(r'reg = <[^>]*>;', f'reg = <{cells}>;', path.read_text(), count=1))

    def check(self):
        return CHECK['check'](self.device)

    def test_repository_contract_passes(self):
        seen, base, span, errors = self.check()
        self.assertEqual(errors, [])
        self.assertEqual((base, span), (CHECK['DRAM_BASE'], CHECK['DRAM_ENVELOPE']))
        self.assertEqual(seen['owned'], CHECK['OWNED_SIZE'])
        self.assertEqual((seen['excluded'], seen['outside']), (64, 64))
        self.assertEqual(seen['vnodes'], 230400)

    def test_payload_envelope_is_fixed(self):
        self.edit_board(r'dram_size = "0x[0-9a-fA-F]+"', 'dram_size = "0x380000000"')
        self.assertTrue(any('dram_size' in error for error in self.check()[3]))

    def test_adt_owned_size_is_fixed(self):
        self.edit_board(r'owned_memory_size = "0x[0-9a-fA-F]+"',
                        'owned_memory_size = "0xB80000000"')
        self.assertTrue(any('owned_memory_size' in error for error in self.check()[3]))

    def test_adt_range_counts_are_fixed(self):
        self.edit_board(r'owned_memory_excluded_ranges = 64', 'owned_memory_excluded_ranges = 63')
        self.assertTrue(any('excluded_ranges' in error for error in self.check()[3]))
        self.edit_board(r'owned_memory_excluded_ranges = 63', 'owned_memory_excluded_ranges = 64')
        self.edit_board(r'owned_memory_outside_ranges = 64', 'owned_memory_outside_ranges = 63')
        self.assertTrue(any('outside_ranges' in error for error in self.check()[3]))

    def test_dts_base_and_envelope_must_match(self):
        self.edit_dts('0 0x80000000 0xb 0x70000000')
        self.assertTrue(any('DTS memory' in error for error in self.check()[3]))
        self.edit_dts('0 0x88000000 0xb 0x80000000')
        self.assertTrue(any('DTS memory' in error for error in self.check()[3]))

    def test_a_cell_wider_than_32_bits_is_refused(self):
        self.edit_dts('0 0x80000000 0 0xB80000000')
        with self.assertRaises(SystemExit):
            self.check()

    def test_vnode_sizing_is_fixed(self):
        self.edit_board(r'"kern\.maxvnodes" = 230400', '"kern.maxvnodes" = 230399')
        self.assertTrue(any('maxvnodes' in error for error in self.check()[3]))

    def test_firmware_upper_banks_and_gaps_match_live_layout(self):
        map_path = self.device / 'firmware/Platforms/ZTE/nx769jPkg/Library/MemoryMapLib/MemoryMapLib.c'
        source = map_path.read_text()
        source = source.replace('0x008F00000', '0x009000000', 1)
        map_path.write_text(source)
        self.assertTrue(any('High_RAM1' in error for error in self.check()[3]))

    def test_missing_and_duplicate_board_map_are_refused(self):
        path = self.device / 'firmware/Platforms/ZTE/nx769jPkg/Library/MemoryMapLib/MemoryMapLib.c'
        source = path.read_text()
        path.write_text(source + next(row for row in source.splitlines() if '"High_RAM0"' in row))
        self.assertTrue(any('High_RAM0' in error for error in self.check()[3]))
        path.unlink()
        self.assertTrue(any('Missing device map' in error for error in self.check()[3]))

    def test_observer_window_ownership(self):
        import subprocess
        compiler = shutil.which('clang++') or shutil.which('g++') or shutil.which('c++')
        self.assertIsNotNone(compiler, 'A host C++ compiler is required for the observer test')
        header = (ROOT / 'firmware/early-cdc/Launch.h').read_text(encoding='utf-8')
        guard = header[header.index('STATIC\nBOOLEAN\nNxObserverWindow'):header.index('STATIC\nEFI_STATUS\nNxPrepareObserver')]
        source = self.device / 'observer.cpp'
        binary = self.device / 'observer.exe'
        source.write_text("""
#include <cassert>
#include <cstdint>
#define STATIC static
#define BOOLEAN bool
#define UINT64 uint64_t
#define UINTN uintptr_t
#define DARWIN_WINDOW_RESERVE(s) ((s) / 64)
""" + guard + """
int main() {
    constexpr uint64_t base = 0x880004000ULL, span = 0x380000000ULL, head = 0x150a4000;
    assert(NxObserverWindow(base, span, head, true, true, 64, 64, false));
    assert(NxObserverWindow(0x8c0004000ULL, 0x80000000, 0, false, false, 0, 0, false));
    assert(!NxObserverWindow(base, span, head, false, true, 64, 64, false));
    assert(!NxObserverWindow(base, span, head, true, false, 64, 64, false));
    assert(!NxObserverWindow(base, span, head, true, true, 64, 64, true));
    assert(!NxObserverWindow(base, span, head, true, true, 63, 64, false));
    assert(!NxObserverWindow(base, span, head, true, true, 64, 63, false));
    assert(!NxObserverWindow(base, span, 0x2f700000, true, true, 64, 64, false));
    assert(!NxObserverWindow(base, span, 0x1000, true, true, 64, 64, false));
    assert(!NxObserverWindow(0x8c0004000ULL, span, head, true, true, 64, 64, false));
}
""", encoding='ascii')
        subprocess.run([compiler, '-std=c++17', '-Wall', '-Werror', str(source), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    unittest.main()
