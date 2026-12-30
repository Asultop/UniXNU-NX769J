"""Synthetic CDC records for the Resident enqueue gap report."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nx769j_swap_timing import analyze


def point(phase, t, token=7):
    return f"NX769J TL p id={token} phase={phase} x=42 y={phase} us={t}\n".encode()


def copy(n, q, token=7, start=None):
    start = q if start is None else start
    return (f"NX769J TL c id={token} n={n} q={q} start={start} ready={start+1} "
            f"copy={start+2} us={start+5} tries=1\n").encode()


def swap(n, q, begin, end, gpu=(0, 0, 0), token=7, swap_id=None):
    observed, jobs, ticks = gpu
    swap_id = n if swap_id is None else swap_id
    return (f"NX769J TL s id={token} swap={swap_id} n={n} begin={begin} end={end} "
            f"q={q} store={q+5} observed={observed} jobs={jobs} cp={ticks}\n").encode()


def wait(swap_id, enter, leave, blocked=1, ok=1, token=7):
    return (f"NX769J TL w id={token} swap={swap_id} enter={enter} leave={leave} "
            f"blocked={blocked} ok={ok}\n").encode()


def gesture(rows, lift=800):
    return point(1, 100) + point(2, 120) + rows + point(3, lift)


class SwapTiming(unittest.TestCase):
    def test_first_new_store_excludes_work_started_before_down(self):
        # R288 288015 relative timing, with a synthetic five-us staging copy.
        down = 396447344
        old = copy(10174, down+6151) + swap(10174, down+6151, down-4337, down+912)
        new = copy(10175, down+35834) + swap(10175, down+35834, down+28683, down+30671)
        raw = point(1, down) + new + old + new + point(3, down+400000)
        row, = analyze(raw)["gestures"]
        self.assertEqual(row["frames"], 2)
        self.assertEqual(row["first_post_down_begin_store_us"], 35839)
        first = row["first_post_down"]
        self.assertEqual(first["status"], "observed")
        self.assertEqual(first["precontact_stores"], 1)
        self.assertEqual(first["candidate"]["n"], 10175)
        self.assertEqual(first["candidate"]["begin_us"] - down, 28683)
        self.assertEqual(first["candidate"]["store_us"] - down, 35839)

    def test_first_new_store_boundaries_and_legacy_copies(self):
        start = copy(2, 200) + swap(2, 200, 100, 150, swap_id=0)
        row, = analyze(gesture(start))["gestures"]
        self.assertEqual(row["first_post_down_begin_store_us"], 105)
        self.assertEqual(row["first_post_down"]["candidate"]["swap"], 0)
        for data, status in ((b"", "no_store"), (copy(2, 200), "incomplete"),
                             (copy(2, 200) + swap(2, 200, 0, 150), "incomplete"),
                             (copy(2, 200) + swap(2, 200, 90, 150), "precontact_only"),
                             (copy(2, 795) + swap(2, 795, 150, 780), "no_store"),
                             (copy(2, 800) + swap(2, 800, 780, 790), "no_store")):
            with self.subTest(data=data):
                row, = analyze(gesture(data))["gestures"]
                self.assertIsNone(row["first_post_down_begin_store_us"])
                self.assertEqual(row["first_post_down"]["status"], status)
                self.assertIsNone(row["first_post_down"]["candidate"])

    def test_unknown_or_conflicting_prefix_cannot_promote_a_later_store(self):
        candidate = copy(7, 400) + swap(7, 400, 360, 390)
        for prefix, reason in (
            (copy(6, 200), "missing_swap"),
            (copy(6, 200) + swap(6, 200, 0, 190), "missing_begin"),
            (copy(5, 200) + swap(5, 200, 90, 190), "sequence_gap"),
            (copy(6, 398) + swap(6, 398, 99, 350), "invalid_order"),
            (copy(6, 200)[:-1] + b" incomplete\n", "unlocated_malformed_record"),
            (swap(6, 200, 120, 190), "orphan_swap"),
            (copy(6, 200) + swap(6, 201, 120, 190), "conflict"),
            (copy(6, 200) + copy(6, 210), "conflict"),
            (copy(6, 200) + swap(6, 200, 130, 190) + swap(6, 200, 120, 190), "conflict"),
        ):
            with self.subTest(reason=reason):
                row, = analyze(gesture(prefix + candidate))["gestures"]
                self.assertIsNone(row["first_post_down_begin_store_us"])
                self.assertEqual(row["first_post_down"]["status"], "incomplete")
                self.assertIn(reason, row["first_post_down"]["uncertainties"])
                self.assertEqual(row["first_post_down"]["candidate"]["n"], 7)
        # A later gap, an unrelated gesture or a wait conflict cannot change the first store.
        others = (copy(9, 600) + copy(9, 610) + copy(6, 200, 9) + copy(6, 220, 9) +
                  wait(7, 120, 160) + wait(7, 120, 180))
        row, = analyze(gesture(candidate + others))["gestures"]
        self.assertEqual(row["first_post_down_begin_store_us"], 305)

    def test_join_echoes_watchdog_and_union(self):
        first = copy(10, 200) + swap(10, 200, 170, 190, (180, 33, 100), swap_id=4294967295)
        second = copy(11, 600) + swap(11, 600, 203, 590, (580, 37, 2020), swap_id=0)
        waits = (wait(1, 120, 280) + wait(1, 260, 300) + wait(2, 300, 370, ok=0) +
                 wait(3, 550, 670) + wait(4, 330, 580, blocked=0) +
                 wait(5, 200, 600, token=8) + wait(8, 600, 700))
        raw = gesture(second + waits + first)
        data = b"".join(b"[  2.234567]: " + line + line for line in raw.splitlines(True))
        data = data.replace(b"observed=580", b"observed=5\r\nNX769J WD ACK 01234567\r\n80", 1)
        report = analyze(data)
        json.dumps(report)
        self.assertEqual(report["matched_swaps"], 2)
        self.assertEqual(report["diagnostics"]["echoes_w"], 7)
        self.assertEqual(report["diagnostics"]["echoes_s"], 2)
        self.assertFalse(report["conflicts"])
        contact, = report["gestures"]
        self.assertEqual((contact["max_gap_us"], contact["max_phase"]), (400, "in_contact"))
        peak = contact["peak_by_phase"]["in_contact"]
        self.assertEqual(peak["begin_minus_previous_store_us"], -2)
        self.assertEqual(peak["end_minus_previous_store_us"], 385)
        self.assertEqual(peak["queue_minus_end_us"], 10)
        self.assertEqual(peak["current"]["swap"], 0)
        self.assertEqual(peak["waits"]["blocked_intervals_us"], [[200, 370], [550, 600]])
        self.assertEqual(peak["waits"]["blocked_union_us"], 220)
        self.assertEqual(peak["waits"]["failed_calls"], 1)
        gpu = peak["gpu_observations"]
        self.assertEqual((gpu["cp_ticks_delta"], gpu["cp_us_delta"], gpu["jobs_delta"]), (1920, 100, 4))
        self.assertEqual((gpu["before_gap_us"], gpu["overlap_us"]), (20, 380))

    def test_no_idle_prefix_and_separate_lift(self):
        raw = gesture(copy(1, 10) + copy(2, 600) + copy(3, 680) + copy(4, 940) +
                      copy(5, 1000) + copy(6, 2_000_800))
        row, = analyze(raw)["gestures"]
        self.assertEqual((row["frames"], row["consecutive_pairs"], row["max_gap_us"]), (4, 3, 260))
        peaks = row["peak_by_phase"]
        self.assertEqual(peaks["in_contact"]["gap_us"], 80)
        self.assertEqual(peaks["post_lift"]["gap_us"], 60)
        self.assertEqual((peaks["cross_lift"]["in_contact_us"], peaks["cross_lift"]["post_lift_us"]),
                         (120, 140))
        self.assertIsNone(peaks["cross_lift"]["current"]["end_us"])
        self.assertIsNone(peaks["cross_lift"]["waits"])
        self.assertIsNone(peaks["cross_lift"]["gpu_observations"])

    def test_next_down_and_missing_retirement(self):
        raw = (gesture(copy(1, 200) + copy(3, 400) + copy(4, 410, start=410)) +
               point(1, 820, 9) + point(4, 850, 9) + copy(5, 870))
        row, = analyze(raw)["gestures"]
        self.assertEqual((row["stop_us"], row["sequence_gaps"], row["max_gap_us"]), (820, 1, 10))
        row, = analyze(gesture(copy(1, 200) + copy(2, 201)))["gestures"]
        self.assertIsNone(row["max_gap_us"])
        self.assertEqual(row["invalid_pairs"], 1)

    def test_documented_r270_gap_without_new_wire_records(self):
        # Reproduce only the documented q/store values. The lift and IDs are synthetic.
        first = copy(111, 490288174, start=490293236)
        second = copy(112, 490911756, start=490911791)
        data = (point(1, 490250000) + first + point(3, 490650000) + second +
                point(1, 510000000, 8) + copy(113, 510000020, 8) + point(3, 510400000, 8))
        report = analyze(data)
        peak = report["maxima"]["cross_lift"]
        self.assertEqual((peak["id"], peak["gap_us"]), (7, 623582))
        self.assertEqual(peak["queue_minus_previous_store_us"], 618515)
        self.assertEqual(report["diagnostics"]["copies_without_swap"], 3)
        self.assertEqual(report["gestures"][0]["first_post_down"]["status"], "incomplete")
        self.assertEqual(report["gestures"][0]["first_post_down"]["stores_without_begin"], 1)
        self.assertIsNone(report["gestures"][0]["first_post_down_begin_store_us"])
        self.assertIsNone(peak["waits"])
        self.assertIsNone(peak["gpu_observations"])
        self.assertIsNone(peak["current"]["end_us"])
        self.assertIsNone(report["gestures"][1]["max_gap_us"])
        self.assertIsNone(report["maxima"]["post_lift"])

    def test_observation_before_gap_is_not_accounted_as_overlap(self):
        rows = (copy(1, 480) + swap(1, 480, 450, 470, (90, 1, 10)) +
                copy(2, 650) + swap(2, 650, 530, 630, (300, 2, 202)) +
                wait(1, 120, 450) + wait(2, 470, 680, blocked=0))
        peak = analyze(gesture(rows))["maxima"]["in_contact"]
        self.assertEqual(peak["waits"]["blocked_union_us"], 0)
        self.assertEqual(peak["gpu_observations"]["overlap_us"], 0)
        self.assertEqual(peak["gpu_observations"]["before_gap_us"], 210)
        self.assertEqual(peak["gpu_observations"]["cp_us_delta"], 10)

    def test_conflicts_survive_echo_and_never_supply_timestamps(self):
        normal = copy(2, 500)
        report = analyze(gesture(copy(1, 200) + normal + copy(2, 501) + normal + copy(3, 700)))
        self.assertEqual(report["conflicts"][0]["kind"], "c")
        self.assertEqual(len(report["conflicts"][0]["variants"]), 2)
        self.assertIsNone(report["gestures"][0]["max_gap_us"])
        data = (copy(1, 200) + copy(2, 500) + swap(1, 200, 165, 190) + swap(1, 200, 170, 190) +
                swap(2, 499, 210, 480) + wait(20, 210, 230) + wait(20, 210, 250))
        report = analyze(gesture(data))
        self.assertEqual({c["kind"] for c in report["conflicts"]}, {"s", "c/s", "w"})
        peak = report["gestures"][0]["peak_by_phase"]["in_contact"]
        self.assertIsNone(peak["current"]["swap"])
        self.assertIsNone(peak["waits"])
        self.assertEqual(peak["gap_us"], 300)
        report = analyze(gesture(point(3, 120) + copy(1, 200) + copy(2, 500)))
        self.assertEqual(report["conflicts"][0]["kind"], "p")
        self.assertFalse(report["gestures"])

    def test_missing_begin_and_inconsistent_gpu_are_unknown(self):
        prefix = copy(1, 200) + swap(1, 200, 160, 190, (185, 23, 350)) + copy(2, 500)
        for gpu in ((0, 0, 0), (185, 23, 350), (184, 25, 410), (501, 30, 900),
                    (470, 22, 920), (470, 24, 349)):
            with self.subTest(gpu=gpu):
                row, = analyze(gesture(prefix + swap(2, 500, 0, 480, gpu)))["gestures"]
                peak = row["peak_by_phase"]["in_contact"]
                self.assertIsNone(peak["begin_minus_previous_store_us"])
                self.assertEqual(peak["end_minus_previous_store_us"], 275)
                self.assertIsNone(peak["gpu_observations"])

    def test_bounded_fields_bad_rows_and_physical_motion(self):
        physical = (b"NX769J MOTION n=2 start_us=500 last_us=900 gap_us=400 queue_us=1 "
                    b"producer_us=1 gc_us=1 copy_us=1 retire_us=1 retries=0\n")
        report = analyze(physical * 2 + wait(4, 5, 4) + wait(8, 1, 2, blocked=2) +
                         swap(1, 250, 210, 200) + swap(1, 200, 100, 201) +
                         swap(3, 100, 0, 100, (90, 1, 1 << 64)) + copy(1, 100)[:-1])
        self.assertFalse(report["gestures"])
        self.assertEqual(len(report["physical_windows"]), 1)
        self.assertEqual(report["diagnostics"]["malformed_s"], 3)
        self.assertEqual(report["diagnostics"]["malformed_w"], 2)
        self.assertEqual(report["diagnostics"]["malformed_c"], 1)
        with self.assertRaises(ValueError):
            analyze(gesture(copy(1, 200)) + b"\r\nNX769J EARLY dropped=1\r\n")


if __name__ == "__main__":
    unittest.main()
