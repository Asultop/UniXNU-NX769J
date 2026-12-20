#!/usr/bin/env python3
"""Record one preset gesture sequence on a foreground NX769J test screen."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import secrets
import sys
import time

from nx769j_console_port import console_build
from nx769j_display_rate import OBSERVER
from nx769j_ui_fps import analyze

PRESETS = {"desktop": ("left", "right"), "applib": ("up", "down"),
           "cc": ("cc", "close"), "nc": ("nc", "close")}
ACK = re.compile(rb"NX769J SWIPE id=(\d+) event=([a-z]+) us=(\d+) samples=(\d+)(?=[\r\n])")
STOP = re.compile(rb"NX769J (?:WD RESET|GC failure|DIRECT quarantine|GPU fault|EARLY dropped)|"
                  rb"panic\(cpu|name=(?:SpringBoard|backboardd) status=")
MAX_BYTES = 64 << 20


def plan(scene, rounds=None, pages=2):
    if rounds is None:
        rounds = 4 if scene in ("cc", "nc") else 3
    if not 1 <= rounds <= 5 or not 0 <= pages <= 5:
        raise ValueError("invalid rounds or page count")
    setup = ["next"] * pages if scene == "applib" else []
    cleanup = ["home"] if scene == "applib" else []
    return setup, list(PRESETS[scene]) * rounds, cleanup


def select_console(ports, location):
    matches = [p for p in ports if console_build(p) == "24A446" and
               (p.location or "").split(":")[0] == location]
    if len(matches) != 1:
        raise RuntimeError("expected exactly one 24A446 console on the specified USB path")
    return matches[0].device


class Capture:
    def __init__(self, link, out):
        self.link = link
        self.out = out
        self.data = bytearray()
        self.seq = secrets.randbelow(999990000) + 1
        self.commands = []
        self.prelude = 0

    def send(self, key, preset):
        msg = f"NX769J SWIPE {key} {preset}\n".encode("ascii")
        if self.link.write(msg) != len(msg):
            raise OSError("short CDC write")

    def read(self):
        chunk = self.link.read(min(65536, self.link.in_waiting or 1))
        if len(self.data) + len(chunk) > MAX_BYTES:
            raise RuntimeError("capture limit reached")
        start = max(self.prelude, len(self.data) - 192)
        self.data.extend(chunk)
        self.out.write(chunk)
        for failure in STOP.finditer(self.data, start):
            # Opening the port can report a ring overrun from an earlier
            # attachment. Never ignore a loss after the first command.
            if self.prelude < 0 and failure[0] == b"NX769J EARLY dropped":
                continue
            raise RuntimeError("test stopped at " + failure[0].decode())

    def drain(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.read()

    def command(self, name):
        self.seq += 1
        key = self.seq
        offset = len(self.data)
        deadline = time.monotonic() + 4
        self.send(key, name)
        try:
            while time.monotonic() < deadline:
                self.read()
                tail = OBSERVER.sub(b"", bytes(self.data[max(offset, len(self.data)-8192):]))
                for m in ACK.finditer(tail):
                    if int(m[1]) != key:
                        continue
                    event = m[2].decode("ascii")
                    if event != ("ready" if name == "ping" else "end"):
                        raise RuntimeError(f"{name} stopped with {event}")
                    self.commands.append(dict(id=key, name=name, us=int(m[3]), samples=int(m[4])))
                    return self.commands[-1]
            raise TimeoutError(f"missing {name} acknowledgement")
        except BaseException:
            if name != "ping":
                self.send(key, "cancel")
            raise

    def run(self, scene, rounds, pages, hz, home=False):
        setup, measured, cleanup = plan(scene, rounds, pages)
        if home:
            setup.insert(0, "home")
        self.prelude = -1
        self.drain(.75)
        self.prelude = len(self.data)
        self.command("ping")
        for preset in setup:
            self.command(preset)
            self.drain(.8)
        start = self.command("ping")["us"]
        ids = []
        for i, preset in enumerate(measured):
            ids.append(self.command(preset)["id"])
            self.drain(2 if i == len(measured)-1 else .8 if scene in ("cc", "nc") else 1.2)
        data = OBSERVER.sub(b"", bytes(self.data[self.prelude:]))
        report = analyze(data, hz, since_us=start)
        report.update(scene=scene, labels=measured, start_us=start, expected=ids,
                      prelude_bytes=self.prelude, analyzed_bytes=len(self.data)-self.prelude, screen_verified=False)
        diag = report["diagnostics"]
        report["complete"] = ([g["id"] for g in report["gestures"]] == ids
                              and all(g["moving"] for g in report["gestures"])
                              and not any(v for k, v in diag.items() if k != "echoes"))
        if report["complete"]:
            for preset in cleanup:
                self.command(preset)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", choices=PRESETS, required=True)
    parser.add_argument("--rounds", type=int)
    parser.add_argument("--pages", type=int, default=2)
    parser.add_argument("--hz", type=float, default=60.33)
    parser.add_argument("--home", action="store_true", help="perform an unmeasured home gesture first")
    parser.add_argument("--tail", type=int, choices=range(61), default=0, metavar="SEC",
                        help="keep reading pending preview rows after measurement for up to 60 seconds")
    parser.add_argument("--location", default="1-2.2")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    plan(args.scene, args.rounds, args.pages)
    if not 24 <= args.hz <= 240:
        parser.error("invalid measured panel frequency")
    import serial
    from serial.tools.list_ports import comports
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from nx769j_pipeline import device_operation_lock, load_config
    with device_operation_lock(load_config(), "ui-fps"):
        port = select_console(comports(), args.location)
        args.out.mkdir(parents=True, exist_ok=False)
        link = serial.Serial(baudrate=115200, timeout=.04, write_timeout=1)
        link.port, link.dtr = port, False
        report = dict(complete=False)
        with (args.out / "cdc.raw").open("xb") as stream:
            session = Capture(link, stream)
            try:
                link.open()
                link.dtr = True
                report = session.run(args.scene, args.rounds, args.pages, args.hz, args.home)
                session.drain(args.tail)
            except BaseException as exc:
                report.update(error=str(exc), complete=False)
                raise
            finally:
                link.close()
                report.update(port=port, location=args.location, commands=session.commands,
                              sha256=hashlib.sha256(session.data).hexdigest())
                (args.out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps({k: report[k] for k in ("scene", "complete", "aggregate", "diagnostics")}))
        return 0 if report["complete"] else 2


if __name__ == "__main__":
    sys.exit(main())
