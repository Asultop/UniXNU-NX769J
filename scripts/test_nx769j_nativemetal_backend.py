#!/usr/bin/env python3
"""Check the NativeMetal iOS transport and PM4 conditional compilation."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


DEVICE = Path(__file__).resolve().parents[1]
PATCH = DEVICE / 'patches/nativemetal/ios27/0003-ios-xnu-backend.patch'
REAL = 'all(any(target_os = "macos", target_os = "ios"), not(test), not(feature = "host-mock"))'
MOCK = 'any(not(any(target_os = "macos", target_os = "ios")), test, feature = "host-mock")'


class TestIosBackend(unittest.TestCase):
    def test_transport_and_pm4_guards_include_ios(self):
        text = PATCH.read_text(encoding='utf-8')
        self.assertIn('a/rust/backend-xnu-adreno/src/transport.rs', text)
        self.assertIn('a/rust/native-metal-v2-ffi/src/lib.rs', text)
        removed = re.findall(r'^-\s*#\[cfg\((.+)\)\]', text, re.M)
        added = re.findall(r'^\+\s*#\[cfg\((.+)\)\]', text, re.M)
        self.assertEqual(len(removed), 51)
        self.assertEqual(len(added), len(removed))
        for before, after in zip(removed, added):
            self.assertEqual(after, before.replace('target_os = "macos"',
                             'any(target_os = "macos", target_os = "ios")'))
        for dependency in ['type ActiveTransport', 'IoKitAdrenoTransport::open',
                           'nm_pm4_a740_emit_batch', 'nm_pm4_a740_compile_pso_draw_state',
                           'let fence =', 'wait_fence_handle']:
            self.assertIn(dependency, text, f'missing patch context {dependency}')

    @unittest.skipUnless(shutil.which('rustc'), 'rustc is unavailable')
    def test_rust_selects_hardware_on_ios_and_preserves_host_mock(self):
        # Type-check the actual patched cfg expressions without an Apple SDK or linker.
        # Adding target_os leaves the host value present, so production predicates must
        # explicitly select either Apple OS and the mock must be their complement.
        rustc = shutil.which('rustc')
        source = '''#![no_std]
pub struct IoKitTransport;
pub struct MockTransport;
#[cfg(REAL)] type ActiveTransport = IoKitTransport;
#[cfg(MOCK)] type ActiveTransport = MockTransport;
pub fn verify_backend(value: ActiveTransport) -> EXPECTED { value }
'''.replace('REAL', REAL).replace('MOCK', MOCK)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for system in ['ios', 'macos']:
                for mode in ['production', 'test', 'host-mock']:
                    with self.subTest(system=system, mode=mode):
                        path = root / 'backend.rs'
                        expected = 'IoKitTransport' if mode == 'production' else 'MockTransport'
                        path.write_text(source.replace('EXPECTED', expected), encoding='utf-8')
                        command = [rustc, '--crate-name', 'nx769j_backend', '--crate-type', 'lib',
                                   '--emit=metadata', '-Aexplicit_builtin_cfgs_in_flags',
                                   '--cfg', f'target_os="{system}"', str(path),
                                   '-o', str(root / 'backend.rmeta')]
                        if mode == 'test':
                            command += ['--cfg', 'test']
                        if mode == 'host-mock':
                            command += ['--cfg', 'feature="host-mock"']
                        result = subprocess.run(command, capture_output=True, text=True)
                        self.assertEqual(result.returncode, 0, result.stderr)

    def test_series_applies_to_pinned_source_when_available(self):
        pin = 'aaaa1f9b3eea57bfb38d30433fcd37c8b524a5e9'
        source = Path(os.environ.get('NX769J_NATIVEMETAL_SOURCE',
                      DEVICE / '.cache/nativemetal-review' / f'NativeMetal-{pin}'))
        if not source.is_dir() or not shutil.which('git'):
            self.skipTest('provide the pristine pin through NX769J_NATIVEMETAL_SOURCE')
        files = re.findall(r'^--- a/(.+)$', PATCH.read_text(encoding='utf-8'), re.M)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            for name in files:
                dest = root / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / name, dest)
            subprocess.run(['git', '-C', str(root), 'apply', '--check', str(PATCH)], check=True)
            subprocess.run(['git', '-C', str(root), 'apply', str(PATCH)], check=True)
            subprocess.run(['git', '-C', str(root), 'apply', '--reverse', '--check', str(PATCH)], check=True)
            ffi = (root / 'rust/native-metal-v2-ffi/src/lib.rs').read_text(encoding='utf-8')
            self.assertIn(f'#[cfg({REAL})]\ntype ActiveTransport = backend_xnu_adreno::transport::iokit::IoKitAdrenoTransport;', ffi)
            self.assertIn(f'#[cfg({MOCK})]\ntype ActiveTransport = backend_xnu_adreno::transport::MockXnuTransport;', ffi)


if __name__ == '__main__':
    unittest.main()
