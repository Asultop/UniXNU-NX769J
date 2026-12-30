"""Exercise the Resident bv41 callbacks without a handset or private file data."""
import ctypes
import ctypes.util
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import tempfile
import unittest

DEVICE = Path(__file__).resolve().parents[1]
HFS = runpy.run_path(str(DEVICE / 'scripts/build-nx769j-resident-hfs.py'))
PATCH = DEVICE / 'patches/xnu-12377/nx769j-resident-hfs-bv4.patch'


def fixtures(lz):
    """One inline file, a multi-piece fork and an exact piece boundary."""
    def encode(block):
        dst = ctypes.create_string_buffer(66000)
        length = lz.LZ4_compress_default(block, dst, len(block), len(dst))
        assert 0 < length < len(block)
        return struct.pack('<4sII', b'bv41', len(block), length) + dst.raw[:length] + b'bv4$'

    for index, size in enumerate((3219, 65536 * 3 + 47, 65536), 1):
        data = bytes((i // 31 + index) % 137 for i in range(size))
        chunks = [encode(data[i:i+65536]) for i in range(0, size, 65536)]
        attr = struct.pack('<IIQ', 0x636d7066, 15 if index == 1 else 16, size)
        fork = b''
        if index == 1:
            attr += chunks[0]
        else:
            offsets = [4 * (len(chunks) + 1)]
            for chunk in chunks:
                offsets.append(offsets[-1] + len(chunk))
            fork = struct.pack('<%dI' % len(offsets), *offsets) + b''.join(chunks)
        yield struct.pack('<III', index, len(attr), len(fork)) + attr + fork + hashlib.sha256(data).digest()


class Reader(unittest.TestCase):
    def test_builder_policy(self):
        enabled = HFS['bv4_enabled']
        env = {'NX769J_HFS_SHADOW': '1', 'NX769J_HFS_BV4': '1'}
        self.assertFalse(enabled({}))
        self.assertTrue(enabled(env))
        for other in ('EXPLICIT_D', 'SESSION_TRIAL', 'LS_ARCHIVE', 'LS_REBUILD', 'PERSONA_ARCHIVE'):
            with self.assertRaises(ValueError):
                enabled({**env, 'NX769J_HFS_' + other: '1'})
        for invalid in ('', '0', '-1', 'true'):
            with self.assertRaises(ValueError):
                enabled({**env, 'NX769J_HFS_SHADOW': invalid})
        with self.assertRaises(ValueError):
            enabled({**env, 'NX769J_HFS_BV4': '2'})

    def test_partial_or_mixed_kernel(self):
        check = runpy.run_path(str(DEVICE / 'scripts/build-nx769j-resident-image.py'))['check_hfs_mode']
        markers = [b'NX769J HFSX bv41 register=', b'NX769J HFSX bv41 op=',
                   b'_nx769j_hfs_bv4_start\0', b'_nx769j_hfs_bv4_fileid\0']
        shadow = b'NX769J HFSX shadow base=read-only volatile=1 physical_writes=disabled'
        explicit = (b'NX769J OwnerData HFSX explicit D only, unencrypted'
                    b'com.apple.system.unixnu.explicit-d.v1_nx769j_hfs_d_mount\0')
        physical = b'NX769J HFSX LUN0 first='
        check(shadow, 'shadow', True)
        check(shadow + b''.join(markers), 'shadow', True)
        for bits in range(1, 16):
            token = b''.join(m for i, m in enumerate(markers) if bits & (1 << i))
            with self.assertRaises(ValueError):
                check(physical + token, 'persistent', True)
            with self.assertRaises(ValueError):
                check(shadow + token + explicit, 'shadow', True)
            if bits != 15:
                with self.assertRaises(ValueError):
                    check(shadow + token, 'shadow', True)

    def test_grown_profiles(self):
        build = runpy.run_path(str(DEVICE / 'scripts/build-nx769j-resident-image.py'))
        common = [b'NX769J HFSX 16GiB admitted', b'nx-hfs-16\0', b'NX769J HFSX bv41 geometry=16GiB',
                  b'_nx769j_owner_hfs_blocks\0', b'NX769J HFSX bv41 register=', b'NX769J HFSX bv41 op=',
                  b'_nx769j_hfs_bv4_start\0', b'_nx769j_hfs_bv4_fileid\0']
        modes = {'persistent-16g': [b'NX769J HFSX LUN0 first=', b'_nx769j_hfs_physical_active\0',
                                   b'_nx769j_hfs_16g_active\0'],
                 'shadow-16g': [b'NX769J HFSX shadow base=read-only volatile=1',
                                b'physical_writes=disabled', b'_nx769j_hfs_shadow_active\0']}
        command = ['owner-staged-apps=1', 'nx-owner-disk=1', 'nx-hfs=1', 'nx-hfs-hi=0x145e1624',
                   'nx-hfs-lo=0x85db3cbd', 'nx-hfs-16=1']
        check = build['check_hfs_mode']
        for mode, tags in modes.items():
            kernel = b''.join(common + tags)
            check(kernel, mode, True)
            build['check_namespace_policy']('alias', mode, command)
            record = {'hfs_mode': mode, 'app_namespace': 'alias'}
            build['check_namespace_record'](record, 'alias', {'NX769J_HFS_16G': 1})
            for bad in (kernel + b'NX769J HFSX readcheck ino=', kernel + common[0],
                        *(kernel.replace(tag, b'') for tag in common + tags)):
                with self.assertRaises(ValueError):
                    check(bad, mode, True)
            for other in build['HFS_MODES']:
                if other != mode:
                    with self.assertRaises(ValueError):
                        check(kernel, other, True)
            for bad in [command[:-1], command + [command[-1]], command[:-1] + ['nx-hfs-16=0']]:
                with self.assertRaises(ValueError):
                    build['check_namespace_policy']('alias', mode, bad)
            with self.assertRaises(ValueError):
                build['check_namespace_record'](record, 'alias', {'NX769J_HFS_16G': 0})
            with self.assertRaises(ValueError):
                build['check_namespace_policy']('bind', mode, command)
            env = {'NX769J_HFS_SHADOW': str(int(mode == 'shadow-16g')), 'NX769J_HFS_BV4': '1',
                   'NX769J_HFS_16G': '1', 'NX769J_APFS_APP_ALIAS': '1'}
            self.assertTrue(HFS['bv4_enabled'](env))
            for key, value in [('HFS_16G', '2'), ('HFS_BV4', '0'), ('APFS_APP_ALIAS', '0'),
                               ('HFS_EXPLICIT_D', '1'), ('HFS_BV4_PROBE', '1'), ('HFS_LS_ARCHIVE', '1')]:
                with self.assertRaises(ValueError):
                    HFS['bv4_enabled']({**env, 'NX769J_' + key: value})

    def test_hfs_file_identity_only_in_reader(self):
        ref = Path(os.environ.get('NX769J_REFERENCE', DEVICE / '3rds/nx789j-hakios-ios26'))
        for mode in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                files = HFS['stage'](ref, DEVICE, Path(tmp), bv4=mode)
                read = next(f for f in files if f.name == 'hfs_readwrite.c').read_text('latin-1')
                self.assertEqual('nx769j_hfs_bv4_fileid' in read, mode)
                self.assertIn('decmpfs_pagein_compressed(ap, &compressed, VTOCMP(vp))', read)
                self.assertIn('panic("decmpfs_pagein_compressed:', read)

    def test_mount_read_and_conversion_order(self):
        series = (PATCH.parent / 'series').read_text().splitlines()
        self.assertEqual(series.count(PATCH.name), 1)
        self.assertGreater(series.index(PATCH.name), series.index('nx769j-resident-hfs.patch'))
        if not os.getenv('NX769J_REPLAY_XNU'):
            self.skipTest('set NX769J_REPLAY_XNU to the ordered XNU replay')
        bsd = Path(os.environ['NX769J_REPLAY_XNU']) / 'bsd/kern'
        src = (bsd / 'decmpfs.c').read_text()
        mount = (bsd / 'kern_exec.c').read_text()
        self.assertLess(mount.index('error = nx769j_hfs_validate(data_mount)'),
                        mount.index('nx769j_hfs_shadow_active() ? nx769j_hfs_bv4_start(data_mount)'))
        self.assertLess(src.index('nx_bv4_clip(cachedSize'), src.index('cluster_copy_ubc_data('))
        self.assertLess(src.index('nx_bv4_volume(vp) && (err'), src.index('err = vn_removexattr('))
        convert = src[src.index('decmpfs_decompress_file(vnode_t'):].split('#pragma mark --- Type1')[0]
        for target in ('ubc_setsize(', 'FILE_IS_CONVERTING,', 'VNOP_WRITE('):
            self.assertLess(convert.index('return ENOTSUP;'), convert.index(target))

    def test_callback_and_retry(self):
        lib = ctypes.util.find_library('lz4')
        cc = os.environ.get('CC') or shutil.which('cc')
        if not cc or not lib or not ctypes.util.find_library('crypto'):
            self.skipTest('requires a C compiler, liblz4 and libcrypto')
        with tempfile.TemporaryDirectory() as tmp:
            decoder = Path(tmp) / 'host.c'
            exe = Path(tmp) / 'test'
            decoder.write_text("""
#include <stdint.h>
#include <stddef.h>
extern int LZ4_decompress_safe(const char *, char *, int, int);
size_t lz4raw_decode_buffer(uint8_t *dst, size_t n, const uint8_t *src, size_t len, void *unused) {
    (void)unused;
    int used = LZ4_decompress_safe((const char *)src, (char *)dst, (int)len, (int)n);
    return used > 0 ? (size_t)used : 0;
}
""")
            subprocess.run([cc, '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                            '-std=gnu11', '-pthread', '-I', DEVICE / 'package/storage',
                            DEVICE / 'package/tests/Nx769jHfsCompression.c', decoder,
                            '-l:' + lib, '-lcrypto', '-o', exe], check=True)
            result = subprocess.run([exe], input=b''.join(fixtures(ctypes.CDLL(lib))),
                                    stdout=subprocess.PIPE, check=True, timeout=30)
            self.assertIn(b'PASS files=3 pieces=6 concurrent=384', result.stdout)


if __name__ == '__main__':
    unittest.main()
