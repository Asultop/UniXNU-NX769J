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
PATCH = DEVICE / 'patches/nativemetal/ios27/main-24d15979/0004-nx769j-submit.patch'
REAL = 'all(any(target_os = "macos", target_os = "ios"), not(test), not(feature = "host-mock"))'
MOCK = 'any(not(any(target_os = "macos", target_os = "ios")), test, feature = "host-mock")'


class TestIosBackend(unittest.TestCase):
    @unittest.skipUnless(shutil.which('rustc'), 'rustc is unavailable')
    def test_prepared_method19_preserves_other_wires(self):
        text = "\n".join(line[1:] for line in PATCH.read_text(encoding="utf-8").splitlines()
                         if line.startswith(("+", " ")) and not line.startswith("+++"))
        roots = text[text.index("const NX_RENDER:"):text.index("#[derive(Debug)]")]
        start = text.index("pub fn nx_scope_prepared")
        method = text[start:text.index("\n    }", start)+6]
        harness = r"""
use std::collections::HashMap;
const NATIVE_ADRENO_ABI_MAX_MANIFEST_LEGACY_ACCESSES: usize = 60;
mod access_flags {pub const PAGE_COUNT_MASK: u32 = 0x3fffffff;}
#[derive(Default, Debug, PartialEq, Clone, Copy)]
struct NmResourceToken {id:u64}
#[derive(Default, Debug, PartialEq, Clone, Copy)]
struct IB {handle:u64,iova:u64,bytes:u64}
#[derive(Default, Debug, PartialEq, Clone)]
struct NativeAdrenoAbiSubmit {buffers:[IB;4], buffer_count:u32}
struct IbSubmitSegment<'a> {ib2_words:&'a[u32],ib2_patches:&'a[u32]}
struct ScopedImportAccess {token:NmResourceToken,is_write:bool}
#[derive(Default, Debug, PartialEq, Clone)]
struct PreparedKernelSubmit {
    nx_flags:u32, sub:NativeAdrenoAbiSubmit, imports_all_valid:bool,
    use_manifest:bool, manifest_flex_active:bool, kernel_has_seed:bool,
    ring_commit:Option<(usize,usize,usize)>, uploaded:Vec<(u64,u32,u32,u32,u64)>,
    resolved_imports:Vec<(u64,u32,bool,u64)>,
}
struct Bo {handle:u64, size_bytes:u64, token:NmResourceToken, is_imported:bool, as_generation:u64,iova:u64}
struct Params {flags:u32}
struct Device {params:Params,bos:HashMap<u64,Bo>,pm4_ring:Option<Bo>,address_space_generation:u64}
@ROOTS@
impl Device {@METHOD@}
fn main() {
    let dev=Device{params:Params{flags:3<<24},bos:(1..=4).map(|id|
        (id,Bo{handle:id,size_bytes:8192,token:NmResourceToken{id},is_imported:id<=2,
            as_generation:1,iova:4096*id})).collect(),pm4_ring:None,address_space_generation:1};
    let seg=[IbSubmitSegment{ib2_words:&[],ib2_patches:&[]}];
    let leases:Vec<_>=(1..=4).map(|id|ScopedImportAccess{token:NmResourceToken{id},is_write:id==2}).collect();
    let mut original=PreparedKernelSubmit{use_manifest:true,imports_all_valid:true,
        resolved_imports:vec![(1,5425,false,0),(2,2703,true,0)],
        uploaded:vec![(5,0,0,0,4096)],..Default::default()};
    original.sub.buffer_count=1;
    original.sub.buffers[0]=IB{handle:5,iova:8192,bytes:128};
    for scanout in [false,true] {
        for mask in 0..32 {
            let mut p=original.clone();
            p.kernel_has_seed=mask&1!=0;
            p.manifest_flex_active=mask&2!=0;
            p.use_manifest=mask&4==0;
            p.imports_all_valid=mask&8==0;
            if mask&16!=0 {p.resolved_imports.resize(61,(7,1,false,0));}
            let before=p.clone();
            dev.nx_scope_prepared(&mut p,&seg,&leases,scanout,Some([None;3]));
            if mask!=0 {assert_eq!(p,before);continue;}
            assert_eq!(p.sub.buffers[0],before.sub.buffers[0]);
            if scanout {
                assert_eq!(p.nx_flags,1<<24);
                assert_eq!(&p.resolved_imports[2..],&[(3,2,false,0),(4,2,false,0),(5,1,false,0)]);
            } else {
                assert_eq!(p.nx_flags,NX_RENDER);
                assert_eq!(p.sub.buffers[1],IB{handle:0x4e58_524d_0000_0002,iova:3,bytes:4});
                assert_eq!(p.resolved_imports,before.resolved_imports);
            }
        }
    }
}
"""
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder) / "scope.exe"
            subprocess.run(["rustc", "--edition=2021", "-", "-o", str(binary)],
                           input=harness.replace("@ROOTS@", roots).replace("@METHOD@", method),
                           text=True, check=True)
            subprocess.run([str(binary)], check=True, timeout=10)

    def test_transport_and_pm4_guards_include_ios(self):
        text = PATCH.read_text(encoding='utf-8')
        self.assertIn('a/rust/backend-xnu-adreno/src/lib.rs', text)
        self.assertIn('a/rust/native-metal-v2-ffi/src/lib.rs', text)
        self.assertIn('nx_scope_prepared', text)
        self.assertIn('prep.manifest_flex_active', text)
        self.assertIn('prep.kernel_has_seed', text)
        self.assertIn('prep.nx_flags', text)
        self.assertIn(REAL, text)
        self.assertIn(MOCK, text)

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
        pin = '24d15979cf470f90b312c2c5db42f41a80638e0b'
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
