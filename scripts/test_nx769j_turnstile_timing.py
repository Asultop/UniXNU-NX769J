"""Check optional PI object pairing and the original fatal timeout evidence.

Set NX769J_XNU_WORK to the selected XNU source to exercise the overlay.
Set NX769J_PI_OUT to a finished timed resident directory to check its
actual objects and to test mismatched inputs in a separate temporary copy.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if __package__:
    from . import nx769j_turnstile_timing as pi
else:
    import nx769j_turnstile_timing as pi


BUILD = runpy.run_path(str(Path(__file__).with_name('build-nx769j-resident-objects.py')))
ENV = dict(UNIXNU_IPSW_BUILD='24A446', UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0',
           XNU_RESIDENT_IO='1', NX769J_PI_TIMING='1')
XNU = os.environ.get('NX769J_XNU_WORK')
OUT = os.environ.get('NX769J_PI_OUT')
PANIC = (b'panic(cpu 3 caller 0xfffffff007401134): Interrupts held disabled timed out: 802 us >= 625 us '
         b'nx_pi_ticks=4,1,15000,200,213,5,2,14991 nx_irq[8]=a0,a1,a2,a3,a4,a5,a6,a7 '
         b'(start: 1230475709, end: 1230491122)\n')


class TurnstileTiming(unittest.TestCase):
    def test_selection_and_patch_scope(self):
        self.assertFalse(pi.enabled({}))
        self.assertFalse(pi.enabled(dict(ENV, NX769J_PI_TIMING='0')))
        self.assertTrue(pi.enabled(ENV))
        for key in ENV:
            with self.subTest(key=key), self.assertRaises(ValueError):
                pi.enabled({**ENV, key: 'invalid'})
        self.assertEqual(sha256(pi.PATCH.read_bytes()).hexdigest(), pi.PATCH_SHA)
        self.assertNotIn('turnstile', BUILD['UNITS'])
        self.assertEqual(BUILD['UNITS'].count('timeout'), 1)
        text = pi.PATCH.read_text()
        self.assertEqual(re.findall(r'^--- a/(.*)$', text, re.M),
                         ['osfmk/kern/turnstile.c', 'osfmk/kern/timeout.c'])
        changes = '\n'.join(line for line in text.splitlines() if line.startswith(('+', '-')))
        for name in ('turnstile_max_hop', 'interrupt_masked_timeout', 'kern_timeout_override',
                     'ml_irq_debug_abandon', 'ml_set_interrupts_enabled', 'splsched(', 'splx(',
                     'thread_reference(', 'thread_deallocate_safe(', 'waitq_unlock(', 'thread_unlock('):
            self.assertNotIn(name, changes)
        self.assertNotIn(pi.PATCH.name, (pi.PATCH.parents[2]/'patches/xnu-12377/series').read_text())

    def test_preemption_timing(self):
        old = (b'preemption disable timeout exceeded: gross 7.91 ms, net 7.76 ms >= 6.250 ms '
               b'(start: 2475068438, \r\nNX769J EARLY panic\r\nend: 2475204598)')
        info = pi.decode_preemption(old)
        self.assertTrue(info['legacy'])
        self.assertEqual((info['gross_ticks'], info['gross_us'], info['net_us']), (136160, 7091, 7076))
        self.assertNotIn('enter', info)
        new = (b'preemption disable timeout exceeded: gross 7091 us, net 7076 us >= 6250 us '
               b'nx_preempt=357,135860 enter[2]=aa,bb,0 exit[4]=1,2,3,4,0,0,0,0 '
               b'(start: 2475068438, end: 2475204598)')
        parsed = pi.decode_preemption(new.replace(b'135860', b'13\r\nNX769J EARLY panic\r\n5860'))
        self.assertEqual((parsed['tid'], parsed['net_ticks']), (357, 135860))
        self.assertEqual(parsed['enter'], ['aa', 'bb'])
        self.assertEqual(parsed['exit'], ['1', '2', '3', '4'])
        for bad in (old+new, old[:-2], new[:-2], old.replace(b'7.91', b'7.910'),
                    new.replace(b'135860', b'135560'), new.replace(b'6250', b'6251'),
                    new.replace(b'enter[2]', b'enter[3]'), new.replace(b'exit[4]', b'exit[3]'),
                    new.replace(b'357,', b'0,'), new.replace(b'7091', b'7092')):
            with self.subTest(row=bad), self.assertRaises(ValueError):
                pi.decode_preemption(bad)

    def test_recipe_gates(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, ENV, clear=True):
            out = Path(directory).resolve()
            for unit in pi.SOURCES:
                original = out/'osfmk/kern'/(unit+'.c')
                original.parent.mkdir(parents=True, exist_ok=True)
                original.write_bytes(b'original')
                src, obj = out/original.name, out/(unit+'.o')
                src.write_bytes(b'nx769j_pi_panic(')
                args = ['clang', '-xc', '--target=arm64e-apple-ios27.0', '-D', 'NX769J_RESIDENT_IO=1',
                        str(original), '-o', obj.name]
                record = dict(file=str(original), arguments=args)
                compile_cmd = BUILD['compile_command']
                with patch.dict(BUILD['PI'], SOURCES={unit: BUILD['digest'](original)},
                                OUTPUTS={unit: BUILD['digest'](src)}):
                    self.assertEqual(compile_cmd(record, src, obj), BUILD['retarget'](record, src, obj)+[pi.FLAG])
                    for bad in (dict(record, arguments=args+[pi.FLAG]),
                                dict(record, arguments=args+['-D', 'NX769J_PI_TIMING=0']),
                                dict(record, arguments=args[:1]+args[2:])):
                        with self.subTest(unit=unit, recipe=bad), self.assertRaises(ValueError):
                            compile_cmd(bad, src, obj)
                    with patch.dict(os.environ, NX769J_PI_TIMING='0'):
                        with self.assertRaises(ValueError):
                            compile_cmd(record, src, obj)
                        if unit == 'timeout':
                            self.assertEqual(compile_cmd(record, original, obj),
                                             BUILD['retarget'](record, original, obj))
                    for path in (src, original):
                        data = path.read_bytes()
                        path.write_bytes(data + b' ')
                        with self.assertRaises(ValueError):
                            compile_cmd(record, src, obj)
                        path.write_bytes(data)

    def test_stale_baseline_or_missing_provider(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            out, tree = root/'private', root/'tree'
            out.mkdir()
            stock = tree/BUILD['OBJECT_ROOT']/'link.filelist'
            stock.parent.mkdir(parents=True)
            files = [out/(u+'.o') for u in BUILD['UNITS']]
            for f in files:
                f.write_text(f.name)
            ordinary = tree/'turnstile.o'
            ordinary.write_bytes(b'stock')
            listing = out/'link.filelist'
            listing.write_text(''.join(str(p)+'\n' for p in [*files, ordinary]))
            stock.write_bytes(listing.read_bytes())
            def check():
                receipt = dict(tree=str(tree), union_root=True, filelist_sha256=BUILD['digest'](listing),
                               objects={f.stem: BUILD['digest'](f) for f in files}, inherited={})
                (out/'resident-objects.json').write_text(json.dumps(receipt))
                return BUILD['verify'](tree, out)
            self.assertEqual(check(), listing)
            provider = out/ordinary.name
            provider.write_bytes(pi.SYMBOL.encode())
            listing.write_text(listing.read_text().replace(str(ordinary), str(provider)))
            with self.assertRaisesRegex(ValueError, 'turnstile or timeout'):
                check()
            listing.write_bytes(stock.read_bytes())
            (out/'timeout.o').write_bytes(pi.SYMBOL.encode())
            with self.assertRaisesRegex(ValueError, 'timing receipt'):
                check()
            (out/'timeout.o').write_bytes(b'timeout.o')
            listing.write_text(listing.read_text()+str(ordinary)+'\n')
            with self.assertRaisesRegex(ValueError, 'exactly one'):
                check()

    def test_panic_evidence(self):
        # The observer may interrupt the panic text even in the middle of a number.
        raw = PANIC.replace(b'15000', b'15\r\nNX769J EARLY panic\r\n000')
        info = pi.decode(raw)
        self.assertEqual(info['sha256'], sha256(raw).hexdigest())
        self.assertEqual(info['ticks'], 15413)
        self.assertEqual(info['peak_site'], 'ticket_wait')
        self.assertEqual(info['callers'][-1], 'a7')
        for site, label in enumerate(pi.SITES):
            peak = 100 if site == 0 or site >= 7 else 14991
            row = PANIC.replace(b',5,2,14991', f',{site},2,{peak}'.encode())
            self.assertEqual(pi.decode(row)['peak_site'], label)
        for bad in (PANIC+PANIC, PANIC[:-4], PANIC.replace(b'nx_pi_ticks', b'nx_wq_ticks'),
                    PANIC.replace(b'625 us', b'800 us'), PANIC.replace(b'802 us', b'803 us'),
                    PANIC.replace(b'213,5', b'212,5'), PANIC.replace(b'213,5', b'213,11'),
                    PANIC.replace(b',5,2,', b',5,4,'), PANIC.replace(b'14991', b'15001'),
                    PANIC.replace(b'4,1,15000', b'4,5,15000')):
            with self.subTest(raw=bad), self.assertRaises(ValueError):
                pi.decode(bad)

    @unittest.skipUnless(XNU, 'set NX769J_XNU_WORK to the prepared 24A446 XNU')
    def test_private_sources(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            pi.stage(Path(XNU), out)
            for name, expected in pi.OUTPUTS.items():
                self.assertEqual(BUILD['digest'](out/(name+'.c')), expected)
                self.assertEqual(BUILD['digest'](Path(XNU)/'osfmk/kern'/(name+'.c')), pi.SOURCES[name])
            with self.assertRaises(FileExistsError):
                pi.stage(Path(XNU), out)

    @unittest.skipUnless(OUT, 'set NX769J_PI_OUT to the timed resident build')
    def test_real_object_pair(self):
        origin = Path(OUT).resolve()
        info = json.loads((origin/'resident-objects.json').read_text())
        tree = Path(info['tree'])
        self.assertIn('pi_timing', info)
        with patch.dict(os.environ, NX769J_PI_TIMING='0'):
            self.assertEqual(BUILD['verify'](tree, origin), origin/'link.filelist')
        with TemporaryDirectory() as directory:
            out = Path(directory).resolve()
            for unit in pi.SOURCES:
                for ext in ('.c', '.o'):
                    shutil.copyfile(origin/(unit+ext), out/(unit+ext))
                detail = json.loads((origin/(unit+'.json')).read_text())
                detail['cmd'] = [v.replace(str(origin)+'/', str(out)+'/') for v in detail['cmd']]
                (out/(unit+'.json')).write_text(json.dumps(detail))
            verify = BUILD['verify_pi']
            verify(tree, out, info)
            with self.assertRaises(ValueError):
                verify(tree, out, dict(info, pi_timing={}))
            for unit in pi.SOURCES:
                for ext in ('.c', '.json', '.o'):
                    path = out/(unit+ext)
                    data = path.read_bytes()
                    if ext == '.json':
                        detail = json.loads(data)
                        detail['cmd'].remove(pi.FLAG)
                        path.write_text(json.dumps(detail))
                    else:
                        path.write_bytes(data + b'x')
                    with self.subTest(unit=unit, ext=ext), self.assertRaises(ValueError):
                        verify(tree, out, info)
                    path.write_bytes(data)
            # Copying the provider over the caller must still fail even
            # when the per-object checksum is recomputed.
            shutil.copyfile(out/'turnstile.o', out/'timeout.o')
            detail = json.loads((out/'timeout.json').read_text())
            detail['sha256'] = BUILD['digest'](out/'timeout.o')
            (out/'timeout.json').write_text(json.dumps(detail))
            with self.assertRaisesRegex(ValueError, 'Unpaired turnstile'):
                verify(tree, out, info)


if __name__ == '__main__':
    unittest.main()
