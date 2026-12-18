#!/usr/bin/env python3
"""Check the 24A446 storage service addon and the pinned kernel handoff."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import runpy
import struct
import sys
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
        report = dict(gpu_addon_sha256='ede64c080d0b128d5202757d3f0520eb3c0f139f1474a1dfc3a63b9937e62fbb',
                      trust_cache_sha256='425f32a054d3e6813859726d10b9a0b83917782725bfa1810f3795e3980d2cd2',
                      data_ramdisk_sha256='308b245a0d31d120b14c167a55fc6e132442bdaaea5392a5409bf75b4086cbdd')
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
        self.assertEqual(plistlib.loads(cache), ADDON['patch_job'](plistlib.loads(original)))
        self.assertEqual(len(plistlib.loads(cache)['LaunchDaemons']), 729)
        bundle = (STAGED / 'owner-trust.bundle').read_bytes()
        self.assertEqual(hashlib.sha256(bundle).hexdigest(), report['trust_sha256'])
        self.assertEqual(ADDON['modules'](bundle)[-1][24:44], bytes.fromhex(report['signing']['cdhash']))


if __name__ == '__main__':
    unittest.main()
