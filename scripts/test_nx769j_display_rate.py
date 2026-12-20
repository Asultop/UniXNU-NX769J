from pathlib import Path
import runpy
import unittest

summarize = runpy.run_path(str(Path(__file__).with_name("nx769j_display_rate.py")))["summarize"]


class FrameTests(unittest.TestCase):
    def test_paired_panel_needs_both_windows(self):
        line = (b"NX769J PANEL paired target=120 result=ok packets=38 "
                b"first=30/251022 final=31/251021 published=120 trig=80000004\n")
        self.assertTrue(summarize(line*2)["paired_panel"]["verified_120"])
        for sample in (line.replace(b"first=30", b"first=15"),
                       line.replace(b"final=31", b"final=15"),
                       line.replace(b"251021", b"501021"),
                       line.replace(b"packets=38", b"packets=37"),
                       line.replace(b"published=120", b"published=60")):
            self.assertFalse(summarize(sample)["paired_panel"]["verified_120"])
            self.assertIsNone(summarize(line+sample)["paired_panel"])

    def test_resident_bytes_are_per_phase(self):
        row = b"NX769J WB phase=0 n=64 resident_kib=65536\r\n"
        data = row * 2 + b"NX769J WB phase=1 n=64 resident_kib=0\n"
        data += b"NX769J WB phase=1 n=0 resident_kib=1\nNX769J WB phase=1 n=128 resident_kib=777"
        self.assertEqual([(r["phase"], r["mean_kib"]) for r in summarize(data)["resident"]],
                         [(0, 1024), (1, 0)])

    def test_high_input_preserves_sparse_windows_in_full_summary(self):
        def sample(end, elapsed, touches):
            return (f"NX769J RATE end={end} format=RGhA n=10 us={elapsed} mdp=55 counter=360a4 "
                    "cache=0 convert=0 post=0 latch=100000 max=120000 late=10\n"
                    f"NX769J FLOW end={end} n=10 producer=0 queue=0 fence=0 gpu_n=10 "
                    f"gpu=100000 map=0 touches={touches} age=0 to_latch=10000 peak=10000\n").encode()
        sparse = sample(1000000, 900000, 4) + sample(2000000, 899999, 5)
        self.assertIsNone(summarize(sparse)["high_input"])
        result = summarize(sparse + sample(3000000, 900000, 5))
        self.assertEqual(result["high_input"]["frames"], 10)
        self.assertEqual(result["motion"]["frames"], 30)

    def test_coherent_control_failure_and_direct_slot_counts(self):
        coh = (b"NX769J GPU coh NC dirty=64 resident=63 read=1024 write=1024/1024 "
               b"control=1024 owned-ro=1\n")
        frame = b"NX769J DIRECT n=64 slot=2 staging=3 unsafe=0\r\n"
        report = summarize(coh + coh + frame + frame + frame.replace(b"slot=2", b"slot=3"))
        self.assertEqual(report["direct"], [dict(n=64, slot=2, staging=3, unsafe=0)])
        self.assertTrue(report["coherence"][0]["passed"])
        for bad in (coh.replace(b"63", b"47"), coh.replace(b"1024/", b"0/")):
            self.assertFalse(summarize(bad)["coherence"][0]["passed"])
        self.assertFalse(summarize(frame[:-2])["direct"])

    def test_pipe_pairs_exact_windows_and_preserves_stage_durations(self):
        rate = (b"NX769J RATE end=700000 format=RGhA n=2 us=24000 mdp=2 counter=360a4 "
                b"cache=1000 convert=2000 post=1000 latch=16000 max=14000 late=0\n")
        flow = (b"NX769J FLOW end=700000 n=2 producer=0 queue=0 fence=3000 gpu_n=2 "
                b"gpu=30000 map=1000 touches=1 age=1000 to_latch=20000 peak=20000\n")
        pipe = b"NX769J PIPE end=700000 n=2 overlap=30000\r\n"
        # Overlap can exceed both the current latch and the current window.
        data = pipe + rate + flow + flow + pipe
        report = summarize(data)
        [row] = report["active_windows"]
        self.assertEqual((row["overlap_us"], row["overlap_ms"]), (30000, 15))
        self.assertEqual(row["flow_ms"]["gpu_roundtrip"], 15)
        self.assertEqual(row["mean_ms"]["latch"], 8)
        self.assertEqual(row["mean_ms"]["other"], 2)
        self.assertEqual(report["motion"]["fps"], 83.333)
        self.assertEqual(report["motion"]["overlap_ms"], 15)
        for invalid in (b"", pipe[:-2], pipe.replace(b"700000", b"700001"),
                        pipe.replace(b"n=2", b"n=1"), pipe.replace(b"30000", b"29979"),
                        pipe.replace(b"30000", b"34007"), pipe + pipe.replace(b"30000", b"31000")):
            rejected = summarize(rate + flow + invalid)
            self.assertIsNone(rejected["motion"])
            self.assertNotIn("flow_ms", rejected["active_windows"][0])
        # A FLOW with a different frame count must not replace the exact pair.
        self.assertEqual(summarize(data + flow.replace(b"n=2", b"n=1"))["motion"], report["motion"])
        self.assertFalse(summarize(data + flow.replace(b"30000", b"31000"))["motion"])
        self.assertIsNone(summarize(data.replace(b"gpu_n=2", b"gpu_n=3"))["motion"])
        self.assertIsNone(summarize(data.replace(b"touches=1", b"touches=3"))["motion"])
        self.assertFalse(summarize(data.replace(b"latch=16000", b"latch=22000"))["active_windows"])

    def test_overlap_limit_and_weighted_motion(self):
        def sample(end, n, us):
            return (f"NX769J RATE end={end} format=RGhA n={n} us=20000 mdp=2 counter=360ac "
                    f"cache=0 convert=0 post=0 latch=20000 max=20000 late=1\n"
                    f"NX769J FLOW end={end} n={n} producer=0 queue=0 fence=0 gpu_n={n} "
                    f"gpu={us} map=0 touches=1 age=0 to_latch=10000 peak=10000\n").encode()
        a = sample(1, 1, 250000)
        b = sample(2, 3, 3000)
        c = sample(3, 2, 0)
        pa = b"NX769J PIPE end=1 n=1 overlap=250000\n"
        pb = b"NX769J PIPE end=2 n=3 overlap=3000\n"
        pc = b"NX769J PIPE end=3 n=2 overlap=0\n"
        self.assertIsNone(summarize(a + pa.replace(b"250000", b"250001"))["motion"])
        report = summarize(a + pa + b + pb + c)
        self.assertEqual(report["motion"]["overlap_ms"], 63.25)
        self.assertEqual(report["motion"]["overlap_frames"], 4)
        self.assertIsNone(report["active_windows"][-1]["overlap_ms"])
        self.assertIsNone(summarize(c)["motion"]["overlap_ms"])
        self.assertEqual(summarize(c + pc)["motion"]["overlap_ms"], 0)

    def test_stage_and_ticket_are_cumulative_and_deduplicated(self):
        stage = b"NX769J STAGE n=32 eligible=28 offered=20 early=14 late=4 aborted=2\r\n"
        ticket = b"NX769J TICKET n=32 queried=51 known=43 narrowed=12 clear=8\n"
        report = summarize(stage + stage + ticket + ticket + stage[:-2] + ticket[:-1])
        self.assertEqual(report["stage"], [dict(n=32, eligible=28, offered=20, early=14,
                                                 late=4, aborted=2)])
        self.assertEqual(report["ticket"], [dict(n=32, queried=51, known=43, narrowed=12, clear=8)])
        self.assertEqual(summarize(stage + stage.replace(b"n=32", b"n=64"))["stage"][-1]["n"], 64)

    def test_display_vote_is_a_request_not_a_clock_measurement(self):
        ok = b"NX769J GPU display vote n=1 level=6 mhz=578 bw=3 rc=0 error=0\r\n"
        bad = ok.replace(b"n=1", b"n=2").replace(b"error=0", b"error=ae")
        timeout = ok.replace(b"n=1", b"n=3").replace(b"rc=0", b"rc=7")
        votes = summarize(ok + ok + bad + timeout + ok[:-2])["display_votes"]
        self.assertEqual([v["acknowledged"] for v in votes], [True, False, False])
        self.assertEqual((votes[0]["requested_mhz"], votes[1]["error"]), (578, 0xae))

    def test_display_fence_proofs_are_distinct_from_poll_counts(self):
        line = b"NX769J FENCE n=64 busy=831 idle=41 queries=9 clear=4 pending=12\r\n"
        [row] = summarize(line + line + line.replace(b"clear=4", b"clear=11") + line[:-3])["fence"]
        self.assertEqual(row, dict(completed=64, lock_busy_polls=831, idle_proofs=41,
                                   surface_queries=9, disjoint=4, pending_polls=12))

    def test_cpu1_records_preserve_split_gpu_rows_and_reset_flags(self):
        def sample(beat, peak):
            return (f"\r\nNX769J WD CPU1 seen=0x{beat:016x} left_ms=0x{14901:016x} "
                    f"fault=0x{0:016x} peak_dC=0x{peak:016x} thermal=0x{0:016x}\r\n").encode()
        stop = (f"\r\nNX769J WD RESET trip seen=0x{42:016x} fault=0x{0:016x} "
                f"peak_dC=0x{902:016x} thermal=0x{1:016x}\r\n").encode()
        data = (sample(0, 0) + b"NX769J AC" + sample(41, 727) + b"CESS n=1 scoped=1/1 "
                b"imports_kib=1/0 owned_kib=1/1 walked=4/4 full=9/9\n" + sample(42, 0xfffffe6f))
        report = summarize(data + stop)
        self.assertEqual(len(report["gpu_access"]), 1)
        wd = report["watchdog"]
        self.assertEqual((wd["samples"], wd["max_observed_c"], wd["min_lease_ms"]), (2, 72.7, 14901))
        self.assertIsNone(wd["last"]["peak_c"])
        self.assertEqual((wd["reset"]["reason"], wd["reset"]["peak_c"]), ("trip", 90.2))
        self.assertIsNone(summarize(data + stop[:-1])["watchdog"]["reset"])

    def test_motion_weights_by_frames_time_and_hid_samples(self):
        def window(end, n, us, gpu, touches, age):
            return (f"NX769J RATE end={end} format=BGRA n={n} us={us} mdp=60 counter=360a4 "
                    f"cache=0 convert=0 post=0 latch=0 max=0 late=0\n"
                    f"NX769J FLOW end={end} n={n} producer=0 queue=0 fence=0 gpu_n={gpu} "
                    f"gpu=20000 map=0 touches={touches} age=0 to_latch={age} peak=0\n").encode()
        idle = window(1, 20, 1000000, 20, 0, 0)
        self.assertIsNone(summarize(idle)["motion"])
        a = window(2, 4, 100000, 4, 2, 120000)
        b = window(3, 6, 400000, 2, 1, 30000)
        sample = summarize(idle + a + a + b.replace(b"late=0", b"late=4").replace(b"max=0", b"max=72000"))["motion"]
        self.assertEqual((sample["frames"], sample["gpu_frames"], sample["fps"]), (10, 6, 20))
        self.assertEqual(sample["stage_ms"]["gpu_roundtrip"], 4)
        self.assertEqual(sample["latest_hid_age_at_latch_ms"], 50)
        self.assertEqual((sample["over_16667_us"], sample["over_budget_pct"], sample["peak_ms"]), (4, 40, 72))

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
