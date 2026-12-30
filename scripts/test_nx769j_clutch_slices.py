"""Exercise NX769J maintenance slices, IRQ windows and queue lifetimes on the host."""
from hashlib import sha256
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from . import nx769j_clutch_slices as slices
else:
    import nx769j_clutch_slices as slices

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / 'package/cpu/tests/ClutchSlices.c'
ORIGINAL = ROOT / 'patches/xnu-12377/nx769j-resident-clutch-scan.patch'
CC = os.environ.get('CC') or shutil.which('gcc') or shutil.which('clang')
XNU = os.environ.get('NX769J_CLUTCH_XNU')


def extract(source, start, end):
    pos = source.index(start)
    return source[pos:source.index(end, pos)]


def additions(diff):
    return ''.join(line[1:] for line in diff.splitlines(True)
                   if line.startswith('+') and not line.startswith('+++'))


def helpers():
    """Reconstruct the complete scan from the two board patches without an XNU checkout."""
    scan = extract(additions(ORIGINAL.read_text()), '/* NX769J scan begin */',
                   '/* NX769J scan end */') + '/* NX769J scan end */\n'
    before = scan[scan.index('static void\nnx769j_clutch_scan('):]
    patch, prim = slices.PATCH.read_text().split('--- a/osfmk/kern/sched_prim.c\n')
    cursors = extract(additions(patch), '/* NX769J cursor begin */', '/* NX769J cursor end */')
    visit = extract(additions(prim), 'boolean_t nx769j_clutch_scan_thread(', '#endif')
    hunks = re.split(r'^@@ .*?@@.*?\n', patch, flags=re.MULTILINE)[1:]
    for hunk in hunks:
        lines = hunk.splitlines(True)
        old = ''.join(s[1:] for s in lines if s.startswith((' ', '-')))
        new = ''.join(s[1:] for s in lines if s.startswith((' ', '+')))
        if old in scan:
            if scan.count(old) != 1:
                raise ValueError('Ambiguous scan hunk')
            scan = scan.replace(old, new)
    if 'nx769j_clutch_scan_thread(thread, scan_context, resumed)' not in scan:
        raise ValueError('Missing per-thread visit in the reconstructed scan')
    return cursors + visit, scan, before.replace('nx769j_clutch_scan(', 'nx_old_clutch_scan(')


def run_model(xnu=None):
    cursor, scan, old = helpers()
    if xnu:
        sources = slices.transform(xnu)
        clutch = sources['sched_clutch'].decode()
        prim = sources['sched_prim'].decode()
        # The portable build must test the same helpers as the private XNU objects.
        if scan not in clutch or any(s not in src for s, src in zip(
                cursor.split('boolean_t nx769j_clutch_scan_thread(', 1), (clutch, prim))):
            raise ValueError('Standalone helper differs from the patched XNU source')
        native = (extract(prim, '#define THREAD_UPDATE_SIZE', '/* Returns whether the kernel should') +
                  extract(prim, 'static boolean_t\nrunq_scan_thread(', '/*\n *\tScan a runq') +
                  extract(prim, 'boolean_t\nsched_clutch_timeshare_scan(', '#endif /* CONFIG_SCHED_CLUTCH */'))
        cursor = native + cursor
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)
        (out / 'ClutchCursor.inc').write_text(cursor)
        (out / 'ClutchScan.inc').write_text(scan + old)
        binary = out / 'scan.exe'
        flags = shlex.split(os.environ.get('CFLAGS', ''))
        if xnu:
            flags.append('-DNX_TEST_CLUTCH_XNU=1')
        subprocess.run([CC, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O2', *flags, '-UNDEBUG',
                        '-I', out, HOST, '-o', binary], check=True, timeout=30)
        for mode in range(14):
            subprocess.run([binary, str(mode)], check=True, timeout=5)
        for seed in range(2, 102):
            subprocess.run([binary, '5', str(seed)], check=True, stdout=subprocess.DEVNULL, timeout=5)


class ClutchSlices(unittest.TestCase):
    def test_scope(self):
        patch = slices.PATCH.read_bytes()
        self.assertEqual(sha256(patch).hexdigest(), slices.PATCH_SHA)
        text = patch.decode()
        self.assertEqual(re.findall(r'^--- a/(.*)$', text, flags=re.MULTILINE),
                         ['osfmk/kern/sched_clutch.c', 'osfmk/kern/sched_prim.c'])
        for operation in ('nx_clutch_unlink_thread', 'nx_clutch_unlink_group'):
            self.assertEqual(additions(text).count(operation + '('), 2)
        for forbidden in ('kern_timeout_override', 'ml_irq_debug_abandon', 'interrupt_masked_timeout',
                          'ml_set_interrupts_enabled', 'kalloc', 'thread_lock(', 'remqueue(',
                          'enqueue_tail(', 'thread_deallocate(', 'thread_reference('):
            self.assertNotIn(forbidden, additions(text))
        self.assertNotIn(slices.PATCH.name, ORIGINAL.with_name('series').read_text())

    @unittest.skipUnless(CC, 'C compiler required')
    def test_slices(self):
        run_model()

    @unittest.skipUnless(XNU and CC, 'optional NX769J_CLUTCH_XNU and C compiler required')
    def test_real_filter(self):
        run_model(Path(XNU))


if __name__ == '__main__':
    unittest.main()
