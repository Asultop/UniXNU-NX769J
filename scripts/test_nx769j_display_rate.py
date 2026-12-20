from pathlib import Path
import runpy
import unittest

summarize = runpy.run_path(str(Path(__file__).with_name("nx769j_display_rate.py")))["summarize"]


class FrameTests(unittest.TestCase):
    def test_swap_deltas_skip_duplicates_idle_and_resets(self):
        def row(t, n):
            return (f"[ {t}.00]: NX769J GOP totals swaps={n} refused=0 copies={n} "
                    f"retired={n} blanks=0 errors=0\n").encode()
        capture = row(1, 290) + row(11, 290) + row(21, 327) + row(21, 327) + row(31, 386) + row(1, 0)
        rows = summarize(capture)["swap_intervals"]
        self.assertEqual([x["retired_per_s"] for x in rows], [3.7, 5.9])

    def test_duplicate_and_partial_frames(self):
        row = (b"NX769J RATE end=3000000 format=RGhA n=10 us=1000000 mdp=30 counter=360a4 "
               b"cache=60000 convert=330000 post=20000 latch=110000 max=120000 late=10\n")
        windows = summarize(row + row + row[:44])["active_windows"]
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0]["latched_fps"], 10)
        self.assertEqual(windows[0]["counter_hz"], 30)
        self.assertEqual(windows[0]["mean_ms"]["other"], 48)
        self.assertFalse(summarize(row.replace(b"330000", b"1330000"))["active_windows"])

    def test_require_valid_pixels_and_time(self):
        row = (b"NX769J M2VBENCH event=result pid=30 format=BGRA8Unorm frames=72 elapsed_us=300000 "
               b"fps_milli=240000 first_ok=1 last_ok=1 ok=1 reason=none\n")
        self.assertEqual(summarize(row)["offscreen"][0]["fps"], 240)
        for bad in (row.replace(b"last_ok=1", b"last_ok=0"), row.replace(b"300000", b"0"),
                    row.replace(b"frames=72", b"frames=5")):
            self.assertIsNone(summarize(bad)["offscreen"][0]["fps"])

    def test_scan_counter_wrap(self):
        cdc = (b"[ 20.0]: NX769J DPU latch confirmed=3 slot=2 frame=4294967294..4294967295\n"
               b"[ 30.0]: NX769J DPU latch confirmed=120 slot=2 frame=298..299\n")
        self.assertEqual(summarize(cdc)["counter_intervals"][0]["counter_hz"], 30)


if __name__ == "__main__":
    unittest.main()
