import unittest

from nx769j_wallpaper import compare


class Wallpaper(unittest.TestCase):
    def test_stripe_and_clock(self):
        from PIL import Image
        base = Image.new("RGB", (1116, 2480))
        frame = base.copy()
        frame.putpixel((88, 280), (255, 0, 0))
        self.assertEqual(compare(base, frame)["changed"], 0)
        frame.paste((0, 0, 25), (0, 1900, 1116, 1902))
        result = compare(base, frame)
        self.assertEqual(result["changed"], 2232)
        self.assertEqual(result["max_channel_delta"], 25)
        self.assertNotEqual(result["sample_sha256"], result["reference_sha256"])

    def test_wrong_pose_or_size(self):
        from PIL import Image
        base = Image.new("RGB", (1116, 2480))
        frame = base.copy()
        frame.putpixel((0, 747), (1, 0, 0))
        for sample in (frame, frame.crop((0, 0, 558, 1240))):
            with self.assertRaises(ValueError):
                compare(base, sample)
