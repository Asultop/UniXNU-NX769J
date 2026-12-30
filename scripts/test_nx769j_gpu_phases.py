"""Exercise the phase and supply model with synthetic CDC rows."""
from collections import Counter
from hashlib import sha256
import unittest

if __package__:
    from . import nx769j_gpu_phases as phases
    from . import test_nx769j_gpu_window as sample
else:
    import nx769j_gpu_phases as phases
    import test_nx769j_gpu_window as sample


ARMED = b'NX769J GPU resident vote armed floor=1/1 render=6/3 touch=11 poll_ms=8\n'
TAIL = b'NX769J GTAIL id=7 us=219146 ms=243 polls=28 exit=6\n'
POWER = (b'[ 0.011002]: NX769J LOCALVBAT n=42 sid=7 status=valid mv=3687 code=4a irq=10\n'
         b'[ 0.015000]: NX769J FAN demand hot=455 sample=1 mv=3637 us=2700\n'
         b'[ 0.015500]: NX769J resident TSENS peak_dC=459 valid=1 trip=0 retries=1\n'
         b'[ 1.135000]: NX769J FAN auto on peak_dC=455 mv=3637 level=3\n'
         b'[ 1.135200]: NX769J FAN auto hall fall=263 rise=264 elapsed_us=500010 gap_us=111 '
         b'rpm_est=10540 breaks=0 skipped_us=0 periods=262 covered_us=497142 collisions=1\n')
BOOT = ARMED + sample.BASE + sample.GV + sample.GCLK + sample.GM + TAIL + POWER


class GpuPhases(unittest.TestCase):
    def test_separate_clocks_and_poll_intervals(self):
        request = [dict(event='end', id=7, step='left', us=39012)]
        output = phases.analyze(BOOT, [7], request)
        self.assertEqual(output['sha256'], sha256(BOOT).hexdigest())
        g, = output['gestures']
        self.assertEqual(g['action'], 'left')
        self.assertEqual(g['tail']['polls'], 28)
        self.assertEqual(g['clock']['touch']['cp_effective_mhz'], 834)
        self.assertEqual(g['exposure']['fan_wait']['polls'], 1)
        self.assertEqual(g['exposure']['other_supply']['polls'], 1)
        self.assertEqual(g['exposure']['supply']['model_in_contact_min_ms'], 0)
        self.assertEqual(g['first_matching_swap']['down_to_begin_us'], -100)
        self.assertEqual(g['phases']['contact']['swaps'], 0)
        self.assertEqual([e['kind'] for e in output['events']],
                         ['sid7', 'demand', 'temperature', 'on', 'hall'])
        self.assertEqual(output['events'][-1]['rpm'], 10540)

    def test_unknown_or_conflicting_windows(self):
        for raw in [BOOT.replace(sample.GV, b''), BOOT + TAIL.replace(b'polls=28', b'polls=27'),
                    BOOT.replace(b'us=219146', b'us=221000'), BOOT.replace(b'polls=28', b'polls=0'),
                    BOOT.replace(b'polls=28', b'polls=4294967296'), BOOT.replace(b'exit=6', b'exit=9')]:
            self.assertIsNone(phases.analyze(raw, [7])['gestures'][0]['tail'])
        diag = Counter()
        votes = dict(start_us=100, duration_ms=10, touch=1)
        self.assertIsNone(phases.tail_record([10100, 30, 3, 6], votes, 40000, diag))
        self.assertEqual(diag['unmatched_gtail'], 1)
        with self.assertRaises(ValueError):
            phases.analyze(phases.window.BOOT_LEASE * 2 + BOOT, [7])
        with self.assertRaises(ValueError):
            phases.analyze(b'NX769J EARLY dropped=0x0000000000000001\n' + BOOT, [7])

    def test_no_filled_in_rates(self):
        raw = BOOT.replace(ARMED, b'').replace(sample.CLOCK, b'')
        g, = phases.analyze(raw, [7])['gestures']
        self.assertIsNone(g['clock'])
        self.assertIsNone(g['moving_fps'])
        self.assertNotIn('model_min_ms', g['exposure']['fan_wait'])
        self.assertIsNone(g['action'])
        old, = phases.analyze(BOOT.replace(b' fan=1', b''), [7])['gestures']
        self.assertNotIn('fan_wait', old['exposure'])
        out = phases.analyze(BOOT + TAIL, [7], [dict(id=7, step='up', event='end', us=90000)])
        self.assertIsNone(out['gestures'][0]['action'])
        self.assertEqual(out['diagnostics']['gtail_echoes'], 1)

    def test_bounds_do_not_assign_individual_frames(self):
        for n, duration, floor, fan, lower, upper in [
                (66, 573, 12, 12, 96, 142), (67, 586, 20, 20, 160, 211),
                (66, 576, 39, 15, 120, 169), (66, 582, 0, 0, 0, 0)]:
            v = dict(samples=n, duration_ms=duration, start_us=1000000, floor=floor,
                     supply=floor, fan_wait=fan)
            result = phases.exposure(v, 8, 1400000)
            self.assertEqual(result['other_supply']['polls'], floor - fan)
            self.assertEqual(result['fan_wait']['model_min_ms'], lower)
            self.assertEqual(result['fan_wait']['model_max_ms'], upper)
            self.assertEqual(result['supply']['model_in_contact_min_ms'], 135 if floor == 39 else 0)
            self.assertNotIn('model_min_ms', phases.exposure(dict(v, duration_ms=5), 8, 1400000)['floor'])

    def test_phase_rejects_unmatched_pairs_and_missing_motion(self):
        clocks = dict(cp_qualified=True, panel_verified=True)
        a = (7, 31, 6000, 13000, 13002, 12000, 50, 106000)
        b = (7, 32, 14000, 20200, 20210, 19900, 51, 163600)
        latch = phases.fps.Latch
        arrivals = {13002: latch(81, 80, 15100, 1, 2500, 0, 13002),
                    20210: latch(82, 81, 23433, 1, 2500, 0, 20210)}
        row = phases.phase([a, b], arrivals, 5000, 24000, clocks, 120)
        self.assertEqual((row['median_cp_us'], row['confirmed_fps']), (3000, 120))
        for changed in [b[:6] + (52, 163600), b[:7] + (105000,), b[:5] + (22000, 51, 163600)]:
            self.assertIsNone(phases.phase([a, changed], arrivals, 5000, 24000, clocks, 120)['median_cp_us'])
        self.assertIsNone(phases.phase([a, b], arrivals, 5000, 22000, clocks, 120)['confirmed_fps'])
        self.assertIsNone(phases.phase([a, b], arrivals, 7000, 24000, clocks, 120)['median_swap_us'])


if __name__ == '__main__':
    unittest.main()
