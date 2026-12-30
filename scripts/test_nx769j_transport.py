# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise the NX769J battery transport entirely in host memory."""
from hashlib import file_digest, sha256
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'package/battery/transport/tests'
HOUJI = ROOT / '3rds/UniXNU-houji-lonzzi/kernel/overlay/iokit/Kernel/houji-ufs-root/battery'
# source-manifest.json at 99beb109. Compile only these portable codecs, when present.
PEER = {
    'QcomSmem.c': '4e9eb0ee22458dad30e1fcb7edb74a9d762222aff0623a6d5b85fb4a6e08bd03',
    'QcomSmem.h': 'f2a25e807bfa0556f2ec19258d8b2f47782acdc5fe1d9bdab23ecbb9f948ae37',
    'QcomGlink.c': '3d7e18c2cae2c6136b1b7bf43f8d69e49c99ed8e60d3ee7cd98c37891df9b1ba',
    'QcomGlink.h': '7e617c764e11ba7ca08e9976e39c35710515a16613ea66f3e845da538ad2df07',
    'QcomSmp2p.c': 'f91c38e60fe86c5a55cbf9e822e0486997f7104d564ea90d6afe6ab40ac9d60b',
    'QcomSmp2p.h': '894f36fd14be184252ce64c4c8c908d161d31433185b190041f4bd18d47d68c6',
}


class TransportTests(unittest.TestCase):
    def test_touch_readback(self):
        self.run_cpp(str(ROOT / 'package/tests/Nx769jTouchReadback.cpp'))

    def test_resident_q6_session(self):
        self.run_cpp(str(ROOT / 'package/tests/Nx769jQ6Session.cpp'))

    def test_resident_fan_route(self):
        self.run_cpp(str(ROOT / 'package/tests/Nx769jFanRoute.cpp'))

    def test_fan_drive(self):
        self.run_cpp(str(ROOT / 'package/tests/Nx769jFanDrive.cpp'))

    def test_smem_arbitration(self):
        self.run_cpp('SmemArbiter.cpp', '-pthread', '-I', str(TESTS / 'host'))

    def test_glink_handoff(self):
        self.run_cpp('GlinkHandoff.cpp')

    def test_cursors(self):
        self.run_cpp('Cursors.cpp')

    def test_smp2p(self):
        self.run_cpp('Smp2p.cpp')

    def test_smp2p_endpoint(self):
        self.run_cpp('Smp2pEndpoint.cpp')

    def test_smp2p_boot(self):
        self.run_cpp('Smp2pBoot.cpp')

    def test_peer_service(self):
        self.run_cpp('PeerService.cpp', str(TESTS.parent / 'PeerService.cpp'))

    def test_transport(self):
        self.run_cpp('Transport.cpp')

    @unittest.skipUnless(HOUJI.is_dir(), 'optional Houji reference checkout absent')
    def test_houji_peer(self):
        cc = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
        if not cc:
            self.skipTest('C compiler required for the Houji peer')
        for name, digest in PEER.items():
            data = (HOUJI / name).read_bytes().replace(b'\r\n', b'\n')
            self.assertEqual(sha256(data).hexdigest(), digest, name)
        with tempfile.TemporaryDirectory() as work:
            objects = []
            for source in ('QcomSmem.c', 'QcomSmp2p.c', 'QcomGlink.c'):
                obj = str(Path(work) / (source + '.o'))
                subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-c',
                                str(HOUJI / source), '-o', obj], check=True)
                objects.append(obj)
            self.run_cpp('Houji.cpp', '-I', str(HOUJI), *objects)

    @unittest.skipUnless(os.environ.get('NX769J_FIRMWARE'), 'optional stock 9008 images absent')
    def test_stock_route(self):
        from pyfatfs.PyFatFS import PyFatFS
        sys.path.insert(0, str(ROOT / 'scripts'))
        try:
            from nx769j_adsp import check_handoff, check_service, fdt
        finally:
            sys.path.pop(0)
        stock = Path(os.environ['NX769J_FIRMWARE']) / 'Official/9008'
        modem = stock / 'modem.img'
        with modem.open('rb') as fp:
            self.assertEqual(file_digest(fp, 'sha256').hexdigest(),
                             'e5df2e61032a14629a30b3a318187deaaeb1d5f93a7373efcad802655469e16d')
        with PyFatFS(str(modem), read_only=True) as volume:
            self.assertEqual(volume.getsize('/image/battmgr.jsn'), 516)
            check_service(volume.readbytes('/image/battmgr.jsn'))
        # Check all four pineapple FDTs, skipping the earlier cliffs tree.
        with (stock / 'vendor_boot.img').open('rb') as fp:
            self.assertEqual(file_digest(fp, 'sha256').hexdigest(),
                             'c479245c1623d8ed1f41697c44c71a42251b6b1350d5d9a59d2fe0f45f60b1b4')
            for offset in (0x8b5cac, 0x944ad2, 0x9d45ef, 0xa624a5):
                fp.seek(offset)
                blob = fp.read(0x90000)
                blob = blob[:struct.unpack_from('>I', blob, 4)[0]]
                check_handoff(blob)
                nodes = dict(fdt.walk(blob))
                dsp = '/soc/remoteproc-adsp@03000000'
                edges = dsp + '/glink-edge/'
                self.assertEqual(nodes[edges + 'qcom,adsp_qrtr']['qcom,glink-channels'], b'IPCRTR\0')
                smem = nodes['/reserved-memory/smem_region@81d00000']
                lock = nodes['/soc/hwlock']
                tcsr = nodes['/soc/syscon@1f40000']
                self.assertEqual(smem['hwlocks'], lock['phandle'] + struct.pack('>I', 3))
                self.assertEqual(lock['compatible'], b'qcom,tcsr-mutex\0')
                self.assertEqual(lock['syscon'], tcsr['phandle'] + struct.pack('>II', 0, 0x1000))
                self.assertEqual(tcsr['reg'], struct.pack('>II', 0x1f40000, 0x20000))
                master = nodes['/soc/qcom,smp2p-adsp/master-kernel']
                self.assertEqual(master['qcom,entry-name'], b'master-kernel\0')
                self.assertEqual(nodes[dsp]['qcom,smem-states'], master['phandle'] + bytes(4))
                self.assertEqual(nodes[dsp]['qcom,smem-state-names'], b'stop\0')
                slave = nodes['/soc/qcom,smp2p-adsp/slave-kernel']
                self.assertEqual(slave['qcom,entry-name'], b'slave-kernel\0')
                names = nodes[dsp]['interrupt-names'].rstrip(b'\0').split(b'\0')
                irq = nodes[dsp]['interrupts-extended']
                for name, bit in ((b'fatal', 0), (b'ready', 1), (b'handover', 2), (b'stop-ack', 3)):
                    at = 12 * names.index(name)
                    self.assertEqual(irq[at:at+8], slave['phandle'] + struct.pack('>I', bit))

    def run_cpp(self, source, *extra):
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++17 compiler required')
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / 'transport.exe'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-fno-exceptions',
                            '-fno-rtti', str(TESTS / source), *extra, '-o', str(binary)], check=True)
            subprocess.run([binary], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
