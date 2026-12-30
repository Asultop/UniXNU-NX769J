"""Regression checks for the resident 24A446 mount and boot arguments."""
from pathlib import Path
import runpy
import struct
import unittest

build = runpy.run_path(str(Path(__file__).with_name('build-nx769j-resident-image.py')))


class ResidentStorage(unittest.TestCase):
    def test_directory_child_attribute(self):
        tool=runpy.run_path(str(Path(__file__).with_name('build-nx769j-resident-apfs.py')))
        import subprocess
        repo=Path(__file__).resolve().parents[1]/'3rds/nx789j-hakios-ios26'
        source=subprocess.check_output(['git','-C',str(repo),'show',tool['REV']+':'+tool['RAMFS']],text=True)
        staged=tool['ramfs_directory_attributes'](source)
        start=staged.index('ramfs_getattr(struct vnop_getattr_args *ap)')
        body=staged[start:staged.index('ramfs_setattr(',start)]
        count=body.index('VATTR_RETURN(vap, va_nchildren, node->rn_nentries);')
        self.assertLess(body.index('lck_mtx_lock(&rm->rm_lock)'),count)
        self.assertLess(count,body.index('lck_mtx_unlock(&rm->rm_lock)'))
        self.assertIn('if (node->rn_type == VDIR)',body[:count])
        with self.assertRaises(ValueError):tool['ramfs_directory_attributes']('changed source')

    def setUp(self):
        self.blob = bytearray(256)
        self.segments = [(0, 256, 0, 256, 3)]
        self.symbols = {b'_maxvfsslots': [0], b'_vfstbllist': [8],
                        b'_vfs_opv_descs': [104], b'_ramfs_vfsops': [176],
                        b'_ramfs_vnodeop_opv_desc': [192]}
        struct.pack_into('<I', self.blob, 0, 1)
        struct.pack_into('<Q16sI', self.blob, 8, 176 | (2 << 51), b'ramfs', 0x72616d66)
        struct.pack_into('<QQQ', self.blob, 104, 160, 192 | (1 << 51), 0)

    def check(self):
        build['verify_ramfs_registration'](self.blob, self.segments, self.symbols)

    def test_threaded_pointers(self):
        self.check()

    def test_linked_but_unregistered(self):
        for offset in (8, 16, 32, 104, 112):
            with self.subTest(offset=offset):
                saved = self.blob[offset]
                self.blob[offset] = 0
                with self.assertRaises(ValueError):
                    self.check()
                self.blob[offset] = saved

    def test_short_table(self):
        self.segments[0] = (0, 256, 0, 110, 3)
        with self.assertRaises(ValueError):
            self.check()

    def test_pack_bringup_profile(self):
        command,storage=build['storage_profile']('ro',b'_nx769j_owner_prepare\0_nx769j_owner_validate_apfs\0_nx769j_owner_transfer\0','pack')
        self.assertIn('nx769j-bringup=pack',command)
        self.assertNotIn('nx769j-bringup=gpu',command)
        self.assertIn('nx-owner-disk=1',command)
        self.assertIn('OwnerData ro',storage)
        with self.assertRaises(ValueError):build['storage_profile']('off',b'','bad profile')

    def test_memory_check_is_explicit_and_preserves_storage(self):
        kernel=b'_nx769j_owner_prepare\0_nx769j_owner_validate_apfs\0_nx769j_owner_transfer\0'
        for mode in ('off','ro','rw'):
            normal,storage=build['storage_profile'](mode,kernel,'pack')
            diagnostic,checked_storage=build['storage_profile'](mode,kernel,'pack',True)
            self.assertNotIn('nx769j-memory-check=',normal)
            self.assertEqual(diagnostic.replace(' nx769j-memory-check=1',''),normal)
            self.assertEqual(checked_storage,storage)
            self.assertEqual(diagnostic.count('nx769j-memory-check=1'),1)

    def test_resident_smp_keeps_observer_and_votes_disabled(self):
        command,storage=build['storage_profile']('off',b'','pack',False,True)
        self.assertIn('cpumask=0xfd',command.split())
        self.assertIn('smp=1',command.split())
        self.assertIn('nx769j-epss=0',command.split())
        self.assertIn('nx769j-gpu-display-vote=0',command.split())
        self.assertNotIn('cpumask=4',command.split())
        self.assertNotIn('nx769j-memory-check=1',command.split())

    def test_epss_cap_requires_seven_core_profile(self):
        with self.assertRaises(ValueError):build['storage_profile']('off',b'','pack',False,False,1200000)
        with self.assertRaises(ValueError):build['storage_profile']('off',b'','pack',False,True,2000000)
        command,_=build['storage_profile']('off',b'','pack',False,True,1200000)
        self.assertIn('nx769j-epss-cap-khz=1200000',command.split())
        self.assertIn('nx769j-epss=0',command.split())

    def test_compressor_budget_replaces_the_default_argument(self):
        command, _ = build['storage_profile']('off', b'', compressor_pages=262144)
        budgets = [arg for arg in command.split() if arg.startswith('vm_compression_limit=')]
        self.assertEqual(budgets, ['vm_compression_limit=262144'])
        with self.assertRaisesRegex(ValueError, 'invalid resident compressor page limit'):
            build['storage_profile']('off', b'', compressor_pages=0)

    def test_driver_pack_adt_slot(self):
        fixture=runpy.run_path(str(Path(__file__).with_name('test_nx769j_adt.py')))
        memory=fixture['node']({'name':b'memory-map\0','TrustCache':bytes(16),
                                'PackedRAMDisk':bytes(16),'GpuAddon':bytes(16)})
        chosen=fixture['node']({'name':b'chosen\0'},[memory])
        root=fixture['node']({'name':b'device-tree\0'},[chosen])
        patched=build['add_driver_pack_slot'](root)
        parsed=build['ADT_PATCH']['parse_adt'](patched)
        mm=[n for n in parsed['children'][0]['children']
            if n['property_map'].get('name')==(11,b'memory-map\0')][0]
        self.assertEqual(mm['property_map']['DriverPack'],(16,bytes(16)))
        self.assertEqual(build['add_driver_pack_slot'](patched),patched)
        slot=[row for row in mm['properties'] if row[0]==b'DriverPack'][0]
        bad=bytearray(patched); bad[slot[2]]=1
        with self.assertRaises(ValueError):
            build['add_driver_pack_slot'](bytes(bad))

    def test_volatile_desktop(self):
        args = build['COMMAND'].split()
        self.assertLess(len(build['COMMAND'].encode()), 1024)
        for item in ('nx769j-ufs-ro=1', 'nx769j-root=1', 'data-persist=0',
                     'sheng-data-persist=0', 'owner-staged-apps=1', 'owner-dataprotect=1',
                     'nx-sa=1', 'nx-data=1', 'sheng-gpu-addon=1', 'offline-key-events=1',
                     'vm_compression_limit=524288'):
            self.assertEqual([s for s in args if s.split('=')[0] == item.split('=')[0]], [item])
        self.assertFalse(set(args) & {'staged-apps=1', 'sheng-staged-apps=1', 'nx769j-data-init=1'})


if __name__ == '__main__':
    unittest.main()
