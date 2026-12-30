"""Host checks for the volatile iOS 27 SpringBoard fixture."""
from pathlib import Path
import runpy
import struct
import tempfile
import zlib
import unittest
from unittest.mock import Mock, patch

seed = runpy.run_path(str(Path(__file__).with_name('build-nx769j-storage-desktop.py')))


def pixel(alpha=True):
    def chunk(tag, body):
        return struct.pack('>I', len(body)) + tag + body + struct.pack('>I', zlib.crc32(tag + body))
    header = struct.pack('>IIBBBBB', 1, 1, 8, 6 if alpha else 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) +
            chunk(b'IDAT', zlib.compress(bytes(5 if alpha else 4))) + chunk(b'IEND', b''))


def settings_macho():
    build = seed['SETTINGS_BUILD']
    markers = (
        build['INSTALL_NAME'].encode(),
        b'SASupport',
        b'STStorageDiskMonitor',
        b'STStorageSpace',
        b'PSGAboutDataSource',
        b'fileURLWithPath:isDirectory:',
    )
    return (b'\xcf\xfa\xed\xfe' +
            struct.pack('<II', build['CPU_TYPE_ARM64'], build['CPU_SUBTYPE_ARM64E']) +
            bytes(24) + b'\0'.join(markers))


class DesktopSeedTest(unittest.TestCase):
    def test_reject_truncation_bad_crc_and_missing_alpha(self):
        png = pixel()
        for bad in (png[:33], png[:-1], png[:44] + bytes([png[44] ^ 1]) + png[45:], pixel(False)):
            with self.subTest(size=len(bad)), self.assertRaises(ValueError):
                seed['check_png'](bad, floating=True)
        seed['check_png'](pixel(False), floating=False)

    def test_caml_requires_an_exact_sibling_for_every_image(self):
        layer = Path('x.ca')
        for src in ('../Blue.png', 'Absent.png', 'assets/Blue.HEIC'):
            files = {layer / 'Blue.png': pixel(),
                     layer / 'main.caml': f'<caml><contents src="{src}"/></caml>'.encode()}
            with self.subTest(src=src), self.assertRaises(ValueError):
                seed['check_layers'](files)

    def test_reject_incomplete_wallpaper_before_conversion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'main.caml').write_bytes(b'not a complete phone collection')
            with self.assertRaisesRegex(ValueError, 'D94AP 7565'):
                seed['wallpaper_overlay'](root, root)

    def test_phone_caml_references_and_deduplication(self):
        layers = [Path(f'{width}.wallpaper/7565.iOS_17_Floating-{width}.ca') for width in (393, 440)]
        files = {}
        for layer in layers:
            caml = []
            for i in range(13):
                files[layer / 'assets' / f'Blue {i}.HEIC'] = bytes([i])
                caml.append(f'<value relativePath="/assets/Blue%20{i}.HEIC" src="assets/Blue%20{i}.HEIC"/>')
            files[layer / 'main.caml'] = ('<caml>' + ''.join(caml) + '</caml>').encode()

        def convert(args, **kwargs):
            Path(args[-1]).write_bytes(pixel())

        with tempfile.TemporaryDirectory() as tmp, patch.dict(seed['wallpaper_overlay'].__globals__,
                wallpaper_files=lambda root: files), patch('subprocess.run', side_effect=convert) as sips:
            result = seed['wallpaper_overlay'](None, Path(tmp))
            self.assertEqual(sips.call_count, 13)
            for layer in layers:
                self.assertIn(b'relativePath="/Blue-0.png" src="Blue-0.png"', result[layer / 'main.caml'])
                self.assertIn(layer / 'Blue-12.png', result)

    def test_settings_payload_uses_the_writable_data_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            dylib = Path(tmp) / seed['SETTINGS_NAME']
            dylib.write_bytes(settings_macho())
            report = seed['settings_manifest'](dylib)
            self.assertEqual(report['path'], seed['SETTINGS_INSTALL_PATH'])
            self.assertEqual(report['data_relative_path'],
                             '/private/var/nx769j-settings/libnx769j_settings_compat.dylib')
            self.assertEqual(report['inject_line'],
                             '; /private/var/nx769j-settings/libnx769j_settings_compat.dylib Preferences')
            self.assertEqual(len(report['sha256']), 64)
            self.assertFalse(report['loading_verified'])

    def test_hardware_named_system_groups_and_fixed_data_window(self):
        expected = tuple(path for path, _, _ in seed['SYSTEM_GROUP_DIRS'])
        self.assertEqual(expected[0], 'containers/Shared/SystemGroup')
        groups = seed['SYSTEM_GROUP_NAMES']
        self.assertEqual(len(groups), 26)
        self.assertEqual(len(set(groups)), len(groups))
        self.assertIn('systemgroup.com.apple.mobilegestaltcache', groups)
        self.assertEqual(len(expected), 1 + 3 * len(groups))
        self.assertEqual(len(set(expected)), len(expected))
        self.assertEqual(seed['SYSTEM_GROUP_DIRS'][0], (expected[0], 0, 0o755))
        for group in groups:
            for suffix in ('', '/Library', '/Library/Caches'):
                self.assertIn((f'{expected[0]}/{group}{suffix}', 501, 0o755), seed['SYSTEM_GROUP_DIRS'])
        self.assertIn('containers/Shared/SystemGroup/systemgroup.com.apple.lsd.iconscache/Library/Caches', expected)
        self.assertIn('containers/Shared/SystemGroup/systemgroup.com.apple.iconservices/Library/Caches', expected)
        self.assertIn('containers/Shared/SystemGroup/systemgroup.com.apple.configurationprofiles/Library/Caches', expected)
        self.assertEqual((seed['ROOT_BUILD']['DIRECT_BYTES'], seed['ROOT_BUILD']['DIRECT_FIRST']),
                         (4 << 30, 120856320))
        with tempfile.TemporaryDirectory() as tmp:
            mount = Path(tmp)
            report = seed['system_groups'](mount, True)
            self.assertEqual(tuple(report['directories']), expected)
            self.assertEqual(tuple(report['created']), expected)
            for relative in expected:
                self.assertTrue((mount / relative).is_dir())
            verified = seed['system_groups'](mount, False)
            self.assertEqual(verified['created'], [])
        with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, 'Missing system-group'):
            seed['system_groups'](Path(tmp), False)

    def test_reject_unknown_input_and_existing_output_before_attach(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            base, output = path / 'seed', path / 'out'
            base.write_bytes(bytes(1155184))
            with self.assertRaisesRegex(ValueError, 'original NX769J'):
                seed['build'](path, base, output)
            self.assertFalse(output.exists())
            output.write_bytes(b'previous')
            with self.assertRaises(FileExistsError):
                seed['build'](path, base, output)
            self.assertEqual(output.read_bytes(), b'previous')

    def test_reject_wrong_volume_before_touching_preferences(self):
        valid = dict(VolumeName='OwnerData', VolumeUUID=seed['VOLUME'], Writable=True)
        for bad in (dict(VolumeName='Data'), dict(VolumeUUID='unknown'), dict(Writable=False),
                    dict(APFSVolumeRoles=['Data'])):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'roleless'):
                seed['preferences'](None, {**valid, **bad}, write=True)

    def test_preferences_match_ram_build(self):
        values = seed['PROFILE']
        self.assertTrue(values['com.apple.purplebuddy']['SetupFinishedAllSteps'])
        self.assertTrue(values['com.apple.purplebuddy']['SetupDone'])
        self.assertTrue(values['com.apple.springboard']['SBDisableAutoDim'])
        self.assertNotIn('BKNoWatchdogs', values['com.apple.springboard'])
        migration = values['com.apple.migration']
        self.assertEqual(migration['LastSystemVersion'], '24A446')
        self.assertEqual(migration['DMUserDataDisposition']['buildVersion'], '24A446')

    def test_direct_preferences_are_verified_without_reinitialization(self):
        volume = dict(VolumeName='OwnerData', VolumeUUID=seed['VOLUME'], Writable=True,
                      APFSVolumeRoles=['Data'])
        with patch.dict(seed['preferences'].__globals__) as namespace:
            install = namespace['install'] = Mock()
            seed['preferences'](None, volume, write=True, direct=True)
            self.assertEqual(install.call_count, 4)
            self.assertTrue(all(call.args[-1] is False for call in install.call_args_list))
            for change in (dict(APFSVolumeRoles=['System']), dict(VolumeUUID='other')):
                with self.assertRaisesRegex(ValueError, 'direct OwnerData'):
                    seed['preferences'](None, {**volume, **change}, write=True, direct=True)

    def test_lite_policy_is_opt_in_and_preserves_ui(self):
        for write in (True, False):
            volume = dict(VolumeName='OwnerData', VolumeUUID=seed['VOLUME'], Writable=write)
            with patch.dict(seed['preferences'].__globals__) as namespace:
                install = namespace['install'] = Mock()
                seed['preferences'](None, volume, write=write)
                self.assertEqual(install.call_count, 4)
                install.reset_mock()
                seed['preferences'](None, volume, write=write, lite=True)
                args = install.call_args.args
                self.assertEqual(install.call_count, 5)
                self.assertEqual(args[1:3], ('db/com.apple.xpc.launchd', 'disabled.plist'))
                self.assertEqual(args[4:], (0, 0o644, seed['plistlib'].FMT_XML, write))
                self.assertEqual(len(args[3]), 16)
                self.assertTrue(args[3]['com.apple.locationd'])
                self.assertTrue(all(v is True for v in args[3].values()))
                for name in ('thermalmonitord', 'watchdogd', 'iconservicesagent', 'lsd',
                             'installd', 'backboardd', 'SpringBoard', 'PosterBoard'):
                    self.assertNotIn('com.apple.' + name, args[3])
