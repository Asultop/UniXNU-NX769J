"""Check D94AP OPP, GPU and ADSP scheduling with host harnesses and the CDC parser."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from nx769j_cdc_boot import ObserverText


class ObserverTests(unittest.TestCase):
    def test_xnu_subsecond_ticks(self):
        cc = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
        if not cc:
            self.skipTest('C compiler required')
        patches = Path(__file__).resolve().parents[1] / 'patches/xnu-12377'
        name = 'nx769j-timebase.patch'
        self.assertEqual((patches / 'series').read_text().splitlines().count(name), 1)
        # Compile the actual hunk, including XNU's removal of whole seconds.
        body = '\n'.join(line[1:] for line in (patches / name).read_text().splitlines()
                         if line.startswith((' \t', '+\t')))
        program = r"""
#include <stdint.h>
#include <assert.h>
#define USEC_PER_SEC 1000000u
static void convert(uint64_t abstime, uint32_t rtclock_sec_divisor, uint64_t *secs, uint32_t *microsecs) {
    uint64_t t64;
""" + body + r"""
}
int main(void) {
    const uint32_t frequencies[] = {19200000, 24000000};
    for (unsigned i = 0; i < 2; ++i) {
        uint32_t hz = frequencies[i], us;
        uint64_t whole, start = UINT64_C(1000000000) * hz;
        for (uint32_t t = 0; t <= hz; ++t) {
            convert(start + t, hz, &whole, &us);
            assert(whole == 1000000000 + (t == hz));
            assert(us < USEC_PER_SEC);
            if (t < hz) assert(us == (i ? t / 24 : (5 * t) / 96));
            else assert(us == 0);
        }
    }
}
"""
        with tempfile.TemporaryDirectory() as work:
            source, binary = Path(work) / 'ticks.c', Path(work) / 'ticks.exe'
            source.write_text(program, encoding='ascii')
            subprocess.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', str(source),
                            '-o', str(binary)], check=True)
            subprocess.run([binary], check=True, timeout=5)

    def test_thermal_trip_selects_minimum_row(self):
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        source = Path(__file__).resolve().parents[1] / 'package/cpu/tests/Tsens.cpp'
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / 'tsens.exe'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(source),
                            '-o', str(binary)], check=True)
            subprocess.run([binary], check=True, timeout=5)

    def test_activity_wakes_the_epss_sampler(self):
        root = Path(__file__).resolve().parents[1]
        panel = (root / 'package/usb/Nx769jPanel.c').read_text(encoding='utf-8')
        observer = (root / 'package/cpu/ObserverEpss.cpp').read_text(encoding='utf-8')
        owners = (root / 'package/gpu/GpuJobOwners.h').read_text(encoding='utf-8')
        start = panel.index('static void smp_wait(')
        worker = panel[start:panel.index('static unsigned enabled;', start)]
        self.assertIn('assert_wait_timeout', worker)
        self.assertIn('thread_wakeup', panel[:start])
        self.assertIn('smp_wait(interval)', worker)
        self.assertIn('if (nx769j_smp_wake) nx769j_smp_wake();', observer)
        self.assertIn('owner == Backboardd && stage == Submitted && nx769j_smp_wake', owners)
        self.assertIn('kTouchBoostNs = 1000000000ULL', observer)
        self.assertIn('kTouchWakeNs = 16000000ULL', observer)
        self.assertIn('bool full = true;', observer)
        self.assertIn('nx769j-opp-full=0 retains', observer)
        # houji keeps the watchdog backend separate. An input/GPU wake may
        # advance the governor but must not create a watchdog feed itself.
        wake = panel[panel.index('void nx769j_smp_wake(void)'):start]
        self.assertNotIn('nx769j_kernel_heartbeat', wake)
        self.assertIn('kernel_watchdog = control && flag("nx769j-kick");', worker)

    def test_opp_read_only_after_smp(self):
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        source = Path(__file__).resolve().parents[1] / 'package/cpu/tests/ObserverEpss.cpp'
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / 'opp.exe'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(binary)], check=True)
            self.assertEqual(subprocess.check_output([binary, 'off'], timeout=5), b'')
            failed = subprocess.check_output([binary, 'no-tm'], timeout=5)
            self.assertIn(b'THERM n=1 deciC=-401,-401,-401,-401 gpu=-401 retry=0', failed)
            self.assertNotIn(b'OPP n=', failed)
            controlled = subprocess.check_output([binary, 'control'], timeout=5)
            self.assertIn(b'DVFS stop d=2 reason=external-request', controlled)
            self.assertIn(b'CX blocked map=1 supply=0 mv=0 good=0 trip=0 stale=1 domains=0xe', controlled)
            self.assertIn(b'stale=0 domains=0x0 sensors=0x10', controlled)
            self.assertIn(b'stale=1 domains=0x0 sensors=0x0', controlled)
            guarded = subprocess.check_output([binary, 'bcl'], timeout=5)
            self.assertIn(b'CX blocked map=1 supply=0 mv=3986 good=1 trip=0', guarded)
            self.assertIn(b'CX blocked map=1 supply=0 mv=3986 good=0 trip=1', guarded)
            self.assertIn(b'BCL window samples=1 invalid=0 min_mv=3986 floor=1 band=0 good=1', guarded)
            self.assertIn(b'BCL sid=1 state=no-adc', guarded)
            self.assertIn(b'BCL trip sid=7 levels=2', guarded)
            self.assertIn(b'BCL low sid=7 mv=3238 samples=4', guarded)
            self.assertNotIn(b'BCL trip sid=1', guarded)
            raw = subprocess.check_output([binary], timeout=5)
            full_run = subprocess.check_output([binary, 'full'], timeout=5)
            conservative = subprocess.check_output([binary, 'conservative'], timeout=5)
        self.assertLess(raw.index(b'THERM n=1 '), raw.index(b'OPP mapped'))
        self.assertIn(b'OPP mapped epss=1 tm=1', full_run)
        self.assertIn(b'ceiling=full touch_ms=1000 wake_ms=16', full_run)
        self.assertIn(b'ceiling=conservative touch_ms=1000 wake_ms=16', conservative)
        self.assertNotIn(b'OPP n=1 ', raw)
        for d, expected in enumerate((0, 50, 60, 30)):
            self.assertIn(f'OPP n=3 d={d} khz={960000 + 19200 * d} busy={expected} '.encode(), raw)
        self.assertIn(b'THERM n=1 deciC=428,428,428,428 gpu=-401 retry=2', raw)
        self.assertIn(b'OPP n=4 d=0 unavailable enable=0x0', raw)
        self.assertIn(b'OPP n=4 d=1 unavailable enable=0xffffffff', raw)
        self.assertIn(b'busy=30 slots=3 req=2,1,-1', raw)
        probe = ObserverText()
        for pos in range(0, len(raw), 7):
            probe.console(raw[pos:pos + 7])
        events = list(probe.progress.events.values())
        self.assertEqual(sum(row.startswith('NX769J LUT d=') for row in events), 4)
        self.assertEqual(sum(row.startswith('NX769J OPP n=2 ') for row in events), 4)
        self.assertEqual(sum(row.startswith('NX769J THERM n=1 ') for row in events), 1)
        self.assertFalse(any(' n=3 ' in row for row in events))
        self.assertIsNone(probe.failure)


class SmpScheduleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
        if not cc:
            raise unittest.SkipTest('C compiler required')
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.binary = Path(work.name) / 'smp.exe'
        source = Path(__file__).resolve().parents[1] / 'package/cpu/tests/ObserverSmp.c'
        subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(cls.binary)], check=True)

    def capture(self, scenario):
        raw = subprocess.check_output([self.binary, scenario], timeout=5)
        probe = ObserverText()
        for pos in range(0, len(raw), 7):
            probe.console(raw[pos:pos + 7])
        self.assertIsNone(probe.failure)
        gpu = [line for line in raw.decode().splitlines() if line.startswith('NX769J GPU ')]
        return gpu, list(probe.progress.events.values())

    def test_ram42_racing_start_count_preserves_thermal_and_requires_full_progress(self):
        gpu, events = self.capture('ram42')
        self.assertIn('NX769J SMP count running=5 verified=6', events)
        self.assertIn('NX769J GPU dispatch mode=cx reports=1 poll=0', gpu)

    def test_deferred_reason_changes_and_final_gate_survives_cdc_deduplication(self):
        gpu, events = self.capture('ram32')
        waits = [line for line in gpu if 'CX deferred' in line]
        self.assertEqual(len(waits), 2, gpu)
        self.assertIn('reason=smp', waits[0])
        self.assertIn('seen_timer=0xf seen_ipi=0x7e', waits[0])
        self.assertIn('reason=opp', waits[1])
        self.assertIn('seen_timer=0x7f seen_ipi=0x7f', waits[1])
        for wait in waits:
            self.assertIn(wait, events)
        self.assertIn('CX skipped after 12 reports reason=opp', gpu[-1])
        self.assertIn(gpu[-1], events)
        self.assertIn('NX769J GPU GMU released private=1 mapped=0', events)

    def test_last_report_can_still_dispatch(self):
        gpu, events = self.capture('last')
        self.assertIn('NX769J GPU dispatch mode=cx reports=12 poll=0', events)
        self.assertFalse(any('skipped' in line for line in gpu))
        self.assertIn('GMU released', gpu[-1])

    def test_no_control_skips_after_twelve_reports_without_opp_calls(self):
        gpu, events = self.capture('control')
        self.assertEqual(len(gpu), 3, gpu)
        self.assertIn('CX deferred reason=control', gpu[0])
        self.assertIn(gpu[0], events)
        self.assertIn('CX skipped after 12 reports reason=control', gpu[-1])

    def test_read_only_and_terminal_modes(self):
        for scenario, expected in (
            ('off', []),
            ('conflict', ['NX769J GPU skipped reason=mode']),
            ('preflight', ['NX769J GPU CX skipped reason=preflight']),
            ('ro', ['NX769J GPU GMU released private=1 mapped=0']),
        ):
            with self.subTest(scenario=scenario):
                gpu, events = self.capture(scenario)
                self.assertEqual(gpu, expected)
                for line in gpu:
                    self.assertIn(line, events)

    def test_adsp_scans_twelve_complete_reports_even_after_gpu_exit(self):
        self.capture('adsp')

    def test_adsp_stays_stopped_after_transient_topology_loss(self):
        self.capture('adsp-lost')

    def test_poll_dispatches_once_without_consuming_reports_or_hiding_cx_status(self):
        gpu, events = self.capture('poll')
        blocked = [line for line in gpu if 'CX blocked' in line]
        self.assertEqual(len(blocked), 5, gpu)  # Report, then ticks 20, 40, 60 and 80.
        self.assertIn(blocked[0], events)
        self.assertEqual(sum('CX deferred reason=opp reports=1' in line for line in gpu), 1)
        self.assertIn('NX769J GPU dispatch mode=cx reports=1 poll=1', events)
        self.assertIn('NX769J GPU CX status=4 writes=1', events)
        self.assertIn('GMU released', gpu[-1])

    def test_poll_releases_before_topology_recovers(self):
        gpu, events = self.capture('lost')
        self.assertEqual(sum('CX blocked' in line for line in gpu), 1)
        self.assertIn('GMU released', gpu[-2])
        self.assertIn('CX skipped reason=topology reports=1', gpu[-1])
        self.assertIn(gpu[-1], events)
