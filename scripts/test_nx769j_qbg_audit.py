"""Offline QBG evidence checks. Timed rows use the R322 capture format."""
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import nx769j_qbg_audit as audit
else:
    import nx769j_qbg_audit as audit


def sample(n=1, second=36, raw=206129):
    prefix = f'[{second:5d}.844'
    rows = [
        f'{prefix}235]: NX769J RTC n={n} apid=51 status=0 raw={raw} ticks={second*19200000} hz=19200000',
        f'{prefix}267]: NX769J WALL n={n} seconds={1798335273+second} usec=19487',
        f'{prefix}557]: NX769J LOCALVBAT n={n} sid=1 status=no-adc mv=0 code=00 irq=10',
        f'{prefix}632]: NX769J LOCALVBAT n={n} sid=7 status=valid mv=3786 code=4c irq=10',
        f'{prefix}999]: NX769J SCPQ n={n} usb=1 dc=0 path=usb state=DISABLED check=0 sel=1 raw=29,04,e2,0087',
        f'[{second:5d}.845122]: NX769J QBG n={n} apid=521 ocv=4d79,4b63 pon_mv=3860,3756 '
        'ibat_raw=c079 ibat2=8000 present2=0 mode=00',
    ]
    return ''.join(row + '\r\n' + row.split(']: ')[1] + '\n' for row in rows).encode()


class PowerEvidence(unittest.TestCase):
    def test_unknown_firmware_has_no_calibration_authority(self):
        with tempfile.TemporaryDirectory() as space:
            base = Path(space)
            for family in ('O', 'H'):
                (base / (family+'adsp.b20')).write_bytes(b'pmqbg_get_accumulator_properties')
                (base / (family+'adsp_dtb.b01')).write_bytes(b'CFGL')
            with self.assertRaises(ValueError):
                audit.audit_firmware(base)

    def test_no_percentage_transfer_to_an_unseen_voltage(self):
        cdc = audit.audit_cdc(sample())
        windows = {'voltage_bins': [dict(bcl_mv=4185, status='Charging')]}
        self.assertEqual(audit.overlap(cdc, windows), [])

    def test_android_samples_stay_in_their_own_windows(self):
        header = ('n,uptime_s,end_s,battery_status,battery_capacity,battery_voltage_now,'
                  'battery_current_now,usb_online,vbat,ib0,ib1,charge_counter\n')
        with tempfile.TemporaryDirectory() as space:
            a, b = Path(space)/'a.csv', Path(space)/'b.csv'
            a.write_text(header + '1,10,11,Charging,68,8400000,1800000,1,4235,93,93,100000\n'
                         '2,14,15,Charging,69,8400000,1800000,1,4235,93,93,103000\n')
            b.write_text(header.replace('vbat,ib0,ib1', 'tz3,tz4,tz5').replace(',charge_counter', '')
                         + '1,20,21,Charging,80,8400000,1800000,1,4235,93,93\n')
            result = audit.audit_android([a, b])
            self.assertEqual(result['samples'], 3)
            self.assertEqual(result['worst_ambiguity_pp'], 12)
            self.assertEqual(result['windows'][0]['counter_delta_uah'], 3000)
            self.assertEqual(result['windows'][0]['sampled_integral_uah'], 2000)
            self.assertNotIn('counter_delta_uah', result['windows'][1])
            raw = a.read_text()
            for broken in (raw.replace('2,14,15', '2,50,51'), raw.replace('2,14,15', '4,14,15'),
                           raw.replace('2,14,15', '2,9,10'), raw.replace('103000', '-1')):
                a.write_text(broken)
                with self.assertRaises(ValueError):
                    audit.audit_android([a])

    def test_paired_rows_do_not_infer_current_or_soc(self):
        result = audit.audit_cdc(sample() + sample(2, 41, 206134))
        self.assertEqual(result['samples'], 2)
        self.assertEqual(result['sid7_mv'], {3786: 2})
        self.assertEqual(result['pon_mv'], {'3860,3756': 2})
        self.assertEqual(result['ibat_raw'], {'c079': 2})
        self.assertEqual(result['ibat2_present'], 0)
        self.assertEqual(result['rtc']['elapsed_s'], 5)
        for field in ('net_current_ua', 'hardware_counter_uah', 'live_soc_pct'):
            self.assertIsNone(result[field])

    def test_reject_mixed_or_inconsistent_capture(self):
        bad = [sample() + sample(), sample() + sample(3, 41, 206134),
               sample() + sample(2, 41, 206120), sample() + sample(2, 41, 206160)]
        for token, replacement in ((b'code=4c', b'code=7f'), (b'mv=3786', b'mv=3785'),
                                   (b'present2=0', b'present2=1'), (b'3860,3756', b'3861,3756'),
                                   (b'raw=29', b'raw=09'), (b'QBG n=', b'MISSING n='),
                                   (b'36.845122', b'56.845122')):
            bad.append(sample().replace(token, replacement))
        for i, capture in enumerate(bad):
            with self.subTest(case=i), self.assertRaises(ValueError):
                audit.audit_cdc(capture)

    def test_disclose_split_sample_without_using_its_untimed_echo(self):
        part = sample(2, 41, 206134).replace(b']: NX769J LOCALVBAT', b']: 769J LOCALVBAT')
        data = sample() + part
        with self.assertRaises(ValueError):
            audit.audit_cdc(data)
        result = audit.audit_cdc(data, report_incomplete=True)
        self.assertEqual(result['excluded'], [dict(sample=2, missing=['LOCALVBAT'])])
        self.assertEqual((result['samples'], result['sid7_mv']), (1, {3786: 1}))
        for broken in (data.replace(b'code=4c', b'code=01'), data + part,
                       sample().replace(b']: NX769J LOCALVBAT', b']: 769J LOCALVBAT')):
            with self.assertRaises(ValueError):
                audit.audit_cdc(broken, report_incomplete=True)


if __name__ == '__main__':
    unittest.main()
