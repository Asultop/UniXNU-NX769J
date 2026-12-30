"""Check the 24A446 mainline graphics contract without building an image."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import nx769j_nativemetal_mainline as metal
from nx769j_cdc_boot import KernelProgress

IMAGE = runpy.run_path(str(ROOT/'scripts/build-nx769j-resident-image.py'))
OUT = Path(os.environ.get('NX769J_BINDING_ROOT',
                         'D:/Unixnu-build/out' if os.name == 'nt' else '/mnt/d/Unixnu-build/out'))
TB = metal.TB_STACK
RUN = OUT/os.environ.get('NX769J_BINDING_RUN', 'r382-tbstack' if TB else 'r379-tb710')
DEFAULT_WORK = OUT/'nx769j-mainline-6e484f52.r379'
TB_WORK = OUT/'tb-stack/metal'
WORK = Path(os.environ.get('NX769J_MAINLINE_WORK', TB_WORK if TB else DEFAULT_WORK))
PAIR = WORK/'pair'
OTHER = (DEFAULT_WORK if TB else TB_WORK)/'pair'
RECEIPT = 'nx769j-tb710fu-pair.json' if TB else 'nx769j-mainline-pair.json'
OTHER_RECEIPT = 'nx769j-mainline-pair.json' if TB else 'nx769j-tb710fu-pair.json'
LEGACY = OUT/'r272-metal/pair'
HOOKS = (b'_native_legacy_gpu_delivered\0', b'_native_legacy_gpu_bind\0',
         b'_nx769j_gop_client_call\0', b'_nx769j_gop_client_closed\0')


def digest(data):
    return sha256(data).hexdigest()


class ReviewedBinding(unittest.TestCase):
    def test_board_pins_and_receipt(self):
        self.assertIs(IMAGE['TB_STACK'], TB)
        receipt = IMAGE['mainline_record']()
        for key, value in metal.identity(metal.pins()).items():
            self.assertEqual(receipt[key], value)
        for file, key, field in (
            ('storage/Nx769jResidentRoot.cpp', 'MAINLINE_ADDON', 'gpuaddon_sha256'),
            ('drivers/Nx769jStaticTrust.inc', 'MAINLINE_CACHE', 'trustcache_sha256'),
        ):
            code = (ROOT/'package'/file).read_text()
            gated = code.split('#if defined(NX769J_TB_STACK)', 1)[1]
            tb, default = gated.split('#else', 1)
            self.assertIn('NX769J_TB_STACK != 1 || !defined(NX769J_METAL_MAINLINE)', tb)
            branch = tb if TB else default.split('#if defined(NX769J_METAL_MAINLINE)', 1)[1].split('#elif', 1)[0]
            self.assertIn('NX769J_METAL_MAINLINE != 1 || defined(NX769J_METAL_R272)', branch)
            initializer = branch.split('pin[32]', 1)[1].split('}', 1)[0]
            pin = ''.join(re.findall(r'0x([0-9a-f]{2})', initializer))
            self.assertEqual(pin, IMAGE[key])
            self.assertEqual(pin, receipt[field])

    def test_changed_review_receipt_or_abi(self):
        record = IMAGE['mainline_record']
        with tempfile.TemporaryDirectory() as tmp:
            here = Path(tmp)
            (here/'data').mkdir()
            changed = dict(record(), metal_profile='r272')
            for data in (json.dumps(changed).encode(), (ROOT/'scripts/data'/OTHER_RECEIPT).read_bytes()):
                (here/'data'/RECEIPT).write_bytes(data)
                with patch.dict(record.__globals__, HERE=here), self.assertRaisesRegex(ValueError, 'receipt'):
                    record()
        wrong = metal.pins()
        wrong['kernel']['kernel_abi_sha256'] = '0'*64
        with patch.object(metal, 'pins', return_value=wrong), self.assertRaisesRegex(ValueError, 'kernel ABI'):
            record()


@unittest.skipUnless((RUN/'kernel.macho').is_file() and (PAIR/'pair.json').is_file(),
                     'Set NX769J_BINDING_ROOT and NX769J_MAINLINE_WORK to the matching private inputs')
class MainlineBinding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kernel = (RUN/'kernel.macho').read_bytes()
        cls.kernel_info = json.loads((RUN/'kernel.json').read_bytes())
        cls.receipt = json.loads((PAIR/'pair.json').read_bytes())
        # The mainline profile retains the same immutable RAM disk. Check its actual pin
        # even when the package stage has not copied the input yet.
        ramdisk = RUN/'inputs/ramdisk'
        if not ramdisk.exists():
            ramdisk = OUT/'r354-ast/inputs/ramdisk'
        cls.items = {name: (PAIR/name).read_bytes() for name in ('gpuaddon', 'trustcache')}
        cls.items['ramdisk'] = ramdisk.read_bytes()
        cls.record = dict(
            payload_pins={k: digest(cls.items[k]) for k in ('ramdisk', 'gpuaddon')},
            gpuaddon_contract=IMAGE['verify_gpuaddon_payload'](cls.items['gpuaddon']),
            metal_profile=cls.kernel_info['metal_profile'], metal_mainline=cls.receipt, gpu_bo_walk=0)

    def test_kernel_and_signed_pair(self):
        kernel, meta, record = self.kernel, self.kernel_info, self.receipt
        embed = json.loads((RUN/'kernel-embed.json').read_bytes())
        self.assertEqual(len(kernel), meta['candidate_bytes'])
        self.assertEqual(embed['bytes'], len(kernel))
        for expected in (meta['candidate_sha256'], meta['native_sha256'], embed['kernel_sha256']):
            self.assertEqual(digest(kernel), expected)
        self.assertEqual(meta['metal_profile'], 'mainline')
        self.assertEqual(meta['adreno_abi_sha256'], record['kernel_abi_sha256'])
        self.assertEqual(digest((PAIR/'pair.json').read_bytes()), IMAGE['MAINLINE_RECEIPT'])
        self.assertEqual(record, IMAGE['mainline_record']())
        self.assertEqual(digest((WORK/'build/manifest.json').read_bytes()), record['build_manifest_sha256'])
        self.assertEqual(json.loads((RUN/'logs/native-metal.json').read_bytes()), record)
        for name in ('gpuaddon', 'trustcache'):
            payload = self.items[name]
            self.assertEqual(len(payload), record[name + '_bytes'])
            self.assertEqual(digest(payload), record[name + '_sha256'])
            self.assertEqual(kernel.count(sha256(payload).digest()), 1)
        for field in ('plugin_cdhash', 'vktest_cdhash'):
            self.assertEqual(self.items['trustcache'].count(bytes.fromhex(record[field])), 1)
        for key in ('R245_ADDON', 'R245_CACHE', 'R272_ADDON', 'R272_CACHE'):
            self.assertEqual(kernel.count(bytes.fromhex(IMAGE[key])), 0, key)
        self.assertTrue(all(hook in kernel for hook in HOOKS))
        self.assertEqual(self.record['gpuaddon_contract']['entries'], 17)
        clients = set(self.record['gpuaddon_contract']['ui_clients'])
        self.assertTrue({'SpringBoard', 'backboardd', 'Preferences'} <= clients)
        self.assertTrue({name.decode() for name in KernelProgress.ui_services} <= clients)
        self.assertNotIn('*', clients)
        other = json.loads((ROOT/'scripts/data'/OTHER_RECEIPT).read_bytes())
        for key in ('gpuaddon_sha256', 'trustcache_sha256'):
            self.assertNotIn(bytes.fromhex(other[key]), kernel)
        for key in ('plugin_cdhash', 'vktest_cdhash'):
            self.assertNotIn(bytes.fromhex(other[key]), self.items['trustcache'])
        IMAGE['verify_graphics_record'](kernel, self.items, self.record)

    def test_driver_receipts_and_supervised_options(self):
        def log(name):
            return json.loads((RUN/'logs'/name).read_bytes())
        pins = log('mainline.json')
        driver = log('gpu-build.json')
        gop = log('gop-mainline.json')
        obj = log('resident-objects.json')
        self.assertTrue(metal.matches_core(pins['core'], self.receipt['core_revision']))
        link = log('link.json')
        self.assertEqual(link['core_revision'], pins['core'])
        self.assertEqual(link['metal'], self.receipt)
        self.assertEqual(link['kernel'], self.kernel_info['candidate_sha256'])
        # mainline.json records the checkout gitlinks even when the iPadOS
        # workflow independently pins the actual driver and plugin.
        upstream = json.loads((ROOT/'scripts/data/nx769j-nativemetal-mainline.json').read_bytes())
        stock = {'NativeMetal': upstream['nativemetal']['commit'],
                 'Adreno740': upstream['kernel']['adreno740_revision']}
        self.assertEqual({name: pins['components'][name] for name in stock}, stock)
        selected = metal.TB_REVISIONS if TB else stock
        self.assertEqual(selected['NativeMetal'], self.receipt['nativemetal_revision'])
        self.assertEqual(selected['Adreno740'], self.receipt['adreno740_revision'])
        self.assertEqual(pins['components']['GopFramebuffer'], gop['revision'])
        self.assertEqual(driver['adreno740_revision'], self.receipt['adreno740_revision'])
        self.assertEqual(driver['adreno740_abi_sha256'], self.receipt['kernel_abi_sha256'])
        self.assertEqual((driver['metal_profile'], gop['profile']), ('mainline', 'mainline'))
        self.assertTrue(gop['gop_client_close'] and gop['direct'] and driver['presenter_task'])
        self.assertIs(driver['ca_note'], True)
        self.assertIs(self.receipt['ca_note'], True)
        self.assertIn(b'NX769J CA v=1 pid=', self.kernel)
        self.assertFalse(obj['bo_prefix'] or driver['bo_prefix'] or obj['air_seed'] or obj['air_capture'])
        if TB:
            self.assertEqual(driver['tb_stack'], 1)
            self.assertEqual(driver['macro_environment']['NX769J_TB_STACK'], '1')
            self.assertEqual(driver['tb_commit'], 'bf1f2570c52d35c55e71b088f0ab0604bdd43ba5')
            self.assertEqual(driver['pins']['adreno740'], ['drivers/Adreno740', selected['Adreno740']])
            self.assertEqual(driver['kernel_abi'], 2)
            self.assertEqual(driver['kernel_abi_sha256'], self.receipt['kernel_abi_sha256'])
            self.assertIs(driver['tb_bridge'], True)
            self.assertTrue(gop['tb_bridge'] and gop['tb_ubwc'] and driver['tb_ubwc'])
            for group, name, expected in (
                    ('adreno_inputs', 'NativeAdrenoABI.h', self.receipt['kernel_abi_sha256']),
                    ('active_inputs', 'Tb710fuA750Driver.cpp', driver['tb_driver_sha256']),
                    ('object_hashes', 'Tb710fuA750Driver.o', driver['tb_driver_object_sha256']),
                    ('archive', 'libNX769JGpu.a', link['archives']['gpu/libNX769JGpu.a'])):
                self.assertEqual([v for k,v in driver[group].items() if Path(k).name == name], [expected], name)
        else:
            self.assertFalse(driver.get('tb_stack', 0))
        # Exercise the actual prepared command when available. Keep the
        # pre-package check for earlier kernels without prepared inputs.
        saved = RUN/'inputs/inputs.json'
        if TB or saved.is_file():
            options = json.loads(saved.read_bytes())
            cmd = (RUN/'inputs/cmdline').read_bytes()
            self.assertEqual(cmd, options['command'].encode() + b'\0')
            for key in ('gpuaddon', 'trustcache'):
                self.assertEqual(digest((RUN/'inputs'/key).read_bytes()), digest(self.items[key]))
            self.assertEqual(options['metal_mainline'], self.receipt)
            self.assertEqual(options['gpuaddon_contract'], self.record['gpuaddon_contract'])
            if TB:
                for option in ('display_delta', 'display_writer', 'cp_irq', 'tb_ubwc'):
                    self.assertIs(options[option], True)
                with self.assertRaisesRegex(ValueError, 'TB710FU A750'):
                    IMAGE['check_graphics_options'](self.kernel, 'smp=1', 'mainline', False, False, False)
            IMAGE['verify_graphics_record'](self.kernel, dict(self.items, cmdline=cmd), options)
            return
        cmd = b'nx769j-gpu-display-vote=1 nx769j-pmic-ro=1 nx769j-bringup=pack smp=1 nx-hfs-16=1\0'
        options = dict(self.record, hfs_mode=obj['hfs_mode'], root_identity=obj['root_identity'],
                       app_namespace=self.kernel_info['app_namespace'], fan_auto=True,
                       local_power_estimate=True, gpu_display_vote=True)
        IMAGE['verify_graphics_record'](self.kernel, dict(self.items, cmdline=cmd), options)

    def test_corrupted_members_or_mixed_pair(self):
        for key in ('trustcache', 'gpuaddon'):
            data = self.items[key]
            corrupt = bytes([data[0] ^ 1]) + data[1:]
            with self.subTest(member=key), self.assertRaises(ValueError):
                IMAGE['verify_resident_cache'](self.kernel, {**self.items, key: corrupt})

    @unittest.skipUnless((OTHER/'pair.json').is_file(), 'Provide the other signed NativeMetal pair')
    def test_reject_cross_stack_substitution(self):
        foreign = {name: (OTHER/name).read_bytes() for name in ('gpuaddon', 'trustcache')}
        receipt = json.loads((OTHER/'pair.json').read_bytes())
        self.assertEqual(receipt, json.loads((ROOT/'scripts/data'/OTHER_RECEIPT).read_bytes()))
        for name, data in foreign.items():
            self.assertEqual(digest(data), receipt[name + '_sha256'])
            with self.subTest(member=name), self.assertRaises(ValueError):
                IMAGE['verify_resident_cache'](self.kernel, {**self.items, name: data})
        with self.assertRaises(ValueError):
            IMAGE['verify_resident_cache'](self.kernel, {**self.items, **foreign})
        with self.assertRaisesRegex(ValueError, 'mainline profile mismatch'):
            IMAGE['verify_graphics_record'](self.kernel, self.items, dict(self.record, metal_mainline=receipt))

    def test_duplicate_missing_and_legacy_pins(self):
        check = IMAGE['verify_resident_cache']
        for key in ('MAINLINE_ADDON', 'MAINLINE_CACHE', 'R272_ADDON', 'R272_CACHE'):
            pin = bytes.fromhex(IMAGE[key])
            with self.subTest(duplicate=key), self.assertRaises(ValueError):
                check(self.kernel + pin, self.items)
            if key.startswith('MAINLINE'):
                with self.subTest(missing=key), self.assertRaises(ValueError):
                    check(self.kernel.replace(pin, bytes(32)), self.items)
        for hook in HOOKS:
            with self.subTest(missing=hook), self.assertRaisesRegex(ValueError, 'handoff'):
                check(self.kernel.replace(hook, bytes(len(hook))), self.items)

    def test_reject_profile_and_receipt_substitution(self):
        for changed in ({'metal_profile': 'r272'}, {'metal_profile': None}, {'gpu_bo_walk': 1},
                        {'metal_mainline': None}, {'metal_mainline': dict(self.receipt, plugin_cdhash='0'*40)},
                        {'payload_pins': {}}, {'gpuaddon_contract': {}}):
            with self.subTest(field=next(iter(changed))), self.assertRaises(ValueError):
                IMAGE['verify_graphics_record'](self.kernel, self.items, dict(self.record, **changed))

    @unittest.skipUnless((LEGACY/'gpuaddon').is_file(), 'provide the R272 pair for the negative control')
    def test_reject_relabelled_r272(self):
        items = dict(self.items)
        for key in ('gpuaddon', 'trustcache'):
            items[key] = (LEGACY/key).read_bytes()
            with self.subTest(substitution=key), self.assertRaises(ValueError):
                IMAGE['verify_resident_cache'](self.kernel, {**self.items, key: items[key]})
        # Also give the old addon its matching kernel and cache. The metadata
        # validator must still refuse to present this combination as mainline.
        old_kernel = (OUT/'r354-ast/kernel.macho').read_bytes()
        old = dict(self.record, payload_pins=IMAGE['verify_payload_pins'](old_kernel, items),
                   gpuaddon_contract=IMAGE['verify_gpuaddon_payload'](items['gpuaddon']))
        IMAGE['verify_resident_cache'](old_kernel, items)
        with self.assertRaisesRegex(ValueError, 'mainline profile mismatch'):
            IMAGE['verify_graphics_record'](old_kernel, items, old)


if __name__ == '__main__':
    unittest.main()
