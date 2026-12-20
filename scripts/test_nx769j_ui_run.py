import io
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
            for phase, x, dt in [(1, 10, 0), (2, 99, 17000), (3, 200, 55000)]:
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
