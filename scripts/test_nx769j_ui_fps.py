# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nx769j_ui_fps import analyze


def point(phase, us, x=0, y=0, finger=8):
    return f"NX769J TL p id={finger} phase={phase} x={x} y={y} us={us}\r\n".encode()


def latch(n, frame, us, swap=None, fence=0, gpu=0, copy=0):
    if swap is None:
        swap = us - 1
    return (f"NX769J TL l n={n} frame={frame} us={us} fence={fence} gpu={gpu} "
            f"copy={copy} swap={swap}\n").encode()


def swipe(t):
    return (point(1, t) + point(2, t + 15000, 5) + point(2, t + 30000, 10)
            + point(3, t + 50000, 10))


class TimelineTests(unittest.TestCase):
    def test_interleaved_observer_preserves_timing_but_never_bridges_loss(self):
        data = swipe(100000) + latch(1, 10, 101000) + latch(2, 11, 111000) + latch(3, 12, 121000)
        expected = analyze(data, 100)
        self.assertEqual(expected["movement"]["wall_fps"], 100)
        heartbeat = (b"\r\nNX769J WD CPU1 seen=0x0000000000000100 left_ms=0x0000000000003a41 "
                     b"fault=0x0000000000000000 peak_dC=0x0000000000000211 thermal=0x0000000000000000\r\n")
        for cut in (data.index(b"115000") + 2, data.index(b"111000") + 3, data.index(b"110999") + 4):
            for record in (heartbeat, b"\r\nNX769J WD ACK abcdef01\r\n"):
                self.assertEqual(analyze(data[:cut] + record + data[cut:], 100), expected)
            for record in (b"\r\nNX769J EARLY dropped=0x10\r\n", heartbeat[:-4],
                           b"\r\nNX769J WD RESET host seen=0x0000000000000000\r\n"):
                with self.assertRaises(ValueError):
                    analyze(data[:cut] + record + data[cut:], 100)

    def test_interrupted_echo_is_not_an_extra_latch(self):
        line = latch(7, 45, 20900)
        preview = b"\nNX769J FB V3 5 546 178666856 402 1 e880c63a 0500068b\n"
        prefix = line.split(b"us=")[0] + b"us"
        result = analyze(prefix + preview + line, 100)
        self.assertEqual(result["diagnostics"]["malformed"], 0)
        self.assertEqual(result["diagnostics"]["echoes"], 1)
        self.assertEqual(analyze(prefix + preview + b"20899\n" + line, 100)["diagnostics"]["echoes"], 1)
        for data in (prefix + preview, prefix + preview + latch(8, 46, 30900),
                     prefix + b"\n" + line, prefix + preview + b"skip\n" + line,
                     prefix + preview + b"20898\n" + line):
            self.assertEqual(analyze(data, 100)["diagnostics"]["malformed"], 1)

    def test_edge_stage_cross_check(self):
        base = swipe(100000) + latch(1, 1, 101000)
        base += latch(2, 5, 141000, 104000, fence=10000, gpu=8000)
        line = b"NX769J TL d n=2 enter=105000 fenced=115000 ready=123000 posted=128000\n"
        def stages(tail):
            return analyze(base+tail, 100)["movement"]["edge_stages"]
        self.assertEqual(stages(line*2), dict(fence=1, transfer=1, latch=1))
        for invalid in (b"", line[:-1], line.replace(b"115000", b"115500"),
                        line+line.replace(b"128000", b"129000")):
            self.assertEqual(stages(invalid), dict(unknown=3))

    def test_missed_edges_sum_hitches_and_include_uncertainty(self):
        data = swipe(100000) + latch(1, 0xffffffff, 101000)
        data += latch(2, 3, 141000, 111001, fence=10000, gpu=8000, copy=2000)
        result = analyze(data, 100)["movement"]["missed_by_slack_us"]
        self.assertEqual(result["0"], dict(validation=1, fence=1, transfer=1, unknown=0))
        self.assertEqual(result["500"], dict(validation=0, fence=1, transfer=1, unknown=1))

    def test_missed_edges_without_swap_are_unknown(self):
        data = swipe(100000) + latch(1, 1, 101000) + latch(2, 4, 131000, 0)
        self.assertEqual(analyze(data, 100)["movement"]["missed_by_slack_us"]["0"]["unknown"], 2)

    def test_first_response_tracks_same_latch_and_excludes_precontact_swaps(self):
        data = swipe(100000) + latch(1, 1, 108000, 99000) + latch(2, 2, 124000, 115000)
        data += latch(3, 3, 141000, 132000) + swipe(200000) + latch(4, 10, 253000, 231000)
        rows = analyze(data, 60)["movement"]["first_response"]
        self.assertEqual(rows, [dict(id=8, start_us=100000, latch=2,
                                     down_to_swap_us=15000, swap_to_latch_us=9000)])

    def test_start_phase_is_never_trimmed(self):
        data = point(1, 100000)
        for i in range(1,23):
            data += point(2, 100000 + i*8000, i)
        data += point(3, 289000, 22)
        for i,k in enumerate([0,2,4,6,7,8,9]):
            data += latch(i+1,k,101000+round(k*1e6/60))
        d = analyze(data,60)
        self.assertEqual(d["movement"]["early"]["fps"],30)
        self.assertEqual(d["movement"]["later"]["fps"],60)
        self.assertEqual(d["movement"]["beats"],9)
        self.assertEqual(d["movement"]["wall_fps"],40)
        self.assertEqual(d["aggregate"]["moving"]["fps"],40)

    def test_k90_reference_gesture_at_120hz(self):
        # Beat sequence from K90's tests/test-ui-fps.py, in the NX769J event format.
        # Attribution uses the measured NX769J phases instead of estimated producer times.
        data = swipe(100000) + latch(10, 1, 101000)
        data += point(1, 1000000) + point(2, 1005000, 10) + point(2, 1015000, 20)
        data += point(2, 1040000, 30) + point(3, 1046000, 30)
        for i, tick in enumerate((0, 1, 4, 5, 6, 7, 19, 20)):
            t = 1004000 + round(tick * 1e6 / 120)
            data += latch(i + 10, (tick - 1) & 0xffffffff, t)
        g = analyze(data, 120, since_us=500000)["aggregate"]
        self.assertEqual(g["total_periods"], 1)
        self.assertEqual(g["moving"]["intervals"], 3)
        self.assertEqual(g["moving"]["fps"], 72)
        self.assertEqual(g["moving"]["over_25ms"], 1)
        self.assertEqual(g["post_release"]["fps"], 120)
        self.assertEqual(g["post_release"]["intervals"], 1)
        self.assertEqual(g["touch_anim"]["intervals"], 5)
        self.assertEqual(round(g["touch_anim"]["fps"], 1), 85.7)

    def test_movement_echo_reversal_and_post_release_stop(self):
        # A pre-touch validation cannot establish first response. The reverse
        # move ends at the same coordinate but still qualifies.
        data = (point(1, 1000) + point(2, 15000, 5) + point(2, 16000)
                + point(2, 29000) + point(3, 40000))
        frames = [10000, 20000, 30000, 40000, 50000, 140000, 150000]
        for i, t in enumerate(frames):
            data += latch(i, t // 10000, t, swap=200 if not i else t - 1)
        d = analyze(data + b"[  11.12]: " + data, 100)
        [g] = d["gestures"]
        self.assertEqual(g["id"], 8)
        self.assertEqual(g["moves"], 2)
        self.assertEqual(g["moving"]["intervals"], 1)
        self.assertEqual(g["post_release"]["intervals"], 1)
        self.assertEqual(g["touch_anim"]["intervals"], 4)
        self.assertEqual(g["first_latch_ms"], 19)
        self.assertEqual(d["aggregate"]["touch_to_latch_p50_ms"], 19)
        self.assertEqual(d["diagnostics"]["echoes"], 12)
        self.assertEqual(d["diagnostics"]["malformed"], 0)
        json.dumps(d, allow_nan=False)

    def test_keep_hitch_while_moving_and_label_multiple_waits(self):
        data = (point(1, 1) + point(2, 70000, 1) + point(3, 160000, 1)
                + latch(1, 201, 10000) + latch(2, 217, 143333, fence=22000, gpu=50000, copy=8000))
        g = analyze(data, 120)["aggregate"]
        for name in ("moving", "touch_anim"):
            self.assertEqual(g[name]["fps"], 7.5)
            self.assertEqual(g[name]["over_90ms"], 1)
            self.assertEqual(g[name]["max_ms"], 133.333)
            self.assertEqual(g[name]["long_causes"], {"fence+gpu": 1})
            self.assertEqual(g[name]["top_long"][0]["copy_ms"], 8)

    def test_aggregate_uses_elapsed_beats_across_gestures(self):
        data = (swipe(0) + latch(1, 0, 10000) + latch(2, 1, 20000)
                + latch(3, 2, 30000) + swipe(200000)
                + latch(12, 77, 210000) + latch(13, 81, 250000))
        report = analyze(data, 100)
        a, b = report["gestures"]
        self.assertEqual((a["moving"]["fps"], b["moving"]["fps"]), (100, 25))
        g = report["aggregate"]["moving"]
        self.assertEqual((g["intervals"], g["fps"], g["p50_ms"], g["p95_ms"]), (3, 50, 10, 40))
        self.assertEqual(g["one_beat_pct"], 66.67)
        self.assertEqual(g["long_causes"], {"unattributed": 1})

    def test_reject_stale_mismatched_and_missing_intervals(self):
        for bad_frame in (0, 87, 120):
            data = swipe(10000) + latch(4, 87, 20000) + latch(5, bad_frame, 30000)
            report = analyze(data, 100)
            self.assertIsNone(report["aggregate"]["moving"])
            self.assertEqual(report["diagnostics"]["invalid_intervals"], 1)
        data = swipe(10000) + latch(4, 87, 20000) + latch(6, 89, 40000)
        self.assertEqual(analyze(data, 100)["diagnostics"]["gaps"], 1)

    def test_wrap_frame_and_sequence(self):
        data = swipe(1) + latch(0xffffffff, 0xffffffff, 10000) + latch(0, 0, 26667)
        self.assertEqual(analyze(data, 60)["aggregate"]["moving"]["fps"], 60)

    def test_conflicting_latch_invalidates_both_sides(self):
        data = (swipe(10000) + latch(4, 87, 20000) + latch(5, 88, 30000)
                + latch(5, 88, 30000, gpu=2) + latch(6, 89, 40000))
        d = analyze(data, 100)
        self.assertIsNone(d["aggregate"]["moving"])
        self.assertEqual(d["diagnostics"]["latch_conflicts"], 1)

    def test_bad_contact_and_cancel_close_the_window(self):
        data = (swipe(1) + point(2, 15001, 999) + point(1, 500000)
                + point(4, 510000) + point(1, 700000))
        d = analyze(data, 100)
        self.assertFalse(d["gestures"])
        self.assertEqual(d["diagnostics"]["point_conflicts"], 1)
        self.assertEqual(d["diagnostics"]["cancelled"], 2)
        self.assertEqual(d["diagnostics"]["incomplete"], 1)

    def test_cancelled_gesture_bounds_previous_tail(self):
        data = (swipe(0) + latch(1, 1, 50000) + point(1, 55000) + point(4, 56000)
                + latch(2, 2, 60000))
        self.assertIsNone(analyze(data, 100)["aggregate"]["post_release"])

    def test_torn_and_overflow_records_and_impossible_swap(self):
        data = (swipe(10000) + latch(2, 1, 20000, swap=20001)
                + latch(3, 1 << 32, 30000) + point(1, 1 << 64)
                + point(2, 123456)[:-2] + b"!\n" + latch(4, 3, 40000)[:-1])
        d = analyze(data, 100)
        self.assertEqual(d["diagnostics"]["malformed"], 5)
        self.assertIsNone(d["aggregate"]["moving"])
        self.assertIsNone(d["gestures"][0]["first_latch_ms"])

    def test_legacy_capture_has_no_timeline(self):
        d = analyze(b"NX769J RATE ...\nNX769J FLOW ...\n", 60)
        self.assertFalse(d["gestures"])
        self.assertIsNone(d["aggregate"]["touch_to_latch_p50_ms"])

    def test_invalid_frequency(self):
        for hz in (-1, 0, float("nan"), float("inf"), 1e6):
            with self.assertRaises(ValueError):
                analyze(b"", hz)


if __name__ == "__main__":
    unittest.main()
