"""Assert the NX769J tree no longer binds the hand-written PMGR shim.

The AMFI bypass is the verified no-PMGR path: the kernel copy is patched to
skip the ApplePMGRNub lookup. The fixture below is a minimal Mach-O with the
same cbnz guard and adrp/add pair the script selects.
"""
import runpy
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/patch-amfi-no-pmgr.py'
MESSAGE = b'"AMFI: No PMGR?\\n" @%s:%d\0'
NAME = b'ApplePMGRNub\0'


def fixture():
    """64-bit Mach-O with one __PLK_TEXT_EXEC segment covering the file."""
    data = bytearray(0x400)
    struct.pack_into('<I', data, 16, 1)                       # ncmds
    struct.pack_into('<II', data, 32, 0x19, 72)               # LC_SEGMENT_64
    data[40:40 + 16] = b'__PLK_TEXT_EXEC'.ljust(16, b'\0')
    struct.pack_into('<QQQQ', data, 56, 0, len(data), 0, len(data))
    name_at, message_at = 0x200, 0x220
    data[name_at:name_at + len(NAME)] = NAME
    data[message_at:message_at + len(MESSAGE)] = MESSAGE
    # Same 4 KiB page: adrp page delta 0, add low 12 bits of the name.
    struct.pack_into('<I', data, 0x100, 0x35000000 | (2 << 5))          # cbnz x?, +8
    struct.pack_into('<I', data, 0x104, 0x90000000)                     # adrp x?, page 0
    struct.pack_into('<I', data, 0x108, 0x91000000 | ((name_at & 0xfff) << 10))
    return data


class NoPmgrBinding(unittest.TestCase):
    def test_no_hand_written_pmgr_reference(self):
        self.assertFalse((ROOT / 'package/Nx769jPlatformPower.cpp').exists())
        removed = ('Nx769jPlatformPower', 'Nx769jPmgrSlots', 'nx769j_pmgr_start',
                   'nx769j_pmgr_init_class', 'nx769j_original_pmgr')
        paths = [*sorted((ROOT / 'package').rglob('*')),
                 *sorted((ROOT / 'scripts').rglob('*')),
                 *sorted((ROOT / 'patches').rglob('*'))]
        for path in paths:
            if not path.is_file() or path.suffix in ('.pyc', '.json') or path == Path(__file__).resolve():
                continue
            text = path.read_text(encoding='utf-8', errors='ignore')
            for token in removed:
                self.assertNotIn(token, text, f'{path.relative_to(ROOT)} still names {token}')
        self.assertNotIn('nx769j-pmgr.patch', (ROOT / 'patches/xnu/series').read_text())
        self.assertFalse((ROOT / 'patches/xnu/nx769j-pmgr.patch').exists())
        probes = (ROOT / 'scripts/build-nx769j-probes.py').read_text()
        self.assertNotIn('Pmgr', probes)
        self.assertNotIn('pmgr', probes)
        self.assertIn("package/cpu/SmpReport.cpp", probes)
        self.assertIn("package/cpu/CpuDvfs.cpp", probes)
        prelink = runpy.run_path(str(ROOT / 'scripts/emit-prelink-nx769j.py'))
        self.assertNotIn('verify_pmgr_vtable', prelink)
        self.assertNotIn('verify_pmgr_factory', prelink)

    def test_amfi_patch_is_idempotent(self):
        original = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source, first, second = tmp / 'kernel.macho', tmp / 'first.macho', tmp / 'second.macho'
            source.write_bytes(original)
            run = lambda a, b: subprocess.run([sys.executable, str(SCRIPT), str(a), str(b)],
                                              capture_output=True, text=True, timeout=30)
            done = run(source, first)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn('wrote', done.stdout)
            self.assertEqual(source.read_bytes(), original, 'the source kernel is never modified')
            patched = first.read_bytes()
            self.assertEqual(struct.unpack_from('<I', patched, 0x104)[0], 0x14000001)
            self.assertEqual(struct.unpack_from('<I', patched, 0x100)[0], 0x35000040)
            again = run(first, second)
            self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
            self.assertIn('already skipped', again.stdout)
            self.assertEqual(second.read_bytes(), patched)
            same = run(source, source)
            self.assertNotEqual(same.returncode, 0)
            self.assertIn('must differ', same.stdout + same.stderr)

    def test_missing_message_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source, output = tmp / 'kernel.macho', tmp / 'out.macho'
            source.write_bytes(bytes(fixture()).replace(MESSAGE, b'\0' * len(MESSAGE)))
            done = subprocess.run([sys.executable, str(SCRIPT), str(source), str(output)],
                                  capture_output=True, text=True, timeout=30)
            self.assertNotEqual(done.returncode, 0)
            self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
