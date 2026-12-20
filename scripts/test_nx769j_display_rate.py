from pathlib import Path
import runpy
import unittest

summarize = runpy.run_path(str(Path(__file__).with_name("nx769j_display_rate.py")))["summarize"]


class FrameTests(unittest.TestCase):
    def test_access_keeps_driver_phase_counts_separate(self):
        data = (b"NX769J ACCESS n=16 scoped=50/48 imports_kib=1024/0 "
                b"owned_kib=768/256 walked=110/107 full=3/2\r\n")
        [row] = summarize(data + data + data[:-3])["gpu_access"]
        self.assertEqual(row["n"], 16)
        self.assertEqual(row["submit"]["scoped"], 50)
        self.assertEqual(row["acquire"], dict(scoped=48, imports_kib=0, owned_kib=256,
                                              walked=107, full=2))

    def test_cost_counts_only_available_stamps(self):
        data = (b"NX769J GC perf n=3 wall_us=150000 gpu_us=1800 stamps=0/2/0/1/0 "
                b"cache_us=75000 submit_kib=30720 acquire_kib=61440 jobs=8\n"
                b"NX769J GC timing n=3 encode_us=1500 submit_us=148000 clipped=0\n")
        [row] = summarize(data + data)["gpu_cost"]
        self.assertEqual((row["gpu_ms"], row["global_cache_ms"], row["global_submit_mib"]), (0.9, 25, 10))
        self.assertEqual(row["commit_wait_ms"], 49.333)
        empty = data.replace(b"0/2/0/1/0", b"0/0/0/3/0").replace(b"gpu_us=1800", b"gpu_us=0")
        self.assertIsNone(summarize(empty)["gpu_cost"][0]["gpu_ms"])

    def test_complete_flow_only(self):
        rate = (b"NX769J RATE end=900 format=BGRA n=5 us=1000000 mdp=30 counter=360a4 "
                b"cache=50000 convert=30000 post=20000 latch=100000 max=290000 late=5\n")
        flow = (b"NX769J FLOW end=900 n=5 producer=450000 queue=50000 fence=40000 "
                b"gpu_n=5 gpu=210000 map=50000 touches=2 age=8000 to_latch=180000 peak=120000\n")
        result = summarize(rate + flow + flow)["active_windows"][0]
        self.assertEqual(result["flow_ms"]["before_validation"], 90)
        self.assertEqual(result["flow_ms"]["gpu_roundtrip"], 42)
        self.assertEqual(result["latest_hid"]["latch_ms"], 90)
        for bad in (b"n=0", b"n=1"):
            self.assertNotIn("flow_ms", summarize(rate + flow.replace(b"n=5", bad))["active_windows"][0])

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
