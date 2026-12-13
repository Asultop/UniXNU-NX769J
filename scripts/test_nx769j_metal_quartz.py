"""Check the captured QuartzCore quads against the Metal replay's actual index list."""
import re
import struct
import unittest
from pathlib import Path


METAL = Path(__file__).resolve().parents[1] / 'third_party/data-a-live/metal'


def corners(fixture, name):
    blob = re.search(rf'{name}_vertices\[192\] = \{{([^}}]+)\}}', fixture)[1]
    records = bytes(int(v, 16) for v in re.findall('0x([0-9a-f]{2})', blob))
    xy = list(struct.iter_unpack('<ff40x', records))
    # Match the replay's min/max mapping. Double coordinates for exact pixel centres.
    axes = [[(v - min(axis)) * 128 / (max(axis) - min(axis)) for v in axis]
            for axis in zip(*xy)]
    return list(zip(*axes))


def coverage(points, indices):
    counts = [0] * (64 * 64)
    for start in (0, 3):
        a, b, c = (points[i] for i in indices[start:start + 3])
        edges = []
        for (x, y), (u, v) in ((a, b), (b, c), (c, a)):
            dx, dy = u - x, v - y
            edges.append((-dy, dx, dy * x - dx * y))
        sign = 1 if sum(e[2] for e in edges) > 0 else -1
        for i in range(len(counts)):
            x, y = 2 * (i % 64) + 1, 2 * (i // 64) + 1
            for ax, ay, offset in edges:
                distance = sign * (ax * x + ay * y + offset)
                # Include only top and left edges so an exact diagonal is counted once.
                if distance < 0 or (distance == 0 and (sign * ax, sign * ay) <= (0, 0)):
                    break
            else:
                counts[i] += 1
    return counts.count(0), counts.count(2)


class QuartzCoverage(unittest.TestCase):
    def test_captured_quads(self):
        fixture = (METAL / 'mtltest_qc.h').read_text(encoding='utf-8')
        replay = (METAL / 'mtltest_qc_replay.h').read_text(encoding='utf-8')
        index_list = re.search(r'indices\[6\] = \{([^}]+)\}', replay)[1]
        indices = [int(v) for v in index_list.split(',')]
        self.assertEqual(len(indices), 6)
        for name in ('qc0', 'qc2'):
            with self.subTest(draw=name):
                points = corners(fixture, name)
                self.assertEqual(len(points), 4)
                self.assertEqual(coverage(points, [0, 1, 2, 2, 1, 3]), (992, 1056))
                self.assertEqual(coverage(points, indices), (0, 0))


if __name__ == '__main__':
    unittest.main()
