"""Check the boundaries of the optional resident object and archive selection."""
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

M = runpy.run_path(str(Path(__file__).with_name('build-nx769j-resident-objects.py')))


class ResidentObjects(unittest.TestCase):
    def test_union_ownership(self):
        check = M['check_union_ownership']
        vfs = self.root/'bsd/vfs/vfs_syscalls.c'
        mount = self.root/'bsd/kern/kern_exec.c'
        vfs.parent.mkdir(parents=True)
        mount.parent.mkdir(parents=True)
        callback = ('checkdirs_callback(proc_t p, void * arg)\n'
                    'if (p == kernproc) {\n'
                    'if (fdp->fd_cdir == olddp && rootvnode == olddp) { fdp->fd_cdir = newdp; }\n'
                    'return PROC_RETURNED; }\nif (vnode_ref(newdp) == 0) {}')
        vfs.write_text(callback)
        mount.write_text('error = mount(p, &request, &result);')
        check(self.root)
        for text in ('int root_ref_balanced = 0;', 'vnode_ref(original_os_root);'):
            mount.write_text(text)
            with self.assertRaisesRegex(ValueError, 'Duplicate compensation'):
                check(self.root)
        mount.write_text('')
        vfs.write_text(callback.replace('p == kernproc', 'p == initproc'))
        with self.assertRaisesRegex(ValueError, 'Missing borrowed'):
            check(self.root)

    def test_mainline_does_not_link_legacy_bo_prefix(self):
        profile = dict(UNIXNU_IPSW_BUILD='24A446', NX769J_METAL_PROFILE='mainline',
                       XNU_RESIDENT_IO='1', XNU_RESIDENT_DRIVERS='1', NX769J_RESIDENT_DIRECT='1',
                       NX769J_ORDERLY_EDL='1', NX769J_GPU_CACHE_RANGES='0', NX769J_GPU_BO_PREFIX='0')
        self.assertFalse(M['bo_prefix_enabled'](profile))
        with self.assertRaises(ValueError):
            M['bo_prefix_enabled'](dict(profile, NX769J_GPU_BO_PREFIX='1', NX769J_GPU_CACHE_RANGES='1'))

    def test_paired_symbolication_sources(self):
        sources = [self.root / f for f in ('bsd/kern/kern_exec.c', 'bsd/dev/arm/systemcalls.c')]
        for file in sources:
            file.parent.mkdir(parents=True)
        for mask in range(4):
            for i, file in enumerate(sources):
                file.write_text('nx769j_symbol_return(' if mask & (1 << i) else 'unchanged')
            if mask in (0, 3):
                self.assertIs(M['symbol_io_sources'](self.root), bool(mask))
            else:
                with self.assertRaisesRegex(ValueError, 'Mismatched'):
                    M['symbol_io_sources'](self.root)

    def test_widget_repair_selection(self):
        select = M['READER']['widget_options']
        cfg = dict(UNIXNU_IPSW_BUILD='24A446', NX769J_WIDGET_LS_PERSIST='1',
                   XNU_RESIDENT_IO='1', XNU_RESIDENT_DRIVERS='1', NX769J_ORDERLY_EDL='1',
                   NX769J_HFS_16G='1', NX769J_HFS_BV4='1', NX769J_ROOT_IDENTITY='3',
                   NX769J_APFS_APP_ALIAS='1')
        self.assertEqual(select(cfg), (False, 3))
        with self.assertRaises(ValueError):
            select(cfg, True)
        for key in cfg:
            with self.subTest(key=key), self.assertRaises(ValueError):
                select(dict(cfg, **{key: '2' if key == 'NX769J_WIDGET_LS_PERSIST' else '0'}))
        for flag in ('HFS_SHADOW', 'HFS_SHADOW_GROW', 'HFS_SHADOW_PACK', 'HFS_SESSION_TRIAL',
                     'CALENDAR_CACHE', 'WIDGET_REFRESH', 'WIDGET_LS_SHADOW', 'AIR_SEED', 'AIR_CAPTURE',
                     'HFS_LS_ARCHIVE', 'HFS_BV4_PROBE', 'HFS_EXPLICIT_D', 'HFS_PERSONA_ARCHIVE'):
            with self.subTest(option=flag), self.assertRaises(ValueError):
                select(dict(cfg, **{'NX769J_' + flag: '1'}))

    def test_shadow_grow_and_production_projection(self):
        check=M['READER']['HFS']['bv4_enabled']
        select=M['READER']['widget_options']
        cfg=dict(XNU_RESIDENT_IO='1', NX769J_HFS_SHADOW='1', NX769J_HFS_BV4='1',
                 NX769J_APFS_APP_ALIAS='1', NX769J_ROOT_IDENTITY='3', NX769J_HFS_SHADOW_GROW='1')
        self.assertTrue(check(cfg))
        self.assertEqual(select(cfg),(False,3))
        trial = dict(cfg, NX769J_ROOT_IDENTITY='1', NX769J_WIDGET_LS_SHADOW='1')
        self.assertTrue(check(trial))
        self.assertEqual(select(trial),(True,1))
        packed = dict(trial, NX769J_HFS_SHADOW_PACK='1')
        self.assertTrue(check(packed))
        refresh = dict(packed,NX769J_WIDGET_REFRESH='1')
        self.assertEqual(select(refresh),(True,1))
        for key,val in (('NX769J_WIDGET_LS_SHADOW','0'),('NX769J_HFS_SHADOW_GROW','0'),
                        ('NX769J_CALENDAR_CACHE','1'),('NX769J_WIDGET_REFRESH','2'),
                        ('NX769J_HFS_16G','1'),('NX769J_HFS_SHADOW','0')):
            with self.assertRaises(ValueError):
                select(dict(refresh,**{key:val}))
        for bad in (dict(packed,NX769J_HFS_SHADOW_GROW='0'),
                    dict(packed,NX769J_HFS_SHADOW='0',NX769J_HFS_16G='1'),
                    dict(packed,NX769J_HFS_SHADOW_PACK='2')):
            with self.assertRaises(ValueError):
                check(bad)
        for key in ('NX769J_HFS_16G','NX769J_WIDGET_LS_SHADOW','NX769J_CALENDAR_CACHE',
                    'NX769J_HFS_LS_REBUILD','NX769J_HFS_BV4_PROBE','NX769J_LS_R281_SLOT'):
            with self.assertRaises(ValueError):
                check(dict(cfg, **{key:'1'}))
        for key in ('XNU_RESIDENT_IO','NX769J_HFS_SHADOW','NX769J_HFS_BV4','NX769J_APFS_APP_ALIAS'):
            with self.assertRaises(ValueError):
                check(dict(cfg, **{key:'0'}))
        for shadow in ('0','1'):
            physical=dict(cfg,NX769J_HFS_16G='1',NX769J_HFS_SHADOW_GROW='0', NX769J_HFS_SHADOW=shadow)
            self.assertEqual(select(physical),(False,3))
            with self.assertRaises(ValueError):
                select(dict(physical,NX769J_WIDGET_LS_SHADOW='1'))

    def test_widget_options(self):
        select=M['READER']['widget_options']
        cfg=dict(XNU_RESIDENT_IO='1', NX769J_HFS_SHADOW='1', NX769J_HFS_BV4='1',
                 NX769J_APFS_APP_ALIAS='1', NX769J_WIDGET_LS_SHADOW='1', NX769J_ROOT_IDENTITY='1')
        self.assertEqual(select({}),(False,0))
        self.assertEqual(select(cfg),(True,1))
        self.assertEqual(select(dict(cfg, NX769J_WIDGET_LS_SHADOW='0', NX769J_ROOT_IDENTITY='2')),(False,2))
        for item in ('NX769J_HFS_16G','NX769J_HFS_BV4_PROBE','NX769J_CALENDAR_CACHE','NX769J_HFS_LS_ARCHIVE',
                     'NX769J_HFS_LS_REBUILD','NX769J_HFS_PERSONA_ARCHIVE','NX769J_LS_R281_SLOT',
                     'NX769J_HFS_EXPLICIT_D','NX769J_HFS_SESSION_TRIAL'):
            with self.assertRaises(ValueError):
                select(dict(cfg,**{item:'1'}))
        for item in ('XNU_RESIDENT_IO','NX769J_APFS_APP_ALIAS','NX769J_HFS_SHADOW','NX769J_HFS_BV4',
                     'NX769J_ROOT_IDENTITY'):
            with self.assertRaises(ValueError):
                select(dict(cfg,**{item:'0'}))
        with self.assertRaises(ValueError):
            select(cfg,True)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_unique_baseline(self):
        names = [v + '.o' for v in M['UNITS']]
        self.assertEqual(len(M['indices'](names)), 11)
        self.assertIn('vfs_syscalls', M['indices'](names))
        for other in (names[:-1], names + ['other/' + names[0]]):
            with self.assertRaises(ValueError):
                M['indices'](other)

    @patch.dict(os.environ, UNIXNU_IPSW_BUILD='24A446', UNIXNU_XNU_ARCH='arm64e',
                UNIXNU_IOS_VERSION='27.0', NX769J_CS_PIPELINE='0', NX769J_RESIDENT_SHA2='0',
                NX769J_CLUTCH_SLICES='0', NX769J_PI_TIMING='0')
    def test_recipe(self):
        for unit, folder in M['EXTRA'].items():
            source = self.root / folder / (unit + '.c')
            original = str(self.root / 'stock' / folder / source.name)
            obj = self.root / (unit + '.o')
            args = ['cc', '--target=arm64e-apple-ios27.0', '-D', 'NX769J_RESIDENT_IO=1',
                    original, '-o', 'old.o']
            rec = dict(file=original, arguments=args)
            if unit == 'sched_clutch':
                # With slices disabled the scheduler must use its stock source.
                with self.assertRaisesRegex(ValueError, 'Unexpected private scheduler unit'):
                    M['compile_command'](rec, source, obj)
                source = Path(original)
            cmd = M['compile_command'](rec, source, obj)
            self.assertEqual(cmd[cmd.index('-o') + 1], str(obj))
            self.assertIn(str(source), cmd)
            self.assertEqual(cmd.count(original), int(unit == 'sched_clutch'))
            self.assertEqual('-DNX769J_CS_POOL=1' in cmd, unit == 'ubc_subr')
            self.assertNotIn('-DNX769J_CS_PIPELINE=1', cmd)
            with patch.dict(os.environ, NX769J_CS_PIPELINE='1'):
                if unit == 'ubc_subr':
                    source.parent.mkdir(parents=True, exist_ok=True)
                    source.write_text('not patched')
                    with self.assertRaises(ValueError):
                        M['compile_command'](rec, source, obj)
                    source.write_text('NX769J CSPIPE chunks=')
                selected = M['compile_command'](rec, source, obj)
                self.assertEqual('-DNX769J_CS_PIPELINE=1' in selected, unit == 'ubc_subr')
                if unit == 'ubc_subr':
                    with patch.dict(os.environ, NX769J_RESIDENT_SHA2='1'):
                        with self.assertRaises(ValueError):
                            M['compile_command'](rec, source, obj)
                        source.write_text('NX769J CSPIPE chunks=\n#include "Nx769jResidentSha2.inc"')
                        self.assertIn('-DNX769J_RESIDENT_SHA2=1', M['compile_command'](rec, source, obj))
            if unit == 'ubc_subr':
                for opt in ('1','2'):
                    with patch.dict(os.environ, NX769J_RESIDENT_SHA2=opt), self.assertRaises(ValueError):
                        M['compile_command'](rec, source, obj)
            for extra in (['-o', 'bad.o'], ['-MMD'], ['-DNX769J_HFS_16G=1'],
                          ['-D', 'NX769J_CS_POOL=0'], ['-DNX769J_CALENDAR_CACHE=1'],
                          ['-DNX769J_RESIDENT_SHA2=0']):
                with self.assertRaises(ValueError):
                    M['compile_command'](dict(rec, arguments=args+extra), source, obj)

    def test_receipt(self):
        root = self.root
        names = [root / (u + '.o') for u in M['UNITS']] + [root / 'carry.o']
        for name in names:
            name.write_text(name.stem)
        listing = root / 'link.filelist'
        listing.write_text(''.join(str(v) + '\n' for v in names))
        digest = M['digest']
        (root / 'resident-objects.json').write_text(json.dumps(dict(
            tree=str(root), filelist_sha256=digest(listing), union_root=True,
            objects={p.stem: digest(p) for p in names[:-1]},
            inherited={str(len(names)-1): digest(names[-1])})))
        self.assertEqual(M['verify'](root, root), listing)
        receipt = root / 'resident-objects.json'
        valid = json.loads(receipt.read_text())
        receipt.write_text(json.dumps(dict(valid, orderly_edl=True, union_root=False)))
        with self.assertRaisesRegex(ValueError, 'union-root'):
            M['verify'](root, root)
        receipt.write_text(json.dumps(valid))
        with self.assertRaises(ValueError):
            M['verify'](root.parent, root)
        for name in (names[0], names[-1], listing):
            saved = name.read_bytes()
            name.write_bytes(saved + b'x')
            with self.assertRaises(ValueError):
                M['verify'](root, root)
            name.write_bytes(saved)

    def test_volumes(self):
        root = self.root
        ufs = root / 'ufs'
        apfs = ufs / 'resident-apfs'
        apfs.mkdir(parents=True)
        archive = apfs / 'libNX769JApfs.a'
        archive.write_bytes(b'fixture')
        (apfs / 'apfs.json').write_text(json.dumps(dict(
            NX769J_CS_POOL=1, NX769J_APFS_APP_ALIAS=1, archive_sha256=M['digest'](archive))))
        modes = ('shadow', 'shadow-16g', 'persistent-16g')
        for expected in modes:
            (root / 'resident-objects.json').write_text(json.dumps({'hfs_mode': expected}))
            for actual in modes:
                symbols = ('_nx769j_hfs_shadow_active' if actual.startswith('shadow') else
                           '_nx769j_hfs_physical_active\n_nx769j_hfs_16g_active')
                (ufs / 'libShengUfs.a').write_bytes(
                    b'nx-hfs-16\0NX769J HFSX 16GiB admitted' if actual.endswith('-16g') else b'')
                with patch('subprocess.check_output', return_value=symbols):
                    if actual == expected:
                        self.assertEqual(M['verify_storage'](root), ufs)
                        with patch('subprocess.check_output', return_value=symbols+'\n_nx769j_sha256_compress'):
                            with self.assertRaises(ValueError):
                                M['verify_storage'](root)
                    else:
                        with self.assertRaises(ValueError):
                            M['verify_storage'](root)
        archive.write_bytes(b'wrong')
        with self.assertRaises(ValueError):
            M['verify_storage'](root)


if __name__ == '__main__':
    unittest.main()
