import io
import hashlib
import json
import tempfile
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_ui_run as ui


class Fake:
    in_waiting = 65536
    def __init__(self, refuse=False):
        self.commands, self.pending, self.refuse = [], b"", refuse

    def write(self, msg):
        _, _, token, preset = msg.decode().split()
        self.commands.append(preset)
        begin = len(self.commands) * 1000000
        event = "ready" if preset == "ping" else "end"
        if self.refuse:
            event = "refused"
        if event == "end":
            duration = 360000 if preset.endswith("360") else 400000
            for phase, x, dt in [(1, 10, 0), (2, 99, 17000), (3, 200, duration)]:
                self.pending += f"NX769J TL p id={token} phase={phase} x={x} y=12 us={begin+dt}\n".encode()
            for n, dt in enumerate([10000, 26667, 43333]):
                self.pending += (f"NX769J TL l n={begin+n} frame={n} us={begin+dt} "
                                 f"fence=20 gpu=30 copy=0 swap={begin+dt-5}\n").encode()
        self.pending += f"NX769J SWIPE id={token} event={event} us={begin+56000} samples=3\n".encode()
        return len(msg)

    def read(self, count):
        data, self.pending = self.pending[:13], self.pending[13:]
        return data


class Runner(unittest.TestCase):
    def test_interleaved_feed_ack_does_not_truncate_swipe_reply(self):
        class WithAck(Fake):
            def write(self, msg):
                length = super().write(msg)
                self.pending = self.pending.replace(b"samples=3\n", b"samples=3\r\nNX769J WD ACK 0123abcd\r\n2\n")
                return length

        cap = ui.Capture(WithAck(), io.BytesIO())
        self.assertEqual(cap.command("ping")["samples"], 32)
        self.assertEqual(bytes(cap.data), cap.out.getvalue())
        self.assertIn(b"WD ACK 0123abcd", cap.data)

    def test_observer_inside_stop_marker_still_stops(self):
        cap = ui.Capture(Fake(), io.BytesIO())
        cap.link.pending = b"NX769J DI\r\nNX769J WD ACK abcd1234\r\nRECT quarantine\n"
        with self.assertRaisesRegex(RuntimeError, "DIRECT quarantine"):
            while cap.link.pending:
                cap.read()

    def test_recovery_is_visible_even_with_complete_latches(self):
        class WithRecovery(Fake):
            def write(self, msg):
                n = super().write(msg)
                if msg.endswith(b"left360\n"):
                    self.pending = 2 * b"NX769J GPU recovery fence=4833 failed_step=0\n" + self.pending
                return n
        cap = ui.Capture(WithRecovery(), io.BytesIO())
        cap.drain = lambda seconds: None
        def update(name):
            return dict(profile='base' if name == 'status' else name, ready=True, applied=1)
        data = ui.compare_profiles(cap, update, 1, 60, False, 360, 1200, 'hold')
        self.assertTrue(data['complete'])
        self.assertFalse(data['stall_free'])
        self.assertEqual(data['runs'][1]['recoveries'], [dict(fence=4833, failed_step=0)])

    def test_hot_comparison_and_restore(self):
        cap = ui.Capture(Fake(), io.BytesIO())
        cap.drain = lambda seconds: None
        calls = []
        def update(name):
            calls.append(name)
            return dict(profile='touch' if name == 'status' else name, applied=len(calls), ready=True)
        result = ui.compare_profiles(cap, update, 1, 60, False, 360, 1200)
        self.assertEqual(calls, ['status', 'base', 'base', 'both', 'both', 'base', 'touch'])
        self.assertTrue(result['complete'])
        self.assertEqual(result['profiles']['base'], result['profiles']['both'])
        def stop(*args):
            raise TimeoutError
        cap.run = stop
        with self.assertRaises(TimeoutError):
            ui.compare_profiles(cap, update, 1, 60, False, 360, 1200)
        self.assertEqual(calls[-1], 'touch')

    def test_two_speeds_keep_distinct_windows(self):
        for first in (360, 400):
            cap = ui.Capture(Fake(), io.BytesIO())
            cap.drain = lambda seconds: None
            data = cap.compare(1, 60, False, first)
            self.assertTrue(data["complete"], data)
            a,b = data["runs"]
            self.assertEqual([a["horizontal_ms"], b["horizontal_ms"]], [first,760-first])
            self.assertTrue(set(a["expected"]).isdisjoint(b["expected"]))
            self.assertLessEqual(a["offset"]+a["analyzed_bytes"], b["offset"])
            self.assertEqual(a["gestures"][0]["duration_ms"],first)
        self.assertEqual(ui.plan("desktop",1,2,360)[1],["left360","right360"])
        self.assertEqual(ui.plan("cc",1,2,360)[1],["cc","close"])
        with self.assertRaises(ValueError):
            ui.plan("desktop",1,2,250)

    def test_verify_pairs_and_refuse_duplicate_or_replaced_evidence(self):
        cap = ui.Capture(Fake(),io.BytesIO())
        cap.drain = lambda seconds: None
        pair = cap.compare(1,60,False,360)
        pair["sha256"] = hashlib.sha256(cap.data).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p/"cdc.raw").write_bytes(cap.data)
            (p/"result.json").write_text(json.dumps(pair))
            summary = ui.summarize_pairs([p])
            self.assertEqual(summary["speeds"]["360"]["fps"],60)
            self.assertEqual(summary["speeds"]["400"]["fps"],60)
            self.assertEqual(summary["speeds"]["360"]["response"],
                             dict(contacts=2, matched=2, down_to_swap_p50_ms=9.995,
                                  swap_to_latch_p50_ms=0.005, down_to_latch_p50_ms=10))
            with self.assertRaises(ValueError):
                ui.summarize_pairs([p,p])
            quiet = ui.Capture(Fake(), io.BytesIO())
            quiet.seq = cap.seq + 100
            delays = []
            quiet.drain = delays.append
            other = quiet.compare(1,60,False,400,2200)
            self.assertEqual(delays.count(2.2),3)
            other["sha256"] = hashlib.sha256(quiet.data).hexdigest()
            q = p/"quiet"
            q.mkdir()
            (q/"cdc.raw").write_bytes(quiet.data)
            (q/"result.json").write_text(json.dumps(other))
            self.assertEqual(ui.summarize_pairs([q])["gap_ms"],2200)
            with self.assertRaisesRegex(ValueError,"idle intervals"):
                ui.summarize_pairs([p,q])
            pair["runs"][0]["complete"] = False
            (p/"result.json").write_text(json.dumps(pair))
            self.assertIsNone(ui.summarize_pairs([p])["speeds"]["360"]["fps"])
            self.assertIsNone(ui.summarize_pairs([p])["speeds"]["360"]["response"]["down_to_latch_p50_ms"])
            (p/"cdc.raw").write_bytes(cap.data[:-1])
            with self.assertRaises(ValueError):
                ui.summarize_pairs([p])

    def test_cost_deltas_require_matching_counters(self):
        def batch(n, t):
            return (f"NX769J GC perf n={n} wall_us={t} gpu_us={t} stamps=0/{n}/0/0/0 cache_us={t} submit_kib={n} acquire_kib={n} jobs={n}\n"
                    f"NX769J GC timing n={n} encode_us=0 submit_us={t} clipped=0\n"
                    f"NX769J ACCESS n={n} scoped={n}/{n} imports_kib=0/0 owned_kib={n}/{n} walked=0/0 full=0/0\n").encode()
        data=batch(16,1000)*2+batch(32,17000)
        self.assertEqual(ui.conversion_cost(data)["gpu_interval_ms"],1)
        self.assertEqual(ui.conversion_cost(data)["conversions"],16)
        self.assertIsNone(ui.conversion_cost(data+batch(32,18000)))
        self.assertIsNone(ui.conversion_cost(batch(16,10000)+batch(32,200)))

    def test_plans(self):
        self.assertEqual(ui.plan("desktop")[1], ["left","right"] * 3)
        self.assertEqual(ui.plan("applib", 1), (["next","next"], ["up","down"], ["home"]))
        self.assertEqual(ui.plan("cc")[1], ["cc","close"] * 4)
        self.assertEqual(ui.plan("nc")[1], ["nc","close"] * 4)
        with self.assertRaises(ValueError):
            ui.plan("desktop", 0)

    def test_filter(self):
        p = SimpleNamespace(vid=0x1209, pid=0x316d, serial_number="NX769J-24A446",
                            location="1-2.2:1.0", device="COM20")
        self.assertEqual(ui.select_console([p], "1-2.2"), p.device)
        with self.assertRaises(RuntimeError):
            ui.select_console([p, p], "1-2.2")
        p.pid = 0x9008
        with self.assertRaises(RuntimeError):
            ui.select_console([p], "1-2.2")

    def test_split_replies_and_fresh_boundary(self):
        cap = ui.Capture(Fake(), io.BytesIO())
        cap.drain = lambda duration: None
        result = cap.run("applib", 1, 2, 60)
        self.assertTrue(result["complete"], result)
        self.assertEqual(result["aggregate"]["moving"]["fps"], 60)
        self.assertEqual(cap.link.commands, ["ping","next","next","ping","up","down","home"])
        self.assertEqual(bytes(cap.data), cap.out.getvalue())

    def test_refused_or_unhealthy(self):
        cap = ui.Capture(Fake(True), io.BytesIO())
        with self.assertRaises(RuntimeError):
            cap.run("desktop", 1, 2, 60)
        self.assertEqual(cap.link.commands, ["ping"])
        cap.link.pending = b"NX769J DIRECT quarantine"
        with self.assertRaises(RuntimeError):
            cap.command("left")
        self.assertEqual(cap.link.commands[-1], "cancel")

    def test_reconnect_loss_is_separate_from_measured_loss(self):
        cap = ui.Capture(Fake(), io.BytesIO())
        cap.prelude = -1
        cap.link.pending = b"NX769J EARLY dropped=10\n"
        while cap.link.pending:
            cap.read()
        cap.prelude = len(cap.data)
        cap.link.pending = b"NX769J EARLY dropped=10\n"
        with self.assertRaisesRegex(RuntimeError, "EARLY dropped"):
            while cap.link.pending:
                cap.read()
