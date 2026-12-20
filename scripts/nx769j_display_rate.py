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
FLOW = re.compile(rb"NX769J FLOW end=(\d+) n=(\d+) producer=(\d+) queue=(\d+) fence=(\d+) "
                  rb"gpu_n=(\d+) gpu=(\d+) map=(\d+) touches=(\d+) age=(\d+) to_latch=(\d+) peak=(\d+)")
TOUCH = re.compile(rb"NX769J TOUCH (?:latency|rate) [^\r\n]*")
PERF = re.compile(rb"NX769J GC perf n=(\d+) wall_us=(\d+) gpu_us=(\d+) stamps=(\d+)/(\d+)/(\d+)/(\d+)/(\d+) "
                  rb"cache_us=(\d+) submit_kib=(\d+) acquire_kib=(\d+) jobs=(\d+)")
TIMING = re.compile(rb"NX769J GC timing n=(\d+) encode_us=(\d+) submit_us=(\d+) clipped=(\d+)")
ACCESS = re.compile(rb"NX769J ACCESS n=(\d+) scoped=(\d+)/(\d+) imports_kib=(\d+)/(\d+) "
                    rb"owned_kib=(\d+)/(\d+) walked=(\d+)/(\d+) full=(\d+)/(\d+)(?=[\r\n])")


def summarize(data):
    result = {"offscreen": [], "active_windows": [], "counter_intervals": [], "swap_intervals": []}
    flow = {int(row[0]): list(map(int, row[1:])) for row in FLOW.findall(data)}
    result["touch"] = []
    result["gpu_cost"] = []
    # Driver-wide snapshots can include other processes and outstanding fences.
    # Keep both phases separate, independent of the conversion reply count.
    result["gpu_access"] = []
    for row in dict.fromkeys(ACCESS.findall(data)):
        values = list(map(int, row))
        fields = ("scoped", "imports_kib", "owned_kib", "walked", "full")
        result["gpu_access"].append(dict(n=values[0], submit=dict(zip(fields, values[1::2])),
                                         acquire=dict(zip(fields, values[2::2]))))
    timings = {int(n): (int(enc), int(wait), int(clipped)) for n, enc, wait, clipped in TIMING.findall(data)}
    for row in dict.fromkeys(PERF.findall(data)):
        n, wall, gpu, missing, valid, unsupported, empty, invalid, cache, submit, acquire, jobs = map(int, row)
        if not n or missing + valid + unsupported + empty + invalid != n:
            continue
        cost = dict(n=n, worker_ms=round(wall / n / 1000, 3), valid_timestamps=valid,
                    gpu_ms=round(gpu / valid / 1000, 3) if valid else None,
                    stamp_status=[missing, valid, unsupported, empty, invalid],
                    global_cache_ms=round(cache / n / 1000, 3),
                    global_submit_mib=round(submit / n / 1024, 3),
                    global_acquire_mib=round(acquire / n / 1024, 3),
                    global_jobs=jobs)
        if n in timings:
            enc, wait, clipped = timings[n]
            cost.update(encode_ms=round(enc/n/1000, 3), commit_wait_ms=round(wait/n/1000, 3),
                        clipped=clipped)
        result["gpu_cost"].append(cost)
    for line in dict.fromkeys(TOUCH.findall(data)):
        times = re.findall(rb"(\w+)_us=(\d+)/(\d+)/(\d+)", line)
        if len(times) == 3:
            result["touch"].append({key.decode(): dict(n=int(n), mean_us=int(mean), peak_us=int(peak))
                                    for key, n, mean, peak in times})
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
        if int(end) in flow:
            f, producer, queue, fence, g, gpu, mapping, touches, age, touch_latch, maximum = flow[int(end)]
            total = producer + queue + fence + gpu + mapping
            if f != count or g > f or touches > f or work + total > duration + count * 10:
                continue
            window = result["active_windows"][-1]
            window["gpu_frames"] = g
            window["flow_ms"] = dict(zip(("before_validation", "queue", "fence", "gpu_roundtrip", "mapping"),
                                         (round(v / f / 1000, 3) for v in (producer, queue, fence, gpu, mapping))))
            if touches:
                window["latest_hid"] = dict(n=touches, validation_ms=round(age/touches/1000, 3),
                                            latch_ms=round(touch_latch/touches/1000, 3), peak_ms=maximum/1000)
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
