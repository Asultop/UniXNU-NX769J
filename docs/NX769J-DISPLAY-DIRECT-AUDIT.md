# Resident direct scanout audit

Use `scripts/nx769j_display_direct_audit.py` with a closed 24A446 capture.
The script reads local files and writes JSON to standard output. It has no
device, port, flashing or build operations.

```powershell
$env:NX769J_R337_CDC = 'D:\Unixnu-build\out\r337-wfi\handset-cdc'
python -B scripts/nx769j_display_direct_audit.py "$env:NX769J_R337_CDC\cdc.raw" --shutdown "$env:NX769J_R337_CDC\shutdown.raw"
python -B scripts/test_nx769j_display_direct_audit.py -v
```

Omit `--shutdown` for the first attachment alone. The test suite uses
synthetic inputs and adds the R337 replay when `NX769J_R337_CDC` is set.
With an adjacent final `record.json`, the CLI checks the closed receipt and
the size of `cdc.raw` using `nx769j_display_widget_trace.closed_raw`.
The JSON shows `receipt_checked=false` for a standalone copy without that
receipt. Both input summaries carry a byte count and SHA-256.

Opening the CDC channel for shutdown can replay the same 24A446 boot banner.
The audit compares the EFI PERF and ENTRY records, rejects overlapping
sequence records and keeps the files separate. A missing boot identity
leaves the shutdown attachment unverified. No pair spans attachments.
`nx769j_ui_fps.timeline_console` removes complete observer frames and rejects
explicit data loss and watchdog resets. The parser keeps the order of
lifecycle records and removes adjacent IOLog echoes.

### Interleaved console records

CPU1 can insert a [framed READY response](../firmware/early-cdc/Observer.c)
inside an untimed echo. The audit counts it in `edl_ready_echoes` only
when the previous timed record is immediately adjacent and every byte
of the echo is present around one complete response. The original
console offsets stay intact. No data is filled from the timed copy.

In `r346-restart/handset-cdc/shutdown.raw`, the PRESENT echo at byte
2,664 has 46 bytes before READY and 19 after. They exactly match the
65-byte timed record. The following offsets in `handset-cdc/cdc.raw`
identify genuinely short records relative to their complete echoes.

| Run | Raw byte offset | Record | Missing bytes |
| --- | ---: | --- | ---: |
| R346 restart | 31,399,154 | COST before MINI 21 row 50 | 8 |
| R346 restart | 35,358,346 | SCAN 931 before MINI 24 row 277 | 12 |
| R348 restart | 54,115,870 | COST 2186 before FB 9 row 1311 | 18 |

Both main captures retain the `partial` result. The audit keeps the
complete echoes as untimed values. It never transfers a timestamp
from a damaged record.

## Reading the result

| Exit | Result | Meaning |
| --- | --- | --- |
| 0 | `consistent_samples` | At least one three-page DIRECT run, a matched pixel sample, paired fence timing, and QUEUE and COST counters were observed. The checks found no fault or incomplete sample. Gaps may remain. |
| 1 | `partial` | A required observation is absent or incomplete. See `summary.incomplete`. |
| 1 | `failed` | The observed records contain an error, timeout or contradiction. See `summary.faults`. |
| 2 | Input error | The receipt, input, observer stream or attachment pairing failed validation. |

Each file has its own events and segments. Boundaries include pause, GOP
restore, resume and permanent stop. A reserved page on `DIRECT resumed`
establishes a new reservation only. Check the next segment for a confirmed
flip. A paused writer may return while an earlier post still awaits its
latch. The audit allows one retained pending page to latch and expects
a confirmed GOP restore before resuming when front or pending was held.
A pause with only an outstanding writer needs no GOP post. A resume after
a permanent stop fails the audit. `RECHECK resumes` counts early copy-loop
continuations and is independent of mode recovery.

- `direct.runs` uses successive `DIRECT confirmed` numbers with explicit
  slots. Only three or more observed cyclic slots establish rotation.
  Singletons have `ordered=null`. `gaps` lists inclusive missing ranges
  between runs. Periodic `DIRECT posts` counters provide a high-water
  mark. They supply no missing slot identities.
- `pixels.samples` joins the worker's 2,790-point `PIXEL` report to
  preflight `SCAN latched=0` and post-confirmation `SCAN latched=1`
  by worker sequence. All slots, the destination, expected and observed
  hashes and both equality flags must agree. The preflight sample precedes
  the VIG and FLUSH writes in `package/display/Nx769jResidentScanout.inc`.
  The driver emits no independent FLUSH write log. A complete sample proves
  agreement at those sampled pixels. It cannot establish full-frame pixel
  equality or the exact number of MMIO writes. A retained sample crossing
  a pause belongs to the segment with its last row.
- `scan_rotation` uses consecutive **worker** sequences with complete
  proofs. Staging submissions use worker sequences too. Never offset
  these numbers to infer the DIRECT confirmation number.
- `timeline.paired_ranges` uses consecutive `TL l` and `TL d` records
  with the same confirmation number. The audit checks timestamp order,
  zero direct copy time, and fence and GPU durations within one microsecond
  of their respective timestamp differences. These rows carry no slot.
  The observed fence duration includes waiting and scheduling.
- `QUEUE`, `LEASE`, `PRESENT` and `DIRECT posts` sample independent
  counters. A pending flag can coexist with equal post and confirmation
  counts during a transition. Inspect the last queue and lease snapshots
  separately. Only explicit `PRESENT cpu` counters report CPU conversions.
  The timeout fields retain the maximum sampled queue and cumulative
  worker values. Missing counters remain unknown.

## First movement and callback timing

The [response reader](../scripts/nx769j_display_response.py) reports
`first_after_reference` separately from the first confirmed enqueue.
It selects the first consecutive Begin strictly after the quantized
10-point reference. An unknown Begin or missing swap breaks that search.
An unconfirmed candidate retains a null latch. The distance is a
reference on the 3× canvas. A trace cannot establish which pixels moved
or the threshold used by a particular SpringBoard gesture recognizer.

| Four horizontal contacts | Confirmed intervals / beats | FPS | First latch lower median (ms) | First latch after reference Begin, from down (ms) | Long / late before Begin |
| --- | --- | --- | --- | --- | --- |
| R367 | 91 / 168 | 65.000 | 42.208 | 97.064, 39.326, 42.832, 42.208 | 11 / 9 |
| R368 | 97 / 188 | 61.915 | 38.680 | 77.640, 41.350, 43.841, 38.680 | 15 / 14 |
| R369 | 94 / 172 | 65.581 | 41.481 | 81.596, 40.358, 41.481, 44.446 | 10 / 7 |
| R370 | 99 / 181 | 65.635 | 35.148 | 42.107, 35.148, 45.278, 30.378 | 11 / 10 |

All four runs matched the same 208 scripted points. R368 swap 966 began
1.141 ms after contact and posted before the first move. Its 10.920 ms
latch cannot measure horizontal response. The next Begin occurred at
59.974 ms. R367 and R368 both matched 56 pixel samples. Respectively
85/86 and 88/89 four-post windows contained at least three source IDs.
Keep the pending DPU page pinned through hardware confirmation.

R369 adds two GROLE v1 rows to each usable window. They cover adjacent
Begins and adjacent Ends across the same pair of complete swaps.
The peak in both rows refers to the longest intervening End-to-Begin gap.
The [reader](../scripts/nx769j_display_roles.py) checks the capture hash,
swap sequence, window, edge counts and CPU bounds before intersecting
the caller time with the release interval. Run it after the GPU window,
DIRECT and overlap readers. A changed thread has no runtime estimate.

R369 reported 105 paired intervals. The table shows one peak per
gesture. CPU values refer to the entire surrounding Begin or End
interval. The last column is a conservative lower bound on how long
the Begin caller did not run after the previous release.

| Swap | Gap (µs) | Begin caller CPU (µs) | End caller CPU (µs) | Minimum off CPU after release (µs) |
| --- | ---: | ---: | ---: | ---: |
| 988 | 63,658 | 58–60 | 5,223 | 60,920 |
| 1053 | 47,861 | 55–58 | 11,919–11,920 | 44,771 |
| 1138 | 39,740 | 63–65 | 6,629–6,630 | 36,314 |
| 1218 | 56,759 | 55–57 | 7,478–7,479 | 53,378 |

The release-to-Begin sum across the seven late intervals was
276,571–276,594 µs. These observations cannot separate blocking from
run-queue latency. All 56 sampled pixels matched, the direct reader
paired 555 timestamps and the three-page audit observed 1,725
confirmations with no timeout. The separate shutdown tail is incomplete.

## R370 cache and callback results

The selected XNU normally serializes nonblocking HIGH callbacks. With
`NX769J_GPU_CLEAN_GROUPS=1`, overlay 0015 splits the three tails of a
large physical clean across HIGH, KERNEL and USER. It preserves the
original operation for each page, the barriers and the synchronous join.
The caller processes canceled work before success. Clean-invalidate,
invalidate and small requests retain their previous scheduling.

The R369 and R370 GC snapshots each covered 240 conversions. Mean wall
time fell from 2,931.333 to 2,760.142 µs. The global maintenance counter
per conversion fell from 1,022.021 to 840.367 µs. Other clients contribute
to this counter. Conversion CP time was 785.862 and 779.442 µs. The
corresponding moving conversion medians were 2,918.5 and 2,678 µs.
Keep the local reduction in conversion time. Overall frame throughput
was nearly unchanged and there was one additional long interval.

`NX769J_GPU_CLEAN_TRACE=1` adds per-window GCLEAN rows. The
[reader](../scripts/nx769j_gpu_clean.py) checks the selected build,
closed capture and method windows. All 210 large reads scheduled three
tails. The cancellation counts were 0, 34 and 18. The second group's
cancellations all fell in the first window. Of these reads 204 had a
size of 21,700 KiB and averaged 379.814 µs. There were also 409
clean-invalidates of this size. Size alone cannot identify the owner.

With `NX769J_GPU_RUNNABLE=1`, the [private sampler](../package/gpu/Nx769jGpuRunnable.c)
uses the osfmk thread build recipe. It samples only the current Begin
caller. The difference between timer timestamp and accumulated runnable
time advances during blocked time. It stays fixed during preemption.
The GREADY reader subtracts blocked and CPU time from the same interval,
allowing for sampling skew and microsecond rounding.

| Swap | Begin period (µs) | Blocked (µs) | Runnable off CPU (µs) | Last unblock to Begin (µs) |
| --- | ---: | ---: | ---: | ---: |
| 1031 | 42,329 | 42,239–42,241 | 16–18 | 60 |
| 1182 | 42,428 | 42,335–42,338 | 20–22 | 67 |
| 1260 | 59,287 | 59,198–59,201 | 7–10 | 59 |

Gesture 370009 lost one edge and has no scheduler estimate. The
confirmed motion intervals remain valid. The 24A446 asynchronous
Begin path posts to the frame-info run loop. Its wait cannot establish
the render thread's blocked time or identify a specific lock.

Run the following after the matched GPU, direct and overlap reports.

```sh
python3 -B scripts/nx769j_display_roles.py "$RUN"
python3 -B scripts/nx769j_gpu_clean.py "$RUN"
```

## R378 and R379

Both runs used the same four 52-point gestures, 120 Hz panel, CA option
and 1.4 GHz CPU ceiling. The DPU trace confirms the latch of an output
page. The separate RGB sample compares 24 positions with the previous
confirmed page. Unchanged samples can miss motion elsewhere. There is
no external measurement of the time light reached the viewer.

| D94AP 24A446 | R370 | R377 | R378 | R379 |
| --- | ---: | ---: | ---: | ---: |
| New confirmations during contact | 102 | 93 | 97 | 98 |
| Confirmations per contact second | 63.618 | 58.048 | 60.575 | 61.184 |
| Moving confirmations per second | 65.635 | 61.017 | 66.909 | 63.017 |
| One / two / longer periods | 52/36/11 | 40/38/12 | 46/38/8 | 49/35/10 |
| First latch, lower median ms | 35.148 | 42.038 | 41.587 | 40.094 |
| First RGB change, lower median ms | unknown | unknown | 104.928 | 101.654 |
| Contact changes / second | unknown | unknown | 56.204 | 58.062 |
| Moving changes / second | unknown | unknown | 63.273 | 61.676 |
| Peak °C | 51.3 | 51.3 | 49.8 | 50.5 |

R378 retained 90 changed samples in 1.601321 seconds of contact. R379
retained 93 in 1.601730 seconds. Each run matched 56 pixel proofs with
zero display timeouts. All 89 and 87 respective four-source windows
contained at least three inputs. Neither observation allows an early
release of a source, pending page or current front page.

The lower median R379 producer path took 2,488 µs from Begin to issue,
1,374 µs to submit, 3,296 µs to release entry, 811 µs to the retirement
record and 121 µs to End entry. These are independent quantiles. The
complete Begin to End entry median was 8,173 µs. Enqueue to the following
Begin added a median 3,065 µs. Nine of ten long intervals were already
late before that Begin. R378 recorded 8,089 µs and 3,041 µs respectively.
The first R379 method window reported a dropped sample. Reject the full
method, cache and IPC joins. The independent 94 matched producer
intervals and the confirmed latch pairs remain usable.

R378 reported 1,572 exact synchronous capture-fence reuses at the last
writer snapshot and no eligible linear interior stores. R379 kept the
synchronous rule, omitted the store selector and added a single unlock
watch for the busy producer case. The R379 CP interrupt registration
failed at the IROUTER comparison before any W1C. The inherited display
SMMU failed inspection before table installation. Both tests therefore
used polling and linear scanout. Do not attribute the motion results
to either interrupt delivery or UBWC. R380 restores the prior eight-line
cache loop because the 32-line trial did not establish a net gain.

Use the sealed run's `logs/motion.json`, `logs/jobs.json`,
`logs/depth.json`, `logs/direct-audit.json` and `handset-cdc/record.json`.
The IPC reader removes only the 255-byte duplicate of a syntactically
complete timed CAH or CDM followed by a matching gesture stamp. R378
contained 42 such echoes. Four of its longest gaps contained a total
of 108 ms without selected CA messages or a measured producer job.
Twelve HID moves still arrived in these intervals. The last timed
dispatch before Begin aligned with the 120 Hz grid in all four cases.
The hooks cannot identify an individual transaction or a missing frame.

## R376 and R377

All five runs used four horizontal contacts with 208 matching points.
The first rate counts only the moving pairs and their panel periods.
The second counts new enqueues confirmed from down through lift divided
by the total contact time. This includes the wait for the first frame,
the tail after the last confirmation and any gap with no movement.
Both rates describe hardware confirmations. Neither proves that content
changed. All first-event columns are lower medians of four contacts.

| Build | Moving fps | New confirmations / contact seconds | Full contact per second | One / two / longer periods | First latch ms | First CP ≥2 ms job latch ms | Peak °C |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: |
| R370 | 65.635 | 102 / 1.603328 | 63.618 | 52 / 36 / 11 | 35.148 | 91.619 | 51.3 |
| R371 | 58.324 | 94 / 1.602070 | 58.674 | 37 / 36 / 14 | 18.270 | 100.705 | 50.9 |
| R372 | 61.006 | 94 / 1.602891 | 58.644 | 45 / 32 / 14 | 43.295 | 99.393 | 51.3 |
| R376 | 67.451 | 90 / 1.602287 | 56.170 | 48 / 28 / 10 | 40.978 | 107.588 | 52.5 |
| R377 | 61.017 | 93 / 1.602130 | 58.048 | 40 / 38 / 12 | 42.038 | 103.278 | 51.3 |

R376's first contact began 107.734 ms before its first new confirmation
and continued for 50.437 ms after its last one. That moving sample
contained only 16 intervals and 29 panel periods. The first R370
contact had 25 intervals over 42 periods. The whole-contact result and
the delayed substantial job favored the R370 control. The R376 frozen
retry saw no new busy misses during the four-contact window. There
was one earlier busy hint with no subsequent proof. Keep the [retry
experiment](../package/display/Nx769jFrozenRetry.patch) separate.

R376 and R377 respectively confirmed at least 1,715 and 1,712 posts
across three DPU pages. The two captures matched 56 of 56 pixel
checks each and had no direct timeout. The worker pixel checks are
sparse and use their own sequence. They do not establish the first
visible change during contact. The four-source sliding windows had at
least three distinct sources in 81 of 82 and 83 of 83 cases. Keep all
source and pending-page leases through their respective fences.

All R377 moving enqueue intervals exceeded 8.333 ms. The preceding
enqueue to next Begin gap alone exceeded one period in all 12 long
intervals. During the 175–325 ms middle section the 48 intervals used
77 panel periods. Begin to End took 8.388 ms at the lower median
and CP took 3.328 ms. The producer work overlaps the CPU timeline.
The leading gap and middle cadence require separate analysis.

The new `whole_contact` field and per-contact bounds come from
`nx769j_display_motion.py`. Run it on a closed directory with the
saved jobs, GPU window and direct audit. R370's separate producer
report requires `--jobs`. Keep the old rates for historical comparisons.
The optional `--ipc` check is independent. R376 attempted 10,220
sends and 10,257 receive observations over four windows. Each exceeded
the 128-entry limit per direction. The old timing rows cannot be
reconstructed from the totals.

## R371 and R372

Each run matched four horizontal contacts, 52 points per contact on the
same trajectories. The current control is R370. The three captures
measure confirmed moving intervals per panel period at 120 Hz.

| Run | Intervals / periods | FPS | One / two / longer periods | First latch (ms) | Latch for first CP job ≥2 ms (ms) | Pixels | Peak °C |
| --- | --- | ---: | --- | ---: | ---: | --- | ---: |
| R370 | 99 / 181 | 65.635 | 52 / 36 / 11 | 35.148 | 91.619 | 58 / 58 | 51.3 |
| R371 | 87 / 179 | 58.324 | 37 / 36 / 14 | 18.270 | 100.705 | 55 / 55 | 50.9 |
| R372 | 91 / 179 | 61.006 | 45 / 32 / 14 | 43.295 | 99.393 | 56 / 56 | 51.3 |

Latency columns use the lower median. A light frame can latch before
the gesture moves far enough to scroll. The first matched producer job
above each of 1, 1.5, 2 and 2.5 ms selected the same swap for all
12 contacts. Neither timing metric identifies the first changed pixel.
The three builds recorded 267/267, 263/263 and 264/264 high-level
acknowledgements. All had zero observed direct timeouts.

Across the three runs 26 of 39 long gaps occurred in the first 175 ms
after touch-down. They accounted for 129 lost periods. Eleven more
occurred from 325 to 375 ms and cost 25 periods. From 175 to 325 ms
only two of 145 intervals were long, yet 143 enqueue gaps exceeded one
period. This middle window averaged 80.930 fps. Investigate onset and
continuous enqueue pacing separately.

### Joining the clocks

The [Y700 study](https://github.com/ttabouch12/iPadOS-27-Lenovo-Legion-Y700-Gen3-TB321FU/blob/57ed31bc12ccec2212cb8de6bdc30479712e4921/package/Tb321fuVsync.cpp#L287-L325)
separates the first submission from the display handoff. The board
records GJOB per completed producer. It excludes conversions, replayed
or dropped work and invalid CP timestamps. The callback reuses the
producer sequence, observation and ticks. Storage is bounded to 96
entries per bank. The policy worker detaches a bank before printing.
An absent, conflicting or ambiguous job cannot supply a duration.

The [job reader](../scripts/nx769j_display_jobs.py) verifies adjacent
swap and job sequences and the exact observation and CP delta before
joining to a confirmed frame. R371 matched 87/87 and R372 matched
91/91. The release entry can follow an earlier asynchronous acquisition.
The CP measurement overlaps the host interval.

| Lower median in µs | R371 | R372 |
| --- | ---: | ---: |
| Begin to issue | 2,568 | 2,525 |
| Issue to successful submit | 1,239 | 1,389 |
| Submit to release entry | 3,496 | 3,257 |
| Release entry to producer stamp | 605 | 801 |
| Stamp to SwapEnd entry | 142 | 154 |

GEND samples the actual End caller, while GREADY covers the asynchronous
Begin caller. Their brackets have opposite skew directions. The two
callers were both blocked for at least 273,615 µs of the seven valid
peak gaps spanning less than 345,980 µs. Gesture 371009 lost one edge
and contributes no scheduler attribution. Neither caller establishes
the identity of the submitting thread. Preserve the distinction between
SwapEnd entry in TL b and the successful return edge in GEND.

### Selection

Use the R370 read groups and leave `NX769J_GPU_CIVAC_GROUPS` and
`NX769J_GPU_JOB_PHASES` off for the control. The scope of overlay 0016
is cached imported buffers at submit and completion. Conservative
submission can treat a read as writable. All maintenance and joins
remain mandatory. R371 counted 186 submit and 184 completion passes
of 21,700 KiB. Their means were 364.355 and 358.223 µs. R372 used the
original scheduling and measured 562.396 and 559.165 µs. The shorter
local durations did not produce a faster desktop in R371.

R372 also changed the signed frontend and allowed one wakeup after a
busy producer query. The cumulative unlock sample rose from three to
six arms, three to five consumptions and zero to one idle proof in the
bracket around the swipes. This cannot prove a specific saved frame.
R372 did not beat R370. The active frontend, presenter, and grouped
read path were restored. The R371 and R372 changes do not form a
single-variable test. No individual frontend patch is proven slower.

For phase studies enable `NX769J_GPU_JOB_PHASES=1`. With runnable
accounting this includes GEND. With the cache trace it also enables
GCIVAC. Use `NX769J_GPU_CIVAC_GROUPS=1` only for a separate scheduling
experiment. It depends on `NX769J_GPU_CLEAN_GROUPS=1`. Run the following
after the overlap, response and GPU-window analyses.

```sh
python3 -B scripts/nx769j_display_jobs.py "$RUN" > "$RUN/logs/jobs.json"
python3 -B scripts/nx769j_display_motion.py "$RUN"
python3 -B scripts/nx769j_gpu_civac.py "$RUN" --baseline "$CONTROL"
```

The archived R370 job report is in `ca-r370-study/jobs/r370.json`.
Pass it to the [motion reader](../scripts/nx769j_display_motion.py)
with `--jobs`. Missing GJOB fields remain unknown.

## R367 producer timing

The R365 archive contains 14 long intervals where the gap from enqueue
to the next Begin already exceeded a panel period. The previous DPU
post and the timestamped TL b after queue retirement, wakeup and source
release bound the combined time from release to Begin at 329,266 to
329,313 µs. The 247,681 µs after observed confirmations overlaps this
interval. Two observed large free lock intervals overlapped 12,831 µs
of that tail. Neither recorded Method 21 peak overlapped the tail.
The four GAP peaks lacked usable CPU deltas and one GM window lost a
sample. These measurements do not identify the blocked thread.

The [overlap tool](../scripts/nx769j_display_overlap.py) keeps the
original timing fields and adds `long_prebegin`. The
[GPU decoder](../scripts/nx769j_gpu_window.py) also reads the following
optional rows. Never infer zero from an absent row.

| Row | Observed interval and limits |
| --- | --- |
| M2 | Longest allocation through dispatch for each owner group. The six fields cover limit query, creation, wiring, walk and clean, lock interval and dispatch. The lock interval includes the try-lock. Masks 0x20 and 0x40 indicate prepared and adopted tables. The count pair covers successful adoptions and sampled large allocations. |
| GCPU v1 | Phase 0 spans the previous successful End to the next recent Begin. Phase 1 spans recent Begin to the matching successful End. The six bins distinguish same thread, bounded sampling skew, changed thread, missing ID, backward runtime and excess beyond the clock brackets. |

Only the first two bins contribute to CPU bounds. The raw CPU samples
enclose a gap and fall inside a swap. The worker reports both bounds,
the peak swap, its classification and lost edges. Thread IDs stay local.
Off-CPU time includes scheduling and sleep. A peak is comparable only
when the gesture, time window and swap correspond. Neither the fence
nor source lifetime changes. All 101 gap and 105 in-swap samples in
R367 crossed threads. R368 had 105 and 109, also all cross-thread.
R368 swap 967 began its gap before the method window opened. The
recorded peak at 985 cannot account for the earlier wait.

## R362 to R365

| Run | Confirmed intervals / panel cycles | FPS | First latch, lower median (ms) | Three or more source IDs per four posts | Pixel matches |
| --- | ---: | ---: | ---: | ---: | ---: |
| R362 | 88 / 177 | 59.661 | 42.646 | 81 / 82 | 55 / 55 |
| R364 | 96 / 174 | 66.207 | 38.682 | 90 / 91 | 59 / 59 |
| R365 | 92 / 173 | 63.815 | 40.110 | 83 / 86 | 55 / 55 |

The four 52-point contact paths match on all three runs. R363 stopped
before the motion test. Each panel reported 120 Hz and the compositor
reported option 200 enabled. The lower source counts still preclude
unconditional early retirement. On R365 all 92 enqueue gaps exceeded a
panel period and 14 of 16 long intervals were late before the next begin.
These tests do not establish sustained 120 fps or extended-use stability.

### Buffer release

The two R362 right swipes included 82 MiB owned frees with 1,007,616
bytes of span metadata transferred to the unlocked teardown. The lock
intervals took 24,191 and 33,944 µs. On 362011, the latter interval
overlapped the slow Method 21 by 22,297 µs. That submit reported a
22,321 µs lock wait. The ticks describe a temporal overlap. They do
not identify every lock acquisition by other clients.

| Complete 20,992-span sample | Lock (µs) | Cache (µs) | Page tables (µs) | Ownership (µs) | Remaining (µs) |
| --- | ---: | ---: | ---: | ---: | ---: |
| R364, 364009 | 14,161 | 2,425 | 11,463 | 170 | 103 |
| R365, 365011 | 10,690 | 2,492 | 7,919 | 169 | 110 |

R365 reused the current range in the two same-list lookups. The
[overlays](../package/gpu/README.md) preserve the original cache and
descriptor checks. Gesture 365009 recorded a 10,706 µs lock interval
but dropped one method sample, so it has no phase attribution. Its
longest Method 21 started after that free. The two valid phase samples
come from different contact windows. Their difference is not a controlled
estimate of the frame rate effect.

### Notification and power evidence

The exact rejected backboardd selector 72 type was 9 on R362, R364
and R365. Type 9 requests a DCP reset. VSync uses type 5. Keep the
unsupported request rejected. R364 recorded six floor polls and two
jobs at 231 MHz during 364009. The other 56 eligible jobs were near
834 MHz. One invalid sample and one retry do not identify their cause.

R365 publishes the same CPU1 status payload in 13 aligned stores with
the original sequence and barriers. The XNU reader orders its loads
around the payload and completes both local cache cleans. The heartbeat
and thermal fields remain separate publications. All 265 interactive
samples were high on R365 and all 60 qualified jobs were near 834 MHz.
One passing window cannot establish a permanent fix for transient drops.

## R361 lock wait

The 120 Hz panel confirmed 88 moving intervals in 179 panel periods.
All four 52-point paths matched R358. The rate changed from 58.324 to
58.994 fps. First-latch delays were 53.058, 28.018, 45.489 and 46.103 ms.
The audit captured 544 timing pairs and 55 matching pixel sequences.
There were no sampled timeouts. Effective CoreAnimation option 200 was
on. Only 80 of 81 four-post windows had three or more source IDs. Keep
the release fence for the previous displayed buffer.

Of 17 long intervals, 15 had already spent over a panel period before
the next SwapBegin. All 88 enqueue intervals exceeded one panel period.
The four touch windows had 265 high votes, one retry, zero invalid
votes and 60 eligible CP0 measurements. The four bin means were 834.001,
834.002, 834.000 and 834.000 MHz. Measured GC work per conversion included
777.375 µs of CP execution. Global cache work in these windows averaged
1,101.821 µs per conversion across all clients.

During gesture 361009 the longest measured Method 21 call lasted
64,733 µs. The new [decoder](../scripts/nx769j_gpu_window.py) assigns
63,835 µs to lock acquisition, zero to retirement sleep, 879 µs to
dispatch and 19 µs to other work. It overlapped swap 1012 by 62,742 µs.
A different client's 90,155 µs Method 4 call began between 170,506,155
and 170,507,156 µs. The two calls overlap, but the GM time includes
post-unlock work. It cannot identify the lock owner. The 67,051 µs
worker interval for the preceding post likewise includes CPU waits.

## R358 closed attachment

R358 reported three pages, 1,702 confirmations, 559 paired timing
observations, 56 matching pixel sequences and no timeout. The main
stream was complete for this audit. During shutdown CPU1 inserted
`EDL STOPPING` into the untimed LEASE echo at byte 3,546. The full
timestamped row starts at 217.289375 s. The following echo contains
all of its original bytes, including the trailing `off=0`.

Keep the initial `logs/direct-audit.json` with status `partial` and
the separate `logs/direct-audit-stopping.json`. The revised decoder
requires a single matching READY, STOPPING and successful physical
QUIESCED token in order. It accepts the split only in the adjacent
untimed echo on the shutdown attachment. The main result and both
segment lists were identical. No fields, timestamps or missing bytes
were supplied from another record. The new result is
`consistent_samples`. This does not authorize a reset or establish
the number of GPU jobs at the final drain.

All 95 R358 motion posts had source IDs. All 83 four-post windows
contained at least three IDs. The option remained on. First responses
were 46.633, 46.642, 45.590 and 35.721 ms. The [response decoder](../scripts/nx769j_display_response.py)
separates the first enqueue from the first swap with a large single-job
CP interval. Neither proves the first changed pixel.

Global acquisition fell from 9,156 to 7,353 KiB per conversion and
maintenance from 1,234 to 1,140 µs relative to R357. Confirmed motion
fell from 61.754 to 58.324 fps. Twelve of 15 long intervals had a
pre-begin gap greater than one period. All 87 moving enqueue intervals
exceeded 8.333 ms. The cache reduction alone did not improve cadence.

## R356 and R357 motion

Both runs used the 24A446 physical volume and four matching 52-point
swipes. R356 contacts 356008–356011 and R357 contacts 357008–357011
matched exactly. Both contact windows had no new compiler work.
The counters in GC reports include concurrent clients.

| Observation | R356 | R357 |
| --- | ---: | ---: |
| Moving confirmations / panel periods | 79 / 175 | 88 / 171 |
| Confirmed motion at 120 Hz (fps) | 54.171 | 61.754 |
| Mean enqueue interval (µs) | 18,252 | 15,896 |
| Median contact SwapBegin to SwapEnd (µs) | 10,673 | 8,386 |
| Mean submit / wait call (µs) | 1,920 / 3,347 | 1,206 / 2,538 |
| GC conversion CP time (µs) | 782.601 | 774.652 |
| GC global maintenance per conversion (µs) | 1,911.659 | 1,233.799 |
| Published / acquired per conversion (KiB) | 52,291 / 9,358 | 29,525 / 9,156 |
| High level touch observations | 263 | 264 |
| Pixel sequences matched | 52 | 55 |
| Sampled confirmation high | 1,594 | 1,621 |

The [R357 alias test](../package/tests/Nx769jImportAlias.cpp) covers
8, 67 and 5,425 scattered pages. The [comparison](../package/gpu/Nx769jImportAlias.h)
requires every byte interval, operation and ordered physical span to
match within the same job. Only actual completed cache work may cover
a peer. A prior CPU-tag hit cannot. Each pinned mapping keeps its own
completion, pin and status. The first observed hit covered 21,700 KiB.
By 203.810588 s there were 3,072 hits covering 66,662,400 KiB in total.

In R356, FB or MINI traffic interrupted COST 200, 232 and 1190 outside
the four contacts. Keep that full audit partial. R357 deferred previews
at unfinished XNU lines. Its main and shutdown streams had 540 timeline
pairs, three display pages, zero timeout counters and no incomplete
display record. One missing MINI preview limits screenshot continuity.

All 95 observed R357 motion posts carried a source surface ID. The
[depth decoder](../scripts/nx769j_display_depth.py) found at least three
IDs in 82 of 83 windows of four consecutive swaps. One window contained
only two IDs. Early release remains unqualified. First-confirmation
times were 95.020, 50.134, 41.129 and 15.974 ms. The first interval
consisted of 70.538 ms before SwapBegin, 16.551 ms in the swap, 3 µs
to enqueue and 7.928 ms to confirmation. In 10 of 12 long motion
intervals the next SwapBegin already arrived over a period after the
prior enqueue. All 88 enqueue intervals exceeded 8.333 ms.

## R355 mainline comparison

The first session recorded 62 direct confirmations, three display pages
and four matching pixel checks. Only the restart contains all four Home
contacts. Its complete audit remains **partial**. At 70.464855 s, MINI
3 row 95 interrupted the hash field of SCAN 5 at byte 778854. An intact
echo follows. Preserve both originals. The restart yielded 49 matching
pixel checks, 404 timeline pairs, 1,496 direct confirmations and no
reported timeout. The three pages measure display ownership. They cannot
establish the CoreAnimation policy or actual producer depth.

The narrower timing result uses the saved contact records after 169 s
and the original capture digest. Compare R352 contacts 352008–352011
with R355 contacts 355508–355511. All four 52-point paths matched.
Both sets had 265 acknowledged high requests in 265 touch samples.

| Moving window or aggregate | R352 | R355 restart |
| --- | ---: | ---: |
| Confirmation intervals / 120 Hz periods | 87 / 179 | 78 / 180 |
| Confirmed fps | 58.324 | 52.000 |
| Mean enqueue interval (us) | 16,889 | 18,481 |
| Mean SwapBegin to SwapEnd (us) | 9,519 | 10,934 |
| Median conversion (us) | 2,637 | 3,732 |
| Single-job CP mean (us) | 3,550 | 3,547 |
| Conversion CP mean (us) | 795 | 795 |
| Conversion elapsed mean (us) | 2,815 | 4,015 |
| Cache maintenance mean (us) | 834 | 2,004 |
| Published / acquired (KiB) | 26,553 / 687 | 53,425 / 9,860 |

R355 had 74 of 78 swap intervals longer than 8.333 ms. In 12 of 18
long intervals the next SwapBegin already arrived over one period after
the prior enqueue. One additional compilation cost 273,912 us during
the covered interaction. The earlier R352 trace had no new compilation.
The mainline driver walks cacheable owned buffers even with an import
manifest. Never infer CPU visibility or a complete owned-buffer list
from a missing import. Cache cost alone cannot explain every late frame.

## R351 Home screen frame timing

The [overlap report](../scripts/nx769j_display_overlap.py) reads the
closed main attachment and the saved `logs/direct-audit.json` and
`logs/gpu-window.json`. It verifies both capture digests, the 24A446
boot marker, both panel measurements, the contact times and the interval
and hardware period counts. It leaves the separate shutdown verdict intact.

```sh
python3 -B -m unittest -v scripts.test_nx769j_display_overlap
python3 -B scripts/nx769j_display_overlap.py /mnt/d/Unixnu-build/out/r350b-wire
python3 -B scripts/nx769j_display_overlap.py /mnt/d/Unixnu-build/out/r351-service
```

Both physical 16 GiB runs used the R272 compositor and measured 120 Hz
mode. The install records match both A image readbacks. The following
SHA-256 prefixes identify the local sources and handset evidence.

| Run | logs/source.sha | kernel.macho | boot_a | vendor_boot_a | cdc.raw |
| --- | --- | --- | --- | --- | --- |
| R350b | `e88217b287d9` | `da588fa7beb8` | `828ac60344db` | `a57c86158b6e` | `b4ce82e2baeb` |
| R351 | `0a2b487eaaeb` | `37a3b0cade10` | `cc0e51762c26` | `864877491628` | `737546fe3cca` |

The four 52-point trajectories matched in order for gestures 350008–350011
and 351008–351011. Both windows had 264 touch vote acknowledgments and
zero supply vetoes. They establish the requested power level only. The
captures include other system work and do not isolate any one source change.

| Moving intervals only | R350b | R351 |
| --- | ---: | ---: |
| Confirmed intervals / panel periods | 85 / 162 | 90 / 176 |
| Confirmed frames per second | 62.963 | 61.364 |
| Enqueues per second | 63.502 | 61.476 |
| Enqueue interval above one period | 85 | 90 |
| SwapBegin to SwapEnd above one period | 37 | 46 |
| Next SwapBegin before previous DPU post | 40 | 43 |
| Next SwapBegin before previous confirmation | 67 | 79 |
| Next enqueue before previous confirmation | 10 | 23 |
| Next conversion reply before previous confirmation | 3 | 3 |
| Largest lead of such a reply in µs | 51 | 51 |
| Maximum reply to DPU post in µs | 454 | 528 |
| At least three periods, with over one period from prior enqueue to SwapBegin | 12 of 14 | 10 of 11 |

Join the later `TL b` by gesture and enqueue timestamp to the later
`TL l`. Join each `TL d` by its own confirmation number. A motion interval
requires two consecutive confirmations during contact with a changed
touch point between them. The first enqueue may predate contact.
`between_confirmations_us` clips each later stage to those two observed
times. The stages sum exactly to 1,342,445 µs and 1,458,055 µs respectively.
The FPS calculation uses hardware frame deltas at 120 Hz. Observation
time includes scheduling and can differ from the actual panel edge.

| Time between observations in µs | R350b | R351 |
| --- | ---: | ---: |
| Before the next SwapBegin | 266,482 | 267,757 |
| Inside the swap | 382,588 | 325,903 |
| SwapEnd to enqueue | 236 | 230 |
| Enqueue to worker | 3,846 | 5,258 |
| Producer check and lease preparation | 14,574 | 2,739 |
| Conversion through reply | 232,571 | 261,971 |
| Reply to DPU post | 6,728 | 7,010 |
| Post to observed confirmation | 435,420 | 587,187 |

R351 confirmations 320 and 322 took ten and nine panel periods. The next
SwapBegin came 73,115 and 68,180 µs after the previous enqueue, including
59,707 and 59,721 µs after its confirmation. The peak `GAP` for gesture
351008 counted zero completed GPU methods on the previous SwapEnd caller.
It lacked a valid same-thread CPU delta. The other threads and the reason
for the delay remain unknown.

The SM8750 NX789J reference at `27f726f` can scan out a splash surface
with four bytes per pixel and retire the previous one on a separate
thread in `MiniIOMobileFramebuffer.cpp` (`scanout`, `latchReaper`).
On NX769J [AppleCLCD](../package/display/SweetFramebuffer.cpp) receives
RGhA at eight bytes per pixel. The
[resident presenter](../package/display/Nx769jResidentPresenter.cpp)
converts it into one of three BGRA pages. The third page can receive work
while the first two are held. Across both runs, a ready successor led
the preceding confirmation by at most 51 µs. Keep the current producer
fence and verified page rotation. Prioritize the compositor delay before
SwapBegin and the [writer wait inside the swap](NX769J-METAL-WRITER.md).
The next timing comparison needs caller continuity and per-swap writer
waits to separate CPU scheduling, submission and GPU retirement.

R351 recorded 561 timeline pairs, 47 explicit slot observations, 86 of
86 matching pixel samples and zero sampled queue or worker timeouts.
The last post count and confirmation count both reached 2,647. The
shutdown sample had 5,441 GPU jobs issued and completed in hardware.
It lacked a DIRECT cancellation event, so this run leaves the R350b
terminal case below untested on hardware.

### CPU cache walk after R351

The R351 GPU window spans the four contacts and their gaps. Across
224 conversions the global cache counters advanced by 190,734 µs,
6,191,208 KiB of submission work and 328,644 KiB of acquisition work.
This includes other clients. It gives no per-swap saving estimate.

On 24A446 Resident IO, `NX769J_GPU_CACHE_RANGES=1` now applies the
[unroll patch](../patches/drivers/Adreno740/nx769j-zzz-ios27-cache-unroll.patch)
after the range patch. Check `cache_unroll` in `gpu-build.json` for
build selection. When CTR_EL0 reports 64-byte lines, each loop handles
eight adjacent lines in a whole-page aperture chunk. Other line sizes
keep the scalar walk. Both DSBs, the 64-page preemption limit, buffer
ownership and GPU fences stay unchanged.

The control object matched the installed build's `NativeAdrenoCpu.o`
(`9553febec20e`) byte for byte. The arm64e inner loops for CVAC, CIVAC
and IVAC each went from 32 instructions to 18 per eight lines, including
one conditional branch per group. GCC ASan and UBSan checked 1,233
equivalent walks and six invalid aperture replies. The integrated
`NativeAdrenoCpu.cpp` matched the tested source (`314466c83fbd`), and
reversing the patch restored the R351 source (`b608c4113b7a`).
R351 contains the control. Device cache time, thermal impact and
confirmed FPS with the new loop remain open.

Run the [integration check](../scripts/test_nx769j_gpu_cache_unroll.py)
in the 24A446 build environment with `NX769J_GPU_TREE` set to the
resolved tree. The optional R351 GPU output enables arm64e instruction
checks alongside the staged source and profile checks.

```sh
NX769J_GPU_TRIAL_SOURCE="$HOME/unixnu-out/r351-service/gpu" \
  python3 -B -m unittest -v scripts.test_nx769j_gpu_cache_unroll
```

## R350b terminal cancellation

The R350b main capture had no direct fault. The last full status
showed 2,607 posts and confirmations. The final sampled confirmation
sequence was 2,641. The combined audit failed during shutdown.

| Device time in seconds | Event |
| --- | --- |
| 315.432227 | backboardd exit with SIGTERM |
| 315.468154 | Checked closed-offer retirement |
| 315.468188 | DIRECT off=reply, front 2, pending -1, lease 0 |
| 315.492380 | Firmware page restored at hardware frame 34996 |

The verified retirement called the ordinary aborted-completion callback.
The copy worker then required a valid conversion reply for the cancelled
lease. The updated path gives a separate indication to the pending
request only after the owner, sequence, delivery and retirement checks
pass. The client remains terminal for the boot. The callback never
turns a cancellation into a success or clears a preexisting failure.

For this one indication the copy worker requires a matching reservation,
an absent or matching requested slot, no outstanding sequence, no
completed slot and no mapping in progress. The lease must differ from
both retained pages. Conflicts keep it pinned. A valid cancellation
releases only the unposted lease. The original surface stays in the
queue until the real edge, firmware restore and producer checks permit
CPU access. A generic abort still disables the direct path. The original
audit and its failure criteria are unchanged.

The updated fixture covers 57 direct scenarios, 27 handoff states
and 128 close races. The producer path also rejects render demand from
a terminated client while retaining CP evidence for outstanding jobs.

## R347 handoff client close

The R272 conversion worker can leave an offered frame pending if its
AGX connection closes before `COMPLETE_SWAP`. A timeout alone cannot
show that the GPU finished reading the source or writing the page.
R347 adds an opt-in close path for 24A446 Resident DIRECT.

Set `NX769J_GOP_CLIENT_CLOSE=1` for both the
[GPU](../scripts/build-nx769j-gpu.py) and
[display](../scripts/build-nx769j-native-display.py) builds.
Both require `XNU_RESIDENT_IO=1`, `XNU_RESIDENT_DRIVERS=1`,
`NX769J_RESIDENT_DIRECT=1` and `NX769J_METAL_PROFILE=r272`.
The GPU builder patches `NativeAdrenoPublish.cpp`. The display builder
inserts [the close methods](../package/display/Nx769jClosedOffer.inc)
into the staged `NativeGOPPresenter`. The userland ABI is unchanged.

1. The [connection tracker](../package/gpu/Nx769jGopClient.h) binds
   the first correctly sized `WAIT_SWAP` from the registered compositor.
   Closing any other connection leaves that worker alone. After a
   successful AGX close, either the closing thread or the last method
   to return notifies the presenter once, outside the GPU lock.
2. The [Resident presenter](../package/display/Nx769jResidentPresenter.cpp)
   disables further offers and records the pending sequence under the
   presenter gate. The copy worker checks that the display and offer
   still match. An undelivered offer needs no retirement ticket if no
   writer was issued or requested.
3. A delivered offer requires an issued sequence and matching slot
   state with no active mapper or accepted completion. The
   [format 5 report](../package/display/Nx769jGpuPresenter.inc) must
   resolve to the conversion sequence, compositor PID and retired CP
   ticket in the [kernel records](../package/display/Nx769jCpTiming.h).
   Two nonzero display idle samples must agree with a fresh, complete
   fence query showing equal submitted and retired counters. The
   retired counter must cover the ticket. Missing evidence keeps the
   offer and mappings pinned.
4. The copy worker claims the exact issued sequence atomically before
   clearing a delivered offer. It drops the offer mapping and memory
   reference outside the gate, then reports `kIOReturnAborted`. The
   normal path checks GOP restoration and producer readiness before
   CPU fallback. A successful cancellation logs
   `NX769J GOP closed offer retired`.

### Linked implementation

For `r347-ticket`, all seven entries in `logs/gop-owner.sha` matched
the checkout and `logs/source.sha`. The candidate, embedded kernel
receipt and `kernel.macho` agree on the kernel digest. The following
arm64e branch targets in `__TEXT_EXEC,__text` match `logs/linked.list`.

| AGXDeviceUserClient method | Branch address | Target address | Symbol |
| --- | --- | --- | --- |
| `clientClose` | `0xfffffff007d99528` | `0xfffffff007cf6cd8` | `_nx769j_gop_client_closed` |
| `runTimed` | `0xfffffff007d9ad54` | `0xfffffff007cf6bac` | `_nx769j_gop_client_call` |
| `runTimed` | `0xfffffff007d9ad74` | `0xfffffff007cf6cd8` | `_nx769j_gop_client_closed` |

The host command `python -B -m unittest scripts.test_nx769j_display_gop_close`
passed three tests on Windows and WSL. The C++ fixture exercised 27
terminal conditions and 128 close races. It also passed under GCC
AddressSanitizer and UndefinedBehaviorSanitizer.

### R347 handset evidence

Both installed images matched their readbacks. The primary capture
closed at 18,121,580 bytes. Orderly shutdown returned a receipt.

| Artifact | SHA-256 |
| --- | --- |
| `logs/gop-owner.sha` | `521ac0a16f0e22be10bf44f3ae4f4a8b3cf0cb412232e6006f2fee0c6f0aeb67` |
| `kernel.macho` | `025be630b9e392db1afc47378dd18dd0e9fb5759f11f381bb8a76fd6a8259832` |
| boot_a | `09e9a36640ed73f62b0a4f695e899cca0d39c371501c64a637b8f46ea705f29e` |
| vendor_boot_a | `b801016e0008ed8675a72483a68221c9b7f7f2dd71de6538260883509f059cae` |
| `cdc.raw` | `58b407cacf67a2f826e225dd80af6aa7d31ca3235d8ae75231d818b95d5d1c11` |
| `shutdown.raw` | `a59d485a7268bf84105ecfe2872be54c5b12b9d8c76b01d775e7312370ccee85` |

The saved audit reported `consistent_samples` with three pages, 15
explicit slot observations, 329 paired timeline records and 26 of 26
matching pixel samples. At 315.304 s the shutdown snapshot showed
745 posts and confirmations with none pending, 749 swaps and
retirements, no issued lease and zero queue timeouts. Neither
attachment contained the cancellation marker. This run exercised
ordinary presentation. Cancellation on a real worker close remains
unverified. The [gesture gaps](NX769J-GPU-AIR-CACHE.md#r347-with-the-private-seed)
cannot be attributed to that path.

## R337 replay

The R337 WFI handset capture uses iOS 27.0.1 / 24A446. The candidate and
readbacks in `handset/install-record.json` agree on both images.

| Artifact | SHA-256 |
| --- | --- |
| boot_a | `80a18e500b98e76047935232cdd05cf631278021f82b23194f2304fed10f6a75` |
| vendor_boot_a | `e5db01c36fc18db51965e86f11d1b193a30c7d220c3c784eeae0024c36ae13b6` |
| cdc.raw | `307945d7467f59d302d49f0558ee71e8b973ec5fa93294a0664bf39a3e641373` |
| shutdown.raw | `44fbbfbbb68055af79a259f3bfe9138ed402c7ad624bec2f09fb12313e71fc3f` |

| Observed evidence | cdc.raw | shutdown.raw |
| --- | ---: | ---: |
| Highest confirmation number | 1,321 | 1,344 |
| Confirmations carrying a slot | 25 | 0 |
| Consecutive DIRECT slots | 1–3 | None |
| Complete worker and SCAN samples | 44/44 | 1/1 |
| Consecutive sampled worker sequences | 4–6 | None |
| Paired latch and fence rows | 474 | 0 |
| QUEUE snapshots | 24 | 1 |
| Unique COST samples | 963 | 2 |
| Maximum observed queue and worker timeout counters | 0 | 0 |

The two timing runs span 32–226 and 292–570. Their maximum observed fence
duration was 24,845 µs. The final DIRECT snapshot showed 1,344 posts,
1,344 confirmations and pending zero. The last QUEUE snapshot still showed
1,349 swaps and 1,348 retirements with lease 1,348 issued. A separate GPU
drain later reported 2,792 issued and 2,792 completed by hardware.
The capture contains no later QUEUE retirement proof.

R337 recorded no DIRECT timeout, fallback, pause, resume or permanent stop.
The new pause and recovery paths have synthetic and host coverage here.
Hardware qualification needs a capture that actually exercises them.
