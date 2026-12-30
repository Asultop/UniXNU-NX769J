#!/usr/bin/env python3
"""Report one 24A446 Frame build and optional closed Prelink capture as JSON."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

if __package__:
    from .nx769j_display_widget_trace import closed_raw
    from .nx769j_startup_timing import pipeline_stats
else:
    from nx769j_display_widget_trace import closed_raw
    from nx769j_startup_timing import pipeline_stats


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check(ok, message):
    if not ok:
        raise ValueError(message)


def image(folder):
    release = folder / "release"
    meta = read(release / "frame.json")
    link = read(release / "frame-link.json")
    pack = read(folder / "candidate/repack.json")
    boot = folder / "candidate/boot.img"
    check(meta["profile"] == pack["os_profile"] == "ios-27.0.1-24A446" and
          pack["header_version"] == 4 and boot.stat().st_size == pack["bytes"] == 96 << 20,
          "Expected the complete 24A446 v4 image")
    check(digest(release / "frame.json") == pack["frame_sha256"] and
          digest(release / "frame-link.json") == meta["link"] and
          meta["native"] == link["native"] == pack["native_link"]["native_sha256"] and
          digest(release / "kernel.macho") == meta["output"] == pack["payload_kernel_sha256"] and
          digest(boot) == pack["output_sha256"], "Frame image and release disagree")
    archives = {Path(key).name: value for key, value in link["archives"].items()}
    check(archives == pack["native_link"]["archives"], "Linked archives differ")
    return dict(boot_sha256=pack["output_sha256"], kernel_sha256=meta["output"],
                metal_pair_sha256=meta["client_pair"], plugin_sha256=pack["graphics"]["pair"]["plugin_sha256"],
                vendor_boot_sha256=pack["required_vendor_boot_a_sha256"], archives=archives,
                members=link["members"], variant=link.get("variant", "original"),
                dependencies=len(link.get("dependencies", {}).get("sha256", {})))


def changes(base, new):
    for field in ("metal_pair_sha256", "plugin_sha256", "vendor_boot_sha256"):
        check(base[field] == new[field], "Different control input " + field)
    archives = sorted(k for k in base["archives"].keys() | new["archives"].keys()
                      if base["archives"].get(k) != new["archives"].get(k))
    shared = base["members"].keys() & new["members"].keys()
    return dict(control_boot=base["boot_sha256"], changed_archives=archives,
                changed_common_objects=sorted(k for k in shared if base["members"][k] != new["members"][k]),
                newly_listed_objects=sorted(new["members"].keys() - shared))


def snapshot(windows, origin, timestamp):
    # Fuxi LegacyDisplayProbe samples every 10 s at first and then every 30 s.
    # Align to GOP activation across boots. Keep untimed echoes out of the bins.
    if origin is None or timestamp is None or timestamp < origin:
        return None
    seconds = (timestamp - origin) // 1_000_000
    width = 10 if seconds < 60 else 30
    start = seconds // width * width
    if start not in windows:
        windows[start] = dict(start_s=start, width_s=width, scan_rows=0, ufs_last=None,
                              max_opp_khz={}, gpu_bw=[], latch_rows=0, ubwc_rows=0,
                              dpu_ack={}, dpu_meta={}, dpu_recoveries=0)
    return windows[start]


def measurements(raw):
    # A UFS console echo can end mid-line at a timestamped scan. Only
    # accept that embedded timestamp if the next line repeats it verbatim.
    joined = re.compile(rb"^NX769J UFS [^\r\n\[]+(?P<row>\[ *\d+\.\d+\]: "
                        rb"(?P<event>NX769J CS(?:PIPE|PAR) [^\r\n]+))\r?\n(?P=event)\r?$", re.M)
    normalized, verified_joins = joined.subn(rb"\g<row>", raw)
    # Keep partial console interleaving out of the sample counts. When a
    # decoded DPU event interrupts another print, its exact echo pairs it.
    dpu_join = re.compile(rb"^[^\r\n]+?(?P<event>HOUJI-DPU10 (?:ack|recovered|defer) [^\r\n]+)"
                          rb"\r?\n(?P=event)\r?$", re.M)
    dpu_extras = [m["event"] for m in dpu_join.finditer(normalized)
                  if not re.match(rb"^\[ *\d+\.\d+\]: HOUJI-DPU10 ", m[0])]
    timed = [(int(sec) * 1_000_000 + int(fraction[:6].ljust(6, b"0")), event)
             for sec, fraction, event in re.findall(rb"^\[ *(\d+)\.(\d+)\]: ([^\r\n]+)", normalized, re.M)]
    stages, windows = {}, {}
    for stamp, event in timed:
        for key, marker in (("governor", b"NX769J OPP governor="),
                            ("gop_active", b"NX769J GOP31 active=1 "),
                            ("data_volume", b"NX769J HFSX dev="),
                            ("first_latch", b"NX769J GOP31 latch=")):
            if key not in stages and event.startswith(marker):
                stages[key] = stamp
    timed.extend((None, line) for line in dpu_extras)
    scans, drains, caps, deferred, sync = [], [], [], [], []
    states, requests, votes, acks, recoveries, latches = {}, {}, [], [], [], []
    l3_writes = []
    restored = None
    preparations = []
    pending = None
    unpaired = 0
    cadence = None
    pair = re.compile(rb"NX769J UFS direct=.* pair=(\d+)/(\d+)/(\d+)/(\d+)/(\d+) "
                      rb"dma2=(\d+)/(\d+)/(\d+)/(\d+) paced=(\d+)")
    fields = "chunks ahead canceled read hash overlap wall error".split()
    pattern = rb"NX769J CSPIPE " + b" ".join(k.encode() + rb"=(\d+)" for k in fields)
    for stamp, line in timed:
        if not line.startswith((b"NX769J ", b"HOUJI-DPU10 ")):
            continue
        window = snapshot(windows, stages.get("gop_active"), stamp)
        if line.startswith(b"NX769J CSPIPE "):
            row = re.fullmatch(pattern, line)
            check(row, "Incomplete CSPIPE record")
            scans.append(dict(zip(fields, map(int, row.groups()))))
            if window is not None:
                window["scan_rows"] += 1
            unpaired += int(pending is not None)
            pending = scans[-1]
        elif line.startswith(b"NX769J CSPAR "):
            row = re.fullmatch(rb"NX769J CSPAR bytes=(\d+) submitted=(\d+) canceled=(\d+) "
                               rb"completed=(\d+) error=(-?\d+)", line)
            check(row, "Incomplete CSPAR record")
            size, submitted, canceled, completed, error = map(int, row.groups())
            # Frame Prelink pipelines the full MiB chunks only. The last full
            # chunk runs synchronously. Account for any extra tail separately.
            chunks, tail = divmod(size, 1 << 20)
            if pending is None:
                unpaired += 1
            else:
                extra = submitted - pending["ahead"]
                valid = (chunks == pending["chunks"] and pending["ahead"] + 1 == chunks
                         and submitted == completed + canceled and not error and not pending["error"]
                         and 0 <= extra <= int(tail > 16384)
                         and 0 <= canceled - pending["canceled"] <= extra)
                preparations.append((size, submitted, completed, canceled, tail, extra, int(not valid)))
                pending = None
        elif row := re.match(rb"NX769J GPU drain parked=(\d+) result=(\d+) issued=(\d+) hardware=(\d+)", line):
            drains.append(dict(zip(("parked", "result", "issued", "hardware"), map(int, row.groups()))))
        elif row := re.match(rb"NX769J frame cap=(\d+),(\d+),(\d+) l3=(\d+)", line):
            caps.append(list(map(int, row.groups())))
            if l3 := re.search(rb" writes=(\d+) failed=(\d+)", line):
                l3_writes.append(int(l3[1]))
        elif row := re.match(rb"NX769J OPP n=\d+ d=(\d+) khz=(\d+) busy=\d+ ", line):
            domain, khz = map(int, row.groups())
            states[domain] = max(khz, states.get(domain, 0))
            if window is not None:
                opp = window["max_opp_khz"]
                opp[domain] = max(khz, opp.get(domain, 0))
        elif row := re.match(rb"NX769J DVFS n=\d+ d=(\d+) khz=(\d+) cap=", line):
            domain, khz = map(int, row.groups())
            requests[domain] = max(khz, requests.get(domain, 0))
        elif row := re.match(rb"NX769J GPU resident vote stopped level=(\d+) restored=(\d+) changes=(\d+)", line):
            restored = dict(zip(("level", "restored", "changes"), map(int, row.groups())))
        elif row := re.match(rb"NX769J GPU resident vote n=\d+ level=(\d+) mhz=(\d+) bw=(\d+) "
                             rb"rc=(-?\d+) error=([0-9a-fA-F]+) .*? ack=(\d+) fallback=(\d+)", line):
            votes.append(dict(zip(("level", "mhz", "bw", "rc", "error", "ack", "fallback"),
                                  (int(x, 16 if i == 4 else 10) for i, x in enumerate(row.groups())))))
            if window is not None:
                window["gpu_bw"].append(votes[-1]["bw"])
        elif row := re.match(rb"HOUJI-DPU10 ack pipe=([0-9a-f]+) status=([0-9a-f]+) meta=([0-9a-f]+) fc=(\d+)", line):
            acks.append(dict(pipe=row[1].decode(), status=row[2].decode(), meta=row[3].decode(), fc=int(row[4])))
            if window is not None:
                pipe = acks[-1]["pipe"]
                window["dpu_ack"][pipe] = window["dpu_ack"].get(pipe, 0) + 1
        elif row := re.match(rb"HOUJI-DPU10 meta pipe=([0-9a-f]+) status=[0-9a-f]+ fc=\d+ after=[0-9a-f]+", line):
            if window is not None:
                pipe = row[1].decode()
                window["dpu_meta"][pipe] = window["dpu_meta"].get(pipe, 0) + 1
        elif row := re.match(rb"HOUJI-DPU10 recovered fc=(\d+) mask=(\d+)", line):
            recoveries.append(dict(fc=int(row[1]), mask=int(row[2])))
            if window is not None:
                window["dpu_recoveries"] += 1
        elif row := re.match(rb"NX769J GOP31 latch=(\d+) frame=(\d+) slot=\d+ stride=\d+ ubwc=([01])", line):
            latches.append(dict(latch=int(row[1]), frame=int(row[2]), ubwc=int(row[3])))
            if window is not None:
                window["latch_rows"] += 1
                window["ubwc_rows"] += latches[-1]["ubwc"]
        elif row := re.match(rb"HOUJI-DPU10 defer reason=4 value=\d+ count=(\d+)", line):
            deferred.append(int(row[1]))
        elif row := pair.match(line):
            names = ("attempts", "hits", "canceled", "serial", "errors",
                     "dma_eligible", "dma_issued", "dma_observed", "dma_failures", "paced")
            cadence = dict(zip(names, map(int, row.groups())))
            if window is not None:
                window["ufs_last"] = cadence
        elif row := re.match(rb"NX769J UFS FINAL fence=(\d+) sync_ok=(\d+) sync_error=(\d+)", line):
            sync.append(dict(zip(("fence", "sync_ok", "sync_error"), map(int, row.groups()))))
    pipe = pipeline_stats(scans)
    unpaired += int(pending is not None)
    accounting = None
    if scans or preparations or unpaired:
        names = ("bytes", "submitted", "completed", "canceled", "tail_bytes", "tail_jobs", "inconsistent")
        accounting = dict(zip(names, map(sum, zip(*preparations)))) if preparations else {}
        accounting.update(pairs=len(preparations), unpaired=unpaired,
                          complete=len(preparations) == 39 and not unpaired and not accounting.get("inconsistent"))
    if pipe:
        pipe["complete_scan_shape"] = (len(scans) == 39 and pipe["chunks"] == 5633 and
                                       not pipe["errors"] and not pipe["inconsistent"])
    return dict(cspipe=pipe, cspar=accounting, joined_scan_rows=verified_joins, last_cumulative_ufs=cadence,
                gop_windows=[windows[key] for key in sorted(windows)],
                gpu_drain=drains[-1] if drains else None,
                stage_us=stages, max_logged_opp_khz=states or None, max_policy_khz=requests or None,
                max_l3_writes=max(l3_writes, default=None), gpu_vote_stop=restored,
                gpu_vote_samples=votes, dpu_ack_samples=acks, joined_dpu_rows=len(dpu_extras),
                dpu_recovery_samples=recoveries, first_logged_latch=latches[0] if latches else None,
                last_logged_latch=latches[-1] if latches else None,
                cpu_caps_khz_and_l3_row=caps, last_ufs_sync=sync[-1] if sync else None,
                max_printed_contention=max(deferred, default=None))


def capture(run, expected):
    folder = run / "handset-cdc"
    raw = closed_raw(folder / "cdc.raw")
    record = read(folder / "record.json")
    install = read(run / "handset/install-record.json")
    for field in ("boot_sha256", "kernel_sha256", "plugin_sha256", "metal_pair_sha256"):
        check(record[field] == expected[field], "Capture mismatch " + field)
    check(install["binding"] == record["binding"], "Different installation binding")
    for part, field in (("boot_a", "boot_sha256"), ("vendor_boot_a", "vendor_boot_sha256")):
        check(install["candidate"][part] == install["readback"][part] == expected[field],
              "Readback mismatch " + part)
    keys = ("fatal", "thermal_trip", "peak_dC", "data_mounted", "gpu_parked", "orderly_receipt",
            "observer_dropped_bytes", "latches", "goodix_downs", "motion_trace_points",
            "data_path_verified", "journal_verified", "flags", "returned", "preview_errors",
            "gop_totals", "physical_key", "native_generation_verified", "unsafe", "reason",
            "unsafe_by_phase", "first_copy_us", "display31", "hid_touch", "continuous")
    return dict(cdc_sha256=hashlib.sha256(raw).hexdigest(), checkpoints={k: record.get(k) for k in keys},
                **measurements(raw))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_root", type=Path)
    parser.add_argument("--control", type=Path)
    parser.add_argument("--capture", type=Path, help="Run containing handset and handset-cdc directories")
    args = parser.parse_args()
    report = {}
    try:
        current = image(args.release_root)
        report["build"] = {k: v for k, v in current.items() if k not in ("archives", "members")}
        if args.control:
            report["comparison"] = changes(image(args.control), current)
        report["capture"] = capture(args.capture, current) if args.capture else None
    except (KeyError, ValueError, OSError, TypeError) as exc:
        report["error"] = str(exc)
    print(json.dumps(report, indent=2))
    return int("error" in report)


if __name__ == "__main__":
    sys.exit(main())
