"""Summarize one NX769J CDC attachment, separating offscreen draws from DPU latches."""
import argparse
import json
from pathlib import Path
import re

PIXEL = re.compile(rb"NX769J PIXEL seq=(\d+) slot=([012]) samples=2790 bad=(\d+) x=(\d+) y=(\d+) "
                   rb"src=([0-9a-f]+) dst=([0-9a-f]+) expect=([0-9a-f]+)(?=[\r\n])")
PANEL = re.compile(rb"NX769J PANEL paired target=120 result=([a-z-]+) packets=(\d+) "
                   rb"first=(\d+)/(\d+) final=(\d+)/(\d+) published=(60|120) trig=")


def paired_panel(data):
    """Keep panel commands, measured counter advancement and advertised rate separate."""
    reports = list(dict.fromkeys(PANEL.findall(data)))
    if len(reports) != 1:
        return None
    status, *values = reports[0]
    packets, first, first_us, last, last_us, published = map(int, values)
    windows = [(first, first_us), (last, last_us)]
    verified = (status == b"ok" and packets == 38 and published == 120 and
                all(240000 <= us <= 300000 and abs(n*1000000-us*120) <= 1000000
                    for n, us in windows))
    return dict(requested_hz=120, result=status.decode(), packets=packets,
                published_hz=published, windows=windows, verified_120=verified)


SCAN = re.compile(rb"NX769J SCAN seq=(\d+) slot=([012]) latched=([01]) hash=([0-9a-f]+) equal=([01])(?=[\r\n])")


def pixel_proofs(data):
    """Cross-check hashes from separate observers and reject conflicting repeats."""
    reports, scans = {}, {}
    for seq,slot,bad,x,y,src,dst,expected in PIXEL.findall(data):
        key = int(seq),int(slot)
        row = int(bad),int(x),int(y),int(src,16),int(dst,16),int(expected,16)
        if reports.setdefault(key,row) != row:
            reports[key] = None
    for seq,slot,phase,digest,equal in SCAN.findall(data):
        key = int(seq),int(slot),int(phase)
        row = int(digest,16),int(equal)
        if scans.setdefault(key,row) != row:
            scans[key] = None
    result = []
    for (seq,slot),row in sorted(reports.items()):
        if not row:
            result.append(dict(seq=seq,slot=slot,status="conflict"))
            continue
        bad,x,y,src,dst,expected = row
        before = scans.get((seq,slot,0))
        after = scans.get((seq,slot,1))
        status = ("conversion" if bad or dst != expected else
                  "unpaired" if not before or not after else
                  "before_flip" if before != (dst,1) else
                  "at_latch" if after != (dst,1) else "match")
        result.append(dict(seq=seq,slot=slot,status=status,mismatches=bad,
                           first=[x,y] if bad else None,source=src,output=dst,expected=expected))
    return result

PRODUCER = re.compile(rb"NX769J PRODUCER n=(\d+) scoped=(\d+) issue_us=(\d+) observe_us=(\d+) "
                      rb"retire_us=(\d+) cp_us=(\d+) valid=(\d+)(?=[\r\n])")
RENDER = re.compile(rb"NX769J RENDER phase=([01]) n=(\d+) roots=(\d+) owned_kib=(\d+)(?=[\r\n])")
RESIDENT = re.compile(rb"NX769J WB phase=([01]) n=(\d{1,20}) resident_kib=(\d{1,20})(?=[\r\n])")
PASS = re.compile(rb"NX769J PASS seq=(\d{1,10}) eligible=(\d{1,10}) changed=(\d{1,10}) "
                  rb"draws=(\d{1,10}) tiles=(\d{1,10}) gmem=(\d{1,10}) sysmem=(\d{1,10})(?=[\r\n])")


def panel_passes(data, proofs):
    """Join cumulative process counters to sampled, verified swaps only."""
    verified = {p["seq"] for p in proofs if p["status"] == "match"}
    counters = {}
    for match in PASS.finditer(data):
        seq, *values = map(int, match.groups())
        if seq not in verified:
            continue
        if counters.setdefault(seq, values) != values or max(values) > 0xffffffff:
            counters[seq] = None
    keys = ("eligible", "changed", "draws", "tiles", "gmem", "sysmem")
    return [dict(seq=seq, **dict(zip(keys, row))) for seq, row in sorted(counters.items())
            if row and row[1] <= row[0] and row[1] <= row[2] and row[1]*2 <= row[3]]


def pass_delta(rows):
    if len(rows) < 2 or any(b[k] < a[k] for a, b in zip(rows, rows[1:]) for k in a):
        return None
    first, last = rows[0], rows[-1]
    if last["seq"] <= first["seq"]:
        return None
    return dict(first=first["seq"], last=last["seq"],
                counts={k: last[k]-first[k] for k in first if k != "seq"})


PACE = re.compile(rb"NX769J PACE n=(\d+) single=(\d+) fresh=(\d+) nudges=(\d+) staged=(\d+) "
                  rb"coarse=(\d+) fine=(\d+) unphased=(\d+)(?: retries=(\d+))?(?=[\r\n])")

WAKE = re.compile(rb"NX769J WAKE n=(\d+) source=([01]) arms=(\d+) lock=(\d+) fence=(\d+) timer=(\d+) stale=(\d+)(?=[\r\n])")
OWNED = re.compile(rb"NX769J OWNED phase=([01]) n=(\d+) ranges=(\d+) owned_kib=(\d+)(?=[\r\n])")
CP_CLOCK = re.compile(rb"NX769J GPU CP timing enabled=([01]) state=([0-9a-f]+) hz=(\d+)(?=[\r\n])")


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
PIPE = re.compile(rb"NX769J PIPE end=(\d+) n=(\d+) overlap=(\d+)(?=[\r\n])")
STAGE = re.compile(rb"NX769J STAGE n=(\d+) eligible=(\d+) offered=(\d+) early=(\d+) "
                   rb"late=(\d+) aborted=(\d+)(?=[\r\n])")
TICKET = re.compile(rb"NX769J TICKET n=(\d+) queried=(\d+) known=(\d+) narrowed=(\d+) "
                    rb"clear=(\d+)(?=[\r\n])")
TOUCH = re.compile(rb"NX769J TOUCH (?:latency|rate) [^\r\n]*")
PERF = re.compile(rb"NX769J GC perf n=(\d+) wall_us=(\d+) gpu_us=(\d+) stamps=(\d+)/(\d+)/(\d+)/(\d+)/(\d+) "
                  rb"cache_us=(\d+) submit_kib=(\d+) acquire_kib=(\d+) jobs=(\d+)")
TIMING = re.compile(rb"NX769J GC timing n=(\d+) encode_us=(\d+) submit_us=(\d+) clipped=(\d+)")
COHERENCE = re.compile(rb"NX769J GPU coh NC dirty=(\d+) resident=(\d+) read=(\d+) "
                       rb"write=(\d+)/(\d+) control=(\d+) owned-ro=([01])(?=[\r\n])")
DIRECT = re.compile(rb"NX769J DIRECT n=(\d+) slot=([012]) staging=(\d+) unsafe=([0-7])(?=[\r\n])")
FENCE = re.compile(rb"NX769J FENCE n=(\d+) busy=(\d+) idle=(\d+) queries=(\d+) clear=(\d+) "
                   rb"pending=(\d+)(?=[\r\n])")
VOTE = re.compile(rb"NX769J GPU display vote n=(\d+) level=(\d+) mhz=(\d+) bw=(\d+) "
                  rb"rc=(\d+) error=([0-9a-f]+)(?=[\r\n])")
ACCESS = re.compile(rb"NX769J ACCESS n=(\d+) scoped=(\d+)/(\d+) imports_kib=(\d+)/(\d+) "
                    rb"owned_kib=(\d+)/(\d+) walked=(\d+)/(\d+) full=(\d+)/(\d+)(?=[\r\n])")
OBSERVER = re.compile(rb"\r\nNX769J WD (?:CPU1 seen=0x([0-9a-f]{16}) left_ms=0x([0-9a-f]{16})"
                      rb"|RESET (boot|stale|trip|host|fault) seen=0x([0-9a-f]{16})) "
                      rb"fault=0x([0-9a-f]{16}) peak_dC=0x([0-9a-f]{16}) thermal=0x([0-9a-f]{16})\r\n")


def watchdog(data):
    samples = []
    reset = None
    for beat, left, reason, previous, fault, raw, flags in OBSERVER.findall(data):
        peak = int(raw, 16)
        if peak >= 1 << 31:
            peak -= 1 << 32
        row = dict(beat=int(beat or previous, 16), fault=int(fault, 16), flags=int(flags, 16),
                   peak_c=peak / 10 if -400 <= peak <= 1500 else None)
        if reason:
            reset = dict(row, reason=reason.decode())
        elif row["beat"]:
            samples.append(dict(row, left_ms=int(left, 16)))
    return dict(samples=len(samples), last=samples[-1] if samples else None, reset=reset,
                max_observed_c=max((s["peak_c"] for s in samples if s["peak_c"] is not None), default=None),
                min_lease_ms=min((s["left_ms"] for s in samples), default=None),
                flagged=sum(bool(s["flags"] or s["fault"]) for s in samples))


def motion_summary(windows):
    """Compare paired RATE/FLOW windows containing recent HID input."""
    motion = [w for w in windows if "latest_hid" in w]
    if not motion:
        return None
    frames = sum(w["n"] for w in motion)
    elapsed = sum(w["elapsed_us"] for w in motion)
    samples = sum(w["latest_hid"]["n"] for w in motion)
    late = sum(w["over_16ms"] for w in motion)
    measured = [w for w in motion if w.get("overlap_us") is not None]
    overlap_frames = sum(w["n"] for w in measured)
    return dict(frames=frames, gpu_frames=sum(w["gpu_frames"] for w in motion),
                elapsed_us=elapsed, fps=round(frames * 1e6 / elapsed, 3),
                overlap_frames=overlap_frames,
                overlap_ms=(round(sum(w["overlap_us"] for w in measured) / overlap_frames / 1000, 3)
                            if overlap_frames else None),
                over_16667_us=late, over_budget_pct=round(100 * late / frames, 2),
                peak_ms=max(w["peak_ms"] for w in motion),
                counter_hz=round(sum(w["elapsed_us"] * w["counter_hz"] for w in motion) / elapsed, 2),
                stage_ms={key: round(sum(w["n"] * w[field][key] for w in motion) / frames, 3)
                          for field in ("flow_ms", "mean_ms") for key in motion[0][field] if key != "other"},
                hid_samples=samples,
                latest_hid_age_at_latch_ms=round(sum(w["latest_hid"]["n"] * w["latest_hid"]["latch_ms"]
                                                     for w in motion) / samples, 3))


def paired_rows(pattern, data):
    """Duplicate CDC echoes agree. Ambiguous pairs cannot grant extra timing budget."""
    rows = {}
    for end, n, *values in pattern.findall(data):
        key = int(end), int(n)
        row = tuple(map(int, values))
        if rows.setdefault(key, row) != row:
            rows[key] = None
    return rows


def summarize(data):
    result = {"offscreen": [], "active_windows": [], "counter_intervals": [], "swap_intervals": []}
    result["watchdog"] = watchdog(data)
    data = OBSERVER.sub(b"", data)
    result["paired_panel"] = paired_panel(data)
    result["pixel_proofs"] = pixel_proofs(data)
    result["panel_passes"] = panel_passes(data, result["pixel_proofs"])
    result["coherence"] = []
    for row in dict.fromkeys(COHERENCE.findall(data)):
        dirty, resident, read, write, after, control, enabled = map(int, row)
        valid = 48 <= dirty <= 64 and 48 <= resident <= 64 and read == write == after == control == 1024
        result["coherence"].append(dict(dirty_lines=dirty, resident_lines=resident, read=read,
                                        write=write, after=after, control=control, passed=valid,
                                        enabled=bool(enabled)))
    result["direct"] = [dict(n=n, slot=slot, staging=staging, unsafe=unsafe)
                        for n, slot, staging, unsafe in (map(int, row) for row in dict.fromkeys(DIRECT.findall(data)))
                        if n]
    result["fence"] = []
    result["display_votes"] = []
    for row in dict.fromkeys(VOTE.findall(data)):
        n, level, mhz, bw, rc = map(int, row[:5])
        error = int(row[5], 16)
        result["display_votes"].append(dict(n=n, level=level, requested_mhz=mhz, bandwidth=bw,
                                            status=rc, error=error, acknowledged=not (rc or error)))
    for row in dict.fromkeys(FENCE.findall(data)):
        n, busy, idle, queries, clear, pending = map(int, row)
        if n and idle <= busy and clear <= queries:
            result["fence"].append(dict(completed=n, lock_busy_polls=busy, idle_proofs=idle,
                                        surface_queries=queries, disjoint=clear, pending_polls=pending))
    flow = paired_rows(FLOW, data)
    pipe = paired_rows(PIPE, data)
    # Stage and ticket rows are cumulative driver snapshots, not RATE windows.
    result["stage"] = [dict(n=n, eligible=eligible, offered=offered, early=early,
                            late=late, aborted=aborted)
                       for n, eligible, offered, early, late, aborted in
                       (map(int, row) for row in dict.fromkeys(STAGE.findall(data))) if n]
    result["ticket"] = [dict(n=n, queried=queried, known=known, narrowed=narrowed, clear=clear)
                        for n, queried, known, narrowed, clear in
                        (map(int, row) for row in dict.fromkeys(TICKET.findall(data))) if n]
    result["touch"] = []
    result["gpu_cost"] = []
    result["producer"] = [
        dict(n=n, scoped=scoped, issue_ms=round(issue/n/1000,3),
             observe_ms=round(observe/n/1000,3), retire_ms=round(retire/n/1000,3),
             cp_ms=round(cp/valid/1000,3) if valid else None, valid=valid)
        for n,scoped,issue,observe,retire,cp,valid in
        (map(int,row) for row in dict.fromkeys(PRODUCER.findall(data)))
        if n and scoped<=n and valid<=n and bool(cp)==bool(valid)]
    result["render"] = [dict(phase=phase, n=n, roots=roots, mean_kib=round(kib/n,2))
                        for phase,n,roots,kib in (map(int,row) for row in dict.fromkeys(RENDER.findall(data)))
                        if n and roots]
    result["resident"] = [dict(phase=phase, n=n, resident_kib=kib, mean_kib=round(kib/n,2))
                          for phase,n,kib in (map(int,row) for row in dict.fromkeys(RESIDENT.findall(data)))
                          if 0 < n < 2**64 and kib < 2**64]
    result["pace"] = [dict(zip(("n","single","fresh","nudges","staged","coarse","fine","unphased","retries"),
                              (int(v or 0) for v in row))) for row in dict.fromkeys(PACE.findall(data))]
    result["cp_clock"] = [dict(enabled=bool(int(on)), state=int(state,16), hz=int(hz))
                          for on,state,hz in dict.fromkeys(CP_CLOCK.findall(data))]
    result["wake"] = [dict(n=n, source=source, arms=arms, lock=busy, fence=fence, timer=timer, stale=stale)
                      for n,source,arms,busy,fence,timer,stale in
                      (map(int,row) for row in dict.fromkeys(WAKE.findall(data))) if n]
    result["owned"] = [dict(phase=phase, n=n, ranges=ranges, owned_kib=kib, mean_kib=round(kib/n,2))
                       for phase,n,ranges,kib in (map(int,row) for row in dict.fromkeys(OWNED.findall(data)))
                       if n and 5 <= ranges <= 60]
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
            overlap_us=None, overlap_ms=None,
            latched_fps=round(count * 1e6 / duration, 2),
            counter_hz=round(int(ticks) * 1e6 / duration, 2),
            mean_ms=dict(zip(("invalidate", "convert", "post", "latch", "other"),
                             (round(v / count / 1000, 3) for v in
                              (cache, convert, post, latch, max(duration - work, 0))))),
            peak_ms=peak / 1000, over_16ms=late))
        key = int(end), count
        if flow.get(key) is not None:
            producer, queue, fence, g, gpu, mapping, touches, age, touch_latch, maximum = flow[key]
            total = producer + queue + fence + gpu + mapping
            # Early work precedes the previous latch. This can exceed the
            # current frame interval. Only the three early phases can overlap.
            overlap = pipe[key][0] if pipe.get(key) is not None else None
            if overlap is not None and overlap > min(250000 * count, fence + gpu + mapping + 3 * count):
                overlap = None
            if g > count or touches > count or work + total - (overlap or 0) > duration + count * 10:
                continue
            window = result["active_windows"][-1]
            if overlap is not None:
                window.update(overlap_us=overlap, overlap_ms=round(overlap / count / 1000, 3))
            window["gpu_frames"] = g
            window["flow_ms"] = dict(zip(("before_validation", "queue", "fence", "gpu_roundtrip", "mapping"),
                                         (round(v / count / 1000, 3) for v in (producer, queue, fence, gpu, mapping))))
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
    result["motion"] = motion_summary(result["active_windows"])
    # Secondary comparison for sustained input. Keep the full motion set
    # above so that slow, sparsely sampled windows remain visible.
    result["high_input"] = motion_summary(
        w for w in result["active_windows"]
        if w["elapsed_us"] >= 900000 and w.get("latest_hid", {}).get("n", 0) >= 5)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--motion", action="store_true", help="show only windows with a paired HID sample")
    parser.add_argument("--watchdog", action="store_true", help="show CPU1 heartbeat and reset evidence")
    args = parser.parse_args()
    report = summarize(args.capture.read_bytes())
    print(json.dumps(report["watchdog"] if args.watchdog else report["motion"] if args.motion else report, indent=2))
