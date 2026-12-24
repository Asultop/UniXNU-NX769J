#!/usr/bin/env python3
"""Host checks for resident desktop prerequisites learned on main."""
import runpy
import struct
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT / 'scripts/build-nx769j-resident-image.py'))


def addon(entries):
    body = bytearray()
    for name, data in entries:
        name = name.encode() + b'\0'
        packed = zlib.compress(data, 9)
        body += struct.pack('<IIQQ', len(name), 0o644, len(data), len(packed))
        body += name + bytes(-len(name) % 8)
        body += packed + bytes(-len(packed) % 8)
    return b'NGPUADD2' + struct.pack('<IIQ', len(entries), 0, 24 + len(body)) + body


class ResidentPrereqTest(unittest.TestCase):
    def test_current_series_keeps_4k_and_dyld_repairs(self):
        arch = (ROOT / 'patches/xnu/series').read_text()
        device = (ROOT / 'patches/xnu-12377/series').read_text()
        self.assertIn('native-4k-user-abi.patch', arch)
        self.assertIn('nx769j-native-4k-page-shift.patch', arch)
        self.assertIn('nx769j-resident-4k-shared-region.patch', arch)
        self.assertIn('nx769j-resident-dyld-slide.patch', arch)
        self.assertIn('nx769j-dyld-pager.patch', device)
        pac = (ROOT / 'patches/xnu-12377/nx769j-resident-dyld-pac-mode.patch').read_text()
        self.assertIn('srp_sign_ptrs', pac)
        self.assertIn('dyld_sign_ptrs', pac)
        self.assertIn('sign_ptrs && si->si_ptrauth', pac)
        self.assertIn('nx769j-resident-dyld-pac-mode.patch', device)
        self.assertIn('nx769j-resident-persona.patch', device)
        self.assertGreater(device.splitlines().index('nx769j-resident-persona.patch'),
                           device.splitlines().index('nx769j-resident-csops-entitlements.patch'))
        self.assertIn('nx769j-resident-fullpath.patch', device)
        self.assertGreater(device.splitlines().index('nx769j-resident-fullpath.patch'),
                           device.splitlines().index('nx769j-resident-persona.patch'))
        self.assertIn('nx769j-resident-hid-map.patch', device)
        self.assertGreater(device.splitlines().index('nx769j-resident-hid-map.patch'),
                           device.splitlines().index('nx769j-resident-fullpath.patch'))
        fullpath = (ROOT / 'patches/xnu-12377/nx769j-resident-fullpath.patch').read_text()
        self.assertIn('ATTR_CMN_FULLPATH', fullpath)
        self.assertIn('ATTR_CMN_DATA_PROTECT_FLAGS', fullpath)

    def test_nx789j_style_system_symlinks_are_followed(self):
        series = (ROOT / 'patches/xnu-12377/series').read_text().splitlines()
        self.assertLess(series.index('nx769j-desktop.patch'),
                        series.index('nx769j-app-follow.patch'))
        self.assertLess(series.index('nx769j-app-follow.patch'),
                        series.index('nx769j-ios27-runtime.patch'))
        patch = (ROOT / 'patches/xnu-12377/nx769j-app-follow.patch').read_text()
        self.assertIn('+\tint error = vnode_lookup(path, 0, &vp, ctx);', patch)
        self.assertIn('-\tint error = vnode_lookup(path, VNODE_LOOKUP_NOFOLLOW_ANY, &vp, ctx);', patch)

    def test_native_metal_clients_are_required(self):
        names = [
            'addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal',
            'addons/NativeAdrenoMetal.bundle/Info.plist',
            'addons/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources',
            'addons/NativeAdrenoMetal.manifest',
            'addons/NativeAdrenoMetal.clients',
        ]
        entries = [(name, b'x') for name in names]
        entries[-2] = (names[-2], b'format NGPUADD2\nbackend NativeMetalV2\nabi 2\n')
        entries[-1] = (names[-1], b'backboardd\nSpringBoard\nPreferences\n')
        report = BUILD['verify_gpuaddon_payload'](addon(entries))
        self.assertTrue(report['native_metal'])
        self.assertEqual(report['entries'], 5)

    def test_probe_only_addon_is_rejected_before_flash(self):
        names = [
            'addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal',
            'addons/NativeAdrenoMetal.bundle/Info.plist',
            'addons/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources',
            'addons/NativeAdrenoMetal.manifest',
            'addons/NativeAdrenoMetal.clients',
        ]
        entries = [(name, b'x') for name in names]
        entries[-2] = (names[-2], b'format NGPUADD2\nbackend NativeMetalV2\nabi 2\n')
        entries[-1] = (names[-1], b'vktest\n')
        with self.assertRaises(ValueError):
            BUILD['verify_gpuaddon_payload'](addon(entries))

    def test_main_ui_overlay_owner_job_is_packed(self):
        source = (ROOT / 'scripts/make-nx769j-gpu-addon.py').read_text()
        self.assertIn('org.blu-sharky.adrenoprobed.plist', source)
        mount = (ROOT / 'patches/xnu/zzy-native-gpu-addon-mount.patch').read_text()
        self.assertIn('LaunchDaemons', mount)
        self.assertIn('org.unixnu.nx769j.vktest.plist', mount)
        self.assertIn('nx769j-resident-gpu-daemon-path.patch', (ROOT / 'patches/xnu-12377/series').read_text())

    def test_dual_entry_verifier_requires_xnup_prefix_support(self):
        verify = BUILD['BOOT']['verify_dual_entry']
        # ARM64 instructions matching firmware/power-on/entry.c validate_abl():
        # movz w10, #0x4e58; movk w10, #0x5055, lsl #16; movz w11, #0xf825; movk w11, #0x315d, lsl #16; str x0, [x1, #0xa0]
        good_insns = struct.pack(
            '<5I',
            0x52800000 | (0x4e58 << 5) | 10,
            0x72a00000 | (0x5055 << 5) | 10,
            0x52800000 | (0xf825 << 5) | 11,
            0x72a00000 | (0x315d << 5) | 11,
            0xf9000000 | (20 << 10) | (1 << 5) | 0,
        )
        good_entry = good_insns + b'linux,initrd-start\0'
        verify(good_entry)
        # Old non-dual-boot entry (missing XNUP prefix handler) must be rejected.
        bad_entry = struct.pack('<4I', 0xd503201f, 0xd503201f, 0xd503201f, 0xd65f03c0) + b'linux,initrd-start\0'
        with self.assertRaises(ValueError):
            verify(bad_entry)

    def test_resident_seed_pin_matches_r190_dbr_and_verifier_catches_mismatch(self):
        import hashlib, re
        src = (ROOT / 'package/storage/Nx769jResidentRoot.cpp').read_text()
        m = re.search(r'nx769j_resident_seed_bytes.*?pin\[32\]\s*=\s*\{([^}]+)\}', src, re.S)
        self.assertIsNotNone(m)
        pin_bytes = bytes(int(tok.strip(), 16) for tok in m.group(1).split(',') if tok.strip())
        self.assertEqual(
            pin_bytes.hex(),
            '616df8f8079277cdac6b1784a6e6d949afeb7838f1f1fb6f6146f57a25aae8fe',
        )
        ramdisk = b'DBRDISK1-test-seed'
        gpuaddon = b'NGPUADD2-test-addon'
        good_kernel = b'\0' * 32 + hashlib.sha256(ramdisk).digest() + b'\0' * 16 + hashlib.sha256(gpuaddon).digest()
        pins = BUILD['verify_payload_pins'](good_kernel, {'ramdisk': ramdisk, 'gpuaddon': gpuaddon})
        self.assertEqual(pins['ramdisk'], hashlib.sha256(ramdisk).hexdigest())
        self.assertEqual(pins['gpuaddon'], hashlib.sha256(gpuaddon).hexdigest())
        with self.assertRaises(ValueError):
            BUILD['verify_payload_pins'](good_kernel, {'ramdisk': b'wrong-seed', 'gpuaddon': gpuaddon})

    def test_ownerdata_uuid_is_distinct_from_ramfs_seed(self):
        seed = (ROOT / 'package/storage/Nx769jResidentSeed.inc').read_text()
        self.assertIn('nx_owner_uuid[16]={0x8b,0x08,0xa1,0x37,0x29,0x02,0x40,0xd5,', seed)
        self.assertIn('0x8d,0xc1,0x44,0xb8,0xf5,0x70,0xab,0xb8}', seed)
        self.assertIn('memcmp(s->vol.volume_uuid,nx_owner_uuid,16)', seed)
        self.assertIn('memcmp(s->vol.volume_uuid,nx_data_uuid,16)', seed)
        self.assertNotIn('volume_uuid,nx_data_uuid,16);\n    printf("NX769J OwnerData', seed)
        defconfig = (ROOT / 'configs/nx769j_ios27_resident_defconfig').read_text()
        self.assertIn('CONFIG_XNU_OWNER_DATA_VOLUME_UUID="8B08A137-2902-40D5-8DC1-44B8F570ABB8"',
                      defconfig)

    def test_resident_loader_donates_the_14g_high_span(self):
        loader = (ROOT / 'firmware/xnup/ResidentLoader.c').read_text()
        adapter = (ROOT / 'package/drivers/Nx769jMemoryAdapter.cpp').read_text()
        command = BUILD['COMMAND']
        self.assertIn('{0x880000000ULL, 0x02F700000ULL}', loader)
        self.assertIn('{0xA00000000ULL, 0x200000000ULL}', loader)
        self.assertIn('const UINTN span = 0x380000000ULL;', loader)
        self.assertIn('banks=4 span=14GiB outside=64MiB', loader)
        self.assertNotIn('backing=0x8c0000000ULL', loader)
        self.assertNotIn('2ULL << 30', loader)
        self.assertIn('p.span==0x380000000ULL', adapter)
        self.assertIn('p.actual>p.span', adapter)
        self.assertIn('a->main_excluded_bytes=p.span-p.actual', adapter)
        self.assertIn('vm_compression_limit=524288', command)
        self.assertLess(len(command.encode()), 1024)

    def test_resident_present_keeps_gpu_target_copy(self):
        presenter = (ROOT / 'package/display/Nx769jResidentPresenter.cpp').read_text()
        adapter = (ROOT / 'package/drivers/Nx769jDisplayAdapter.cpp').read_text()
        self.assertIn('nx769j_gc_target()', presenter)
        self.assertIn('output->getBytesNoCopy()', presenter)
        self.assertIn('NX769J PRESENT offers=', presenter)
        self.assertIn('NX769J DIRECT latch slot=0 confirmed=', presenter)
        self.assertIn('probeDirectLatch(0)', presenter)
        self.assertIn('if (!recovered)', presenter)
        self.assertNotIn('reserveIdleSlot()', presenter)
        self.assertIn('The paired Magic9 mode uses the existing splash mapping.', adapter)
        preview = (ROOT / 'package/display/GopPreview.cpp').read_text()
        display = (ROOT / 'scripts/build-nx769j-native-display.py').read_text()
        cdc = (ROOT / 'package/usb/Nx769jCdc.c').read_text()
        self.assertIn('GopPreview.cpp', display)
        self.assertIn('nx769j_preview_start()', presenter)
        self.assertIn('samplePreview(pixels)', presenter)
        self.assertIn('constexpr unsigned width = 1116, height = 2480, limit = 12;', preview)
        self.assertIn('NX769J_OBSERVER_USB_STATUS', cdc)
        self.assertIn('nx769j_cdc_preview_row', cdc)

    def test_resident_seed_creates_containermanager_roots(self):
        seed = (ROOT / 'package/storage/Nx769jResidentSeed.inc').read_text()
        for name in ('InternalDaemon', 'TempDir', 'XPCService', 'VPNPlugin',
                     'Temp', 'Staging', 'Bundle', 'com.apple.MobileCoreServices',
                     'keybags', 'backup', 'PersonaVolumes', 'dslocal', 'nodes',
                     'Default', 'users', 'groups', 'config', 'ProtectedSystem',
                     'nx769j-wallpaper', 'NXWALL1',
                     'NX769J skip-setup preferences written',
                     'nx_skip_com_apple_purplebuddy'):
            self.assertIn(name, seed)
        header = (ROOT / 'package/storage/Nx769jSkipSetup.h').read_bytes()
        self.assertIn(b'com.apple.purplebuddy.plist', header)
        self.assertIn(b'0x53,0x65,0x74,0x75,0x70,0x44,0x6f,0x6e,0x65', header)
        self.assertIn(b'0x53,0x65,0x74,0x75,0x70,0x46,0x69,0x6e,0x69,0x73,0x68,0x65,0x64,0x41,0x6c,0x6c,0x53,0x74,0x65,0x70,0x73', header)
        builder = (ROOT / 'scripts/build-nx769j-resident-apfs.py').read_text()
        self.assertIn('Nx769jSkipSetup.h', builder)

    def test_persona_bootstrap_adopts_mobile_and_system_ids(self):
        source = (ROOT / 'package/drivers/Nx769jPersona.c').read_text()
        builder = (ROOT / 'scripts/build-nx769j-driver-framework.py').read_text()
        patch = (ROOT / 'patches/xnu-12377/nx769j-resident-persona.patch').read_text()
        self.assertIn('NX_PERSONA_MOBILE 1000', source)
        self.assertIn('NX_PERSONA_SYSTEM 99', source)
        self.assertIn('NX_PERSONA_PROXY  1001', source)
        self.assertIn('FEEDEEEE-DDDD-CCCC-BBBB-0000000001F5', source)
        self.assertIn('persona_proc_adopt', source)
        self.assertIn('proc_transstart', source)
        self.assertIn('current_persona_get_id', source)
        self.assertIn('Nx769jPersona.c', builder)
        self.assertEqual(patch.count('nx769j_persona_ensure(p);'), 3)
        self.assertLess(patch.index('including exec_resettextvp'),
                        patch.index('nx769j_persona_ensure(p);'))
        self.assertLess(patch.index('nx769j_persona_ensure(p);'),
                        patch.index('nx769j_storage_exec(p);'))
        self.assertIn('__attribute__((weak))', patch)


if __name__ == '__main__':
    unittest.main()
