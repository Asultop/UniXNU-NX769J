"""Check offline battery comparisons against LocalPower and the existing CDC parser."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from . import nx769j_battery_residuals as report
    from .test_nx769j_qbg_audit import sample
else:
    import nx769j_battery_residuals as report
    from test_nx769j_qbg_audit import sample


CXX = os.getenv('CXX') or shutil.which('c++') or shutil.which('clang++')
PUBLISHED = b'NX769J LOCALPS cell_mv=3637 estimated_pct=21 external=1 capable=0 phase=7 charging=0'
TIMED = b'[   60.802762]: ' + PUBLISHED + b'\n'


def saved():
    first = sample().replace(b'state=DISABLED check=0', b'state=FULLON check=1').replace(b'e2,0087', b'e2,1983')
    data = first + b''.join(sample(i, 31+i*5, 206124+i*5) for i in range(2, 6))
    return data.replace(b'mv=3786 code=4c', b'mv=3637 code=49')


class BatteryResiduals(unittest.TestCase):
    @unittest.skipUnless(CXX, 'requires a host C++ compiler')
    def test_every_accepted_millivolt_matches_production(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root/'curve.cpp'
            exe = root/'curve.exe'
            source.write_text(r'''
#include "Nx769jLocalPower.h"
#include <cstdio>
int main() {
    for (unsigned mv=3000;mv<=4650;++mv)std::printf("%u\n",nx_local_power::estimate(mv));
}
''')
            subprocess.run([CXX, '-std=c++17', '-O2', '-Wall', '-Werror',
                            *shlex.split(os.getenv('CXXFLAGS', '')), '-I', report.LOCAL.parent,
                            str(source), '-o', str(exe)], check=True, timeout=30)
            expected = subprocess.check_output([exe], text=True, timeout=10)
            self.assertEqual(list(map(int, expected.split())), [report.estimate(i) for i in range(3000, 4651)])
        self.assertIsNone(report.estimate(2999))
        self.assertIsNone(report.estimate(4651))

    def test_neighbor_codes_keep_low_voltage_discontinuity(self):
        self.assertEqual(report.estimate(3550), 10)
        self.assertEqual(report.estimate(3549), 3)
        for mv, values in ((3587, (3, 13, 17)), (3637, (13, 17, 21)), (3687, (17, 21, 30))):
            row = report.sensitivity(mv, 1)
            self.assertEqual((row['minus_one_code_pct'], row['curve_pct'], row['plus_one_code_pct']), values)

    def test_android_is_grouped_by_state_and_weighted_by_rows(self):
        header = ('n,uptime_s,end_s,battery_status,battery_capacity,battery_voltage_now,'
                  'battery_current_now,usb_online,vbat,ib0,ib1\n')
        with tempfile.TemporaryDirectory() as space:
            a, b = Path(space)/'a.csv', Path(space)/'b.csv'
            a.write_text(header + '1,10,11,Charging,68,8400000,1800000,1,4185,93,93\n'
                         '2,14,15,Charging,80,8400000,1800000,1,4185,93,93\n'
                         '3,19,20,Charging,100,8800000,1900000,1,4434,93,93\n')
            b.write_text(header.replace('vbat,ib0,ib1', 'tz3,tz4,tz5') +
                         '1,20,21,Discharging,100,8400000,-500000,0,4235,93,93\n'
                         '2,25,26,Discharging,91,8300000,-500000,0,2999,93,93\n')
            rows = report.android([a, b])
            self.assertEqual((rows['samples'], rows['excluded_outside_curve']), (5, 1))
            charging, discharge = rows['curve_minus_android']
            self.assertEqual((charging['samples'], charging['mean_pp'], charging['max_pp']), (3, 14.667, 28))
            self.assertEqual((discharge['mean_pp'], discharge['mean_absolute_pp']), (-3, 3))
            first = rows['voltage_bins'][0]
            self.assertEqual((first['curve_pct'], first['min_diff_pp'], first['max_diff_pp']), (96, 16, 28))
            with self.assertRaisesRegex(ValueError, 'duplicated Android'):
                report.android([a, a])

    def test_recheck_echo_and_fragments_are_not_reference_charge(self):
        data = saved() + TIMED + PUBLISHED + b'\n31865]: ' + PUBLISHED + b'\n'
        row = report.resident(data, {'voltage_bins': [dict(bcl_mv=3637)]})
        self.assertEqual(row['shared_android_bcl_mv'], [3637])
        self.assertEqual(row['recheck_by_phase'], {'FULLON': 1})
        self.assertEqual(row['excluded_timestamp_fragments'], 1)
        self.assertEqual(row['published_minus_curve']['samples'], 1)
        self.assertEqual(row['published_minus_curve']['mean_pp'], 4)
        self.assertEqual(row['timed_publications'][0]['time_us'], 60802762)
        for key in ('live_soc_pct', 'resident_soc_error_pp', 'hardware_counter_uah', 'net_current_ua'):
            self.assertIsNone(row[key])
        self.assertIsNone(report.resident(saved())['published_minus_curve'])

    def test_malformed_publications_and_incomplete_samples(self):
        for broken in (TIMED+TIMED, TIMED.replace(b'21 ', b'101 '), TIMED.replace(b'3637', b'3638'),
                       TIMED.replace(b'charging=0', b'charging=1'), TIMED.replace(b'phase=7', b'phase=8')):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                report.resident(saved()+broken)
        data = saved().replace(b'NX769J LOCALVBAT n=1 sid=7', b'interrupted')
        with self.assertRaises(ValueError):
            report.resident(data)
        result = report.resident(data, report_incomplete=True)
        self.assertEqual(result['samples'], 4)
        self.assertEqual(result['recheck_by_phase'], {})
        self.assertEqual(result['excluded'], [dict(sample=1, missing=['LOCALVBAT'])])


if __name__ == '__main__':
    unittest.main()
