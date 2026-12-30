#!/usr/bin/env python3
"""Check the 24A446 storage service addon and the pinned kernel handoff."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch
import zlib

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ADDON = runpy.run_path(str(HERE / 'build-nx769j-storage-addon.py'))
with patch.object(sys, 'path', [str(HERE), *sys.path]):
    BOOT = runpy.run_path(str(HERE / 'build-power-on-image.py'))
STAGED = Path(os.getenv('NX769J_SIGNED_CACHE', ROOT / 'out/r25/signed'))
STOCK = Path(os.getenv('NX769J_LAUNCHD_CACHE',
                       'D:/UniXNU-NX769J/24A446/ram02/os/System/Library/xpc/launchd.plist'))
CHECK = BOOT['check_storage_addon']
PATCH = ROOT / 'patches/xnu-12377/nx769j-storage-service.patch'
EXIT_PATCH = PATCH.with_name('nx769j-boot-exit.patch')
ARGS = tomllib.loads((ROOT / 'board.toml').read_text('utf8'))['payload']['kernel_args']


def read_entries(raw):
    magic, count, zero, end = struct.unpack_from('<8sIIQ', raw)
    if (magic, zero, end) != (b'NGPUADD2', 0, len(raw)) or not 0 < count <= 4096:
        raise ValueError('Invalid addon header')
    at, entries = 24, {}
    for _ in range(count):
        plen, mode, size, packed = struct.unpack_from('<IIQQ', raw, at)
        at += 24
        name = raw[at:at + plen].decode('utf8')
        at += (plen + 7) & ~7
        if not name.endswith('\0') or name[:-1] in entries or at + packed > end:
            raise ValueError('Bad addon entry')
        data = zlib.decompress(raw[at:at + packed])
        if len(data) != size:
            raise ValueError('Bad decompressed length')
        entries[name[:-1]] = (mode, data)
        at += (packed + 7) & ~7
    if at != end:
        raise ValueError('Trailing addon bytes')
    return entries


def trust(*entries):
    modules = [struct.pack('<I16sI', 2, bytes(16), 1) + entry + bytes([2, 0, 0, 0])
               for entry in entries]
    start = 4 * (1 + len(entries))
    return struct.pack('<I', len(entries)) + b''.join(
        struct.pack('<I', start + 48 * i) for i in range(len(entries))) + b''.join(modules)


class StorageAddonTests(unittest.TestCase):
    def test_overlay_directory_admission(self):
        """Run the actual metadata gates with and without resident I/O."""
        cc = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('Requires a host C compiler')
        for patch_name, count in [(PATCH, 2), (PATCH.with_name('nx769j-interface-namer.patch'), 1)]:
            added = '\n'.join(s[1:] for s in patch_name.read_text('utf8').splitlines()
                              if s.startswith('+') and not s.startswith('+++'))
            start = added.index('status = vnode_getattr(dir, &va, ctx);')
            body = added[start:added.index('vnode_put(dir);', start)]
            code = r'''
#include <errno.h>
struct attr { unsigned va_uid, va_mode, va_nchildren, supported; };
#define mask_va_uid 1
#define mask_va_mode 2
#define mask_va_nchildren 4
#define VATTR_IS_SUPPORTED(a,k) ((a)->supported & mask_##k)
#define VATTR_IS(a,k,v) (VATTR_IS_SUPPORTED(a,k) && (a)->k == (v))
#define vnode_getattr(d,a,c) (err)
#define vnode_isdir(d) (is_dir)
#define vnode_mount(d) (mount)
static int evaluate(int err, int is_dir, int mount, struct attr va) {
    int status, data_mount = 1;
    (void)va;
''' + body + r'''
    return status;
}
int main(void) {
    struct attr valid = {0, 0755, EXPECTED, 7};
    if (evaluate(0, 1, 1, valid)) return 1;
    if (evaluate(EIO, 1, 1, valid) != EIO) return 2;
    if (evaluate(0, 0, 1, valid) != EINVAL || evaluate(0, 1, 2, valid) != EINVAL) return 3;
    struct attr bad[] = {
        {0, 0755, EXPECTED+1, 7}, {0, 0755, EXPECTED-1, 7},
        {501, 0755, EXPECTED, 7}, {0, 0775, EXPECTED, 7}, {0, 0757, EXPECTED, 7},
        {0, 0755, EXPECTED, 6}, {0, 0755, EXPECTED, 5}, {0, 0755, EXPECTED, 3}
    };
    for (unsigned i=0; i<sizeof(bad)/sizeof(bad[0]); i++)
        if (evaluate(0, 1, 1, bad[i]) != EINVAL) return 10+i;
    return 0;
}
'''
            with tempfile.TemporaryDirectory() as directory:
                exe = Path(directory) / 'metadata.exe'
                for flags in ([], ['-DNX769J_RESIDENT_IO=1']):
                    with self.subTest(patch=patch_name.name, flags=flags):
                        subprocess.run([cc, '-std=c11', '-Wall', '-Werror', *flags,
                                        f'-DEXPECTED={count}', '-x', 'c', '-', '-o', exe],
                                       input=code.encode(), check=True)
                        self.assertEqual(subprocess.run([exe]).returncode, 0)

    def test_kernel_pair_and_capability_checks(self):
        """Exercise the same C predicates that gate the overlay and decode clone support."""
        compiler = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
        if not compiler:
            self.skipTest('Requires a host C compiler')
        added = '\n'.join(line[1:] for line in PATCH.read_text('utf8').splitlines()
                          if line.startswith('+') and not line.startswith('+++'))
        pair = added[added.index('#define NX_SA_PREFIX'):added.index('\n}', added.index('nx769j_storage_entry(')) + 2]
        clones = added[added.index('static int\nnx769j_storage_clones'):added.index('/* Check both paths')]
        source = r'''
#include <assert.h>
#include <errno.h>
#include <string.h>
#define VOL_CAPABILITIES_FORMAT 0
#define VOL_CAP_FMT_CLONE_MAPPING 0x04000000
#define VFSATTR_IS_SUPPORTED(attr, field) ((attr)->supported)
struct vfs_attr {
    int supported;
    struct { unsigned valid[1], capabilities[1]; } f_capabilities;
};
''' + pair + clones + r'''
int main(void) {
    const char *cache = "nx769j-xpc-24A446/launchd.plist";
    const char *sig = "nx769j-xpc-24A446/launchd.plist.sig";
    nx769j_storage_entry(cache, -1);
    nx769j_storage_entry("firmware/ath12k/WCN7850/hw2.0/amss.bin", ENOSPC);
    nx769j_storage_entry("other/launchd.plist.sig", 0);
    assert(nx769j_storage_pair == 1 && !nx769j_storage_error);
    nx769j_storage_entry(sig, 0);
    assert(nx769j_storage_pair == NX_SA_PAIR && !nx769j_storage_error);
    nx769j_storage_entry(cache, 0);
    assert(nx769j_storage_error == EEXIST);
    nx769j_storage_pair = nx769j_storage_error = 0;
    nx769j_storage_entry(sig, EIO);
    nx769j_storage_entry(cache, 0);
    assert(nx769j_storage_error == EIO && nx769j_storage_pair != NX_SA_PAIR);
    nx769j_storage_entry(sig, -1);
    assert(nx769j_storage_error == EIO);
    struct vfs_attr attr = {0};
    attr.f_capabilities.capabilities[0] = VOL_CAP_FMT_CLONE_MAPPING;
    assert(nx769j_storage_clones(&attr) == -1);
    attr.supported = 1;
    assert(nx769j_storage_clones(&attr) == -1);
    attr.f_capabilities.valid[0] = VOL_CAP_FMT_CLONE_MAPPING;
    assert(nx769j_storage_clones(&attr) == 1);
    attr.f_capabilities.capabilities[0] = 0;
    assert(nx769j_storage_clones(&attr) == 0);
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / 'storage-test.exe'
            subprocess.run([compiler, '-std=c11', '-Wall', '-Werror', '-x', 'c', '-', '-o', exe],
                           input=source.encode(), check=True)
            subprocess.run([exe], check=True)

    def test_storage_handoff_and_lifecycle_markers(self):
        source = PATCH.read_text('utf8')
        self.assertIn('nx769j_storage_entry(name, error);', source)
        self.assertIn('nx769j_storage_error || nx769j_storage_pair != NX_SA_PAIR', source)
        self.assertNotIn('native_gpu_addon_failed ||', source)
        for path in ('/private/var', '/private/var/mobile'):
            self.assertIn(f'nx769j_storage_path("{path}", data_mount)', source)
        self.assertIn('vfs_getattr(mp, &attr, ctx)', source)
        self.assertIn('NX769J storage path=%s status=%d same_data=%d clones=%d', source)
        self.assertEqual(re.findall(r'step = "([^"]+)"', source), [
            'addon', 'pair', 'stock', 'directory', 'metadata', 'cache', 'signature',
            'mount', 'view-cache', 'view-signature', 'verified'])
        self.assertIn('VATTR_IS(&va, va_nchildren, 2)', source)
        self.assertIn('VATTR_IS(&va, va_nlink, 1)', source)
        self.assertIn('!vfs_isrdonly(vnode_mount(vp))', source)
        lifecycle = EXIT_PATCH.read_text('utf8')
        self.assertEqual(lifecycle.count('proc_knote(p, NOTE_EXEC);'), 2)
        self.assertEqual(lifecycle.count('if (!error) nx769j_storage_exec(p);'), 2)
        self.assertEqual(lifecycle.count('os_atomic_inc(&logged, relaxed) <= 64'), 2)
        for event in ('exec', 'exit'):
            self.assertIn(f'NX769J storage {event} pid=%d name=spaceattributiond', lifecycle)
        self.assertIn('pid > 1024 && !storage', lifecycle)
        self.assertIn('!strcmp(p->p_name, "spaceattributiond")', lifecycle)

    def test_patch_never_changes_other_jobs_or_other_constraints(self):
        job, gate = ADDON['JOB'], ADDON['GATE']
        source = {'LaunchDaemons': {job: {'Label': ADDON['LABEL'], gate: ['filesystems:e-apfs'],
                                           'MachServices': {'com.apple.spaceattributiond': True}},
                                     'other': {'Label': 'other', gate: ['wlan']}}}
        result = ADDON['patch_job'](source)
        self.assertNotIn(gate, result['LaunchDaemons'][job])
        result['LaunchDaemons'][job][gate] = ['filesystems:e-apfs']
        self.assertEqual(result, source)
        for value in [[], ['wlan'], ['filesystems:e-apfs', 'wlan']]:
            source['LaunchDaemons'][job][gate] = value
            with self.assertRaises(ValueError):
                ADDON['patch_job'](source)

    def test_only_one_owner_entry_can_be_appended(self):
        a, b, c = b'a' * 20, b'b' * 20, b'c' * 20
        ADDON['verify_append'](trust(a, b), trust(a, b, c), c)
        for bad in [trust(b, a, c), trust(a, c), trust(a, b, a), trust(a, b, c, c),
                    b'', trust(a, b, c)[:-1], trust(a, b, c) + b'xx']:
            with self.subTest(size=len(bad)), self.assertRaises(ValueError):
                ADDON['verify_append'](trust(a, b), bad, c)

    def test_image_requires_the_paired_inputs_and_kernel(self):
        source = PATCH.read_text('utf8')
        markers = [b'NX769J storage cache stage=', b'NX769J storage Data blocks=',
                   b'/private/var/ngpu/nx769j-xpc-24A446\0']
        for name in ('cache_hash', 'signature_hash'):
            body = source.split(name + '[32] = {')[1].split('};')[0]
            digest = bytes(int(v, 16) for v in re.findall(r'0x[0-9a-f]{2}', body))
            self.assertEqual(len(digest), 32)
            markers.append(digest)
        report = dict(gpu_addon_sha256='b869be4c51f96cc8810cc1feccea17d37196c30dd5d5fec7ae87c4a9a10c4823',
                      trust_cache_sha256='1fa325d301a38e33bc07b67f64f701911ee803a99740a9ee1c52c6758cd7162b',
                      data_ramdisk_sha256='630404bf839e01bbebd280a646e667194e57783cecd1cba2f38750d558e92cd9')
        kernel = b''.join(markers)
        CHECK(kernel, ARGS, report)
        for name in report:
            with self.assertRaises(ValueError):
                CHECK(kernel, ARGS, {**report, name: None})
        for item in markers:
            with self.assertRaises(ValueError):
                CHECK(kernel.replace(item, b''), ARGS, report)
        for flag in ('nx-sa=1', 'nx-data=1', 'sheng-gpu-addon=1'):
            for args in (ARGS + [flag], [v for v in ARGS if v != flag]):
                with self.assertRaises(ValueError):
                    CHECK(kernel, args, report)

    def test_signed_stock_roundtrip(self):
        if not STOCK.is_file() or not (STAGED / 'storage-addon.json').is_file():
            self.skipTest('Requires the local 24A446 cache and signed result')
        report = json.loads((STAGED / 'storage-addon.json').read_bytes())
        original = STOCK.read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(), ADDON['STOCK'])
        packed = (STAGED / 'gpuaddon').read_bytes()
        self.assertEqual(hashlib.sha256(packed).hexdigest(), report['addon_sha256'])
        entries = read_entries(packed)
        self.assertEqual(len(entries), 11)
        base = ADDON['PREFIX'] + '/launchd.plist'
        mode, cache = entries.pop(base)
        sig_mode, signature = entries.pop(base + '.sig')
        self.assertEqual((mode, sig_mode), (0o644, 0o644))
        self.assertEqual(hashlib.sha256(cache).hexdigest(), report['cache_sha256'])
        self.assertEqual(hashlib.sha256(signature).hexdigest(), report['signing']['detached_signature_sha256'])
        source = PATCH.read_text('utf8')
        for name, data, count in (('stock_hash', original, 1), ('cache_hash', cache, 2),
                                  ('signature_hash', signature, 2)):
            body = source.split(name + '[32] = {')[1].split('};')[0]
            digest = bytes(int(v, 16) for v in re.findall(r'0x[0-9a-f]{2}', body))
            self.assertEqual(digest, hashlib.sha256(data).digest())
            self.assertEqual(source.count(f', {len(data)}, {name});'), count)
        self.assertEqual(plistlib.loads(cache), ADDON['patch_job'](plistlib.loads(original)))
        self.assertEqual(len(plistlib.loads(cache)['LaunchDaemons']), 729)
        bundle = (STAGED / 'owner-trust.bundle').read_bytes()
        self.assertEqual(hashlib.sha256(bundle).hexdigest(), report['trust_sha256'])
        self.assertEqual(ADDON['modules'](bundle)[-1][24:44], bytes.fromhex(report['signing']['cdhash']))


if __name__ == '__main__':
    unittest.main()
