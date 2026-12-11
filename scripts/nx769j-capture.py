#!/usr/bin/env python3
"""One hardware session, one command, one evidence set.

Every bring-up round so far has been a sequence of manual steps: read the arbiter
map, sweep the bus, force a key edge, ask the gauge, pull a screenshot, then run the
report and the milestones by hand. This runs that sequence against a port and writes
the transcript plus the verdict, so the moment a phone answers the whole evidence
set lands in one directory.

  nx769j-capture.py --dry-run                 print the sequence
  nx769j-capture.py --port COM7 --out DIR     run it, write console.log + verdict.txt
  nx769j-capture.py --selftest                exercise the runner on a fake port

A step is sent once and waited for by marker, not by sleep: the console stays quiet
until something happens, and a fixed sleep either wastes the window or cuts the
answer. A step that misses its marker is recorded as a timeout and the run
continues, because the interesting failure is usually the next step's.
"""
import argparse
import importlib.util
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

DEFAULT_SECONDS = 12.0

# (label, line sent, marker that proves the answer, seconds to wait)
PLAN = [
    # Grammar from package/keys: "r <ppid> <reg> <count>", "id <ppid>", "s <slave> <count>".
    ("power key type", "NX769J SPMI id 0013", "NX769J SPMI ppid 0013", DEFAULT_SECONDS),
    ("power key status", "NX769J SPMI r 0013 10 8", "NX769J SPMI p 0013 r 10", DEFAULT_SECONDS),
    ("volume up type", "NX769J SPMI id 018d", "NX769J SPMI ppid 018d", DEFAULT_SECONDS),
    ("sweep slave 0", "NX769J SPMI s 0 20", "NX769J SPMI", 60.0),
    ("sweep slave 1", "NX769J SPMI s 1 20", "NX769J SPMI", 60.0),
    # Key indices, not usages: nx769j_keys_inject refuses anything outside 0..3.
    ("volume up edge", "NX769J KEY 1 1", "NX769J KEY inject 1 1", DEFAULT_SECONDS),
    ("volume up release", "NX769J KEY 1 0", "NX769J KEY inject 1 0", DEFAULT_SECONDS),
    ("power edge", "NX769J KEY 0 1", "NX769J KEY inject 0 1", DEFAULT_SECONDS),
    ("power release", "NX769J KEY 0 0", "NX769J KEY inject 0 0", DEFAULT_SECONDS),
    ("gauge read", "NX769J BATT id 0060 a0", "NX769J BATT id ppid 0060", DEFAULT_SECONDS),
    ("gauge scan", "NX769J BATT scan 0 a0 20", "NX769J BATT scan", 60.0),
    # Wait-only steps. The GPU runs from the nx769j-gpu boot argument and prints as it
    # goes, so the session watches for the two lines that answer the open GPU questions
    # rather than sending anything: the CP report says where the stream stopped, and the
    # power-up count says whether all seventeen registers reached CP_INIT.
    ("gpu cp report", "", "NX769J GPU exec:", 25.0),
    ("gpu pwrup count", "", "pwrup list:", 15.0),
]

# The screenshot frame is host driven (a CDC control request arrives from the host),
# not a console line, so it is listed here rather than in PLAN.
HOST_STEPS = [("screenshot", "the host sends the frame request; NX769J SHOT1 answers")]


def report_module():
    spec = importlib.util.spec_from_file_location("report", HERE / "nx769j-capture-report.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def milestone_module():
    spec = importlib.util.spec_from_file_location("milestone", HERE / "nx769j-milestone.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_step(port, label, line, marker, seconds, say=print):
    """Send one line and collect output until marker appears or the wait expires."""
    # An empty line means the step only waits: the GPU reports on its own, driven
    # by the nx769j-gpu boot argument, so there is nothing to send.
    if line:
        port.write((line + "\n").encode())
        port.flush()
    collected, state = [], "timeout"
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        raw = port.readline()
        if not raw:
            continue
        text = raw.decode(errors="replace")
        collected.append(text.rstrip())
        if marker in text:
            state = "answered"
            break
    say("  %-20s %s" % (label, state))
    return state, collected


def run(port, say=print, scale=1.0):
    transcript, summary = [], []
    for label, line, marker, seconds in PLAN:
        state, lines = run_step(port, label, line, marker, seconds * scale, say)
        summary.append((label, state))
        transcript.extend(lines)
    return transcript, summary


def verdict(transcript):
    text = "\n".join(transcript) + "\n"
    rows = milestone_module().verdicts(text)
    # render() already returns the joined block; joining it again turns it into characters.
    return milestone_module().render(rows) + "\n"


class FakePort:
    """Echoes a canned answer per sent line, so the runner is testable offline."""

    def __init__(self, answers, spontaneous=()):
        self.answers = answers
        self.pending = b""
        self.sent = []
        # Lines the device prints on its own, for the steps that only wait.
        self.spontaneous = b"".join(spontaneous)

    def write(self, data):
        self.sent.append(data.decode().strip())
        line = data.decode().strip()
        for marker, answer in self.answers.items():
            if line.startswith(marker):
                self.pending += answer
                return len(data)
        return len(data)

    def flush(self):
        pass

    def readline(self):
        if not self.pending and self.spontaneous:
            self.pending, self.spontaneous = self.spontaneous, b""
        if not self.pending:
            return b""
        head, _, rest = self.pending.partition(b"\n")
        self.pending = rest
        return head + b"\n"


def selftest():
    answers = {
        "NX769J SPMI id 0013": b"NX769J SPMI ppid 0013 api 533 type 00000000 rev 01\n",
        "NX769J SPMI id 018d": b"NX769J SPMI ppid 018d api 397 type 00000000 rev 01\n",
        "NX769J SPMI r": b"NX769J SPMI p 0013 r 10: 80\n",
        "NX769J SPMI s": b"NX769J SPMI sweep slave 0 first 00 count 20: 2 mapped peripherals\n",
        "NX769J KEY 1 1": b"NX769J KEY inject 1 1\n",
        "NX769J KEY 1 0": b"NX769J KEY inject 1 0\n",
        "NX769J KEY 0 1": b"NX769J KEY inject 0 1\n",
        "NX769J KEY 0 0": b"NX769J KEY inject 0 0\n",
        "NX769J BATT id": b"NX769J BATT id ppid 0060 r a0 raw 6400 copy 6400 direct 61 uV sram 122 uV\n",
        "NX769J BATT scan": b"NX769J BATT scan: 1 candidate(s) from 4 window(s)\n",
    }
    # The GPU prints on its own, so the two wait-only steps draw from this queue.
    spontaneous = [
        b"NX769J GPU exec: RBBM_STATUS 00000003 INT 00000001 cp-int 00005\n",
        b"pwrup list: 17 registers\n",
    ]
    # The waits are shortened so the self test measures the runner, not the clock.
    port = FakePort(answers, spontaneous)
    transcript, summary = run(port, say=lambda _line: None, scale=0.002)
    states = dict(summary)
    assert len(summary) == len(PLAN), summary
    assert all(state == "answered" for state in states.values()),         [item for item in states.items() if item[1] != "answered"]
    assert port.sent[0].startswith("NX769J SPMI id 0013"), port.sent[:2]
    assert "BATT scan" in port.sent[-1], port.sent[-1]

    # A silent port is reported as a timeout, does not raise and does not hang.
    states = dict(run(FakePort({}), say=lambda _line: None, scale=0.001)[1])
    assert set(states.values()) == {"timeout"}, states

    rendered = verdict(transcript)
    assert "summary:" in rendered, rendered.splitlines()[:3]
    assert "gpu power-up list" in rendered, rendered.splitlines()[:3]
    print("selftest ok: %d console step(s), %d host step(s)" % (len(PLAN), len(HOST_STEPS)))


def dry_run(say=print):
    say("console steps:")
    for label, line, marker, seconds in PLAN:
        say("  %-20s %-26s wait %4.0fs for %s" % (label, line, seconds, marker))
    say("host steps:")
    for label, note in HOST_STEPS:
        say("  %-20s %s" % (label, note))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port")
    cli.add_argument("--out")
    cli.add_argument("--dry-run", action="store_true")
    cli.add_argument("--selftest", action="store_true")
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if args.dry_run:
        dry_run()
        return 0
    if not args.port:
        cli.error("--port, --dry-run or --selftest is required")
    import serial

    out = Path(args.out or ("out/capture-%s" % time.strftime("%Y%m%d-%H%M%S")))
    out.mkdir(parents=True, exist_ok=True)
    with serial.Serial(args.port, 115200, timeout=0.5) as port:
        transcript, summary = run(port)
    (out / "console.log").write_text("\n".join(transcript) + "\n", encoding="utf-8")
    (out / "verdict.txt").write_text(verdict(transcript), encoding="utf-8")
    print("wrote %s and %s" % (out / "console.log", out / "verdict.txt"))
    missed = [label for label, state in summary if state != "answered"]
    if missed:
        print("steps without an answer: " + ", ".join(missed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
