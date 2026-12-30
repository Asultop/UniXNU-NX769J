#!/usr/bin/env python3
"""Relate NX769J COST counters to TL s frame gaps and gesture maxima.

The COST counters are cumulative uint32_t microsecond/task counters. Reports are
sampled at accepted frame sequences. This tool keeps each counter as an
independent delta and never adds overlapping stages into a claimed frame cost.
"""
from __future__ import annotations
import argparse
import json
import re
from bisect import bisect_left, bisect_right
from pathlib import Path

from nx769j_swap_timing import analyze as analyze_swaps
from nx769j_ui_fps import timeline_console

U32=1<<32
COST_RE=re.compile(rb"NX769J COST seq=(\d+) us=(\d+) q=(\d+) cold=(\d+) compile=(\d+) lock=(\d+) drain=(\d+) scheduled=(\d+) shadow=(\d+) writer=(\d+) timeout=(\d+)(?=[\r\n])")
SWAP_RE=re.compile(rb"NX769J TL s id=(\d+) swap=(\d+) n=(\d+) begin=(\d+) end=(\d+) q=(\d+) store=(\d+) observed=(\d+) jobs=(\d+) cp=(\d+)(?=[\r\n])")
COST_FIELDS=("q","cold","compile","lock","drain","scheduled","shadow","writer","timeout")

def records(data: bytes, pattern, names):
    out=[]; seen=set(); raw=0
    for m in pattern.finditer(data):
        raw+=1
        vals=tuple(map(int,m.groups()))
        if vals in seen: continue
        seen.add(vals); out.append(dict(zip(names,vals)))
    return out, raw, raw-len(out)

def u32_delta(new:int, old:int):
    return (new-old) & 0xffffffff

def cost_deltas(costs):
    ordered=sorted(costs,key=lambda x:(x["us"],x["seq"]))
    for i,c in enumerate(ordered):
        if i==0:
            c["delta_from_previous"]=None
            continue
        p=ordered[i-1]
        d={k:u32_delta(c[k],p[k]) for k in COST_FIELDS}
        reset=[k for k in COST_FIELDS if c[k] < p[k] and d[k] > 0x7fffffff]
        c["delta_from_previous"]={"from_seq":p["seq"],"sample_interval_us":c["us"]-p["us"],"counters_us":d,"possible_reset_fields":reset}
    return ordered

def associate(swaps,costs):
    ordered=sorted(costs,key=lambda x:(x["us"],x["seq"]))
    times = [c["us"] for c in ordered]
    stores = {s["n"]: s["store"] for s in swaps}
    out = []
    for s in swaps:
        # COST.seq is a GC sequence. TL s.n is a retirement sequence and has
        # CPU fallback/lease events, so sequence equality is deliberately not
        # used. The only direct association is the shared microsecond clock.
        # Only one serial worker owns a conversion. If a later request
        # was already enqueued, its cost cannot belong to the prior store.
        start = max(s["end"], s["q"], stores.get(s["n"] - 1, 0))
        lo = bisect_left(times, start)
        hi = bisect_right(times, s["store"])
        candidates = ordered[lo:hi]
        previous = ordered[hi - 1] if hi else None
        following = ordered[hi] if hi < len(ordered) else None
        c=candidates[0] if len(candidates)==1 else None
        status="unique_interval" if len(candidates)==1 else "overlap_ambiguous" if candidates else "missing_interval"
        row=dict(s,association=status,overlap_cost_seqs=[x["seq"] for x in candidates],
                 cost_seq=c["seq"] if c else None,cost_us=c["us"] if c else None,
                 cost_minus_end_us=c["us"]-s["end"] if c else None,
                 cost_minus_store_us=c["us"]-s["store"] if c else None,
                 end_minus_store_us=s["end"]-s["store"],
                 previous_cost_seq=previous["seq"] if previous else None,
                 previous_cost_us=previous["us"] if previous else None,
                 next_cost_seq=following["seq"] if following else None,
                 next_cost_us=following["us"] if following else None,
                 store_minus_previous_cost_us=s["store"]-previous["us"] if previous else None,
                 next_cost_minus_store_us=following["us"]-s["store"] if following else None,
                 sampled_cumulative={k:c[k] for k in COST_FIELDS} if c else None,
                 sampled_delta_from_previous=c.get("delta_from_previous") if c else None)
        out.append(row)
    return out

def gesture_costs(gesture_id, swaps, assoc, gestures):
    frames = sorted((s for s in assoc if s["id"] == gesture_id), key=lambda s: s["n"])
    matched = [s for s in frames if s["association"] == "unique_interval"]
    g = next((x for x in gestures if x["id"] == gesture_id), None)
    # The first cumulative sample can include work since boot. Never
    # attribute it to the current swipe. Exclude the post-lift tail too.
    internal = []
    if g:
        seen = set()
        for row in matched:
            delta = row.get("sampled_delta_from_previous")
            if not delta or delta["possible_reset_fields"] or row["cost_seq"] in seen:
                continue
            start = row["cost_us"] - delta["sample_interval_us"]
            if g["down_us"] <= start < row["cost_us"] < g["up_us"]:
                internal.append(delta)
                seen.add(row["cost_seq"])
    components = {k: sum(d["counters_us"][k] for d in internal)
                  for k in COST_FIELDS} if internal else None
    return dict(id=gesture_id, max_gap_us=g.get("max_gap_us") if g else None,
                tl_s_records=len(frames), cost_records=len(matched),
                missing_cost_records=len(frames) - len(matched),
                first_cost_seq=matched[0]["cost_seq"] if matched else None,
                last_cost_seq=matched[-1]["cost_seq"] if matched else None,
                covered_intervals=len(internal),
                sampled_interval_us=sum(d["sample_interval_us"] for d in internal) if internal else None,
                compile_delta_internal_us=components["compile"] if components else None,
                counter_deltas_internal_us=components,
                overlap_note="Stage durations may overlap and must not be summed.")


def analyze_capture(raw: bytes):
    console = timeline_console(raw)
    costs, raw_costs, echo_costs = records(console, COST_RE, ("seq", "us", *COST_FIELDS))
    swaps, raw_swaps, echo_swaps = records(
        console, SWAP_RE, ("id", "swap", "n", "begin", "end", "q", "store", "observed", "jobs", "cp"))
    for report in costs:
        if not 0 < report["seq"] < 1 << 64 or not 0 < report["us"] < 1 << 64 or any(
                report[k] >= U32 for k in COST_FIELDS):
            raise ValueError("Invalid COST counter")
    if len({c["seq"] for c in costs}) != len(costs):
        raise ValueError("Conflicting COST sequence")
    if len({s["n"] for s in swaps}) != len(swaps):
        raise ValueError("Conflicting TL s retirement")
    ordered = cost_deltas(costs)
    assoc = associate(swaps, ordered)
    swap_report = analyze_swaps(raw)
    gestures = swap_report.get("gestures", [])
    coverage = [gesture_costs(g["id"], swaps, assoc, gestures) for g in gestures]
    return dict(
        input_bytes=len(raw),
        cost=dict(raw_matches=raw_costs, unique_reports=len(ordered), duplicate_echoes=echo_costs,
                  reports=ordered),
        tl_s=dict(raw_matches=raw_swaps, unique_records=len(swaps), duplicate_echoes=echo_swaps,
                  records=assoc),
        gesture_analysis=dict(gestures=gestures, maxima_by_phase=swap_report.get("maxima", {}),
                              cost_coverage_by_gesture=coverage),
        method=dict(counter_delta="Unsigned 32-bit per-process totals. Time fields use microseconds.",
                    association="One report between the later of enqueue and previous store, and the current store.",
                    sampling="Only deltas contained within one contact contribute to that contact.",
                    overlap="Counters can overlap. Missing measurements remain unknown."))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    text = json.dumps(analyze_capture(args.capture.read_bytes()), indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
