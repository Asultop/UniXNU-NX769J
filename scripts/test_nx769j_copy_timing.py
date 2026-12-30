"""Check contact timing independently of hardware flip measurements."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nx769j_copy_timing import analyze


def point(phase, t):
    return f'NX769J TL p id=7 phase={phase} x=5 y={phase} us={t}\n'.encode()


def copy(n, q, token=7, tries=1):
    return (f'NX769J TL c id={token} n={n} q={q} start={q+3} ready={q+8} '
            f'copy={q+20} us={q+28} tries={tries}\n').encode()


def gesture(rows):
    return analyze(point(1, 100) + point(2, 120) + rows + point(3, 1100))


class CopyTiming(unittest.TestCase):
    def test_physical_staging_is_independent_of_scripted_contacts(self):
        row = (b'NX769J MOTION n=3 start_us=50000 last_us=100000 gap_us=30000 '
               b'queue_us=15000 producer_us=900 gc_us=3300 copy_us=3300 retire_us=99 retries=2\n')
        out = analyze(b'[  0.100100]: ' + row + row)
        self.assertEqual(out['gestures'], [])
        window, = out['physical_windows']
        self.assertEqual((window['staging_fps'], window['max_gap_us']), (40, 30000))
        self.assertEqual((window['mean_us']['producer'], window['retries']), (300, 2))
        for bad in (row.replace(b'n=3', b'n=31'), row.replace(b'30000', b'24000'), row[:-1]):
            result = analyze(bad)
            self.assertEqual(result['physical_windows'], [])
            self.assertEqual(result['diagnostics']['malformed_motion'], 1)
        self.assertEqual(analyze(row + row.replace(b'retries=2', b'retries=3'))['physical_windows'], [])
        tail = row.replace(b'n=3', b'n=1').replace(b'100000', b'50000').replace(b'30000', b'0')
        self.assertIsNone(analyze(tail)['physical_windows'][0]['staging_fps'])

    def test_echo_retry_and_late_store(self):
        first = copy(3, 100, tries=2)
        result = gesture(copy(2, 50, 6) + first*2 + copy(4, 700) + copy(5, 1090))
        self.assertEqual((result['staging_rows'], result['latch_rows']), (4, 0))
        row, = result['gestures']
        self.assertEqual(row['copies_in_contact'], 2)
        self.assertEqual(row['after_lift'], 1)
        self.assertEqual(row['retries'], 1)
        self.assertEqual(row['first_copy_us'], 28)
        self.assertEqual(row['interval_us']['max'], 600)
        self.assertEqual(row['copies_per_contact_second'], 2000)
        self.assertEqual([row[k + '_us']['p50'] for k in
                          ('queue', 'producer', 'worker', 'copy', 'total')], [3, 5, 12, 8, 28])

    def test_exclude_missing_conflicting_and_invalid_intervals(self):
        for rows in (b'', copy(1, 102), copy(1, 102) + copy(3, 202),
                     copy(1, 102) + copy(2, 110),
                     copy(1, 102) + copy(2, 202) + copy(2, 203),
                     copy(1, 102) + copy(2, 202) + copy(3, 302, tries=0),
                     copy(1, 102) + copy(2, 202) + b'NX769J TL c id=7 n=3\n'):
            with self.subTest(rows=rows):
                row, = gesture(rows)['gestures']
                self.assertIsNone(row['copies_per_contact_second'])

    def test_cancelled_or_lost_stream(self):
        self.assertFalse(analyze(point(1, 1) + copy(1, 9) + point(4, 90))['gestures'])
        with self.assertRaises(ValueError):
            gesture(b'NX769J WD RESET\n')


if __name__ == '__main__':
    unittest.main()
