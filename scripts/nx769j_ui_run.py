#!/usr/bin/env python3
"""Record one preset gesture sequence on a foreground NX769J test screen."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import secrets
from statistics import median
import sys
import time

from nx769j_cdc_boot import ObserverText
from nx769j_console_port import console_build, paired_ports
from nx769j_display_rate import PERF, TIMING, ACCESS, PRODUCER
from nx769j_display_rate import panel_passes, pass_delta, pixel_proofs
from nx769j_ui_fps import analyze, timeline_console

PRESETS = {"desktop": ("left", "right"), "applib": ("up", "down"),
           "cc": ("cc", "close"), "nc": ("nc", "close")}
ACK = re.compile(rb"NX769J SWIPE id=(\d+) event=([a-z]+) us=(\d+) samples=(\d+)(?=[\r\n])")
STOP = re.compile(rb"NX769J (?:WD RESET|GC failure|DIRECT quarantine|GPU fault|EARLY dropped)|"
                  rb"panic\(cpu|name=(?:SpringBoard|backboardd) status=")
MAX_BYTES = 64 << 20


def plan(scene, rounds=None, pages=2, horizontal_ms=400):
    if rounds is None:
        rounds = 4 if scene in ("cc", "nc") else 3
    if not 1 <= rounds <= 5 or not 0 <= pages <= 5:
        raise ValueError("invalid rounds or page count")
    setup = ["next"] * pages if scene == "applib" else []
    cleanup = ["home"] if scene == "applib" else []
    if horizontal_ms not in (360, 400):
        raise ValueError("unknown horizontal duration")
    names = list(PRESETS[scene])
    if scene == "desktop" and horizontal_ms == 360:
        names = [name + "360" for name in names]
    return setup, names * rounds, cleanup


def producer_cost(data):
    """Report CPU issue and retirement separately from the CP interval."""
    rows = {}
    for match in PRODUCER.findall(data):
        n, *values = map(int, match)
        if not n or values[0] > n or values[-1] > n or rows.setdefault(n,values) != values:
            return None
    if len(rows) < 2:
        return None
    lo,hi = min(rows),max(rows)
    count = hi-lo
    delta = [b-a for a,b in zip(rows[lo],rows[hi])]
    scoped,issue,observe,retire,cp,valid = delta
    if min(delta)<0 or scoped>count or valid>count or bool(cp)!=bool(valid):
        return None
    return dict(jobs=count, scoped=scoped, valid=valid, issue_ms=round(issue/count/1000,3),
                observe_ms=round(observe/count/1000,3), retire_ms=round(retire/count/1000,3),
                cp_ms=round(cp/valid/1000,3) if valid else None)


def conversion_cost(data):
    """Use matching counter endpoints inside the run, never whole-boot averages."""
    def rows(pattern):
        known = {}
        for record in pattern.findall(data):
            n, *fields = map(int, record)
            if known.setdefault(n, fields) != fields:
                known[n] = None
        return {n: v for n, v in known.items() if v is not None}
    perf, timing, access = map(rows, (PERF, TIMING, ACCESS))
    samples = sorted(perf.keys() & timing.keys() & access.keys())
    if len(samples) < 2:
        return None
    first, last = samples[0], samples[-1]
    count = last - first
    def delta(table):
        return [b-a for a, b in zip(table[first], table[last])]
    p, t, a = map(delta, (perf, timing, access))
    if min(p+t+a) < 0 or sum(p[2:7]) != count:
        return None
    return dict(first=first, last=last, conversions=count,
                worker_ms=round(p[0]/count/1000, 3),
                commit_wait_ms=round(t[1]/count/1000, 3),
                global_cache_ms=round(p[7]/count/1000, 3),
                global_cache_mib=round((p[8]+p[9])/count/1024, 3),
                owned_mib=round((a[4]+a[5])/count/1024, 3),
                valid_stamps=p[3], gpu_interval_ms=round(p[1]/p[3]/1000, 3) if p[3] else None)


def select_console(ports, location):
    matches = [p for p in paired_ports(ports) if console_build(p) == "24A446" and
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
        self.observer = ObserverText()
        self.stop_tail = b""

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
        # Reset and loss records belong to the raw stream. A console fault
        # can itself be split by a complete observer record.
        console = self.observer.console(chunk)
        joined = self.stop_tail + console
        for data, offset, previous in ((self.data, start, 0), (joined, 0, len(self.stop_tail))):
            for failure in STOP.finditer(data, offset):
                if failure.end() <= previous:
                    continue
                if self.prelude < 0 and failure[0] == b"NX769J EARLY dropped":
                    continue
                raise RuntimeError("test stopped at " + failure[0].decode())
        self.stop_tail = joined[-192:]
        return console

    def drain(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.read()

    def command(self, name):
        self.seq += 1
        key = self.seq
        tail = b""
        deadline = time.monotonic() + 4
        self.send(key, name)
        try:
            while time.monotonic() < deadline:
                tail += self.read()
                for m in ACK.finditer(tail):
                    if int(m[1]) != key:
                        continue
                    event = m[2].decode("ascii")
                    if event != ("ready" if name == "ping" else "end"):
                        raise RuntimeError(f"{name} stopped with {event}")
                    self.commands.append(dict(id=key, name=name, us=int(m[3]), samples=int(m[4])))
                    return self.commands[-1]
                tail = tail[-192:]
            raise TimeoutError(f"missing {name} acknowledgement")
        except BaseException:
            if name != "ping":
                self.send(key, "cancel")
            raise

    def run(self, scene, rounds, pages, hz, home=False, horizontal_ms=400, gap_ms=1200):
        if gap_ms not in (1200, 2200):
            raise ValueError("unsupported swipe interval")
        setup, measured, cleanup = plan(scene, rounds, pages, horizontal_ms)
        if home:
            setup.insert(0, "home")
        if not self.commands:
            self.prelude = -1
            self.drain(.75)
            self.prelude = len(self.data)
        self.command("ping")
        for preset in setup:
            self.command(preset)
            self.drain(.8)
        start = self.command("ping")["us"]
        begin = len(self.data)
        ids = []
        for i, preset in enumerate(measured):
            ids.append(self.command(preset)["id"])
            self.drain(2 if i == len(measured)-1 else .8 if scene in ("cc", "nc") else gap_ms/1000)
        data = timeline_console(bytes(self.data[begin:]))
        report = analyze(data, hz, since_us=start)
        recoveries = sorted({(int(fence), int(step)) for fence, step in
                             re.findall(rb"NX769J GPU recovery fence=(\d+) failed_step=(\d+)", data)})
        report["recoveries"] = [dict(fence=f, failed_step=s) for f,s in recoveries]
        report.update(scene=scene, labels=measured, start_us=start, expected=ids,
                      gap_ms=800 if scene in ("cc","nc") else gap_ms,
                      prelude_bytes=self.prelude, offset=begin, analyzed_bytes=len(self.data)-begin,
                      horizontal_ms=horizontal_ms if scene == "desktop" else None,
                      conversion=conversion_cost(data), producer=producer_cost(data), screen_verified=False)
        for gesture in report["gestures"]:
            gesture["duration_ms"] = round((gesture["end_us"]-gesture["start_us"])/1000, 3)
        diag = report["diagnostics"]
        report["complete"] = ([g["id"] for g in report["gestures"]] == ids
                              and all(g["moving"] for g in report["gestures"])
                              and not any(v for k, v in diag.items() if k != "echoes"))
        if report["complete"]:
            for preset in cleanup:
                self.command(preset)
        return report

    def compare(self, rounds, hz, home, first_ms, gap_ms=1200):
        # Warm up with the original pair. Keep both speeds on the same USB
        # session and exclude the unmeasured pair from the reports.
        warm = self.run("desktop", 1, 0, hz, home, 400, gap_ms)
        results = []
        for ms in (first_ms, 760-first_ms):
            report = self.run("desktop", rounds, 0, hz, False, ms, gap_ms)
            for gesture in report["gestures"]:
                if abs(gesture["duration_ms"] - ms) > 25:
                    report["complete"] = False
            results.append(report)
        valid = all(r["complete"] for r in results)
        return dict(scene="desktop", warmup=warm, runs=results, complete=valid,
                    screen_verified=False, hz=hz, gap_ms=gap_ms)


def compare_profiles(session, update, rounds, hz, home, ms, gap_ms, candidate='both'):
    """Compare A/B/B/A with a single console, identical gestures and no reboot."""
    original = update('status')
    if not original['ready']:
        raise RuntimeError('Goodix worker not ready')
    runs = []
    try:
        update('base')
        warm = session.run('desktop', 1, 0, hz, home, ms, gap_ms)
        for profile in ('base', candidate, candidate, 'base'):
            ack = update(profile)
            if not ack['ready'] or ack['profile'] != profile:
                raise RuntimeError('Unconfirmed profile')
            session.drain(.3)
            result = session.run('desktop', rounds, 0, hz, False, ms, gap_ms)
            if any(abs(g['duration_ms'] - ms) > 25 for g in result['gestures']):
                result['complete'] = False
            result.update(profile=profile, applied=ack['applied'])
            runs.append(result)
    finally:
        restored = update(original['profile'])
    summary = {}
    for name in ('base', candidate):
        subset = [r for r in runs if r['profile'] == name]
        rows = [r['aggregate']['moving'] for r in subset]
        if not all(r['complete'] for r in subset) or not all(rows):
            continue
        n = sum(row['intervals'] for row in rows)
        seconds = sum(row['seconds'] for row in rows)
        summary[name] = dict(fps=round(n / seconds, 3), intervals=n, seconds=seconds,
                             over_25ms=sum(row['over_25ms'] for row in rows))
    return dict(scene='desktop', warmup=warm, runs=runs, profiles=summary,
                stall_free=not any(r['recoveries'] for r in [warm, *runs]),
                complete=len(summary) == 2 and restored['profile'] == original['profile'],
                screen_verified=False, hz=hz, restored=restored)


def summarize_pairs(paths):
    """Verify and replay captures. Weight FPS by panel time, never by run count."""
    groups = {360: [], 400: []}
    skipped, seen = [], set()
    gap = None
    for directory in paths:
        record = json.loads((directory / "result.json").read_bytes())
        raw = (directory / "cdc.raw").read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if record.get("sha256") != digest or digest in seen:
            raise ValueError(f"changed or repeated capture {directory}")
        seen.add(digest)
        if record.get("error") or len(record.get("runs", [])) != 2:
            skipped.append(dict(path=str(directory), reason="partial session"))
            continue
        if gap is None:
            gap = record.get("gap_ms",1200)
        if gap != record.get("gap_ms",1200) or any(r.get("gap_ms",1200)!=gap for r in record["runs"]):
            raise ValueError("compare different idle intervals separately")
        if sorted(r["horizontal_ms"] for r in record["runs"]) != [360, 400]:
            raise ValueError("expected a paired desktop run")
        last = 0
        for run in record["runs"]:
            ms, start = run["horizontal_ms"], run["offset"]
            end = start + run["analyzed_bytes"]
            if not last <= start < end <= len(raw):
                raise ValueError("overlapping or invalid capture extent")
            last = end
            data = timeline_console(raw[start:end])
            checked = analyze(data, record["hz"], since_us=run["start_us"])
            rows = checked["gestures"]
            durations = [round((g["end_us"]-g["start_us"])/1000,3) for g in rows]
            ids = [g["id"] for g in rows]
            problems = [k for k,v in checked["diagnostics"].items() if k!="echoes" and v]
            if not ids or ids != run["expected"] or not all(g["moving"] for g in rows):
                problems.append("incomplete movement coverage")
            if any(abs(t-ms)>25 for t in durations):
                problems.append("duration mismatch")
            if not run["complete"] or problems:
                skipped.append(dict(path=str(directory), ms=ms, reason=", ".join(problems) or "incomplete"))
                continue
            if checked["aggregate"] != run["aggregate"]:
                raise ValueError("motion data does not match raw records")
            groups[ms].append(dict(path=str(directory), duration_ms=durations, hz=record["hz"],
                                    moving=checked["aggregate"]["moving"],
                                    movement=checked["movement"],
                                    passes=pass_delta(panel_passes(data, pixel_proofs(data))),
                                    first_ms=checked["aggregate"]["touch_to_latch_p50_ms"],
                                    producer=producer_cost(data), conversion=conversion_cost(data)))
    result = {}
    for speed, runs in groups.items():
        # Recover the integer number of panel refreshes before adding times.
        seconds = sum(round(r["moving"]["seconds"]*r["hz"])/r["hz"] for r in runs)
        n = sum(r["moving"]["intervals"] for r in runs)
        costs = [r["conversion"] for r in runs if r["conversion"]]
        mean = {}
        for metric in ("commit_wait_ms", "global_cache_ms", "global_cache_mib", "gpu_interval_ms"):
            weight = "valid_stamps" if metric == "gpu_interval_ms" else "conversions"
            total = sum(c[weight] for c in costs)
            mean[metric] = (round(sum(c[metric]*c[weight] for c in costs if c[weight])/total,3)
                            if total else None)
        elapsed = sum(r["movement"]["observed_us"] for r in runs)
        beats = sum(r["movement"]["beats"] for r in runs)
        first = [item for run in runs for item in run["movement"]["first_response"]]
        def latency(*keys):
            values = [sum(row[key] for key in keys) for row in first]
            return median(values) / 1000 if values else None
        response = dict(contacts=sum(len(r["duration_ms"]) for r in runs), matched=len(first),
                        down_to_swap_p50_ms=latency("down_to_swap_us"),
                        swap_to_latch_p50_ms=latency("swap_to_latch_us"),
                        down_to_latch_p50_ms=latency("down_to_swap_us", "swap_to_latch_us"))
        misses = {}
        stages = Counter()
        for run in runs:
            stages.update(run["movement"]["edge_stages"])
            for slack, counts in run["movement"]["missed_by_slack_us"].items():
                misses.setdefault(slack, Counter()).update(counts)
        if sum(stages.values()) != beats-n or any(sum(counts.values()) != beats-n for counts in misses.values()):
            raise ValueError("missed edge accounting disagrees with the panel counter")
        result[str(speed)] = dict(runs=runs, intervals=n, seconds=round(seconds,6),
                                  response=response, missed_by_slack_us=misses, edge_stages=stages,
                                  missed=beats-n, wall_fps=round(n*1e6/elapsed,3) if elapsed else None,
                                  conversion_mean=mean, fps=round(n/seconds,3) if seconds else None)
    return dict(speeds=result, excluded=skipped, gap_ms=gap)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summarize", type=Path, nargs="+", help="replay paired capture directories offline")
    parser.add_argument("--scene", choices=PRESETS)
    parser.add_argument("--rounds", type=int)
    parser.add_argument("--horizontal-ms", choices=(360,400), type=int, default=360,
                        help="desktop motion duration, or first measured speed for --compare")
    parser.add_argument("--compare", action="store_true", help="warm up and run both desktop speeds")
    parser.add_argument("--hot-compare", nargs='?', const='both', choices=('touch', 'desktop', 'both', 'hold'),
                        help="compare against base in A/B/B/A order on dual ACM")
    parser.add_argument("--gap-ms", type=int, choices=(1200,2200), default=1200,
                        help="desktop inter-swipe interval. 2200 is an independent quiet control")
    parser.add_argument("--pages", type=int, default=2)
    parser.add_argument("--hz", type=float, default=60.33)
    parser.add_argument("--home", action="store_true", help="perform an unmeasured home gesture first")
    parser.add_argument("--tail", type=int, choices=range(61), default=0, metavar="SEC",
                        help="keep reading pending preview rows after measurement for up to 60 seconds")
    parser.add_argument("--location", default="1-2.2")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.summarize:
        print(json.dumps(summarize_pairs(args.summarize), indent=2))
        return 0
    if not args.scene or not args.out:
        parser.error("live runs require --scene and --out")
    if args.compare and args.scene != "desktop":
        parser.error("--compare is for desktop only")
    if args.hot_compare and (args.compare or args.scene != "desktop"):
        parser.error("--hot-compare requires desktop without --compare")
    if args.gap_ms != 1200 and args.scene != "desktop":
        parser.error("the quiet control requires the desktop scene")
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
                if args.hot_compare:
                    from nx769j_hot import control, select
                    with serial.Serial(select(comports(), args.location), 115200,
                                       timeout=.08, write_timeout=1) as aux:
                        aux.reset_input_buffer()
                        report = compare_profiles(session, lambda name: control(aux, name),
                                                  args.rounds, args.hz, args.home,
                                                  args.horizontal_ms, args.gap_ms, args.hot_compare)
                elif args.compare:
                    report = session.compare(args.rounds, args.hz, args.home, args.horizontal_ms, args.gap_ms)
                else:
                    report = session.run(args.scene, args.rounds, args.pages, args.hz,
                                         args.home, args.horizontal_ms, args.gap_ms)
                session.drain(args.tail)
            except BaseException as exc:
                report.update(error=str(exc), complete=False)
                raise
            finally:
                link.close()
                report.update(port=port, location=args.location, commands=session.commands,
                              sha256=hashlib.sha256(session.data).hexdigest())
                (args.out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
        for item in report.get("runs", [report]):
            moving = item["aggregate"]["moving"] or {}
            print(json.dumps(dict(scene=item["scene"], complete=item["complete"], profile=item.get("profile"),
                                  ms=item["horizontal_ms"], fps=moving.get("fps"), recoveries=item["recoveries"],
                                  p95_ms=moving.get("p95_ms"), conversion=item["conversion"],
                                  diagnostics=item["diagnostics"])))
        return 0 if report["complete"] else 2


if __name__ == "__main__":
    sys.exit(main())
