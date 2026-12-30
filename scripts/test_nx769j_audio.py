"""NX769J audio binding and consumer tests. No firmware or device needed."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from . import nx769j_audio as a
    from .nx769j_wifi import GIC, SMMU
    from .test_nx769j_stock_fdt import string, u32
else:
    import nx769j_audio as a
    from nx769j_wifi import GIC, SMMU
    from test_nx769j_stock_fdt import string, u32


class AudioTests(unittest.TestCase):
    def setUp(self):
        self.nodes = {
            '/soc': {'interrupt-parent': u32(1)},
            GIC: {'compatible': string('arm,gic-v3'), 'phandle': u32(1)},
            SMMU: {'compatible': string('qcom,qsmmu-v500'), '#iommu-cells': u32(2)},
            a.IPCC: {'compatible': string('qcom,ipcc'), 'reg': u32(0x406000, 0x1000),
                     '#interrupt-cells': u32(3), '#mbox-cells': u32(2), 'phandle': u32(91)},
            a.GCC: {'compatible': string('qcom,pineapple-gcc\0syscon'), '#clock-cells': u32(1), 'phandle': u32(25)},
            a.ADSP: {'compatible': string('qcom,pineapple-adsp-pas')},
            a.EDGE: {'transport': string('smem'), 'qcom,glink-label': string('lpass'),
                     'qcom,remote-pid': u32(2), 'mboxes': u32(91, 3, 0),
                     'interrupt-parent': u32(91), 'interrupts': u32(3, 0, 1)},
            a.GPR: {'compatible': string('qcom,gpr'), 'reg': u32(2), 'qcom,glink-channels': string('adsp_apps'),
                    'qcom,intents': u32(512, 20)},
            a.GPR + '/spf_core': {'compatible': string('qcom,spf_core'), 'reg': u32(3)},
            a.GPR + '/audio-pkt': {'compatible': string('qcom,audio-pkt'), 'reg': u32(0x17),
                                   'qcom,audiopkt-ch-name': string('apr_audio_svc')},
            a.GPR + '/q6prm': {'compatible': string('qcom,audio_prm'), 'reg': u32(7)},
            a.SPF: {'compatible': string('qcom,spf-core-platform')},
            a.LPASS: {'compatible': string('qcom,lpass-cdc'), 'phandle': u32(3)},
            a.VOTE: {'compatible': string('qcom,audio-ref-clk'), '#clock-cells': u32(1), 'phandle': u32(4)},
            a.CARD: {'compatible': string('qcom,pineapple-asoc-snd'), 'qcom,model': string('pineapple-mtp-snd-card'),
                     'qcom,wsa-max-devs': u32(0), 'qcom,mi2s-audio-intf': u32(1),
                     'qcom,tdm-audio-intf': u32(0), 'clocks': u32(4, 0), 'clock-names': string('lpass_audio_hw_vote'),
                     'wcd939x-i2c-handle': u32(5), 'asoc-codec-names': string('wcd939x_codec\0lpass-cdc'),
                     'asoc-codec': u32(6, 3)},
            a.WCD: {'reg': u32(14), 'compatible': string('qcom,wcd939x-i2c'), 'phandle': u32(5)},
            a.CODEC: {'compatible': string('qcom,wcd939x-codec'), 'phandle': u32(6),
                      'qcom,rx-slave': u32(7), 'qcom,tx-slave': u32(8)},
        }
        for node, handle, device in ((a.RX, 7, 0x01170224), (a.TX, 8, 0x01170223)):
            master = node.rpartition('/')[0]
            self.nodes[master.rpartition('/')[0]] = {}
            self.nodes[master] = {'compatible': string('qcom,swr-mstr'), '#address-cells': u32(2), '#size-cells': u32(0)}
            self.nodes[node] = {'compatible': string('qcom,wcd939x-slave'), 'phandle': u32(handle),
                                'reg': u32(0xe, device)}
        for bus, base, irq in ((a.AMP_BUS, 0x98c000, 467), (a.CODEC_BUS, 0xa8c000, 356)):
            self.nodes[bus.rpartition('/')[0]] = {'compatible': string('qcom,geni-se-qup')}
            self.nodes[bus] = {'compatible': string('qcom,i2c-geni'), 'reg': u32(base, 0x4000),
                               'interrupts': u32(0, irq, 4), '#address-cells': u32(1), '#size-cells': u32(0)}
        self.nodes[a.AMP_BUS].update({'clock-names': string('se-clk\0core-clk'), 'clocks': u32(25, 81, 25, 74),
                                      'qcom,clk-freq-out': u32(400000)})
        self.nodes[a.CODEC_BUS].update({'clock-names': string('se-clk'), 'clocks': u32(25, 106)})
        for addr, channel in ((0x34, 1), (0x35, 0)):
            self.nodes[a.AMP_BUS + f'/aw882xx_smartpa@{addr:x}'] = {
                'compatible': string('awinic,aw882xx_smartpa'), 'reg': u32(addr), 'sound-channel': u32(channel),
                'aw-rx-port-id': u32(0x1006), 'aw-tx-port-id': u32(0x1007),
                'aw-rx-topo-id': u32(0x1000ff01), 'aw-tx-topo-id': u32(0x1000ff00)}

    def reject(self, check, rows):
        check(a.Handoff(self.nodes))
        for path, key, value in rows:
            with self.subTest(node=path, prop=key), self.assertRaises(ValueError):
                check(a.Handoff({**self.nodes, path: {**self.nodes[path], key: value}}))

    def test_transport(self):
        self.reject(a.check_gpr, [(a.ADSP, 'status', string('disabled')), (a.IPCC, '#mbox-cells', u32(1)),
                                  (a.EDGE, 'mboxes', u32(91, 3, 2)), (a.EDGE, 'interrupt-parent', u32(1)),
                                  (a.GPR, 'qcom,intents', u32(20, 512)), (a.GPR, 'qcom,glink-channels', string('IPCRTR')),
                                  (a.GPR + '/spf_core', 'reg', u32(1)), (a.GPR + '/q6prm', 'reg', u32(3)),
                                  (a.GPR + '/audio-pkt', 'qcom,audiopkt-ch-name', string('adsp_apps'))])

    def test_physical_buses(self):
        amp = a.AMP_BUS + '/aw882xx_smartpa@34'
        self.reject(a.check_buses, [(amp, 'sound-channel', u32(0)), (amp, 'aw-rx-topo-id', u32(0x1000ff00)),
                                    (amp, 'aw-tx-port-id', u32(0x1006)), (a.AMP_BUS, 'interrupts', u32(0, 356, 4)),
                                    (a.AMP_BUS, 'qcom,clk-freq-out', u32(100000)), (a.WCD, 'reg', u32(0x34)),
                                    (a.CODEC_BUS, 'clocks', u32(4, 106)), (a.GCC, 'phandle', u32(91))])

    def test_soundwire_links(self):
        self.reject(a.check_card, [(a.CARD, 'asoc-codec', u32(3, 6)), (a.CARD, 'clocks', u32(25, 0)),
                                   (a.CARD, 'wcd939x-i2c-handle', u32(6)), (a.CARD, 'qcom,wsa-max-devs', u32(2)),
                                   (a.CARD, 'qcom,mi2s-audio-intf', u32(0)), (a.CARD, 'qcom,tdm-audio-intf', u32(1)),
                                   (a.CARD, 'asoc-codec-names', string('wcd939x_codec\0wcd939x_codec')),
                                   (a.CODEC, 'qcom,tx-slave', u32(7)), (a.RX, 'reg', u32(14, 0x01170223)),
                                   (a.TX.rpartition('/')[0], 'status', string('disabled'))])

    def test_packet_and_smartpa_fixtures(self):
        cc = next((shutil.which(name) for name in ('cc', 'gcc', 'clang') if shutil.which(name)), None)
        cxx = next((shutil.which(name) for name in ('c++', 'g++', 'clang++') if shutil.which(name)), None)
        if not cc or not cxx:
            self.skipTest('C and C++ compilers required')
        root = Path(__file__).resolve().parents[1]
        suffix = '.exe' if os.name == 'nt' else ''
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            gpr = work / 'sheng-gpr.o'
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-c',
                            str(root / 'package/ShengGpr.c'), '-o', str(gpr)], check=True, timeout=120)
            packet = work / ('AudioReachPack' + suffix)
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            str(root / 'package/tests/AudioReachPack.cpp'),
                            str(root / 'package/audio/PadAudioReach.c'), str(gpr), '-o', str(packet)],
                           check=True, timeout=120)
            packed = subprocess.run([str(packet)], check=True, capture_output=True, text=True, timeout=30)
            self.assertIn('PASS AudioReach packing against the reference byte layout', packed.stdout)
            self.assertIn('4441 checks', packed.stdout)
            smartpa = work / ('Nx769jAw88261' + suffix)
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            str(root / 'package/tests/Nx769jAw88261.cpp'),
                            str(root / 'package/audio/Nx769jAw88261.c'),
                            str(root / 'package/usb/GeniI2c.c'), '-o', str(smartpa)],
                           check=True, timeout=120)
            probe = subprocess.run([str(smartpa)], check=True, capture_output=True, text=True, timeout=30)
            self.assertIn('PASS NX769J AW88261 read-only PID probe', probe.stdout)
            self.assertIn('88 checks', probe.stdout)

    def test_gpr_worker(self):
        # UniXNU-sheng@639d6a0: package/tests/gpr_host.c exercises the verified
        # ShengGpr.c codec and SPF readiness state machine on the host.
        if not any(shutil.which(name) for name in ('cc', 'gcc', 'clang')):
            self.skipTest('C compiler required')
        check = Path(__file__).resolve().with_name('check-gpr-host.py')
        done = subprocess.run([sys.executable, str(check)], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('PASS GPR:', done.stdout)

    def test_session_and_probe_lifetimes(self):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        cxx = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not cc or not cxx:
            self.skipTest('C and C++ compilers required')
        package = Path(__file__).resolve().parents[1] / 'package'
        audio = package / 'audio'
        flags = ['-Wall', '-Wextra', '-Werror', '-UNDEBUG']
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            probe = work / 'probe.exe'
            subprocess.run([cc, '-std=c11', *flags, audio/'tests/Aw88261Lifecycle.c',
                            audio/'Nx769jAw88261.c', package/'usb/GeniI2c.c', '-o', probe],
                           check=True, timeout=60)
            self.assertIn('5 busy phases', subprocess.check_output([probe], text=True, timeout=30))
            objects = []
            for source in (package/'ShengGpr.c', audio/'PadAudioReach.c'):
                objects.append(work / (source.stem + '.o'))
                subprocess.run([cc, '-std=c11', *flags, '-c', source, '-o', objects[-1]],
                               check=True, timeout=60)
            session = work / 'speaker.exe'
            subprocess.run([cxx, '-std=c++17', *flags, audio/'tests/SpeakerSession.cpp',
                            *objects, '-o', session], check=True, timeout=60)
            result = subprocess.check_output([session], text=True, timeout=30)
            self.assertIn('11 startup drains, 7 terminal faults', result)
            self.assertIn('19 token boundary cases and 5 shutdown revocations', result)
