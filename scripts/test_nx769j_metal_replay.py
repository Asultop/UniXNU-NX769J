#!/usr/bin/env python3
"""Keep kernel-only GPU and failed probes separate from real Metal work."""
import importlib.util
from pathlib import Path
import unittest

PATH = Path(__file__).with_name('nx769j-metal-replay.py')
SPEC = importlib.util.spec_from_file_location('metal_replay', PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

PASS = '''NXNM stage=system-discovery result=PASS
NXNM result=PASS pixels=256 wrong=0
NX769J GPU clients opened 2 closed 1
NX769J GPU discovery vktest name 1 class 1 plugin 1 created 1 status 00000000
NX769J GPU jobs vktest submit 2 last 87/5 retire 2 last 87/5 drop 0 last 0/0
NX769J GPU submits calls 2 IBs 2 max 1 over16 0
NX769J GPU fence waits calls 2 timeouts 0 fence 0 observed 0 issued/completed 0/0
'''


class MetalReplayTests(unittest.TestCase):
    def test_system_jobs_and_final_waits_are_required(self):
        report = (PASS + 'nm-gpubench\n device : Qualcomm Adreno 750 (NativeMetal V2)\n'
            + ''.join(name + ' PASS wrong 0\n' for name in MODULE.SCENARIOS)
            + 'overall: PASS\nNXNM compute=PASS words=4096 wrong=0 guards=0\n'
            + 'NX769J GPU wait results calls 5 completed 4 pending 1 expired 0 failed 0\n')
        self.assertTrue(MODULE.analyze(report)['api_verified'])
        self.assertFalse(MODULE.analyze(report)['system_gpu_verified'])
        report += ('[ 10.0]: NX769J GPU jobs backboardd submit 1 last 61/3 retire 1 last 61/3 drop 0 last 0/0\n'
                   '[ 20.0]: NX769J GPU jobs backboardd submit 2 last 61/4 retire 2 last 61/4 drop 0 last 0/0\n'
                   '[ 45.0]: NX769J GPU jobs backboardd submit 3 last 61/5 retire 3 last 61/5 drop 0 last 0/0\n'
                   '[ 45.0]: NX769J GPU jobs Poster submit 2 last 70/6 retire 1 last 70/5 drop 1 last 70/6\n'
                   '[ 45.0]: NX769J GPU jobs unknown submit 4 last 80/7 retire 1 last 80/4 drop 3 last 80/7\n')
        analyzed = MODULE.analyze(report)
        self.assertTrue(analyzed['system_gpu_verified'])
        self.assertEqual(analyzed['gpu_jobs']['Poster']['submitted'], 2)
        self.assertEqual(analyzed['gpu_jobs']['unknown']['dropped'], 3)
        self.assertFalse(MODULE.analyze(report.replace('[ 45.0]', '[ 25.0]'))['system_gpu_verified'])
        self.assertTrue(MODULE.analyze(report.replace('timeouts 0', 'timeouts 7'))['system_gpu_verified'])
        for bad in (report.replace('expired 0', 'expired 1'),
                    report.replace('failed 0', 'failed 1'),
                    report.replace('pending 1', 'pending 2'),
                    report.replace('retire 3', 'retire 2'),
                    report.replace('drop 0 last 0/0', 'drop 1 last 0/0'),
                    report + 'NXNM driver pid=61 error=0 failed pipeline\n',
                    report + '[backboardd:61] FATAL exception\n'):
            with self.subTest(bad=bad):
                self.assertFalse(MODULE.analyze(bad)['system_gpu_verified'])

    def test_gop_progress_reports_unchanged_tail_without_changing_gate(self):
        report = (PASS + 'nm-gpubench\n device : Qualcomm Adreno 750 (NativeMetal V2)\n'
                  + ''.join(name + ' PASS wrong 0\n' for name in MODULE.SCENARIOS)
                  + 'overall: PASS\nNXNM compute=PASS words=4096 wrong=0 guards=0\n'
                  + 'NX769J GPU wait results calls 5 completed 5 pending 0 expired 0 failed 0\n'
                  + '[ 10.0]: NX769J GOP totals swaps=10 refused=0 copies=10 retired=10 blanks=0 errors=0\n'
                  + '[ 20.0]: NX769J GOP totals swaps=20 refused=0 copies=20 retired=20 blanks=0 errors=0\n'
                  + '[ 45.0]: NX769J GOP totals swaps=30 refused=0 copies=30 retired=30 blanks=0 errors=0\n'
                  + '[ 75.0]: NX769J GOP totals swaps=30 refused=0 copies=30 retired=30 blanks=0 errors=0\n'
                  + '[105.0]: NX769J GOP totals swaps=30 refused=0 copies=30 retired=30 blanks=0 errors=0\n')
        result = MODULE.analyze(report)
        self.assertEqual(result['gop_progress']['advancing_samples'], 3)
        self.assertEqual(result['gop_progress']['final_retired'], 30)
        self.assertGreaterEqual(result['gop_progress']['longest_unchanged_seconds'], 60)
        self.assertTrue(result['compositor_stall_suspected'])

    def test_kernel_only_is_incomplete(self):
        result = MODULE.analyze('GPU WROTE MEMORY fence 2\nCP_INIT done\n')
        self.assertFalse(result['user_metal_verified'])

    def test_real_smoke_and_benchmark_are_separate(self):
        result = MODULE.analyze(PASS)
        self.assertTrue(result['user_metal_verified'])
        self.assertFalse(result['benchmark_verified'])
        report = (PASS + 'nm-gpubench\n  device : Qualcomm Adreno 750 (NativeMetal V2)\n'
                  + ''.join(name + ' PASS wrong 0\n' for name in MODULE.SCENARIOS)
                  + 'overall: PASS\n')
        self.assertTrue(MODULE.analyze(report)['benchmark_verified'])
        self.assertFalse(MODULE.analyze(report)['api_verified'])
        compute = report + 'NXNM compute=PASS words=4096 wrong=0 guards=0\n'
        self.assertTrue(MODULE.analyze(compute)['api_verified'])
        self.assertFalse(MODULE.analyze(compute + 'NXNM compute=FAIL words=4096 wrong=1 guards=0\n')['api_verified'])
        self.assertFalse(MODULE.analyze(compute.replace('timeouts 0', 'timeouts 1'))['api_verified'])
        interleaved = report.replace('nm-gpubench\n', 'Sandbox: unrelated lognm-gpubench\r\n')
        self.assertTrue(MODULE.analyze(interleaved)['benchmark_verified'])
        self.assertFalse(MODULE.analyze(report.replace('created 1', 'created 0'))['benchmark_verified'])
        self.assertFalse(MODULE.analyze(report.replace('fetch_blend_order PASS', 'fetch_blend_order MISSING'))['benchmark_verified'])
        self.assertFalse(MODULE.analyze(report + 'fetch_blend_order FAIL wrong 16\n')['benchmark_verified'])
        self.assertFalse(MODULE.analyze(report.replace('Qualcomm Adreno 750', 'Apple GPU'))['benchmark_verified'])
        self.assertFalse(MODULE.analyze(report + 'memorystatus: vktest [87] exceeded mem limit')['benchmark_verified'])
        self.assertFalse(MODULE.analyze(report + 'overall: FAIL\n')['benchmark_verified'])

    def test_duplicates_preserve_counts(self):
        result = MODULE.analyze(PASS + '[ 1.0]: ' + PASS)
        self.assertTrue(result['user_metal_verified'])
        self.assertEqual(result['submits'], 2)

    def test_failures_and_missing_rows(self):
        cases = [PASS.replace('drop 0', 'drop 1'), PASS.replace('retire 2', 'retire 1'),
                 PASS.replace('NXNM result=PASS pixels=256 wrong=0', ''),
                 PASS.replace('GPU clients opened 2', 'GPU clients opened 0'),
                 PASS.replace('IBs 2', 'IBs 0'),
                 PASS + '[vktest:87] FATAL exception\n',
                 PASS + 'pac_exception_triage: process vktest[87] hit a pac violation\n',
                 PASS + 'NXNM signal 0xb 0x1\n',
                 PASS + 'NXNM result=FAIL pixels=256 wrong=1\n']
        for text in cases:
            with self.subTest(text=text):
                self.assertFalse(MODULE.analyze(text)['user_metal_verified'])

    def test_stored_pac_failure(self):
        path = PATH.parents[1] / 'out/sm8650-loop/hw-nmv2-3/round-01/cdc.raw'
        if not path.exists():
            self.skipTest('Local device capture is absent')
        result = MODULE.replay(path.read_bytes())
        self.assertEqual(len(result['pac_pids']), 20)
        self.assertEqual(result['submits'], 0)
        self.assertFalse(result['user_metal_verified'])

    def test_device_positive_and_negative_controls(self):
        for run, verified in ((7, False), (8, False), (10, True), (11, True), (12, True)):
            path = PATH.parents[1] / f'out/sm8650-loop/hw-nmv2-{run}/round-01/cdc.raw'
            with self.subTest(run=run):
                if not path.exists():
                    self.skipTest('Local device capture is absent')
                report = MODULE.replay(path.read_bytes())
                self.assertTrue(report['user_metal_verified'])
                self.assertEqual(report['benchmark_verified'], verified)
                if verified:
                    self.assertEqual(report['fence_timeouts'], 0)
                    self.assertEqual(report['submits'], 229)
                    self.assertEqual(report['probe_starts'], 1)
                else:
                    self.assertTrue(report['benchmark_failures'])


if __name__ == '__main__':
    unittest.main()
