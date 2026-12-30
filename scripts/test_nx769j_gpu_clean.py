from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nx769j_gpu_clean import parse


ROW = (b'NX769J GCLEAN id=100 v=1 mode=1 us=123 n=3 kib=65100 t=1500/560 '
       b'src=3/1/0/1500 w=0/0/0/3 cancel=1/1/0 err=0 drop=0\n')


class Clean(unittest.TestCase):
    def test_echo_and_totals(self):
        data = ROW + b'[ 0.183123]: ' + ROW + ROW.replace(b'id=100', b'id=102')
        t = parse(data, {100: 123, 102: 123}, True)['totals']
        self.assertEqual((t['source_size_mean_us'], t['source_size_reads']), (500, 6))
        self.assertEqual(t['canceled'], [2, 2, 0])

    def test_reject_stale_or_incomplete(self):
        for bad in [b'', ROW[:-1], ROW + ROW.replace(b'560', b'540'),
                    ROW.replace(b'err=0', b'err=1'), ROW.replace(b'drop=0', b'drop=3'),
                    ROW.replace(b'us=123', b'us=456'), ROW.replace(b'mode=1', b'mode=0'),
                    ROW.replace(b'cancel=1', b'cancel=5'), ROW.replace(b'src=3', b'src=4'),
                    ROW.replace(b'3 kib', b'1 kib'), ROW.replace(b'65100', b'65099'),
                    ROW.replace(b'3/1/0/', b'3/4294967296/0/')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(bad, {100: 123}, True)


if __name__ == '__main__':
    unittest.main()
