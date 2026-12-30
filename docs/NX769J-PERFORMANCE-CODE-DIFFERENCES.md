# NX769J performance code differences and proposed changes

[Performance plan](NX769J-PERFORMANCE-PLAN.md) · [Board evidence](../porting.toml) · [Metal source revisions](SM8650-METAL-REFERENCES.md)

**Frame 07 Prelink is the selected control.** See the
[Frame 08 host work](NX769J-FRAME-08.md), [Frame 09 handset results](NX769J-FRAME-09.md),
[Fuxi path comparisons](NX769J-FUXI-REFERENCE.md) and
[validation order](NX769J-PERFORMANCE-PLAN.md#validation-order)
for CPU, GPU, display and storage. R379 Resident explains historical
behavior. Keep its code paths and measurements separate from Prelink tests.

Start by measuring the gap between one enqueue and the next SwapBegin.
In five historical swipe replays, 55 of the 59 long intervals had already
spent one 120 Hz period in that gap. The records cannot identify the thread
or wait that caused it. Trace the next producer before changing queue depth,
GPU clocks or display recovery.

The review covers the 15 board areas. The detailed timing analysis covers
the display, GPU, CPU and root read paths. This document records the
pre-implementation review. The Frame 08 record identifies the changes tested.
The external libraries provide implementation examples. No matched handset
benchmark ranks the three Metal implementations.

| Symptom | Start here | First check |
| --- | --- | --- |
| Slow first change | [Input and scheduling](#input-and-producer-scheduling) | Did the callback start before the target refresh? |
| Uneven motion | [Queue drain](#commit-completion-and-callbacks) and [fence waits](#gpu-waits-and-interrupt-delivery) | Which sequence delayed the current surface? |
| Delayed release or corrupt output | [Scanout](#scanout-compression-and-tile-rendering) | Did both pipes confirm the same mapping generation? |
| Expensive submits | [Method 21](#method-21-handle-lookup-and-cache-maintenance) | How many mappings actually reached lookup? |
| No change after a higher vote | [GPU and CPU policy](#gpu-bandwidth-and-cpu-capacity) | Was the request eligible, acknowledged and observed? |
| Slow startup or peripheral work | [Boot and storage](#boot-and-storage) and [other board paths](#other-board-paths) | Which interval contributed to elapsed time? |

## Choose the code that actually runs

Review snapshot on 2026-12-30, board base
`f3f61cde9fcc6c4dbfc935ad17e4ef37f261367d` plus local changes.
Target iOS 27.0.1 (24A446), D94AP, XNU 12377.121.6, SM8650 and Adreno 750.
Only 387 of 414 R379 source digests matched the review snapshot.
Line numbers below locate the reviewed code. Follow the symbol if a file moves.

| Path | What selects it | Where a change belongs |
| --- | --- | --- |
| Regular board build | [Board selection](../board.toml#L25-L45), [board override](../configs/nx769j_ios27.config#L5) and [fileset_without_gpu](../scripts/build-nx769j-gpu.py#L830-L845) | Check the resolved fileset and archive members. The board disables `CONFIG_XNU_NATIVE_ADRENO`. A board defconfig alone does not establish the active GPU path. |
| R379 Resident | [Direct audit](NX769J-DISPLAY-DIRECT-AUDIT.md#L199-L254), mainline NativeMetal `6e484f52`, plugin `b1f17c987aca`, boot `f7fdb338d9ff` | Historical reference only. The Resident frontend patches, presenter and TB710 waiter explain the old trace. |
| Frame 07 kernel | [Source selection](../scripts/build-nx769j-frame.py#L14-L44), [staging](../scripts/build-nx769j-frame.py#L81-L106), [archive replacements](../scripts/build-nx769j-frame.py#L251-L260) | Frame 07 replaces only `ObserverEpss.o`, `HoujiDpu10Backend.o`, `NativeAdrenoVm.o` and `GpuPower.o` in the inherited R429 archives. Modify the corresponding board patches. Adding a publisher requires a new source, compile recipe and archive member replacement. |
| Frame 07 client | [Signed pair checks](../scripts/pack-nx769j-frame.py#L105-L119) bind R429 compositor48, NativeMetal `2ff51c48`, plugin `a0d442c95186` | A client change needs its own staged variant, signed pair, kernel binding and receipts. The existing packer only permits the kernel member to differ. |
| Frame 07 storage | [Inherited archive checks](../scripts/build-nx769j-frame.py#L243-L260) retain the R429 UFS and HFS archives. | Trace the Prelink reader in [Boot and storage](#boot-and-storage). A change to Resident read pairing would miss this build. |

[Frame 07](NX769J-FRAME-07.md) has boot digest `9f858c2126e9…` and kernel
digest `90e396e4a3c5…`. Its seven QEMU cases cover menu and payload checks.
The original `hardware_tested=false` receipt covers packaging. Two later
handset controls match both digests. The [comparison](NX769J-FRAME-09.md#handset-comparison)
reports both pairs and the limits of unattended observation.

For source references outside this checkout, use these roots from the build
receipts. Edit a versioned input and regenerate the output for a new candidate.

- **Client** refers to `out/prelink-revival/compositor48/final-source/drivers/NativeMetal/`.
  The frontend is `objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm`
  (SHA-256 prefix `47e398b277c7`). The sibling checkout
  `UniXNU-NX769J-GopV2/package/display/gopv2/upstream_client/stage.py`,
  lines 178–190, already applies the submit, import and handoff patches.
- **Publisher** refers to `~/unixnu-out/prelink-revival/perf426/gpu-c/`.
  **Frame** refers to the four expanded units in `~/unixnu-out/nx769j-frame-07/`.
  These generated sources explain the call sites. The board patches below
  make the differences reproducible.

## Evidence behind the priorities

Each run used the same four 52-point gestures at nominal 120 Hz.
A long interval spans at least three panel periods. The last column counts
long intervals where the prior enqueue to the next Begin exceeded 8.333 ms.
The capture prefixes identify `handset-cdc/cdc.raw` under each `out/` run.

| Run | Tree | Capture SHA-256 prefix | Contact confirmations/s | Enqueue gaps over budget | Already late before Begin |
| --- | --- | --- | ---: | ---: | ---: |
| `r377-merge` | DPSK | `efab2e4bf0bd` | 58.048 | 90/90 | 12/12 |
| `r378-graphics` | DPSK | `3214d0b12c6a` | 60.575 | 90/92 | 8/8 |
| `r379-tb710` | DPSK | `a7fc0059f072` | 61.184 | 93/94 | 9/10 |
| `r383b-motion` | NativeV2 | `f5d79dd98f44` | 64.299 | 89/100 | 12/13 |
| `r385-dpu` | Upstream | `40d98342b4d1` | 65.531 | 89/102 | 14/16 |
| All intervals | | | | **451/478** | **55/59** |

The runs differ in temperature, kernel or plugin. R383b lacks a separate
installation receipt in its run directory. Use these counts to locate shared
symptoms. They cannot isolate the benefit of a code change.

**First response.** R379 recorded 98 latches in 1.601730 s of contact.
The lower median across four gestures was 40.094 ms to the first latch and
101.654 ms to the first changed RGB sample. Only 24 positions on linear
output were checked. These events can come from different frames. The
measurement excludes physical finger sensing and optical response.

**Sustained motion.** In R379 the middle window (175–325 ms) reached 85.217
confirmations/s with a median enqueue gap of 10.715 ms. Across the five
runs, the opening window (0–175 ms) accounted for 239 of 409 extra panel
periods. A repeated period need not represent a discarded render job.

| R379 interval | P50 ms | P95 ms | What to inspect |
| --- | ---: | ---: | --- |
| Previous enqueue to Begin | 3.065 | — | Callback readiness, scheduling and any preceding wait |
| Begin to producer submission | 3.864 | 10.049 | Queue backlog, encoding, imports and submit lock |
| Producer command processor work | 3.240 | 3.541 | GPU execution within the producer interval |
| Begin to End entry | 8.173 | 14.549 | Submission and completion observation |
| Consecutive enqueues | 11.598 | 56.021 | Supply of new outputs |
| Enqueue to display worker | 0.029 | 0.092 | Consumer dispatch |
| Conversion | 2.769 | 3.389 | Conversion and wait |
| Display request to latch | 5.904 | 9.842 | Panel phase and confirmation |

These intervals overlap. Do not sum their percentiles. The first method
window dropped a sample. Leave attribution to IPC or specific locks open.
Use [motion summaries](../scripts/nx769j_display_motion.py#L54-L78),
`logs/jobs.json` and `logs/gpu-window.json` for the separate distributions.

## P0 · Preserve the measurement and recovery paths

1. **Reject unrelated replays.** [report](../scripts/nx769j_display_motion.py#L286-L317)
   checks closed raw bytes, hashes, run identity, build profile and audit state
   for mainline captures. Both R429 and R430 archived `motion-replay.json`
   files point to `cb5d2f25159b…` from R400c. Their own captures start with
   `8e0a7ebf3295` and `21786898fb0c`. Keep the old replays as fixtures.
   The [Prelink reader](../scripts/nx769j_frame_report.py) now checks the
   kernel, client and installation. Producer timing still needs complete
   gestures and loss checks as in [motion tests](../scripts/test_nx769j_display_motion.py).
2. **Bind included headers.** At review time all 4 Frame 07 sources, 66
   members and 15 archives matched. The receipts omitted individual hashes
   for `AdaptiveEpss.h`, `FrameManifest.h` and `FrameBandwidth.h`. Frame 08
   [collects compiler dependencies](../scripts/build-nx769j-frame.py#L141-L181)
   for each [translation unit](../scripts/build-nx769j-frame.py#L183-L216).
   [The packer](../scripts/pack-nx769j-frame.py#L57-L66) rejected a changed
   header in a disposable fixture. The old Frame 07 receipt stays intact.
3. **Keep the scheduler watchdog.** The R380 CPU2 preemption timeout decoded
   to 7.091 ms gross and 7.076 ms net against 6.250 ms.
   [decode_preemption](../scripts/nx769j_turnstile_timing.py#L140-L167)
   accounts for missing decimal padding. [The clutch scan](../package/cpu/Nx769jClutchSlices.patch#L146-L161)
   counts up to 32 items and checks 3,072 ticks only between items when
   [timing is enabled](../patches/xnu-12377/nx769j-resident-clutch-scan.patch#L16-L18).
   Capture CPU, thread, caller, lock wait, hold time and the slowest item.
   Only split work after locating an overrun. Preserve progress and the
   original limit. Check [scan cases](../scripts/test_nx769j_clutch_slices.py)
   and [timeout decoding](../scripts/test_nx769j_turnstile_timing.py). The old
   panic alone cannot identify a GPU, UFS or scheduler call site.

## P1 · Find the first missed refresh

### Input and producer scheduling

[Goodix worker](../package/touch/GoodixTouch.cpp#L419-L455) checks the IRQ
latch, retries delivery and advances the replay. It sleeps 1 ms when active
and 4 ms when idle, with an optional 96-poll warm window. Replay bypasses
physical contact detection. The R379 trace cannot assign 101.654 ms to polling.

[Android Frame Pacing](https://developer.android.com/games/sdk/frame-pacing)
uses target presentation times and synchronization fences.
[DRM explicit fencing](https://docs.kernel.org/gpu/drm-kms.html#explicit-fencing-properties)
separates dependencies on input buffers from completion of display work.
Apply those distinctions to the trace before changing pacing.

| Record on one clock | Key to retain | Decision it supports |
| --- | --- | --- |
| Physical IRQ or replay point, HID delivery | Input source, gesture, point and contact time | Separate sensor and delivery delays from replay |
| CA wake request, runnable, running, Begin | Update ID, thread, CPU and target refresh | Distinguish late wake request from time waiting for a CPU |
| Queue commit, submit start and return, finish drain | Update, queue, sequence, IOSurface and dependency | Find which queue consumed the remaining budget |
| GPU completion, conversion and enqueue | Last writer, fence, mapping generation and page | Distinguish execution from waiting to observe it |
| Request, latch, RGB change and release | Pipe, page, generation and panel counter | Locate missed refreshes and prevent early reuse |

Use the first stage with negative time remaining to select the experiment.
If a callback becomes runnable late, inspect the previous update and its
waits. If it is runnable on time but starts late, test scheduling. Count
unmatched events and overflows. Never join frames by nearest timestamp alone.

### Commit, completion and callbacks

**Resident.** [nx_sync_writer and nx_drain_writer](../patches/nativemetal/ios27/main-6e484f52/0004-ios-frontend.patch#L75-L86)
exclude conversion and event waits from the compositor writer path.
The drain also requires a fresh writer with a sequence outside the submit
thread and reentrant calls. The [sequence wait](../patches/nativemetal/ios27/main-6e484f52/0004-ios-frontend.patch#L641-L669)
and [synchronous retirement](../patches/nativemetal/ios27/main-6e484f52/0004-ios-frontend.patch#L695-L723)
are separate. The [conversion buffer](../patches/nativemetal/ios27/main-6e484f52/0003-board-presenter.patch#L281-L291)
also calls `waitUntilCompleted`.

**Frame 07 client.** The staged frontend already permits asynchronous
WindowServer commits under the guards at lines 31625–31666. At lines
3489–3510, `finishExternalUpdate` calls `nm_v2_ws_drain_pending_submits`.
When the submit mask indicates work, lines 27884–27894 snapshot registered
queues and visit them in turn. Each `_waitForPendingSubmissions` at lines
27846–27864 checks `_submitExecuting || _readyToSubmit.count > 0` and
avoids waiting on its own submit queue. Two seconds is the warning interval.
The loop can repeat. This tests submission progress, which can precede GPU
completion. Both deadline selectors discard their argument at lines 31695
and 31767. Check call frequency, units and clock origin before using it.

| Reference code | Mechanism to evaluate | Limit to retain |
| --- | --- | --- |
| [SnapMetal slot reservation](https://github.com/gdsjzh/SnapMetal/blob/d181bb6957f6918f802ef61dfc66a107d37178bb/src/runtime.cpp#L9447-L9477) and [completion path](https://github.com/gdsjzh/SnapMetal/blob/d181bb6957f6918f802ef61dfc66a107d37178bb/src/runtime.cpp#L23470-L23513) | Reserve a position in the pending list before marking it ready. Track trailing CPU work separately. | `unsynced_app_iosurf_rt` excludes some unsynchronized output. Its [deadline wrapper](https://github.com/gdsjzh/SnapMetal/blob/d181bb6957f6918f802ef61dfc66a107d37178bb/src/ios/snapmetal_metal_bundle.mm#L8718-L8721) also ignores the value. |
| [metal2adreno retire_worker_thread](https://github.com/VeloXNU/metal2adreno/blob/3060954be3ac012cf36ae99281feca6af5db629e/src/core/m2a_queue.c#L277-L355) | Drop the retirement lock before waiting on hardware. Publish a per-queue retired epoch before reclaiming resources and dispatching callbacks. | One worker waits on the FIFO head with `UINT64_MAX`. A slow head can hold up other work. |

[SnapMetal's Houji selectors](https://github.com/gdsjzh/SnapMetal/blob/d181bb6957f6918f802ef61dfc66a107d37178bb/include/snapmetal/kmd_houji.hpp#L33-L34)
use Submit 5 and WaitFence 6. NX also uses a Method 21 access manifest.
Keep the existing ABI, identifiers and signed pair. Evaluate the queue rules
independently of any backend replacement.

**Proposed experiment.** Trace `_commitBuffer:preferInline:` (27369),
`_drainSubmitWorker` (27609) and `_executeCommitOnSubmitQueueWithCoalesced:`
(30028). For each finish wait, record the initial target sequence, newest
sequence at exit, surface dependencies, elapsed time and reason.

For example, update U needs queue A through sequence 42. A43 arrives during
the wait. If A43 is independent, waiting for an empty queue can extend U.
First count such cases without changing execution. If they explain late
frames, compare the current drain with a snapshot of the last required
sequence on each contributing queue. If A42 depends on B7, include B7.
Fall back to the full drain for unknown dependencies, aliases or late writes.

Keep ordered submission separate from completion and resource release.
Test coalescing, events across queues, shadow copies, callback reentry,
cancellation, timeout and close during a wait. Reject any trace with early
release, a missing callback or incorrect pixels. Compare finish wait P95,
Begin-to-submit P95 and first changed output at equal tracing cost.

### GPU waits and interrupt delivery

| Path | Actual wait | Proposed change and check |
| --- | --- | --- |
| Resident | [tb710::wait](../package/gpu/Nx769jTb710Irq.inc#L141-L189) caps each slice at 200 µs, registers, rechecks generation and falls back after a bounded number of expirations. | Count slices per fence and completion-to-run latency. Only trial a different bounded slice if timer exits delay ready work. Keep the total deadline, recheck, stop wakeup and polling fallback. |
| Frame 07 client | `rust/backend-xnu-adreno/src/lib.rs` at 1043 and 6403 tries `try_fast_wait_fence` on the status page before `WAIT_FENCE`. | Count fast returns, stale epochs, blocking calls and nonblocking misses separately. Preserve fault, recovery and suspend checks. |
| Frame 07 publisher | `Tb710fuA750Driver.cpp:414` enters the GPU interrupt handler. `adreno740/NativeAdrenoPublish.cpp` uses `wakeReadyWaitersLocked` (442), `dispatchWithScanoutWait` (1273) and `runCore` (1337). | Measure completion, waiter eligibility, wakeup and first execution separately. Keep scanout waits distinct. Check the linked publisher digest before testing a new policy. |

R379 fell back to polling after IRQ check 11. R383b had 97 wakeups and
12,856 expirations in 12,953 slices. R385 had 129 wakeups and 13,706
expirations in 13,835 slices with 3,580 CP completions. These are whole-boot
counters. Multiple expirations can belong to one successful fence.
[GPU wait tests](../scripts/test_nx769j_gpu_wait.py) should include completion
between registration and sleep, teardown and stale generations.

### Scanout, compression and tile rendering

[Resident presentation](../package/display/Nx769jResidentPresenter.cpp#L784-L888)
retains the input during conversion. [submit](../package/display/Nx769jResidentScanout.inc#L306-L322)
can wait for an earlier post or recovery even with three pages. R379 ended
with 1,701/1,701 display confirmations, 1,705/1,705 queue retirements,
zero full events and zero timeouts. Increase depth only if a new trace
shows backpressure from capacity and no increase in frame age.

**Fence query cost.** In Publisher `adreno740/NativeAdrenoPublish.cpp:1174–1215`,
`native_adreno_surface_fences` takes the submit lock, reads scanout leaves
and then checks the imported pages. The sibling GopV2
`package/display/gopv2/timing430/proof.patch` checks the mapping serial
for an existing page audit before a second live lookup. Its R431 host
fixture reduced lock-held live checks from 600 to 3 while retaining 600
outer checks and 600 fence samples. That fixture used a different publisher.

Evaluate this separately on perf426. Retain the outer live-domain check,
invalidate on map, unmap and recovery, and require a complete audit on
each miss. Defer the frame when the proof is unavailable. Always read
fresh fence progress. Measure lock hold time and contention per query
with stable pages, rapid remaps and late imports. Keep the original path
if the measured cost does not justify the added state.

**Display compression.** R379, R383b and R385 recorded zero UBWC flips.
The six timed R429 acknowledgements on pipe `7000` all had `meta=0`.
In Frame `HoujiDpu10Backend.cpp`, lines 827–833 and 905–942, `defer reason=4`
means fence-query contention while `sample reason=4` means a decoder fault.
Track the two enums separately. Metadata clearing alone cannot explain
those six acknowledgements.

[FrameRecovery](../package/display/FrameRecovery.patch#L24-L77) checks pin
identity and handles both pipes. Record writer, mapping serial, addresses,
FLUSH and both pipe states through a later clean edge. Compare linear and
UBWC with identical content and confirmed mode counts. Keep the previous
page pinned through faults and preview use. Reject stale releases, damaged
output or a stuck recovery. Use [Frame display cases](../scripts/test_nx769j_frame.py#L217-L226)
and [TB710 tests](../scripts/test_nx769j_tb710_dpu.py) on their respective paths.

**Render passes.** Client `cpp/pm4-a740/src/emitter.cpp:4469–4799` checks
attachments, tiling, indirect buffer limits and GPU-specific cases.
[Mesa Turnip autotuning](https://docs.mesa3d.org/drivers/freedreno.html#autotune)
can compare estimated bandwidth or measured render-pass times. Group
repeated eligible passes by size, format, load/store actions and sample
count. Compare GMEM and SYSMEM GPU time and pixel results with scanout
fixed. Keep current exclusions and fall back on unfamiliar pass shapes.
A faster render pass does not establish a successful UBWC display flip.

## P2 · Test changes only where they can take effect

### Method 21 handle lookup and cache maintenance

[ManifestIndex](../package/gpu/FrameManifest.h#L9-L32) builds 64 buckets
when there are 5–160 entries and at least 8 tracked mappings.
[FrameManifest.patch](../package/gpu/FrameManifest.patch) constructs it
before the eligibility checks. In Frame `NativeAdrenoVm.cpp` inspect
`publishMappedScoped` (1005–1039), `acquireImportedScoped` (1110–1127),
`needsAcquireWork` (1176–1185) and `collectAcquireScoped` (1251–1269).
Some mappings never need a lookup. The tracked count overstates the work
saved by indexing when most mappings are skipped.

The [comparison counter](../package/cpu/tests/FramePolicy.cpp#L150-L176)
omits construction time. A separate review microbenchmark included it.
The fixture used 32 batches per shape and a fixed random seed of 769.
Each entry was 32 bytes, half the probes hit, and the two orders alternated
over 11 measured rounds after warmup. These are median nanoseconds per batch
on WSL x86-64, Ryzen 9 8945HX, GCC 13.3 `-O2`. The last two columns are a
repeat on the same host. The fixture excludes real mapping and cache work.

| Entries | Tracked | Lookups | Linear | Build and probe | Repeat linear | Repeat build and probe |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 | 8 | 8 | 23.53 | 30.06 | 22.40 | 29.32 |
| 32 | 32 | 2 | 32.38 | 49.02 | 32.74 | 49.42 |
| 32 | 32 | 32 | 554.30 | 98.52 | 610.84 | 92.79 |

**Proposed change.** Count actual eligible lookups per method first. Compare
linear scan, the current eager index and a lazy index built after enough
real probes. Avoid a second full mapping pass just to count eligible entries.
Choose thresholds from arm64e timings that include setup and lookup. Keep
the current policy when the gain falls within repeat variation.

Keep full 64-bit handle checks, original duplicate order, CPU tag conflict
handling, writer counts and deferred pins. Require
[test_manifest_methods](../scripts/test_nx769j_frame.py#L119-L149) to keep
the 805-case trace identical (4,988,312 bytes in the reference fixture).
The [Frame 09 host results](NX769J-FRAME-09.md#host-verification) now cover
sparse and forced single-bucket cases. Early-exit timing remains open.

**Separate experiment.** Lines 1035–1078 can merge disjoint ranges for
one handle into `min_lo..max_hi`. Record requested page count, merged
span, actual maintenance bytes and time. If gaps dominate, test a bounded
list of intervals with a full-span fallback. Recheck aliases, page clipping
and write visibility with [cache range tests](../scripts/test_nx769j_gpu_cache_ranges.py).
Do not combine this experiment with a lookup policy change.

### GPU bandwidth and CPU capacity

- [ResidentVote](../package/gpu/Nx769jGpuVote.h#L52-L59) maps Floor to
  231 MHz/index 1, Render to 578 MHz/3 and Touch to 834 MHz/6.
  [Bandwidth::demand](../package/gpu/FrameBandwidth.h#L25-L58) and the
  [power patch](../package/gpu/FrameBandwidth.patch#L38-L66) can raise
  **Render only** to index 4 while retaining 578 MHz. They require two
  fresh 4–32 ms retirement deltas and valid supply and temperature.
  All 1,316 sampled touch votes across the historical runs requested Touch.
  Test a sustained animation after lift. Count eligible samples, successful
  GMU acknowledgements, actual residency, thermal peaks and frame intervals.
  An inactive switch gives no evidence of a gain.
- [Demand::update](../package/cpu/AdaptiveEpss.h#L7-L38),
  [the observer patch](../package/cpu/AdaptiveEpss.patch) and
  [choose](../package/cpu/ObserverPolicy.h#L126-L148) use peak core demand
  per domain, touch recency and thermal state. The 1.4/1.6/1.8 GHz ceilings
  select available non-turbo rows. The top model result was 1,708,800 kHz.
  [Linux capacity-aware scheduling](https://docs.kernel.org/scheduler/sched-capacity.html)
  accounts for frequency and core capacity. Record critical thread runtime,
  run queue delay, CPU, rate readback and L3 vote together. Test CPU and L3
  independently. Keep domain 0 read-only, [supply checks](../package/cpu/Bcl.h#L78)
  and [L3 ownership and restore checks](../package/cpu/AdaptiveEpss.h#L45-L82).

**CPU and L3 share a decision.** [Demand::update](../package/cpu/AdaptiveEpss.h#L25-L41)
derives the shared L3 request from the highest domain ceiling.
[ObserverEpss](../package/cpu/AdaptiveEpss.patch#L70-L83) raises that request
before governing the domains and releases it on idle or policy failure.
Changing the ceiling alone can move both clocks. For an isolated CPU
comparison, keep the inherited L3 request in both variants and log its
readback. Then hold the CPU policy fixed and compare inherited and adaptive
L3. Compare actual CPU residency across those runs before assigning a gain
to L3. If the build cannot isolate them, report a joint result.

### Boot and storage

The [menu](../firmware/menu/Nx769jMenu.inc) and
[loader timings](NX769J-BOOT-PIPELINE.md#L92-L98) include a deliberate
eight-second choice window. R379 measured 8.315 s from DXE to FV. Report
menu time, first XNU, Data mount, SpringBoard and first presentation
separately. Keep the choice and recovery paths intact.

#### Frame 07 Prelink

The Frame 07 `release/frame-link.json` and R429 `logs/native.json` agree on
`radio_native424/libShengUfs.a` (SHA-256 prefix `97e2af73e01c`) and
`ufs/hfs/libNX769JHfs.a` (`4ee53b14a6d8`). The selected UFS member is
`NativeUfs.late.o` (`ec60e99c9a71`). The following source paths are relative
to the sibling `UniXNU-NX769J-GopV2/package/` tree.

| Source and lines | What it controls | Proposed comparison |
| --- | --- | --- |
| `radio_native424/selector.py:101–113` and `storage/nx769j_cadence_mode.py:19–23` | The radio update replaces `Nx769jSourceStorage.o` and retains the cadence21 reader. | For a reader variant, rebind its archive and dependent receipts. Keep the startup provider, scan hint, root inputs and other archive members fixed. |
| `storage/Nx769jRootCadence.h:5–24` and `storage/nx769j_root_cadence.py:47–77` | After eight consecutive helper cancellations, the owner runs up to seven tails locally before probing again. A running helper resets the policy. | Separate scheduled, canceled and local work. Compare one cadence parameter at a time only if helper overhead is material. Keep the DMA overlap policy unchanged. |
| `storage/Nx769jPrelinkUfs.inc:59–124` | `nx_owner_io` handles physical Data separately and requests FUA on writes. The root read-only flag does not describe Data. | Time existing reads, write completion and sync separately. Keep the volume, durability, journal, failure handling and shutdown fence intact. |

**Parent measurement.** In `out/r429-prelink/handset-cdc/cdc.raw` (SHA-256
prefix `8e0a7ebf3295`), count only the timestamped CSPIPE rows. Each has
a second console copy. The 39 rows cover 5,633 full MiB and report zero
errors. Using the [19.2 MHz counter conversion](../scripts/nx769j_startup_timing.py#L152-L168)
gives the following totals for the outer scan.

| Read path | Outer verification | Overlap | Verification outside reads | Elapsed |
| ---: | ---: | ---: | ---: | ---: |
| 25.870115 s | 16.196008 s | 15.979915 s | 0.216093 s | 26.209349 s |

The read interval includes filesystem work and inner verification.
Collect device service, root checks, copying, decompression and scheduling
separately. The 0.216093 s measures the exposed outer verification work.
It is not a bound on the cost of all verification. R429 and Frame 07
share storage inputs but have different CPU and display policies. Repeat
the measurements on the chosen control before attributing a change.

#### R379 Resident

[Linux blk-mq](https://docs.kernel.org/block/blk-mq.html) separates software
queues, hardware dispatch and completion tags. On the
[Resident paired path](../package/storage/Nx769jResidentDirect.inc#L135-L139),
[nx_pair_reserve](../package/storage/Nx769jRootPair.inc#L8-L42) reserves
slots 0 and 1 together when idle. The pair uses two 128 KiB reads.
[Both issued requests are collected](../package/storage/Nx769jRootPair.inc#L73-L95)
before [root_verify_pair](../package/storage/Nx769jResidentRoot.cpp#L257-L279)
runs outside the disk lock. The hardware's 32 slots include a panic slot.

R379 recorded 8.685 s reading, 5.061 s verifying, 5.013 s overlapping
and 8.807 s elapsed across 39 pipeline samples before mapping. Around
the swipes the root counter rose by only four calls and 37 blocks. It
excludes other Data traffic. The Prelink and Resident filesystems and
read interfaces differ. The gap between their scan times cannot isolate
a UFS policy effect.

The Resident [Data path](../package/storage/Nx769jResidentDirect.inc#L201-L305),
[UFS pair fixture](../scripts/test_nx769j_ufs_root_pair.py) and
[verification fixture](../scripts/test_nx769j_root_verify_pair.py) document
the older locking, retry and error behavior. For Frame 07, test those
failure cases against the selected [Prelink reader](#frame-07-prelink).

## Other board paths

The [module inventory](../package/drivers/modules.json) describes a separate
driver plan. A linked archive, an implemented module and a working handset
session each require different evidence. These paths have source-level
limits. Their contribution to the swipe timings remains unknown.

| Area and code | Current constraint | Proposed measurement and conditional change |
| --- | --- | --- |
| Diagnostics · [observer](../firmware/early-cdc/Observer.c#L331-L411), [dwc3_poll](../package/usb/Dwc3.c#L780) | The early observer handles commands and heartbeat. The regular USB path has a polling budget. | Pair minimal logging with full tracing. Track lost records, polls and CPU time. Batch noncritical output only if it disturbs the workload. Keep heartbeat and stop handling prompt. |
| Network · [Wi-Fi input](../package/WifiNetPackets.h#L40-L71), [shim work loops](../drivers/Ath12kWifi/shim/src/lx_rt.c#L338-L403) | The receive path allocates and copies each 14–2,000 byte frame. It delivers a batch at 64 packets. [NAPI](https://docs.kernel.org/networking/napi.html) budgets receive work per poll. | Measure poll duration, drops, bytes copied and allocation failures independently of delivery batch size. Test a bounded receive budget under sustained traffic. Preserve ownership of borrowed buffers. |
| Network · [modem link polling](../package/baseband/Nx769jMpssLink.c#L606-L676) | Session start, polling, timeouts and stop share link state. | Count useful polls and reconnect delays in a confirmed session. Only back off idle polls if response deadlines and stop still hold. |
| Audio · [SpeakerSession](../package/audio/Nx769jSpeakerSession.h#L45-L133) | One pending operation covers a 480-frame period at 48 kHz, or 10 ms. | Compare WRITE_DONE P99 with period boundaries and count underruns. Trial another period only after showing starvation and independent DMA ownership. Reject stale replies after stop. |
| Camera · [request admission](../package/camera/PadVirtualUvc.cpp#L796-L822), [popBulkReq](../package/camera/PadVirtualUvc.cpp#L895-L944) | A locked array search shifts later requests on removal. An empty queue can sleep 2 ms. | Measure queue depth, lock time and wake delay. For costly shifts, try separate bounded bulk and interrupt queues. For idle delay, test a signalled wait. Check cancellation, ordering and detach epochs. |
| Sensors · [SSC client](../package/sensors/Nx769jSsc.cpp#L63-L114), [batch contract](../package/sensors/README.md#L69-L83) | Negotiated stream rates, SSC ticks and 64-event batches constrain delivery. | Measure sample age and gaps at an advertised rate before tuning batch size. Preserve owner checks, monotonic ticks, stop and lease expiry. |

## How to judge the next comparison

1. **Extend the Frame 07 baseline to interactive work.** Follow the
   [handset checkpoints](NX769J-FRAME-07.md#handset-checkpoints) and verify
   the capture against the exact boot, kernel and client. The historical
   command `python3 -B scripts/nx769j_display_motion.py out/r379-tb710`
   requires the original mainline receipts. It cannot qualify Prelink.
2. **Match the workload.** Alternate baseline and variant with one variable
   changed. Hold client and kernel fixed where applicable. Record every
   changed digest, panel counter rate, brightness, initial temperature,
   charging state, warmup and gesture hash. Repeat the four 52-point paths.
   Use separate physical touches and no-touch animations.
3. **Report both outcomes.** Show per-gesture times to first changed output,
   unknown samples, P50/P95 enqueue gaps, missed periods, 0–175 ms and
   175–325 ms windows, peak temperature and trigger counts. For compressed
   output use a verified equivalent pixel check or mark the result unknown.
   A physical touch-to-light claim needs synchronized optical evidence.
4. **Decide from paired runs.** Attribute a gain only when its intended
   metric improves beyond baseline variation with no regression in frame
   age, visible output, reliability or thermal behavior. Stop and preserve
   the logs on a panic, incorrect page release, storage error or failed drain.
   For future code changes, update the owning areas in [porting.toml](../porting.toml)
   and check the record both locally and against `origin/main`.
