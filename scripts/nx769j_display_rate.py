"""Summarize one NX769J CDC attachment, separating offscreen draws from DPU latches."""
import argparse
import json
from pathlib import Path
import re


WINDOW = re.compile(rb"NX769J RATE end=(\d+) format=(RGhA|BGRA) n=(\d+) us=(\d+) mdp=(\d+) "
                    rb"counter=([a-fA-F0-9]+) cache=(\d+) convert=(\d+) post=(\d+) latch=(\d+) "
                    rb"max=(\d+) late=(\d+)")
BENCH = re.compile(rb"NX769J M2VBENCH event=result pid=(\d+) format=(BGRA8Unorm|RGBA16Float) "
                   rb"frames=(\d+) elapsed_us=(\d+) fps_milli=(\d+) first_ok=(\d) last_ok=(\d) ok=(\d) reason=([\w-]+)")
LATCH = re.compile(rb"\[\s*(\d+\.\d+)\]: NX769J DPU latch confirmed=(\d+) slot=\d+ frame=\d+\.\.(\d+)")
TOTALS = re.compile(rb"\[\s*(\d+\.\d+)\]: [^\r\n]*?NX769J GOP totals swaps=(\d+) refused=(\d+) "
                    rb"copies=(\d+) retired=(\d+) blanks=(\d+) errors=(\d+)")


def summarize(data):
    result = {"offscreen": [], "active_windows": [], "counter_intervals": [], "swap_intervals": []}
    for row in dict.fromkeys(BENCH.findall(data)):
        pid, fmt, frames, us, milli, first, last, ok, reason = row
        count, duration = int(frames), int(us)
        passed = (first == last == ok == b"1" and reason == b"none" and count == 72 and
                  duration > 0 and int(milli) == count * 1_000_000_000 // duration)
        result["offscreen"].append(dict(pid=int(pid), format=fmt.decode(), frames=count,
                                         elapsed_us=duration, verified=passed, reason=reason.decode(),
                                         fps=round(count * 1e6 / duration, 2) if passed else None))
    for row in dict.fromkeys(WINDOW.findall(data)):
        end, fmt, n, us, ticks, source, *times = row
        count, duration = int(n), int(us)
        cache, convert, post, latch, peak, late = map(int, times)
        work = cache + convert + post + latch
        if (not count or not duration or work > duration + count * 4 or late > count
                or int(source, 16) not in (0x360a4, 0x360ac)):
            continue
        result["active_windows"].append(dict(
            end_us=int(end), source=fmt.decode(), n=count, elapsed_us=duration,
            latched_fps=round(count * 1e6 / duration, 2),
            counter_hz=round(int(ticks) * 1e6 / duration, 2),
            mean_ms=dict(zip(("invalidate", "convert", "post", "latch", "other"),
                             (round(v / count / 1000, 3) for v in
                              (cache, convert, post, latch, max(duration - work, 0))))),
            peak_ms=peak / 1000, over_16ms=late))
    points = [(float(t), int(n), int(f)) for t, n, f in LATCH.findall(data)]
    for (t0, n0, f0), (t1, n1, f1) in zip(points, points[1:]):
        if t1 - t0 >= 2 and n1 > n0 and 0 < (f1 - f0) % 2**32 <= (t1 - t0) * 240:
            result["counter_intervals"].append(dict(start=t0, end=t1, latches=n1 - n0,
                counter_hz=round(((f1 - f0) % 2**32) / (t1 - t0), 2)))
    previous = None
    for ts, *raw in TOTALS.findall(data):
        t, values = float(ts), list(map(int, raw))
        if previous:
            start, prior = previous
            diff = [v - p for v, p in zip(values, prior)]
            if t > start and min(diff) >= 0 and any(diff):
                swapped, refused, copied, retired, blanks, errors = diff
                result["swap_intervals"].append(dict(
                    start=start, end=t, submitted=swapped, refused=refused, retired=retired,
                    copies=copied, blanks=blanks, errors=errors,
                    retired_per_s=round(retired / (t-start), 2)))
        previous = t, values
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.capture.read_bytes()), indent=2))
