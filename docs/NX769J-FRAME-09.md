# Frame 09 Prelink on NX769J

[Plan](NX769J-PERFORMANCE-PLAN.md) · [Frame 07 control](NX769J-FRAME-07.md) · [Frame 08 changes](NX769J-FRAME-08.md) · [Fuxi comparison](NX769J-FUXI-REFERENCE.md)

**Keep Frame 07 as the performance control.** Frame 09 booted twice and
completed shutdown twice. Its signed scan took 0.815 s and 1.542 s longer
than the preceding control. Both runs also took longer to reach the first
logged latch and recorded more DPU recoveries. The last installation was
Frame 09. There was no automatic rollback or change of policy on failure.

## What ran

The board base is `f3f61cde9fcc6c4dbfc935ad17e4ef37f261367d` with local
changes. Target iOS 27.0.1 (24A446, D94AP), XNU 12377.121.6 on SM8650.
The prepared core is `58fd80fd6f5561f0a1e7397f4828f250f798989c`.
The R429 compositor48 NativeMetal client (`2ff51c48`) and vendor boot stayed
fixed. R379 is historical. Frame 08 was tested offline only.

| File under `out/dpsk-frame-09/` | SHA-256 |
| --- | --- |
| `candidate/boot.img` | `4061cb6d9bc5cf9a97c8bf39d1f21b19f9a152e1a0c3a318b882a288ad0dc707` |
| `release/kernel.macho` | `9288482d5da1f9bf60e50ea1c51b653ad6980368ef0580b01e2ee7beec000733` |
| `release/uefi/normal.fd` | `5553abcaa5385f9c4576223b8c97d26d96e5a64bd983aecdbe3071ae71f30ef8` |
| Signed client pair in `logs/device.json` | `2b6288e5f57dc911c81383d40062aa5b64fcf2cc285757b2aecde82e82c8f0c4` |

The [builder](../scripts/build-nx769j-frame.py#L88-L134) applies the Frame 07
patches and then the Frame 08 changes. `--frame09` selects the wider index.
The [link](../scripts/build-nx769j-frame.py#L243-L260) changes three archives
against Frame 07. The six compiled units have 666 recorded dependencies.
A newly listed member in the comparison can reflect more complete reporting.

| Archive and unit | Change from the control | Remaining cost |
| --- | --- | --- |
| `libNativeLegacyDisplay.late.a`, `ObserverEpss.cpp` | [Reuse EPSS rows](../package/cpu/FrameObserver.patch) for each sample and admit the selected touch ceiling directly. | Waking the observer, reading counters and applying limits still take time. |
| `libNX769JGpu.a`, `NativeAdrenoVm.cpp` | [Filter before indexing](../package/gpu/FrameLookup.patch). [FrameProbe](../package/gpu/FrameProbe.h#L6-L42) uses 128 byte-sized heads and a constant end marker of 255 outside the 160-entry limit. | The index grows from 232 to 296 bytes. Full handle checks and duplicate ordering remain. Collisions can still force a long walk. |
| `libNX769JGpu.a`, `NativeAdrenoPublish.cpp` | The pinned `timing430/proof.patch` reuses the page audit for a mapping serial and reads live progress on every successful query. | A new mapping still needs an audit. Missing proof stops the query. |
| `libNX769JGpu.a`, `GpuPower.cpp` | Recompiled against the same [bandwidth rules](../package/gpu/FrameBandwidth.h). | A different object hash alone cannot establish a policy change. |
| `libNativeLegacyDisplay.late.a`, `HoujiDpu10Backend.cpp` | [Withdraw the staged key](../package/display/FrameScanout.patch) and check the remaining pins under one lock. | Both pipes still need confirmation. The producer of VIG1 errors remains unknown. |
| `libShengUfs.a`, `NativeUfs.cpp` | [Schedule the next helper](../package/storage/FrameCadence.h) after 8, 16 and then 32 groups following eight cancellations. A successful helper resets the cadence. | The caller can now verify 31 groups locally while a helper could have run. DMA, verification, FUA and final sync rules stay in place. |

## Handset comparison

The four directories below are relative to `D:/Unixnu-build/out`.
Each run used a 180 s unattended observation deadline with physical Goodix
input enabled and no replay. The order was fixed. Starting temperature,
firmware startup time and background work were not controlled. Each row is
one boot. All times below are seconds.

| Directory | Raw SHA-256 prefix | Read | Hash | Overlap | Scan wall | GOP active to first logged latch | Peak °C |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `dpsk-frame-07` | `83120dc6c407` | 25.450 | 15.739 | 15.480 | 25.824 | 31.488 | 56.0 |
| `dpsk-frame-09` | `c8f13cd7dd54` | 26.324 | 15.833 | 15.639 | 26.639 | 32.730 | 57.9 |
| `dpsk-repeat-07` | `7754c4723e30` | 25.715 | 16.296 | 15.907 | 26.223 | 31.945 | 57.5 |
| `dpsk-repeat-09` | `816cdd673c70` | 27.264 | 16.357 | 15.994 | 27.765 | 33.617 | 57.5 |

The read interval grew by 0.875 s and 1.549 s. The hash interval grew by
0.093 s and 0.061 s. Read and hash overlap. Their individual times cannot
be added to estimate wall time. The read interval includes work in software.
It cannot establish a regression in UFS media service. The first logged
latch moved by 1.242 s and 1.672 s relative to GOP activation. Absolute boot
timestamps have different starting offsets.

| Run | UFS helper hits / canceled / paced | CSPAR completed / canceled | GPU issued = completed | GOP swaps / last sampled latch | DPU ACK / recovery |
| --- | ---: | ---: | ---: | ---: | ---: |
| 07 first | 546 / 1377 / 8316 | 5594 / 0 | 6698 | 6747 / 6720 | 17 / 11 |
| 09 first | 443 / 457 / 9339 | 5594 / 0 | 5754 | 5801 / 5793 | 30 / 21 |
| 07 repeat | 572 / 1652 / 8015 | 5548 / 46 | 6497 | 6548 / 6519 | 30 / 19 |
| 09 repeat | 608 / 937 / 8694 | 5576 / 18 | 5697 | 5740 / 5734 | 57 / 46 |

- **Storage.** Each capture covers 39 CSPIPE/CSPAR pairs, 5,633 full MiB,
  21,692,416 tail bytes and 5,594 submitted jobs. All submissions are
  accounted for and all scan error counts are zero. The last full chunk
  per group runs synchronously. See `prelink-revival/startup-advice/ubc_subr.c`
  lines 6397–6410 and 6450–6497. The older startup report expects a job
  for every rounded-up MiB and Resident milestones. Its `cspar_inconsistent`
  result does not describe this pipeline. UFS counters are the last printed
  cumulative samples. They cover a separate helper for 512 KiB windows.
  Fewer canceled helpers did not translate into a shorter scan.
- **CPU and GPU.** The highest sampled P-domain OPP after initial setup was
  1,708,800 kHz in each run. The observer printed zero L3 writes. The GPU
  vote samples contain bandwidth indices 3 and 1. No sample confirms index 4.
  These observations leave clock residency and power unknown. The stop
  records show level 1 restored and all GPU submissions drained.
- **Display.** All 134 decoded data acknowledgments name VIG1 (`0x7000`)
  with `meta=0`. All 97 decoded recovery messages have mask 2. The
  [Fuxi time windows](NX769J-FUXI-REFERENCE.md#time-windows) separate these
  observations from the scan. A recovery log can cover multiple indications.
  Swaps, sampled latch counters and GPU jobs measure different things.
- **Input and visible output.** All runs registered active Goodix HID and
  produced lock-screen MINI previews. The captures have zero touch downs,
  no physical key event and no motion trace. No optical panel observation
  or synchronized input-to-display measurement was made. These runs cannot
  establish FPS, gesture latency, home-screen responsiveness or app I/O.

## Installation and return to EDL

Each run bound the QEMU image, installation, CDC archive and USB arrival.
The A-slot backup sequence was R431 → 07 → 09 → 07. The original
`dpsk-frame-07/handset/backup/boot.img` has SHA-256
`0944b39038871f16cd599c40b7a33e5c863b5b8293207a58a5f208b47bb55a55`.
Only `boot_a` was written by the installer. Full readback matched each
candidate. GPT, `vendor_boot_a` and `recovery_a` remained unchanged.
No EDL Data writes were made. Normal OS activity continued on mounted Data.
The first preflight stopped before device access on a host variable error.
The corrected run retained the initial log.

The starting HFSX volume was clean. Each run verified Data mount, the Data
path and journal. Each reached the observation deadline with continuous CDC,
zero dropped observer bytes, no panic and no thermal trip. The collector
flagged backboardd and SpringBoard exits only during requested shutdown.
Final UFS reports show `fence=1 sync_ok=1 sync_error=0`. All four orderly
receipts have flags `0x91e5b` and a fresh COM10 arrival on path `1-2.2`.
The final arrival matched `dpsk-repeat-09/logs/returned.json`.

The per-run records are `handset/install-record.json`, `handset/volume.json`,
`handset-cdc/record.json`, `logs/device.json` and `logs/returned.json`.
`dpsk-frame-09/logs/trials.json` contains all four image and capture digests.
The build-only `hardware_tested=false` field predates installation.
Raw captures, backups and device-specific helpers stay outside Git.

## Host verification

- The combined suite passed 57 tests. The display SMMU suite passed 34
  cases. In the publisher fixture the locked page checks fell from 600 to
  3 for 600 queries over three mappings, with 600 progress reads in both.
- Each of the four VM variants emitted 4,988,312 identical trace bytes on
  the 805 original cases and again on 805 [forced collisions](../package/gpu/tests/FrameManifest.cpp).
- The strict 55-entry link checked 213 required symbols with zero missing
  or stubbed imports. `logs/kernel.log` retains 49 inherited double-bind
  conflicts, missing search directories and an ignored arm64 archive.
  Both the control and the candidate passed offline verification. The
  100,663,296-byte Android v4 candidate passed seven QEMU menu tests for
  Android, TWRP, EDL, XNU and three invalid payloads.
- [Fuxi fixtures and the outstanding reset failure](NX769J-FUXI-REFERENCE.md#host-checks)
  are separate host experiments. The phone ran the original reviewed images.

Median nanoseconds per batch over 11 rounds in
[FrameLookup.cpp](../package/gpu/tests/FrameLookup.cpp), including setup.

| Entries / tracked / lookups | Clang 07 → 09 | GCC 07 → 09 |
| --- | ---: | ---: |
| 32 / 32 / 0 | 39.89 → 1.16 | 43.87 → 1.87 |
| 160 / 128 / 128 | 491.12 → 411.14 | 489.84 → 369.90 |
| 160 / 128 / 128, one bucket | 18921.17 → 19520.79 | 20505.51 → 20696.22 |

The dense and filtered cases improved on this host. Both compilers showed
a slower worst case. The benchmark excludes GPU execution, cache work and
the outer mapping walk.

## Reproduction

Use the [Frame 07 prerequisites](NX769J-FRAME-07.md#reproduction) and
[Frame 08 setup](NX769J-FRAME-08.md#reproduction) in WSL. Use fresh output
directories and keep the four completed runs intact.

```bash
w="$HOME/unixnu-out/nx769j-frame-09-rebuild"
o="/mnt/d/Unixnu-build/out/dpsk-frame-09-rebuild"
export PYTHONPATH="$PWD/../UniXNU-NX769J-GopV2/scripts:$HOME/unixnu-out/r285-latch/test-deps"
python3 -B scripts/build-nx769j-frame.py --frame09 --out "$w"
python3 -B scripts/pack-nx769j-frame.py --build "$w" --out "$o"
python3 -B scripts/pack-nx769j-frame.py --build "$w" --out "$o" --verify-only
for d in out/dpsk-{frame,repeat}-{07,09}; do
  python3 -B scripts/nx769j_frame_report.py "$d" --control out/dpsk-frame-07 --capture "$d" > "$w/$(basename "$d").json"
done
```

Run the [menu launcher](../scripts/test_nx769j_frame_menu.py) against
the exact candidate. Verify the three archive identities and signed pair
before comparing another run. The next isolated storage experiment should
measure helper queue delay, local verification time and read latency per
group at constant CPU policy. For display, correlate VIG1 first error with
surface generation, fence and the previous clean two-pipe latch. Keep the
failed timing results and the current image available for that comparison.
