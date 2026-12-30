"""Offline checks for the D94AP ADSP observer and firmware boundaries."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

import fdt
from nx769j_adsp import check_bandwidth, check_service, check_split
from nx769j_cdc_boot import ObserverText


class AdspTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('NX769J_ADSP_TREE'), 'provide the staged arm64e 24A446 tree')
    def test_bcm_xnu_object(self):
        tree = Path(os.environ['NX769J_ADSP_TREE']).resolve()
        root = Path(__file__).resolve().parents[1]
        recipe = tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
        record = json.loads(recipe.read_text().strip().rstrip(','))
        self.assertIn('--target=arm64e-apple-ios27.0', record['arguments'])
        script = root/'scripts/build-nx769j-battery.py'
        source = root/'package/battery/adsp/tests/AdspBcmKernel.cpp'
        # Use the target helper from this exact tree, without changing the
        # target or import path of other host tests in the same interpreter.
        helper = """
import json, runpy, subprocess, sys
from pathlib import Path
tree, builder, source, dest, recipe = map(Path,sys.argv[1:])
sys.path.insert(0,str(tree/'scripts'))
m = runpy.run_path(str(builder))
record = json.loads(recipe.read_text().strip().rstrip(','))
args = m['compile_command'](record,dest,source,tree)
args += ['-DNX769J_RESIDENT_IO=1','-DNX769J_TCS_CONTROL=1','-DNX769J_FAN_AUTO=1',
         '-DNX769J_HFS_SHADOW=1','-Wno-missing-field-initializers','-mstrict-align',
         '-mgeneral-regs-only','-Wframe-larger-than=2048']
subprocess.run(args,cwd=record['directory'],check=True)
m['check_object'](dest.read_bytes(),dest.name)
"""
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)/'bcm.o'
            subprocess.run([sys.executable, '-B', '-c', helper, tree, script, source, dest, recipe],
                           env=dict(os.environ, UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0',
                                    UNIXNU_IPSW_BUILD='24A446'), check=True, timeout=60)
            self.assertIn(b'_nx_test_bcm\0', dest.read_bytes())

    def test_sparse_readers(self):
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        tests = Path(__file__).resolve().parents[1] / 'package/battery/adsp/tests'
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / 'survey.exe'
            for name in ('Survey.cpp', 'ProxyPower.cpp', 'AopLink.cpp', 'AdspLoadState.cpp', 'AdspRails.cpp', 'AdspBcmSlot.cpp', 'AdspBoot.cpp', 'AdspPas.cpp', 'AdspMemory.cpp', 'AdspTail.cpp', 'AdspOwnership.cpp', 'AdspPlatform.cpp'):
                subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(tests / name),
                                '-o', str(binary)], check=True)
                subprocess.run([binary], check=True, timeout=5)

    def test_cold_preflight_is_exclusive_and_read_only(self):
        source = (Path(__file__).resolve().parents[1] / 'package/battery/adsp/Survey.cpp').read_text()
        self.assertIn('bool mapSender(bool write = true)', source)
        self.assertIn('coldOnly = PE_parse_boot_argn("nx769j-adsp-cold"', source)
        self.assertIn('master = !coldOnly &&', source)
        self.assertIn('bus.mapSender(false)', source)
        self.assertIn('Aoss::Size, VM_PROT_READ)', source)
        self.assertIn('const bool pas = layout && probePas();', source)
        self.assertIn('!writable || !ram || (offset & 3)', source)
        marker = '    if (coldOnly) {'
        start = source.index(marker)
        depth = 0
        end = None
        for index in range(start, len(source)):
            if source[index] == '{':
                depth += 1
            elif source[index] == '}':
                depth -= 1
                if depth == 0:
                    end = index + 1
                    break
        self.assertIsNotNone(end)
        block = source[start:end]
        for forbidden in ('channel.connect(', 'owner.prepare(', 'proxyPass(', 'writeBox(',
                          'messageKick(', 'openChannel(', 'ring('):
            self.assertNotIn(forbidden, block)
        self.assertTrue(block.rstrip().endswith('}'))
        self.assertIn('return;', block)

    def test_metadata_and_bss_extents(self):
        def fixture(size, tail=b'hash', data=b'fw'):
            b = bytearray(52 + 3 * 32)
            b[:7] = b'\x7fELF\x01\x01\x01'
            struct.pack_into('<I', b, 28, 52)
            struct.pack_into('<HH', b, 42, 32, 3)
            struct.pack_into('<8I', b, 52, 0, 0, 0, 0, len(b), 0, 0x07000000, 0)
            struct.pack_into('<8I', b, 84, 1, 0, 0, 0x9df00000, 2, size, 0, 4096)
            struct.pack_into('<8I', b, 116, 0, 0, 0, 0, 4, 4, 0x02000000, 0)
            files = {'adsp.b00': b, 'adsp.b01': data, 'adsp.b02': tail, 'adsp.mdt': b + b'hash'}
            return check_split('adsp', lambda name, maximum: files[name])
        self.assertEqual(fixture(0x4080000)['end'], '0xa1f80000')
        for bad in (0x4080001, 0x4680000, 1, 0x407ffff):
            with self.assertRaises(ValueError):
                fixture(bad)
        with self.assertRaisesRegex(ValueError, 'metadata mismatch'):
            fixture(0x4080000, b'xxxx')
        with self.assertRaisesRegex(ValueError, 'size mismatch'):
            fixture(0x4080000, data=b'f')

    def test_domain(self):
        data = dict(sr_domain=dict(soc='msm', domain='adsp', subdomain='charger_pd', qmi_instance_id=74),
                    sr_service=[dict(provider='tms', service='servreg')])
        check_service(json.dumps(data))
        data['sr_domain']['qmi_instance_id'] = 73
        with self.assertRaises(ValueError):
            check_service(json.dumps(data))

    @unittest.skipUnless(os.getenv('NX769J_FIRMWARE'), 'NX769J firmware directory required')
    def test_factory_aop_descriptor(self):
        # See docs/official-aop-link.md for the RV32 address translation.
        for directory, table in [('Official/9008', 0x11e78), ('HyperOS4/Firmware/Firmware', 0x11e90)]:
            if os.getenv('NX769J_OFFICIAL_ONLY') == '1' and not directory.startswith('Official/'):
                continue
            with self.subTest(directory=directory):
                image = (Path(os.environ['NX769J_FIRMWARE']) / directory / 'aop.img').read_bytes()
                self.assertEqual(struct.unpack_from('<H', image, 18)[0], 243)
                self.assertEqual(hashlib.sha256(image[0x163e:0x16dc]).hexdigest(),
                                 '768156ad340f99c20347c507f6119418397dc18ebb279b4938f430023f3036ec')
                app, endpoint, size, peer, client, signal, base = struct.unpack_from('<7I', image, table)
                self.assertEqual(image[app - 0x81ff000:][:5], b'apps\0')
                self.assertEqual(image[endpoint - 0x81ff000:][:9], b'aop_apps\0')
                self.assertEqual((size, peer, client, signal, base), (1024, 104, 8, 0, 0x01300000))
                offset = (0xc0 + peer + 7) & ~7
                self.assertEqual((offset, size - offset), (0x128, 728))

    @unittest.skipUnless(os.getenv('NX769J_FIRMWARE'), 'NX769J firmware directory required')
    def test_bcm_firmware_and_paths(self):
        for directory, offsets in [('Official/9008', (0x8b5cac, 0x944ad2, 0x9d45ef, 0xa624a5)),
                                   ('HyperOS4/Firmware/Firmware', (0x8d1cac, 0x960abc, 0x9f05c3, 0xa7e46d))]:
            if os.getenv('NX769J_OFFICIAL_ONLY') == '1' and not directory.startswith('Official/'):
                continue
            base = Path(os.environ['NX769J_FIRMWARE']) / directory
            # 31 records and their complete 8-byte auxiliary data in the two AOP images.
            self.assertEqual(hashlib.sha256((base / 'aop.img').read_bytes()[0x1eba0:0x1ef80]).hexdigest(),
                             '04ee0653e7491c2c2be4f0ef5b6e713f7039b5079612cf9420e09b1903096000')
            vendor = (base / 'vendor_boot.img').read_bytes()
            for off in offsets:
                with self.subTest(directory=directory, offset=off):
                    size = struct.unpack_from('>I', vendor, off + 4)[0]
                    nodes = dict(fdt.walk(vendor[off:off+size]))
                    dsp = nodes['/soc/remoteproc-adsp@03000000']
                    check_bandwidth(nodes, dsp)
                    links = dsp['interconnects']
                    with self.assertRaisesRegex(ValueError, 'DDR paths'):
                        check_bandwidth(nodes, dict(dsp, interconnects=links[16:] + links[:16]))
                    nodes['/soc/interconnect@1680000']['qcom,bcm-voters'] = bytes(4)
                    with self.assertRaisesRegex(ValueError, 'HLOS voter'):
                        check_bandwidth(nodes, dsp)

    def test_grant_failure_after_valid_pair(self):
        for outcome in (b'revoked=1 n=3 rc=-4 present=0x0 valid=0x0', b'expired=1'):
            probe = ObserverText()
            raw = b'NX769J ADSP grant valid=1 ram=8c0004000,80000000 mdt64=1,1\nNX769J ADSP grant ' + outcome + b'\n'
            for byte in raw:
                probe.console(bytes([byte]))
            self.assertEqual(list(probe.progress.events.values()), raw.decode().splitlines())

    def test_fragmented_cdc(self):
        probe = ObserverText()
        raw = (b'NX769J ADSP smem rc=0 reads=81 last=0x19f010 items=0xc valid=0xc slave=0 state=0x0\n'
               b'NX769J BAT boot rc=0 reads=72 mv=-1,7854,7855 soc=-1,58,58\n'
               b'NX769J ADSP cmd-db ok=1 reads=1091 lcx=8 lmx=5 xo=4\n'
               b'NX769J ADSP link n=1 rc=0 items=0xc tx=1,0,0 rx=0,0,0 pending=0 slave=0 state=0x0 ready=0 restart=0\n'
               b'NX769J ADSP link n=12 rc=0 items=0xc tx=1,0,0 rx=0,0,0 pending=0 slave=0 state=0x0 ready=0 restart=0\n'
               b'NX769J ADSP fifo n=1 desc=0x1234 tx=0x4567 rx=0x0 layout=0 ro=1\n'
               b'NX769J ADSP stage alloc=1 loads=56 copied=24287528 zero=43396913 sealed=1 meta=1,1 submitted=0\n'
               b'NX769J ADSP proxy ok=1\n'
               b'NX769J ADSP aoss status=3 map=1 magic=4d41494c ver=1 up=0x3f box=0x128 size=728 pending=0 peer=c0,104,0 feat=0 ch=ffff0000,ffff0000\n'
               b'NX769J ADSP smp2p unique=1 base=0x19f000 gap=8192 need=360 line=32 reads=70 err=0 ro=1\n'
               b'NX769J ADSP qmp result=0 before=0,0 after=ffff,ffff up=0xff kicks=1 polls=2 pending=0,0\n'
               b'NX769J ADSP master rc=0 lock=0,1,0 bell=1 expected=0x1a3070\n'
               b'NX769J ADSP grant valid=1 ram=8c0004000,80000000 mdt64=1,1\n'
               b'NX769J ADSP grant accepted=1 n=4 supply=0\n'
               b'NX769J ADSP votes rc=0 cx=0 mx=0 xo=3 held=0\n'
               b'NX769J ADSP bcm rc=0 match=8 complete=16 changed=0 held=0 last=50068 status=10101 resp=0 reads=2968\n'
               b'NX769J ADSP bcm id=0 name=LP0 address=50050 path=1 raw=0,0 paired=1\n'
               b'NX769J ADSP bcm id=7 name=ACV address=50068 path=3 raw=1,2 paired=1\n'
               b'NX769J ADSP support api=0,1 dtb=0,1 dsp=0,1 submitted=0\n'
               b'NX769J ADSP load on=1 rc=0 phase=2 polls=2 kicks=1 pending=0\n'
               b'NX769J ADSP rail-check before=0,0,0 active=0,0,0 after=0,0,0 rc=5 release=0 held=0\n'
               b'NX769J ADSP L14B rc=0 complete=3 raw=c80,1,7 match=7 held=0\n'
               b'NX769J ADSP rails deferred supply=0\n'
               b'NX769J ADSP load on=0 rc=0 phase=4 polls=2 kicks=2 pending=0\n'
               b'NX769J SCPQ input n=1 icl_max_ma=500 icl_final_ma=500 batif_rt=0 missing=0\n'
               b'NX769J ADSP split status=0 image=0 program=0 files=58 hashed=56 bytes=24299936 reads=6150 calls=1900\n')
        for i in range(0, len(raw), 3):
            probe.console(raw[i:i+3])
        self.assertEqual(list(probe.progress.events.values()), raw.decode().splitlines())
