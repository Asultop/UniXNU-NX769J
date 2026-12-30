"""Replay both 24A446 root table build paths with the selected UFS commands.

NX769J_ROOT_TREE is a resolved UniXNU tree. The optional table patch is
applied only to a temporary copy. No device or installed image is opened.
"""
import hashlib
import os
from pathlib import Path
import runpy
import shlex
import struct
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
STORAGE = ROOT / 'package/storage'
DRIVERS = ROOT / 'package/drivers'
BUILD = runpy.run_path(str(ROOT / 'scripts/build-nx769j-sheng-ufs.py'))


def fixtures(work, kit):
    # Use temporary test credentials and repeated synthetic pages, with the
    # real table sizes. Hash the full synthetic image without staging 16 GB.
    key, pub = work / 'key.pem', work / 'pub.pem'
    subprocess.run(['openssl', 'genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:3072',
                    '-out', key], capture_output=True, check=True)
    subprocess.run(['openssl', 'pkey', '-in', key, '-pubout', '-out', pub], check=True)
    anchor = runpy.run_path(str(kit / 'tools/manifest.py'))['public_anchor'](pub)
    (work / 'anchor.bin').write_bytes(anchor)
    for i, pages in enumerate((19500, 11488)):
        batch = hashlib.shake_256(bytes([i])).digest(128 * 4096)
        hashes = b''.join(hashlib.sha256(batch[n:n + 4096]).digest() for n in range(0, len(batch), 4096))
        image, table = hashlib.sha256(), hashlib.sha256()
        with (work / f'table{i}.bin').open('wb') as stream:
            for _ in range(pages):
                stream.write(hashes)
                table.update(hashes)
                image.update(batch)
        hdr = struct.pack('<8s4I2Q16s32s32s32sQ', b'VROOT01\0', 1, 160, 4096, 0,
                          pages * len(batch), pages * 128, bytes([i + 1]) * 16, image.digest(),
                          table.digest(), hashlib.sha256(anchor).digest(), 1)
        sig = subprocess.check_output(['openssl', 'dgst', '-sha256', '-sign', key], input=hdr)
        (work / f'policy{i}.bin').write_bytes(hdr + sig)
        (work / f'page{i}.bin').write_bytes(batch[:4096])


def piece(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def sources(work, tree):
    source = (tree / 'drivers/ShengUfs').resolve()
    BUILD['stage_source'](source, work)
    commands = work / 'RootCommands.h'
    commands.write_text(BUILD['resident_commands'](commands.read_text()))
    bridge = (source / 'tests/RootCommandsBridge.cpp').read_text().split('#include "../RootCommands.h"')[0]
    bridge = bridge.replace('void *lock; };', 'void *lock; uint32_t dmaBytes; };')
    (work / 'Bridge.h').write_text(bridge.replace('#include "../', '#include "'))
    direct = (STORAGE / 'Nx769jResidentDirect.inc').read_text()
    owner = piece(direct, 'static bool nxHostOnline', 'extern "C" int nx769j_resident_hfs_check')
    owner += piece(direct, 'extern "C" uint64_t nx769j_owner_hfs_blocks', 'static void rootDiagnosticFailure')
    owner += '#include "Nx769jRootPair.inc"\n'
    owner += piece(direct, 'extern "C" int nx769j_resident_ufs_read(', 'extern "C" int nx769j_owner_prepare(void);')
    owner += piece(direct, 'extern "C" int nx769j_ufs_drain(void) {', 'extern "C" int nx769j_owner_validate_apfs')
    (work / 'Owner.h').write_text(owner)
    disk = (DRIVERS / 'Nx769jResidentDisk.inc').read_text()
    layers = piece(disk, 'static int disk_stopped;', '// The transport alone selects shadow mode.')
    layers += piece((DRIVERS / 'Nx769jResidentIo.c').read_text(),
                    'int nx769j_resident_read_pair(uint64_t,void *,void *);', 'void nx769j_resident_stop(void)')
    (work / 'Disk.h').write_text(layers.replace('\n#endif\n', '\n'))
    for name in ('serial', 'paired'):
        src = BUILD['resident_root_source'](ROOT, work, table_pair=name == 'paired')
        code = piece(src.read_text(), 'extern "C" int nx769j_resident_publish(void)\n{',
                     '#if defined(NX769J_RESIDENT_SHA2)')
        (work / (name + '.h')).write_text(code.replace('nx769j_resident_publish', name + '_publish'))


class RootTables(unittest.TestCase):
    def test_build_selection(self):
        enabled = BUILD['root_table_pair_enabled']
        env = dict(UNIXNU_IPSW_BUILD='24A446', XNU_RESIDENT_IO='1', NX769J_UFS_ROOT_PAIR='1')
        self.assertFalse(enabled(env, 'arm64e', '27.0'))
        self.assertFalse(enabled(dict(env, NX769J_ROOT_TABLE_PAIR='0'), 'arm64e', '27.0'))
        env['NX769J_ROOT_TABLE_PAIR'] = '1'
        self.assertTrue(enabled(env, 'arm64e', '27.0'))
        for key, value in (('UNIXNU_IPSW_BUILD', 'other'), ('XNU_RESIDENT_IO', '0'),
                           ('NX769J_UFS_ROOT_PAIR', '0'), ('NX769J_ROOT_TABLE_PAIR', '2')):
            with self.subTest(flag=key), self.assertRaisesRegex(ValueError, 'NX769J_ROOT_TABLE_PAIR'):
                enabled({**env, key: value}, 'arm64e', '27.0')
        for arch, ios in (('arm64', '27.0'), ('arm64e', '26.0')):
            with self.subTest(arch=arch, ios=ios), self.assertRaisesRegex(ValueError, 'NX769J_ROOT_TABLE_PAIR'):
                enabled(env, arch, ios)

    def test_staging_keeps_serial_source(self):
        stage = BUILD['resident_root_source']
        source = STORAGE / 'Nx769jResidentRoot.cpp'
        original = source.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            self.assertEqual(stage(ROOT, work, table_pair=False), source)
            self.assertFalse(list(work.iterdir()))
            staged = stage(ROOT, work, table_pair=True)
            self.assertEqual(staged, work / source.name)
            self.assertIn(b'NX769J ROOTTABLE volume=', staged.read_bytes())
            self.assertEqual(stage(ROOT, work, table_pair=False).read_bytes(), original)
            self.assertNotIn(b'NX769J ROOTTABLE volume=', original)

    @unittest.skipUnless(os.getenv('NX769J_ROOT_TREE'), 'set NX769J_ROOT_TREE to the resolved 24A446 tree')
    def test_authentication_slots_and_stop_budget(self):
        tree = Path(os.environ['NX769J_ROOT_TREE']).resolve()
        kit = tree / 'kits/VerifiedRoot'
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            sources(work, tree)
            flags = shlex.split(os.getenv('CXXFLAGS', ''))
            includes = ['-I', work, '-I', STORAGE, '-I', kit / 'include', '-I', tree / 'drivers/ShengUfs']
            provider = work / 'provider.c'
            provider.write_text((kit / 'tests/openssl_provider.c').read_text() +
                                '\nconst struct vr_crypto vr_xnu_crypto = {hash, verify};\n')
            subprocess.run([os.getenv('CC', 'cc'), '-std=c11', '-O2', *includes, *flags, '-c',
                            kit / 'src/verified_root.c', provider], cwd=work, check=True)
            subprocess.run([os.getenv('CXX', 'c++'), '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-Wno-unused-function', '-Wno-unused-variable', '-Wno-unused-parameter',
                            '-Wno-missing-field-initializers', '-pthread', '-DNX769J_UFS_ROOT_PAIR=1',
                            '-DNX769J_HFS_16G=1', '-DNX769J_HFS_ALIGNED=1', '-DNX769J_PACK_MODULE=1',
                            '-DNX769J_RESIDENT_IO=1', *includes, *flags, '-UNDEBUG',
                            ROOT / 'package/tests/Nx769jRootTables.cpp', STORAGE / 'Nx769jUfsAdapter.cpp',
                            'verified_root.o', 'provider.o', '-lcrypto', '-o', 'tables'], cwd=work, check=True)
            fixtures(work, kit)
            subprocess.run([work / 'tables'], cwd=work, check=True, timeout=60)


if __name__ == '__main__':
    unittest.main()
