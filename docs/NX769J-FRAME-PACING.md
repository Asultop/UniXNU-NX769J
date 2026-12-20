# NX769J frame pacing checklist

These checks apply to D94AP, iOS 27.0.1 (24A446), NativeMetal V2,
the paired Magic9 pipes and the UniXNU boot path. Use a separate
candidate and release directory on D: for each hardware image.

## R82 paired 120 Hz test

Build the NativeMetal image with `--panel-hz 120` and the matching
kernel and DarwinBoot loader. Omitting this option retains the R81
60 Hz request. Check `paired_panel.verified_120`, the reported VSync rate
and the MDP counter in long RATE windows before selecting a rate for
gesture analysis. R82 used `--hz 120.69` from the first three long
windows. Use the actual measured value for other boots, including a
possible recovery at 60 Hz.

R82 and R81 use the same signed GPU bundle. At 120 Hz the three
complete pairs (sessions 1, 4 and 5) delivered 716 intervals in
10.510933 seconds across 36 swipes. Elapsed FPS rose from 57.37 to
68.12. Median first response fell from 102.79 to 80.68 ms. Sessions
2 and 3 had preview data interrupting 360 ms telemetry. Including
their intact 400 ms groups gave 68.32 FPS across 48 swipes. The wider
touch windows averaged 60.88 FPS. A refresh opportunity can repeat
the previously displayed frame.

## Record the control

1. Check the device worktree HEAD, status, source pins and the ordered
   kernel and Metal series. Keep the reference image, its readback and
   raw CDC capture. Record the current USB path and active slot.
2. Start from the same first home page with a visible wallpaper. Check
   lock screen, icons, Control Center and Settings. Record the wallpaper
   and device temperature for the comparison.
3. Run the two swipe speeds in both orders. Keep all raw captures and
   command acknowledgements. Count unique confirmed nonblank DPU flips.
   Record panel frequency separately from delivered FPS.

## Build and package

1. Resolve the 24A446 profile with the pinned SM8650 sources. Keep the
   NX769J device tree and A750 GMEM, SMMU, GMU and firmware settings.
2. Apply the driver patches with the board recipes. Build the arm64e
   driver objects and the display, touch and CDC paths. Check the submit
   stack limit. Relink the kernel and verify its imports and USB branches.
3. Apply the NativeMetal series to pristine pinned sources. Rebuild Rust
   after FFI or backend changes. Compile the frontend, PM4, AIR and
   the embedded scanout shader with the matching Apple SDK and Mesa
   compiler archives. Audit the arm64e boundary and verify signatures.
4. Pair the exact expanded kernel digest with the DarwinBoot observer.
   Repack the verified R54 envelope with the signed NativeMetal addon,
   matching trust entries and kernel. Preserve the Data seed and boot
   menu. Check Android v4, 1584-byte header, AVB and 96 MiB extent.
5. Run module tests, integration fixtures, entry and malformed-image
   checks. Run the nativemetal pipeline test, build and package gates.
   These gates check the pinned artifacts. They do not compile sources.

## Flash and observe

1. Verify the current installed hash, replacement hash and installer
   before interrupting CDC. Snapshot the running capture. Check CDC-EDL
   returns 05c6:9008 on the original USB path.
2. Check LUN4 geometry, active slot, the complete boot_a backup and
   recovery hash. Write only boot_a. Read it back in full and compare
   GPT and recovery before resetting. Keep a verified rollback image.
3. Confirm UniXNU, XNU, launchd, SpringBoard and backboardd on the new
   CDC attachment. Check UFS integrity, HID delivery and the kernel
   watchdog. Stop on a panic, thermal trip or GPU stall.
4. Require three successful direct slots and advancing DPU latches.
   Check CPU fallback, invalid access plans, retired GPU jobs, temperature
   and process exits. A confirmed vote does not measure the applied GPU
   frequency. A conversion CP interval does not measure an entire frame.

## Check image integrity

1. Collect two stationary native GOP previews with the same lock screen
   wallpaper. Extract them with `scripts/nx769j_gop_preview.py`. This
   checks row CRCs and rejects incomplete frames.
2. Run `python scripts/nx769j_wallpaper.py REFERENCE.png SAMPLE.png`
   using the R68 copy 66 lock screen as reference. Pillow reads the RGB
   previews. The comparison uses rows 448 through 2199. It rejects a
   different upper gradient. Record the pixel count and both hashes.
   An exact match applies to that RGB565 snapshot and region only.
3. Check PLAN grants the render list to backboardd alone. Check PIXEL
   and both SCAN phases by sequence and slot in the display rate report.
   The first three direct frames and every 32nd direct frame compare
   2,790 points after the GPU fence, before the flip and at retirement.
   Treat missing or conflicting phases as inconclusive. Check PAIR for
   pipe disagreements or reads that straddled a frame boundary.
4. Inspect transitions and Control Center on the handset. An upstream
   rendering error can survive a correct conversion and flip. Sparse
   samples cannot exclude a brief flash or a panel scan issue.

## Repeat the measurement

Only one reader may own the CDC handle. Stop the background collector
before these commands and resume it afterward. Keep the initial
background capture separate from the measured sessions.

```powershell
python scripts/nx769j_ui_run.py --scene desktop --hz 120.69 --compare --horizontal-ms 360 --tail 15 --out RUN1
python scripts/nx769j_ui_run.py --scene desktop --hz 120.69 --compare --horizontal-ms 400 --tail 15 --out RUN2
python scripts/nx769j_ui_run.py --summarize RUN1 RUN2
python scripts/nx769j_display_rate.py RUN1/cdc.raw
python scripts/nx769j_gop_preview.py RUN1/cdc.raw --out RUN1/panel
```

Each group covers three pairs of opposite swipes with a 1.2 s pause
between gestures. Check the raw digest, sequence continuity, physical
frame count, movement duration and first response. Replay complete
groups only and disclose exclusions. Compare both the panel-based
estimate and the observed microsecond intervals. Keep the first 100 ms
inside the result. A peak, a short steady segment or the panel rate
alone cannot establish 60 FPS. Confirm the foreground scene independently.

Read `movement.first_response` per contact. The two intervals use the
same first confirmed latch whose swap started during contact. A late
latch of a pre-contact swap cannot serve as a first response. Compare
down-to-swap and swap-to-latch separately. Report missing contacts and
keep individual timestamps. The sum of group medians need not equal the
median of the total.

For each skipped refresh, `missed_by_slack_us` compares the estimated
edge to three lower bounds. They are the validation timestamp, that
timestamp plus the fence wait, and the same sum plus GPU round trip
and CPU copy time. Count the first bound that exceeds the edge. Leave
the rest unknown. The kernel records these successive spans on one
request. Queueing, scheduling and the exact edge instant are unknown.
Repeat with 500 microseconds of slack to check sensitivity. These
groups do not establish the cause of a missed edge.

## Trace panel passes and late frames

Use the same capture for PASS, PIXEL and both SCAN samples. The signed
plugin reports process-wide counters. Only retain records joined to a
matching pixel proof. For each speed inspect `runs[].passes` between
the first and last verified sequence. A null delta means that the
capture cannot support the comparison. A zero `changed` delta means
the routing experiment did not change any decisions in that interval.
GMEM and SYSMEM count emitted passes. Draw and tile totals describe
the original plans selected for rerouting. None of these values are
per-frame GPU timings.

For gaps of two to eight refresh periods, TL d records display entry,
writer completion, conversion reply and the post timestamp. Check their
order against the corresponding TL l and compare the differences to
the reported durations. The `edge_stages` counts locate the outstanding
stage at each estimated missed refresh. A missing, inconsistent or
conflicting detail goes to `unknown`. Older recordings keep the
duration-based analysis above.

## Compare with the R75 visual control

* R75 boot_a SHA-256 is
  `368928e8498415e393ca4c1bb4f8db1e9f58e9513d7b3bf71790caadeec0bea3`.
  The user confirmed clean stationary and moving images. The 360 and
  400 ms baseline groups delivered 38.116 and 39.824 FPS respectively.
* Check this boot's CP read and write controls before interpreting WB
  counters. Compare RENDER and WB counters at the same phase and job
  number. WB counts bytes of qualifying mappings per job. These counts
  can repeat a backing store and do not measure physical memory usage.
  Zero WB is a valid fallback. CP copies alone cannot validate rendering.
* R76 reached 46.812 and 47.985 FPS in three paired runs. The user
  confirmed normal desktop, scrolling and Control Center. All 72
  sparse checks matched. Of 116 missed refreshes, the nominal bounds
  classified 12 at validation, 34 at the fence and 48 at transfer,
  leaving 22 unknown. With 500 microseconds of slack the counts were
  11, 30, 43 and 32. Preserve the full first response distribution
  when testing scheduling changes.
* Preserve both the visual and timing evidence. If pictures regress,
  return to the control before trying another cache policy.

Store the release manifest, image, comparison JSON, timing JSON, screen
evidence and raw logs outside Git. Commit board changes with porting
evidence and run the porting checks against the parent and origin/main.
