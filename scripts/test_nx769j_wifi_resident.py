"""Offline checks for the Resident WCN survey. No driver or hardware calls."""
from hashlib import sha256
import json
from pathlib import Path
import struct
import tempfile
import unittest

if __package__:
    from . import nx769j_wifi_resident as radio
else:
    import nx769j_wifi_resident as radio


DB = b'NX769J PEER cmd-db arc=1 cx=30030 mx=30040 xo=300d0 wcn=ff reads=3939'
MAP = b'NX769J PEER smem=1 cmd=1 writes=0'
PINS = (b'NX769J PEER wlan=0 core=22f801 phy=222801 off=3f bt=0 se=80004000 gates=1 '
        b'pin=0 mux=0 oe=0 in=60 latch=0')
RSC = b'NX769J ADSP passive bcm=1 matched=8 rsc=30200 idle=7 pending=0 empty=1'


def sample(*events):
    return radio.BOOT_LEASE + b''.join(f'[   50.{i:06d}]: '.encode() + event + b'\n' + event + b'\n'
                                      for i, event in enumerate(events))


RAW = sample(DB, MAP, PINS, RSC)


class ResidentWifi(unittest.TestCase):
    def test_r355_mask_order_and_bit_meanings(self):
        report = radio.survey(RAW.replace(b'phy=222801', b'ph\r\nNX769J WD ACK 12341234\r\ny=222801'))
        self.assertEqual(report['radio_us'], 50000002)
        self.assertEqual([p['gpio'] for p in report['pins'] if p['level']], [95, 96])
        self.assertFalse(any(p['mux'] or p['oe'] or p['latch'] for p in report['pins']))
        self.assertEqual(report['pcie0']['off'], ['slv_axi', 'mstr_axi', 'cfg_ahb', 'aux', 'pipe', 'slv_q2a_axi'])
        self.assertFalse(report['pcie0']['gdsc_conditions_met'])
        self.assertEqual(report['uart14']['off'], ['se6'])
        self.assertEqual([s['shared_with_bt'] for s in report['supplies']], [True]*6 + [False]*2)
        self.assertTrue(all(s['resolved'] for s in report['supplies']))
        self.assertTrue(report['drv2']['empty'])
        self.assertEqual(report['ownership'], 'unverified')

    def test_ideal_clock_values_still_prove_no_owner_or_link(self):
        raw = RAW.replace(b'22f801', b'80000000').replace(b'222801', b'80000000')
        raw = raw.replace(b'off=3f', b'off=0').replace(b'80004000 gates=1', b'4000 gates=0')
        report = radio.survey(raw)
        self.assertTrue(report['pcie0']['gdsc_conditions_met'])
        self.assertEqual(report['pcie0']['off'] + report['uart14']['off'], [])
        self.assertEqual(report['ownership'], 'unverified')
        self.assertEqual((report['uart_protocol'], report['pcie_link']), ('unobserved', 'unobserved'))

    def test_missing_keys_and_phy_rate_bit(self):
        report = radio.survey(RAW.replace(b'wcn=ff', b'wcn=7e').replace(b'off=3f', b'off=40'))
        self.assertEqual([s['key'] for s in report['supplies'] if not s['resolved']], ['ldob15', 'smpi4'])
        self.assertEqual(report['pcie0']['off'], ['phy_rchng'])

    def test_unusable_surveys(self):
        for old, new in ((b'pin=0', b'pin=3'), (b'bt=0', b'bt=2'), (b'wlan=0', b'wlan=1'),
                         (b'gates=1', b'gates=0'), (b'cmd=1', b'cmd=0'), (b'writes=0', b'writes=1'),
                         (b'in=60', b'in=80'), (b'3939', b'8193'), (b'phy=222801', b'phy=ffffffff')):
            with self.subTest(new=new), self.assertRaises(ValueError):
                radio.survey(RAW.replace(old, new))
        for raw in (RAW + RAW, sample(DB, MAP, RSC), sample(DB, MAP, PINS, PINS, RSC),
                    sample(MAP, DB, PINS, RSC), RAW.replace(b'[   50.000002]: ', b'')):
            with self.assertRaises(ValueError):
                radio.survey(raw)

    def test_linked_tables(self):
        data = b''.join(struct.pack('<9s3xI', k.encode(), uv) for k, uv, _, _ in radio.board.RAILS)
        data += struct.pack('<7I', 16, 17, 18, 19, 94, 95, 96)
        seg = [dict(name='__TEXT', off=0, va=4096, size=len(data), filesize=len(data))]
        names = {'__ZN8nx_radioL8suppliesE': 4096, 'nx_radio11inspectPinsE4pins': 4096+128}
        radio.check_tables(data, seg, names)
        for byte in (0, 12, 112, 128, 152):
            changed = bytearray(data)
            changed[byte] ^= 1
            with self.subTest(byte=byte), self.assertRaises(ValueError):
                radio.check_tables(changed, seg, names)
        with self.assertRaises(ValueError):
            radio.check_tables(data, [{**seg[0], 'filesize': len(data)-1}], names)

    @unittest.skipUnless(radio.ARCHIVE.is_file(), 'saved Android facts unavailable')
    def test_archived_vendor_and_changed_routes(self):
        nodes = radio.tree(radio.read_fdt(radio.ARCHIVE))
        radio.check_routes(nodes)
        b = radio.board
        for path, key in ((b.DRV, 'qcom,drv-id'), (b.DRV, 'qcom,tcs-offset'),
                          (b.DRV + '/channel@0', 'qcom,tcs-config'), (b.UART, 'interrupts-extended'),
                          (b.RC, 'msi-map'), (b.RADIO, 'supported-ids'), (b.BT, 'qcom,bt-reset-gpio')):
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                radio.check_routes({**nodes, path: {**nodes[path], key: b''}})

    def test_reject_cross_boot_and_stale_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ('candidate', 'handset', 'handset-cdc', 'logs'):
                (root / folder).mkdir()
            (root/'kernel.macho').write_bytes(b'test')
            (root/'handset-cdc/cdc.raw').write_bytes(RAW)
            pair = {'boot_a': 'a'*64, 'vendor_boot_a': 'b'*64}
            records = {
                'handset/install-record': dict(binding='c'*64, verified=True, candidate=pair, readback=pair),
                'handset-cdc/record': dict(binding='c'*64, bytes=len(RAW)),
                'logs/loader-timing': dict(capture_sha256=sha256(RAW).hexdigest()),
                'candidate/manifest': dict(output_sha256=pair['boot_a'], entries=[],
                                           inputs=dict(target='ios-27.0.1-24A446'),
                                           vendor_boot_a=dict(output_sha256=pair['vendor_boot_a'])),
            }
            for key, change, message in (
                    ('handset/install-record', {'readback': dict(pair, boot_a='d'*64)}, 'installation'),
                    ('handset-cdc/record', {'binding': 'd'*64}, 'installation'),
                    ('logs/loader-timing', {'capture_sha256': 'a'*64}, 'digest'),
                    ('candidate/manifest', {}, 'kernel')):
                for filename, data in records.items():
                    (root / (filename+'.json')).write_text(json.dumps(data | change if filename == key else data))
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, message):
                    radio.audit(root, root, radio.ARCHIVE)


if __name__ == '__main__':
    unittest.main()
