"""Check the two NX769J factory hardware revisions without merging DT overlays."""
import os
from pathlib import Path
import struct
import unittest

if __package__:
    from . import fdt
else:
    import fdt


@unittest.skipUnless(os.getenv('NX769J_FIRMWARE'), 'NX769J factory firmware directory required')
class OfficialHardware(unittest.TestCase):
    def test_overlays(self):
        raw = (Path(os.environ['NX769J_FIRMWARE']) / 'Official/9008/dtbo.img').read_bytes()
        magic, total, header, entry, count, table, _, version = struct.unpack_from('>8I', raw)
        self.assertEqual((magic, header, entry, version), (0xd7b7ab1e, 32, 32, 0))
        self.assertTrue(header <= table <= table + count * entry <= total <= len(raw))
        revisions = []
        for i in range(count):
            size, off = struct.unpack_from('>II', raw, table + entry * i)
            self.assertTrue(table + count * entry <= off < off + size <= total)
            blob = raw[off:off + size]
            if b'aw882xx_smartpa' not in blob:
                continue
            nodes = dict(fdt.walk(blob))
            def node(suffix):
                row, = (props for path, props in nodes.items()
                        if path.startswith('/fragment@') and path.endswith('/' + suffix))
                return row
            def cells(data):
                return struct.unpack('>' + 'I' * (len(data) // 4), data)
            with self.subTest(entry=i):
                revisions.append(cells(nodes['/']['qcom,msm-id'])[1])
                up = node('gpio_keys/vol_up')
                self.assertEqual(cells(up['gpios'])[1:], (6, 1))
                self.assertEqual(cells(up['debounce-interval']), (15,))
                slider = node('gpio_keys_nubia/game_sw')
                self.assertEqual(cells(slider['gpios'])[1:], (65, 0))
                self.assertEqual(cells(slider['gpion'])[1:], (182, 0))
                self.assertEqual(cells(slider['debounce-interval']), (30,))
                for address, channel in ((0x35, 0), (0x34, 1)):
                    amp = node(f'aw882xx_smartpa@{address:x}')
                    self.assertEqual(cells(amp['reg']), (address,))
                    self.assertEqual(cells(amp['sound-channel']), (channel,))
                    self.assertEqual(cells(amp['aw-rx-port-id']), (0x1006,))
                wlan = node('qcom,cnss-kiwi@b0000000')
                self.assertEqual(cells(wlan['wlan-en-gpio'])[1:], (16, 0))
                for suffix, mv in (('-io', 1800), ('-io12', 1200), ('-ant-share', 1800),
                                   ('-rfa2', 1316), ('-dig', 916), ('-rfa1', 1864),
                                   ('-aon', 976), ('', 940)):
                    self.assertEqual(cells(wlan[f'qcom,vdd-wlan{suffix}-config']),
                                     (mv * 1000, mv * 1000, 0, 0, 1))
        self.assertCountEqual(revisions, [0x10000, 0x20000])


if __name__ == '__main__':
    unittest.main()
