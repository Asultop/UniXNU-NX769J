# NX769J gpu integration

The active build uses the Fuxi driver submodules with the D94AP adapter
and SM8650 board providers. See [native link](../../evidence/DEPENDENCY-AUDIT.md)
and [current validation](../../evidence/HDOF.md) for the source list and tests.

## Historical implementation notes

The experiments below describe the previous device implementation.
Their boot arguments and performance results do not qualify this build.

# GPU

The current 24A446 renderer is [NativeMetal V2](../../docs/NATIVEMETAL-IOS27.md).
Follow the [R82 procedure](../../docs/NX769J-FRAME-PACING.md) for the paired
120 Hz test. The sections below preserve earlier hardware experiments.
Legacy build commands apply only to their historical revisions.

## Final reset with GPU ownership retained

The 24A446 Resident build enables this path with
`NX769J_ORDERLY_EDL=1` in the GPU, driver framework and pack module
builders. Keep the kernel and prelinked callbacks from the same build.
The GPU archive records `orderly_edl` in `gpu-build.json`.

Only a ready GPU and the final reset gate can request parking. The
driver seals admissions, including conversion and shared submissions,
and blocks hang recovery and replay. The gate stays closed on timeout.
The drain uses the existing submit lock and retires completed jobs
through the normal cache and reference path. It requires a healthy
single ring, zero outstanding jobs and exact agreement between the
issued fence, retired prefix, hardware fence and last submission.
The hardware idle check also requires the ring read pointer to catch
up and the GPU busy bit to clear.

The polling budget is the earlier of the manager deadline and 500 ms.
Each failed attempt releases the lock before sleeping. A late result
cannot authorize parking. A successful `NX769J GPU drain parked=1`
leaves the GPU power domain, SMMU and backing allocations owned until
hardware reset. The driver manager records the GPU in its parked mask.
An ordinary stop or a partial startup keeps the previous refusal when
the GPU still owns resources.

Set `NX769J_GPU_TREE` to the resolved 24A446 tree and run
`python3 -B scripts/test_nx769j_gpu_drain.py`. Check the GPU drain,
driver manager, storage drain and matching observer receipt separately
on hardware.

On R334 (`r334-park`, 24A446), the handset returned to EDL after the
vote worker reported level 1 restored. The GPU drain reported
`parked=1 result=1 issued=82 hardware=82 elapsed_ms=0`. The time field
uses whole milliseconds. The matching observer receipt `0x90e17`
records GPU ownership retained, shadow Data and a successful idle UFS
drain. The UFS record has `sync_ok=0 persist_eligible=0`. This run
qualifies the supervised reset with live allocations retained. It
provides no evidence of GPU power-off, DMA release, physical Data
persistence or the GPU frequency reached during the run.

## R367 GX acknowledgement

The startup exchange requires the existing 1/1 floor performance and
bandwidth pair. Check each core register operation and barrier. After
the HFI response, bit 31 must be clear before GPU_SET, asserted within
the original 100 polls and clear after acknowledgement. A CM3 fault,
an unavailable status word or failed access rejects startup before
reading the GX debug registers. The old diagnostic fallback value
`0xdeadbeef` happened to contain bit 31. A host failure injection
reproduced the false positive. No handset occurrence is established.

The runtime vote checks also reject an all-ones HFI status before and
after exchange. An uncertain pair stops voting. The existing voltage,
Hall, temperature and heartbeat limits remain in force. The
[startup replay](../../scripts/test_nx769j_gpu_gx.py) covers 25 cases
including 14 failed operations. The [vote worker](../../scripts/test_nx769j_gpu_resident_vote.py)
checks the four feature combinations. A GMU acknowledgement cannot
measure DDR traffic. See [large BO allocation](../../docs/NX769J-GPU-BO.md#r366-and-r367-prepared-spans)
for the independent memory path.

## Effective CP rate during compositor jobs

For mainline use `NX769J_GPU_CP_RATE=1`. The board builder records
`cp_rate` and the selected tenth patch in `gpu-build.json`. With the
option off the builder omits that patch. The earlier R272 profile uses
`NX769J_GPU_CLOCK_AUDIT=1` and the separate `clock_audit` field. The experiment uses the existing supervised GPU vote
worker, scripted touch windows and CP timeline. It leaves the power
policy, counter selection, access permissions and user ABI unchanged.

The NX769J Android 14 graphics driver assigns its Gen7 9.1 target the
Gen7 9.0 register list in `adreno-gpulist.h`. The global list in
`adreno_gen7_9_0_snapshot.h` covers CP0, its selector and the counter
enable register without a pipe selection. Linux v6.16
`a6xx_gpu.c` reads CP cycles before each matching always-on timestamp
in `a7xx_submit`. Its `hw_init` selects event zero for CP0.
This board reads the existing selector at dword 0x8d0 and control at
0x500. Only selector zero and control one qualify.

At most 16 render attempts per scripted vote window can qualify. The
driver requires a single current ring with no outstanding predecessor.
It leaves context resets, pending table switches, preemption, conversion
jobs and tight ring reservations on the original path. Two extra
four-word CP_REG_TO_MEM packets read CP0 at dwords 0x300 and 0x301
into bytes 1536 to 2559 of the 4096-byte fence page. The existing XO
slots at bytes 512 to 1535, CCU operations and fence ordering stay intact.
Retirement checks the same fence, counter mode and vote epoch. The mainline prologue includes both-thread IFPC control before context
reset. The extra reads precede the original two XO packets at words 11
and 29 for a four-word IB. Removing those two packets reproduces the
unmodified command stream in the host fixture. A replay,
stale slot, intervening submission, non-advancing value or interval
outside 0.5 to 50 ms cannot supply a rate.

The worker emits one `NX769J GCLK` row per completed scripted window.
`n` counts attempts and `armed` counts returned probes with both CP
reads requested. The final selector and control values are hexadecimal.
`f`, `r` and `t` group valid jobs by the acknowledged floor, render
and interactive requests. Each triplet gives job count, summed CP
cycles and summed 19.2 MHz XO ticks. The offline
`nx769j_gpu_window.py` decoder checks the matching vote and clock
records and computes `cp_effective_mhz = cycles * 19.2 / ticks`.
An empty or unqualified sample leaves the rate unknown. This measures
the CP interval only. It cannot establish an instantaneous PLL rate,
clock residency outside those intervals or achieved DDR throughput.

With `NX769J_GPU_TREE` set, run
`python3 -B -m unittest scripts.test_nx769j_gpu_clock scripts.test_nx769j_gpu_window`.
The host tests check the board register lists, packet order, slot reuse,
ring wrap, space limits, vote transitions and missing evidence.

## Timing a slow Method 21 submit

The mainline `0011-method21.patch` records the longest completed
`SubmitManifestFlex` from the current presenter in each scripted GPU
window. It works with CP sampling on or off. At the end of the window
the vote worker emits at most one `NX769J M21` row, only above 8,333 µs.
The submitter uses the existing nonblocking meter after dispatch. It
neither prints nor waits for the meter.

| Field | Meaning |
| --- | --- |
| `id`, `us`, `dt` | Gesture, absolute call entry in boot microseconds and elapsed microseconds |
| `lock` | Time waiting for the GPU lock after a failed try-lock |
| `retire` | Sum of waits for in-flight retirement, including lock reacquisition |
| `dispatch` | Timed lock span after subtracting those waits, including synchronous cache work |
| `other` | Remaining call time outside both measured lock intervals |
| `fail`, `drop` | Nonzero return status and window-wide dropped method samples |

Durations are split in Mach ticks before conversion to whole microseconds.
The four spans may sum to three microseconds less than `dt`. The original
`GM` lock span still includes the retirement sleep. Compare `us` and
`us + dt` to each `TL b` begin and end. These counters cover both producer
and conversion calls. They cannot identify a surface, isolate GPU execution,
or prove a frame depended on the call. A missing row can mean an incomplete
window, no qualifying call or inconsistent timing.

R358 and R359 precede this change. Their longest Method 21 calls during
the first right swipe lasted 23,468 and 15,022 µs. The rounded `GM`
timestamps place the calls within swaps 1047 and 1045 respectively.
Only three contact pairs matched completely. R359 retained one malformed
`COST` record and the full overlap audit stayed incomplete.

Run `python3 -B scripts/test_nx769j_gpu_method21.py` to check sample
selection, error handling and the output budget. With a fresh mainline
archive and the resolved tree, also set `NX769J_MAINLINE_GPU_OUT` and
`NX769J_GPU_TREE` and run `python3 -B scripts/test_nx769j_gpu_mainline.py`.

## Method 4 release and timing

The 24A446 arm64e Resident mainline build accepts four optional switches.
All default to zero. The GPU builder records the selected Adreno740
patches and the following fields in `gpu-build.json`.

| Set to 1 | Receipt | Effect |
| --- | --- | --- |
| `NX769J_GPU_FREE_SPANS` | `free_spans` | Delete eligible physical span arrays after releasing the GPU lock |
| `NX769J_GPU_FREE_TRACE` | `free_trace` | Report the longest sampled BoFree from another process in each scripted window |
| `NX769J_GPU_FREE_PHASES` | `free_phases` | Measure three intervals in that same call. Requires both preceding switches |
| `NX769J_GPU_SMMU_SAME_LIST` | `smmu_same_list` | Use the private ArmSmmu4K translation unit described below, independently of tracing |

Either of the first two switches selects `0012-free-spans.patch`.
With deferred spans enabled, one noncopyable stack object owns the
descriptor and the logical and backing arrays detached by that call.
The client withdraws this destination before a retirement sleep and
before unlocking. The driver still checks leases and device references,
acquires GPU writes, removes the mapping, synchronizes the TLB and
clears page ownership under the lock. Only the final array deletes
move out, before the existing descriptor completion and release.
Allocation offers cannot adopt that destination. Pool grants, scanout
leases, promoted imports, occupied outputs and quarantine retain their
original release rules.

The worker prints at most one `NX769J M4` at window close. It uses the
same nonblocking meter and boot clock as `GM` and `M21`. A same-PID
task mismatch or closed producer cannot qualify. There is no minimum
duration. The first completed call wins an exact tie.

| Field | Meaning |
| --- | --- |
| `id us dt` | Gesture ID, absolute call entry and elapsed time in microseconds |
| `take give` | Absolute acquisition and pre-unlock timestamps in boot microseconds |
| `lock retire post` | Initial lock wait, retirement sleep including reacquisition, and time from the pre-unlock timestamp through cleanup |
| `bo src` | Logical bytes handed off for disposal and their source. 0 means none, 1 owned descriptor, 2 imported descriptor, 3 pool grant |
| `meta` | Allocated bytes in the arrays actually transferred for deletion after unlock |
| `fail drop` | Nonzero return status and dropped method samples for the window |

When `retire` is nonzero the lock can be released within `take..give`.
A positive wait shorter than a microsecond prints as 1. The time
intersection with an M21 call bounds possible contention. It cannot
identify the owner of every wait. `post` includes other completion
work and scheduling. `meta` measures capacity, so it cannot reveal
how many physical runs the BO contains.

`0013-free-phases.patch` carries timings in that call's own storage.
Join `NX769J M4P` to M4 using both `id` and `us`. The worker omits
this row on failure, a retry, a dropped method sample, missing or
inconsistent timings, or a release outside the measured path. The VM
and client must identify the same writable, cacheable system BO, with
an owned descriptor and transferred arrays. Each duration is measured
in Mach ticks and rounded down independently to whole microseconds.

| Field | Measured operation |
| --- | --- |
| `spans` | Logical physical runs used by the VM unmap |
| `cache` | Full `acquireDeviceWrites` call, including any worker waits |
| `table` | `ArmSmmu4KLiveUpdateContextBatch`, including verification, publication, TLB invalidation and synchronization |
| `owner` | `noteOwned` clearing page ownership |

The three spans exclude constructing the range array, retiring earlier
jobs, removing client records and disposing of the detached objects.
Each is elapsed time, so a descheduled caller can inflate the result.
A missing row leaves the breakdown unknown.

### Identical unmap lists

The GPU builder checks the ArmSmmu4K gitlink and checkout at
`caa70b01196ddc4c19f464076478aece48e1e389` and the pinned SHA-256
values for the original source, patch and result. Only this GPU archive
compiles `gpu-smmu/ArmSmmu4KLive.c` from its own output directory.
The receipt includes the relative path and object digest. A null
`smmu_same_list` selects the shared source unchanged.

The VM passes its unmap ranges as both `before` and `changes`. Under
the driver gate they stay immutable through the transaction. The kit
checks every range for alignment, bounds, table-page overlap and
budget. It rejects any start at or below the previous range's last
byte. All of these checks finish before the first optimized lookup.

When the arrays have the same base pointer and count, two facts apply.

1. The current page address is `changes[i].iova + offset` with
   `offset < changes[i].bytes`. Sorted, disjoint ranges make index
   `i` the unique lookup result. Both the unmap preflight and the
   existing-leaf check reuse this range. The actual descriptor must
   still match. A 2 MiB block base can precede the current range and
   retains its own lookup.
2. After checking a changed leaf, the kit reads a 64 KiB sibling only
   if its address is absent from `changes` and present in `before`.
   The same immutable list cannot give those two answers. R363 and
   R364 applied only this second optimization.

Different pointers or counts retain the original searches. Both
changes preserve every descriptor read, table publication, TLB
operation, synchronization and failure path. With the option off
the builder applies neither change.

With `NX769J_GPU_TREE` set to the resolved tree and
`NX769J_MAINLINE_GPU_OUT` to a fresh GPU build, run on Linux with GNU
host compilers and LLVM object tools available.

```sh
NX769J_DRIVER_SANITIZERS=1 python3 -B -m unittest \
  scripts.test_nx769j_gpu_same_list scripts.test_nx769j_gpu_mainline \
  scripts.test_nx769j_gpu_method4 scripts.test_nx769j_gpu_method21
```

The host comparison matched 383 cases, including 19 layouts of an
82 MiB BO, 136 mixed lower and upper address-space cases, eight
range mismatches and three post-publication mutations. Another 128
of the 383 cases test overlaps, duplicate starts, reordered disjoint
ranges and out-of-bounds addresses at every adjacent pair of a
32-page list and the final pair of a 20,992-page list. All 128
refused before a descriptor read, store, publication or MMIO call.
The suite compares table and register digests, descriptor operations,
invalidations, synchronization and error retention.

R364's `364009` M4P observed 20,992 runs in 85,983,232 bytes. Every
run was one 4 KiB GPU page. A 48-bit host replay with that shape took
12 warm samples per case. The table-update median was 2,006 µs with
the R364 code, 1,485 µs with just the preflight lookup replaced,
1,563 µs with just the existing-leaf lookup replaced and 1,036 µs
with both replaced. The aligned fixture eliminated 41,984 searches
and kept 147,313 descriptor reads, 20,992 writes and 41 publications.
Starting one page later gave 2,011 µs and 1,018 µs respectively.

An earlier host Method 4 replay isolated the R363 sibling search
change. It used the actual client, VM and ownership code with software
registers and counted cache requests. The table shows median
microseconds over 18 warm observations per layout and build, in
A/B/B/A process order.

| Physical layout | Runs | Original table | Private table | Original owner | Private owner |
| --- | ---: | ---: | ---: | ---: | ---: |
| Scattered 4 KiB | 20,992 | 5,413 | 1,875 | 41 | 40 |
| Paired 8 KiB | 10,496 | 4,987 | 1,716 | 35 | 34 |
| One 2 MiB-aligned range | 1 | 747 | 740 | 30 | 31 |
| One range offset by 4 KiB | 1 | 1,119 | 731 | 30 | 30 |

Every replay requested an acquire of 85,983,232 bytes and transferred
1,007,616 bytes of span metadata. The cache fixture counts requested
bytes only. These host results cannot predict Arm cache costs, hardware
TLB latency, the handset's physical layout or a change in frame rate.

## Pending fence polls and compositor gaps

Set `NX769J_GPU_POLL_BACKOFF=1` for a 24A446 Resident comparison.
The GPU builder records `poll_backoff` in `gpu-build.json`. Leave it
unset or set it to `0` for the control. Rebuild the GPU and Sweet
display archives together. Keep the display mode, gesture path, power
limits, cooling and GPU addon fixed.

The board uses a 20 us idle callback. Like NX789J's
`RedwoodGPU.cpp` wait loop, the trial increases the interval only
while a fence is pending outside the GPU lock. Method 6 keeps its
original callback for the first 500 us and for budgets up to 1 ms.
It requests 40 us until 1 ms, then 80 us, clipped to the next locked
stall check or timeout. Mailbox and custom callbacks keep their own
policy. Completion still requires the original locked fence check.

With `NX769J_GPU_TREE` set to the prepared tree, run
`python3 -B scripts/test_nx769j_gpu_poll.py`. The test executes both
pinned method 6 loops on a deterministic clock. At a 3 ms completion,
the pause count falls from 150 to 63. The largest additional detection
delay across integer completion times up to 12 ms is 60 us per wait,
0.72% of a 120 Hz period. Real timer delivery and scheduling can add
more time. The trial's `NX769J GW` counts pauses and extended intervals
for the compositor's completed method 6 calls inside each scripted GM
window. These counts do not measure CPU time or hardware interrupts.

Use `scripts/nx769j_gpu_window.py` with the ordered gesture IDs.
`prebegin.peak` joins consecutive client swaps during contact and
measures the previous enqueue to the next SwapBegin. Its signed latch
offset shows whether the first page was already confirmed. The GPU
worker emits at most one `NX769J GAP` per scripted window, for the
longest observed gap above 16,667 us from successful SwapEnd return
to the next SwapBegin. The last touch must be within 16,667 us and
the SwapBegin sample within 100 us of entry. A missing row leaves
`prebegin.caller` empty. The two intervals have different start points.

`contact_pipeline` uses pairs with both enqueues and both confirmations
inside one contact. It requires consecutive swap IDs, consecutive
confirmed frames, consistent panel timing and movement between the
confirmations. The first moving interval can include an earlier enqueue,
so this subset can be smaller than the full FPS sample. A short gap
ends within one panel period of the previous enqueue. The signed
confirmation offset is negative when the next SwapBegin was already
under way at the previous latch.

The CPU delta uses XNU's current thread runtime. A changed caller or an
inconsistent clock gives `cpu_us=-1`. Off-CPU time includes sleep and
scheduler delay. Wait, object and submission totals count the wall time
of completed GPU methods on the previous SwapEnd thread. They can overlap
its CPU time. The probe pair counts busy and total nonblocking SwapWait
queries for that thread and the previous or latest swap. Check GAP
`drop` and GM `d` before interpreting zero activity.

## Compact Method 19 seed trial

The R272 control uses the nine patches in
`patches/nativemetal/ios27/series`. The optional
[compact seed patch](../../patches/nativemetal/ios27/experiments/0010-nx769j-compact-seeds.patch)
applies only to a fresh copy. Set `NX769J_NATIVE_SEED_REPO` to a
NativeMetal checkout containing the pinned commit and choose two new
output directories.

```sh
python3 -B scripts/nx769j_gpu_seed_trial.py --repo "$NX769J_NATIVE_SEED_REPO" --out "$WORK/control"
python3 -B scripts/nx769j_gpu_seed_trial.py --repo "$NX769J_NATIVE_SEED_REPO" --out "$WORK/trial" --compact-seeds
export NX769J_NATIVE_SEED_BASE="$WORK/control/NativeMetal"
export NX769J_NATIVE_SEED_TRIAL="$WORK/trial/NativeMetal"
python3 -B -m unittest scripts.test_nx769j_gpu_seed_trial -v
(cd "$NX769J_NATIVE_SEED_TRIAL" && cargo test --offline --locked -p native-metal-v2-ffi -p backend-xnu-adreno --lib)
```

Each source package has an adjacent `sources.json` with the revision,
patch digests, output hashes and archive hash. The compiler checks need
host Clang, the GNU Objective-C runtime and a Rust 2024 toolchain.

An eligible backboardd batch omits ordinary IOSurface seed collection
because the compact 16-byte range has no CPU tag field. The runtime
checks the A750, current ABI, capability bits, owner, address-space
generation and live leases. Unknown modes, scanout batches, unverified
roots and managed or transitioning NoCopy roots retain the full path.
The query releases both Rust locks before the Objective-C root check.
Both commit paths keep normal validation, cache actions, resource pins,
fence completion and sweep scheduling.

The host fixture compares seed calls and visits with synthetic roots.
Use the [normal arm64e build](../../docs/NATIVEMETAL-IOS27.md#host-build)
for a complete trial. Device timing, invalid submissions, surface
lifetimes, thermal limits and matched GPU votes still need separate
verification.

## Auditing a missing touch prefix

`nx769j_gpu_window.py --audit-touch` takes the same two captures and
ordered IDs as `--compare`. It reports strict matches separately from
complete movement payloads missing the line prefix. A fragment must
have its own ID, coordinates and timestamp, fall between adjacent
raw events and match one missing point in the other trajectory.
Both end acknowledgements must agree on the number of samples.
This mode leaves the captures and independent timing results unchanged.
The default comparison still rejects different trajectories.

## Prepared system buffers

Set `NX769J_GPU_PREPARED_RUNS=1` for an optional 24A446 Resident IO
build. The GPU builder records `prepared_runs` in `gpu-build.json`.
Omit the variable or set it to `0` to keep the per-page walk. Use a
fresh output directory for each build.

Only a system buffer adopted from a successful cache clean can use the
physical run length returned by its still-wired descriptor. The entire
run must fit the buffer and the GPU address width. Imports, kernel
allocations and write-combined buffers keep their existing walks.
No cache operation or page ownership check is skipped.

With `NX769J_GPU_TREE` set to the resolved UniXNU tree, run
`python3 -B scripts/test_nx769j_gpu_prepared_runs.py`. The test stages
both variants from the pinned driver and checks the returned spans,
descriptor query counts, error paths and release. Measure allocation
latency and frame pacing separately on the device.

R323 delivered 55.862 confirmed frames per second on the four Home
swipes. The R322 run measured 61.017. Sparse GMU messages cannot establish
identical clock residency for those contacts. Keep the option disabled
until a comparable device run demonstrates a benefit.

## Cache maintenance across physical runs

Set `NX769J_GPU_CACHE_RANGES=1` on 24A446 Resident IO to use
[bounded aperture lookups](../../patches/drivers/Adreno740/nx769j-zzz-ios27-cache-ranges.patch).
The GPU builder records `cache_ranges` in `gpu-build.json`. It defaults
to false and is independent of `NX769J_GPU_PREPARED_RUNS`.

For a multi-page run, `NativeAdrenoMaintainSpans` limits the request to
the current physical span, logical request, DRAM extent and remaining
part of the 64-page batch. XNU's `phystokv_range` may shorten it further.
The normal aperture fallback covers one page. Single pages keep
`phystokv`. Invalid lengths and unusable aliases fail the operation.
The selected clean, clean-and-invalidate or invalidate loop still visits
every cache line in order. Each batch keeps the issuing CPU pinned through
both barriers. The submit and retirement paths retain all mapping holds,
cache checks and fence handling.

With `NX769J_GPU_TREE` set to the prepared 24A446 tree, run
`python3 -B scripts/test_nx769j_gpu_cache_ranges.py`. It stages both
variants and exercises the target XNU translation functions with synthetic
aperture entries. A contiguous 5425-page example in one entry needs 85
lookups. The 129-page fragmented and single-page fallback cases still
need 129 each. These are host lookup counts. Compare device cache time,
producer issue and retirement, confirmed frame intervals and GPU vote
distribution under matched workloads before attributing a speedup.

## Resident display votes

The R318 24A446 image uses `--gpu-display-vote` with the R272 addon,
managed fan, PMIC observer and capped SMP profile. The default command
keeps the option off. The power owner starts the GPU worker after
attachment. Quiesce requests the floor before stopping the drivers.

| Request | GPU table level | Bandwidth index |
| --- | ---: | ---: |
| Startup or idle, 231 MHz | 1 | 1 |
| Recent producer, 578 MHz | 6 | 3 |
| Interactive, 834 MHz | 11 | 6 |

The GMU receives HFI message 30. The worker leaves AP DRV2 requests
alone. It checks the startup table, electrical and cooling state, and
observer heartbeat. A stale signal removes permission to increase the
request. At 55 C the policy caps at render, and at 60 C it requests
the floor. Thermal hysteresis applies when cooling. An indeterminate
HFI result stops requests and can leave the last state unresolved.
Check each logged request against its acknowledgement. The first
24 changes and every 32nd change are reported, along with failures
and stops. These events do not measure physical frequency or FPS.

With automatic cooling enabled, the 24A446 worker uses the three-state
observer reader. A concurrent publication allows one new sample after
10 microseconds. The worker discards an invalid sample and any second
collision. Heartbeat, temperature, voltage and fan checks still apply.

During each touch request the worker counts the acknowledged floor,
render and interactive levels. `NX769J GV` emits these counts in that
order after the request ends. `retry` counts collisions, `invalid`
counts rejected observer states, `beat` counts heartbeat holds and
`supply` counts missing electrical or fan clearance. `defer` counts
polls where the requested level differed from the acknowledged level.
The totals count samples, so different poll intervals can skew their
fractions. The desktop pacing decoder associates a summary only when
both its gesture ID and start time match a complete contact.

### Continuing a vote during a moving animation

R337 (`r337-wfi`, 24A446, kernel SHA-256
`c6e90e7b073c3220f29b70a0a8eb7443e28b2b9843c235dc9e1e3f11b5f29068`)
provides the baseline. Its four Home drags 337008 through 337011
stayed at the render pair 6/3 for all 264 polls. The 61 valid CP
samples totaled 165129663 cycles over 5485277 XO ticks, or 578.000 MHz.
The recent SID7 observations were 3637 mV. The interactive pair 11/6
requires more than 3650 mV. These drags show the voltage cap working.
The home gesture 337006 had three attempts and no armed counter.

The up gesture 337004 supplied 16 valid CP samples at 834.001 MHz.
Its last motion was at 213206247 us. At 213394616 us, vote 22 changed
from 11/6 to 6/3 at 3687 mV and 46.7 C. The compositor was still busy.
Match each `TL b` enqueue time to `TL l` by `swap`. Within each range,
take consecutive snapshots whose job counts advance by one. Divide
the CP tick delta by 19.2 and measure the later swap's end minus begin.

| Swaps in 337004 | Matched latches | Adjacent pairs | Median CP duration | Median swap duration |
| --- | ---: | ---: | ---: | ---: |
| 97–108, before the downshift | 12 | 11 | 2931.9 us | 6073 us |
| 109–143, through 650 ms after motion | 35 | 34 | 4154.5 us | 7987 us |

These are two phases of one animation. Their contents can differ.
The CP samples cover the original touch window only. Achieved memory
bandwidth and an FPS benefit from the new policy remain unverified.

The NX789J reference at `2399474` uses staged touch requests in
`hakios_dada_cpu.c` and limits ordinary downshifts in
`dada_gpu_smooth_target_speed`. NX769J uses its existing A750 table
and the 650 ms animation bound in `Nx769jDisplayVote.h`. The Resident
worker can continue an acknowledged 11/6 pair beyond the original
180 ms while two successive compositor retirement observations show
progress. Both the age and the interval between new observations must
be below 32 ms. The added CP time must be 1 to 32 ms. Reading an
unchanged snapshot keeps the original deadline.

Missing or invalid progress ends the extension. The worker cannot
start a new interactive vote in the tail. Every poll still requires
valid voltage, cooling, temperature and observer progress. A cap,
shutdown or failed exchange retains its original priority. The
650 ms limit runs from the last movement, including the first 180 ms.
The existing 250 ms render deadline still starts at retirement.

Rebuild the Resident GPU archive with the same supervised vote settings.
Run `python3 -B scripts/test_nx769j_gpu_resident_vote.py` for worker,
cutoff, shutdown and recorded-snapshot cases. On device, compare the
same gesture at matched voltage, temperature and cooling. Keep the
original `GV` and `GCLK` windows separate. A scripted extension emits
one `NX769J GTAIL` row with gesture ID, start time in microseconds,
elapsed milliseconds, polls retaining 11/6 and the last acknowledged
level at exit. An exit level of zero indicates an unresolved exchange.
Compare confirmation intervals, missing frames and CP durations through
650 ms after motion. Verify the return to the floor and the final drain.

### R338 gesture and cooling measurements

The R338 `r338-grow` kernel is `ae7eff5fadf4`. The closed 24A446
capture has SHA-256
`3887c6b907014c91881c66cac7f5f48da5e2589de5b649dc2965f15efbaad7bb`.
Run the independent phase decoder once per capture. Use a complete
chronological list of gesture IDs. The gesture plan supplies action
names only. The clock comes from the handset.

```sh
python3 -B scripts/nx769j_gpu_phases.py "$RUN/handset-cdc/cdc.raw" \
  --gestures "$RUN/handset-cdc/gestures.jsonl" \
  --ids 338002 338004 338006 338008 338009 338010 338011
python3 -B -m unittest scripts.test_nx769j_gpu_phases
```

The paired panel check recorded 30 beats in 251028 and 251029 us at
the published 120 Hz mode. The CP reference was 19.2 MHz with state 5.
`moving_fps` uses adjacent confirmed panel frames that contain movement.
Within a phase, the decoder also computes a separate rate using only
matched swaps and confirmations entirely inside its time range. The
two populations can differ. A first latch does not prove that the
corresponding pixels changed.

| ID and action | GV polls 1/6/11 | Valid jobs by CP rate | First matched latch after down (ms) | Moving FPS | GTAIL ms / polls / exit |
| --- | --- | --- | ---: | ---: | --- |
| 338002 close | 0/0/48 | 9 at 834 MHz | 353.490 after lift | Unavailable | 472 / 54 / 6 |
| 338004 up | 0/0/73 | 16 at 834 MHz | 223.758 | 115.556 | 243 / 28 / 1 |
| 338006 home | 0/0/43 | 1 at 834 MHz | 274.027 after lift | Unavailable | None |
| 338008 left | 12/0/54 | 15 at 834 MHz | 47.568 | 52.308 | None |
| 338009 right | 20/0/47 | 14 at 834 MHz | 48.365 | 61.277 | None |
| 338010 left | 39/27/0 | 2 at 231 and 14 at 578 MHz | 42.691 | 55.000 | None |
| 338011 right | 0/0/66 | 15 at 834 MHz | 44.650 | 62.500 | 246 / 28 / 6 |

The CP rates here are rounded job measurements. The acknowledged
GPU and bandwidth pairs remain 1/1, 6/3 and 11/6. The first 16
attempts can miss later transitions. There is no measured DDR rate.
The tail rows count continuing high votes beyond the touch window.
Their durations end at a policy check, which can follow the 650 ms
threshold by a polling interval. The up gesture had 25 confirmations
fully inside the continued vote, with a median 2895 us CP delta
from 26 consecutive single-job samples. Its exit at level 1 does
not identify the disqualifying condition.

#### First frame and sustained movement

On 338004 the first swap began 61.985 ms after down, occupied
151.077 ms, reached the enqueue point in another 0.004 ms and took
10.692 ms from enqueue to confirmation. The 115.556 FPS value covers
26 movement intervals after that initial wait. On 338006 the same
four measurements were 67.337, 199.393, 0.004 and 7.293 ms. Both
windows were entirely at the interactive ACK. The longest compositor
method in those windows was method 2, buffer allocation, at 47.496
and 48.219 ms. The reported completion offsets place each allocation
inside the first swap. The aggregates cannot assign either call to
that swap's thread or account for the full delay.

The four Home drags in `logs/matched-contacts.json` cover 88 moving
intervals and 182 beats, giving 58.022 FPS. Compare the following
two independent clocks. The first gap runs from a client enqueue to
the next swap begin. The second starts at the previous confirmation.

| ID | Largest gap before begin (ms) | After prior latch (ms) | Median swap duration (ms) | Median one-job CP delta (ms) |
| --- | ---: | ---: | ---: | ---: |
| 338008 | 69.543 | 59.864 | 9.803 | 2.847 |
| 338009 | 39.758 | 26.923 | 8.641 | 3.372 |
| 338010 | 30.452 | 22.121 | 10.102 | 4.381 |
| 338011 | 40.170 | 31.369 | 8.716 | 3.360 |

Each matched GAP record had zero completed GPU methods on the tracked
caller and no same-thread CPU time. A different client can still have
work in flight. In `logs/frame-cost.json`, the cumulative surface writer
drain time divided by the change in reported sequence was 6.977, 5.905,
8.292 and 5.268 ms for the first and last in-contact snapshots of the
four drags. The corresponding value on 338004 was 0.002 ms. The
snapshots bracketing the largest 338009 and 338011 gaps each added
only 5 us to the writer counter. No sampled contact delta reported
a writer timeout or a cold compile. These sparse counters overlap
other work and cannot label individual frames. The capture contains
no identified foreground application benchmark.

#### Supply and fan timing

The four Home windows had no invalid observer, stale heartbeat or
deferred polls. Their 71 floor polls matched 71 missing supply
clearances. Of those, 47 polls explicitly reported waiting for the fan.
The driver records no per-poll timestamps. The following conditional
bounds assume each interval includes at least the requested 8 ms sleep.
For k of n polls and a truncated GV duration of m ms, the lower bound
is 8k and the exclusive upper bound is m + 1 − 8(n − k). These are
bounds on sampled decisions. Actual GPU residency is unknown.

| ID | GV ms / polls | Supply polls | Fan wait polls | Modeled supply ms | Modeled fan wait ms |
| --- | ---: | ---: | ---: | --- | --- |
| 338008 | 573 / 66 | 12 | 12 | [96, 142) | [96, 142) |
| 338009 | 586 / 67 | 20 | 20 | [160, 211) | [160, 211) |
| 338010 | 576 / 66 | 39 | 15 | [312, 361) | [120, 169) |
| 338011 | 582 / 66 | 0 | 0 | 0 | 0 |

All blocked polls on 338008 or 338009 could fit after lift. On 338010
the same model leaves at least 128.468 ms of supply restriction during
contact. The 24 other supply polls span a modeled [192, 241) ms.
The reasons for those individual polls remain unresolved.

The last observed cool stop was at 102.285291 s. Periodic SID7 at
231.867236 s was 3687 mV. Touch-triggered samples at 234.587922
and 236.090384 s recorded 3637 mV at 45.9 and 45.5 C. That voltage
limits a cleared request to render. Another periodic sample at
237.041046 s was 3687 mV. At 237.210409 s the fan controller
reported level 3 using the earlier 3637 mV observation. At
237.210448 s it reported 10540 RPM over 500010 us.

The second demand log preceded the Hall result by 1120.064 ms.
`Nx769jFanDrive.h` requires a 100 ms supply wait, 500 ms of PWM settling
and a 500 ms Hall measurement. During startup `Nx769jFanAuto.inc`
sets `qualifying`, which excludes those polls from `fan_wait` in
`Nx769jKeys.cpp`. This fits the 338010 timing. Other supply checks can
produce the same result. Keep the voltage, temperature, freshness,
qualification and fault gates. The evidence supports measuring
qualification separately and splitting preparation from locked buffer
allocation before changing either policy. Even with 66 interactive
polls on 338011, a 40 ms pre-begin gap remained.

### Touch cooling

The R324 desktop sample had 113 floor and 152 interactive polls. Each
floor poll lacked supply clearance. The original log cannot attribute
every failure to a particular check. In the touch cooling build, `fan`
counts the subset seen with a valid voltage, an idle fan, a temperature
from 45 C to below 55 C and a live interactive request.

Select `NX769J_FAN_TOUCH=1` in both the GPU and keys builds alongside
automatic cooling. Two distinct, consecutive hot heartbeats can ask
the key thread for a fresh SID7 and SCPQ pair. The request expires
after 150 ms. Allow at most two extra reads in 5.5 seconds and require
at least 250 ms since the previous power sample. The normal reporting
loop keeps its original schedule. Only the existing serialized fan
controller can start the fan. It still needs two qualified samples,
a 20-second delay after a stop and a working Hall signal. A touch
request grants no GPU or fan permission on its own.

#### Completing the second power sample

The physical R346 restart predates this change. On 346108 the vote
worker observed 34 floor and 32 touch polls. All 34 floor polls lacked
clearance and reported a fan wait. On 346109 the counts were 41 floor
and 26 touch, with 13 fan waits. The `supply` counter includes any
supervised poll without clearance. It cannot identify low voltage by
itself.

The normal samples at 231.805 and 236.998 s bracketed a 3936 mV
supplemental read at 235.493 s. These gaps were below 6.5 s. The first
touch window ended at 235.674 s, leaving 181 ms for a second read that
required at least 250 ms. The first qualified Hall result after the
swipes began was 10671 RPM at 238.120 s. The 28 remaining floor polls
on 346109 overlap the expected startup and Hall measurement interval.
The log cannot assign a cause to each of those polls.

An active touch can begin a pair. During an animation the GPU worker
can request completion only while the last compositor retirement is
less than 250 ms old and the last movement is less than 650 ms old.
The [key sampler](../keys/README.md) rechecks demand and supply. No
boost is allowed during startup qualification, including a temperature
dip below 45 C with zero published RPM. The original 180 ms touch
request, animation vote rules, GMU bandwidth table and voltage limits
are unchanged.

Rebuild keys and GPU together. Run the worker and controller checks
with `python3 -B scripts/test_nx769j_gpu_resident_vote.py` and
`python3 -B scripts/test_nx769j_gpu_cooling.py`. These host cases
establish the admission rules. A runtime comparison requires the same
gestures, the actual Hall window, supply clearance and confirmed
display intervals.

#### Ending render demand on handoff close

After R350b, the resident voter distinguishes a temporarily busy
producer snapshot from a terminal display handoff. A confirmed close
clears the cached render timestamp on the next policy poll. The voter
also checks for closure before committing a pending transition. This
ends the 250 ms render hold and prevents a stale animation from
extending the touch vote or requesting a second hot sample. A current
touch still qualifies under the original 180 ms, supply, temperature
and Hall rules. No operation cancels an already submitted HFI exchange.

The presenter and the voter share the private
`nx769j_producer_closed` query. Use the paired archives. The host
voter test covers closure during contact, after lift, on a late
snapshot and during transition acquisition. The R350b hardware record
predates this change.

#### Identifying the submitting task

The 24A446 Resident DIRECT build selects the presenter task patch with
`NX769J_GOP_CLIENT_CLOSE=1`. It follows the optional BO prefix patch
and works with that patch disabled. Check `presenter_task` in
`gpu-build.json`. The other profiles keep their original behavior.

After consuming and clearing the pending owner PID, the submitting
thread checks the boot-time compositor task and the open handoff. A
job carries one Boolean in existing padding. Retirement checks that
Boolean, the original PID and the terminal state. It never looks up the
retiring thread's task. Conversion, replay, suppressed and dropped jobs
cannot update the producer clock. The CP receipt path remains separate
so a closing display can still prove conversion retirement.

The BO, method and swap counters also check the caller's task. A reused
PID cannot count as the compositor. The isolated arm64e job layout has
size 0x2a18, with the Boolean at 0x21c9 and `vm_next` still at 0x21d0.
Rebuild the GPU archive and use the matching resident presenter. Check
the actual pinned sources and the host counter fixture from the board
checkout.

```sh
NX769J_GPU_TREE="$tree" python3 -B scripts/test_nx769j_gpu_presenter_task.py -v
python3 -B scripts/test_nx769j_gpu_methods.py -v
```

With `nx769j-gpu-diag=1`, job counters read process names through a 64-byte
buffer. Exact names remain separate, poster-family processes aggregate as
`Poster`, and non-empty unmatched processes aggregate as `unknown`. Empty
names remain unclassified. This keeps `WidgetRenderer_Default` observable and
distinguishes wallpaper work from other unclassified clients.

## 24A446 inherited clocks

`nx769j-gpu-ro=1` selects a single read-only survey after all seven XNU
cores report ready. `observer/GpuPowerObserve.h` and `GpuReadPolicy.h` come
from houji-lonzzi `99beb109d66d24d3a1780901cb8958ec3fb24b06` under
`kernel/overlay/iokit/Kernel/houji-ufs-root`. The board checks the ABL
register ranges at packaging and checks the live CX, MX and GFX ARC tables
against [both AOP images](../../docs/official-power-firmware.md) before MMIO.

The `NX769J GPU gates` stage is 1 for disabled CFG AHB, 2 for unavailable
CX, 3 for stopped clocks, 4 after reading GR0 and 5 for invalid reads.
Use the valid mask, not an unread zero. The 13 allowed reads exclude GX,
GMU and SMMU context banks. No clocks, domains or streams are changed.
Even stage 4 is not a rendering result. GOP still uses the CPU.

Check one complete SQE, GMU, AQE and ZAP set with
`python scripts/nx769j_gpu_firmware.py DIRECTORY`. See the
[stock comparison](../../docs/official-vendor-drivers.md) for release IDs.
Only the separate memory preparation step consumes the shared GMU file.

## 24A446 GMU memory preparation

Set `NX769J_GMU_IMAGE` to the absolute path of `gmu_gen70900.bin` on the
build host. The RAM profile uses `nx769j-gmu-plan=1`, `nx769j-gpu-cx=1` and
`nx769j-bcl=1`. Use `nx769j-gpu-ro=1` instead of the CX flag to keep
memory preparation without clock writes. Omit the plan flag and unset
the variable with the read-only mode to build the clock survey alone. Keep the file and generated header out of Git. The
builder accepts only a regular 78588-byte image matching both manifests.
No SQE, AQE or ZAP binary is included by this path.

The ABL check uses the GMU `reg` window at `0x03d68000` and resolves the
SMMU phandle at packaging. The GPU user, LPAC, secure and GMU streams must
be 0, 1, 2 and 5 with zero masks. See the [stock binding](../../docs/official-gmu-smmu.md).

After an ARC match, the kernel rechecks the file and builds a disposable
CPU image of a fresh GMU address space. The 104 firmware pages precede
18 HFI, 16 log, one VRB and four trace pages. VRB word 2 points to the
trace header. Queue storage starts after the last kernel reservation. All 17 rings must fit. External data goes to its
backing extent. [TCM staging](../../docs/official-gmu-tcm.md) verifies
the three payloads and preserves the seven-word DTCM gap. Expect
`GPU GMU tcm=0 words=119,10,6 dst=1b400,1d3e6,1d3f7 written=0`. A successful CDC record
reads `GPU GMU plan=0 ext=77808 tcm=540 queues=17 first=60002350 last=60012350 mapped=0`.
The values describe an inactive image. No live IOVA, ASID, context bank,
DMA mapping, GMU reset, firmware execution or rendering follows. The
SMP worker keeps the audited allocation throughout a deferred CX request
and the stream survey. It releases the private image after the survey,
on lost topology or after twelve reports without the full prerequisites.

`GmuTables.h` builds a private three-level tree from the physical
addresses of 143 backing pages and six table pages. The [cold binding](../../docs/official-gmu-runtime.md)
checks the descriptors, payloads and headers, translates each CPU page again
and retains the root and five GMU register values in private memory. Expect
`GPU GMU tables=0 pages=143 pt=6 ias=39 oas=36 mapped=0`. The device
never receives a table address. HFI, log, VRB and trace descriptors use Normal NC.
After audit, [GmuCache.h](observer/GmuCache.h) checks the two disjoint,
page-aligned spans. The worker checks `CTR_EL0` for 64-byte lines and
cleans backing then tables to the point of coherency with a `dsb sy`
before, between and after the two loops. Expect `GPU GMU clean=1 line=64
held=1 mapped=0` and a later `GPU GMU released private=1 mapped=0`.
This covers initial CPU writes only. Live DMA still needs explicit ownership,
consistent memory attributes and queue synchronization in both directions.

Run `python -B scripts/test_nx769j_gmu_layout.py` and
`python -B scripts/test_nx769j_gpu_runtime.py` with the local image in
`.cache/gpu-firmware/` for the layout and cold binding fixtures.

## 24A446 supervised CX preparation

`nx769j-gpu-cx=1` replaces `nx769j-gpu-ro=1` in the RAM development
image. Never combine these flags. Restore the latter for no GPU writes.
The worker waits for all seven timer and IPI bits. It requires the complete
ARC tables, a live EPSS governor and five fresh TSENS groups below 70 C.
With BCL enabled, the first report can precede valid measurements.
After the private table walk the worker waits up to 12 eligible reports
for the governor to admit CX. `CX deferred` and `CX skipped` do not issue
a request. It accepts only the [run 25 cold state](../../docs/EARLY-CDC.md#d94ap-ram-run-25).

`CxPrepare.h` uses the 20F66 board sequence without the old driver ABI.
All retention bits are already set. Clear only collapse at GPUCC `0x9108`,
wait up to 2 ms for `0x9168`, then request AHB `0x911c` and the SMMU
vote `0x7000`. Allow 500 us for vote readback. The latter must run. AHB
can read zero as on this handset in 20F66. Never write GCC, SMMU, GX, GMU
or PLL registers. Recheck the live value before each change. A failure
stops the sequence without retrying or dropping a shared vote.

The first `GPU gates` line describes inherited state. `GPU CX status=0`
requires the five GR0 reads, the measured ID triple, and no global fault.
Mask `0x1f7f` omits the unused GMU clock. A mismatch is not permission to
program page tables. This step does not initialize a queue or supply Metal.

### GMU stream and context survey

With CX and GMU staging selected, the [ownership reader](observer/GmuOwnership.h)
requires a successful cold request and the exact run 26 GR0 including
`sCR0=0x2f0406`. It reads only 24 SMR and S2CR pairs and 22 SCTLRs,
twice. Between groups it checks CX, AHB, the vote, the governor and GR0.
No stream, TTBR or context register is written. `SMMU scan=0` means both
passes agreed and the cold paths were idle. Values 1 through 5 indicate
geometry, read, change, busy and lost prerequisites. Slot or CB 255 means
no candidate. A candidate gives no authority to change the live routing.

On a stable inactive scan, `SMMU retained` reports nonzero invalid SMRs
and disabled SCTLRs in CB2 through CB21. Each mask uses hardware indices.
`all` and `any` are the bitwise AND and OR across the respective full set,
including zero entries. A uniform nonzero value still blocks selection.
This uses the same 140 reads and does not change the ownership policy.

A retained snapshot includes five `SMMU controls` rows. Each lists four
SCTLR values starting at `first` in hardware order. The milestone reader
checks all five rows against the scan and summary. Compare by bank across
boots. A change in a disabled control does not identify its owner or give
the GMU permission to map it.

Compare the [stock allocation order](../../docs/official-gmu-smmu.md)
and [UEFI modules](../../docs/official-uefi-comparison.md). Keep CB0 and
CB1 for graphics. A masked match can already include SID 5.

## 20F66 staged driver

Adreno 750 (`qcom,adreno-43051401`, gen7_9_1) bring-up on SM8650. The code runs in the kernel because the minimal UEFI
firmware has none of the vendor clock, RPMh or SCM drivers that houji's handoff path relies on.

- `GpuPower.cpp`: staged and gated, enabled with the boot-arg `nx769j-gpu=<mode>`. The boot-arg is unset by default.

  | Mode | Adds |
  |---|---|
  | 1 | Read the GCC and GPUCC state, the GPU SMMU and RBBM_STATUS |
  | 2 | `gcc_gpu_cfg_ahb_clk` |
  | 3 | CX GDSC plus the AHB and SMMU vote clocks |
  | 4 | The GMU's own 4K SMMU context (stream 5) |
  | 5 | GMU clock tree read; command DB turned into HFI tables |
  | 6 | GPLL0 votes, gpucc PLL0 and PLL1, hub 200 MHz, GMU 260 MHz |
  | 7 | GMU cold start and HFI startup |
  | 8 | HFI perf vote and OOB GPU_SET (GX on) |
  | 9 | `GpuCommand.cpp`: the GPU SMMU context, SQE, hw_init, ring 0, CP_INIT and one CP_MEM_WRITE |
  | 10 | `GpuCommand.cpp`: the zap shader through TrustZone, then CP_SET_SECURE_MODE 0 (`nx769j-gpu-zap=0` skips it) |
  | 11 | `GpuPublish.cpp`: the NativeAdrenoPublish user-client service and the IOAcceleratorES/AGXAccelerator for Metal and Turnip |

  It is a port of UniXNU-sheng `package/GpuPowerProbe.cpp` (2d4b58b7, SM8550 / A740). Linux runs both GPUs through the same
  a740-family GMU and HFI code.
- `GpuPowerBoard.h`: the SM8650 GCC and GPUCC facts. They match SM8550 except for three values:
  - the CX GDSC hw_ctrl register (0x9168);
  - the PLL0/PLL1 L and alpha values;
  - the GMU clock (260 MHz).
- `ShengGmuVotes.c`: sheng's HFI vote builder. Its inputs are generated.
- `GpuCommand.cpp`: mode 9, the command processor. It sets up the GPU's own SMMU context (bank 0, ASID 2, streams 0 and 1),
  copies `gen70900_sqe.fw` without its first dword, runs the A750 branches of Linux v6.16 `hw_init` (global clock gating with
  the P2S handshake, `RB_CMP_DBG_ECO_CNTL` bit 19, `TPL1_DBG_ECO_CNTL1` 0xc0700), starts ring 0 with the power-up list and
  CP_INIT, then has the GPU write 0x05e9a750 into a scratch page. Completion is polled; no interrupt is attached.
- `GpuBridge.h`: the accessors `GpuPower.cpp` hands to `GpuCommand.cpp` after the GMU cold start.

### Guarded indirect transfer

Set `nx769j-gpu=11 nx769j-gpu-ib=1` to run two small jobs before service publication.
The test uses the pinned `NativeAdrenoUserClient` core on the kernel VM. Each pass allocates
a single 4 KiB BO, maps it at `GpuClientVaStart`, and submits a `CP_MEM_WRITE` indirect buffer
through the normal framed ring. It writes a 16 x 16 gradient at byte 2048. The blue channel changes
on the second pass to detect stale data at the reused address.

The CPU publishes the BO before submission and acquires it after a successful 200 ms fence wait.
Each `ib` result must have `correct 256 untouched 0 wrong 0 guard_changed 0`. The test unmaps
and frees each completed BO, then requires `close 0 live 0`. A failed submit or wait leaves the
mapping owned by the kernel client and stops publication. This transfer exercises the command
processor, buffer lifetime and fence handling. Shader execution, user page tables, IOServiceOpen
and Metal presentation each need separate tests.

`scripts/build-nx769j-gpu.py` does the following:

- Generates the GMU registers, the RSC/PDC setup, the OPP and BCM tables and the firmware arrays from
  `.cache/adreno-source` (Linux v6.16) and `.cache/gpu-firmware` (stock vendor/firmware). Both are pinned in
  `scripts/data/nx769j-adreno-inputs.json` and not committed.
- Compiles the needed Adreno740, AdrenoFirmware, ArmSmmu4K, AdrenoPM4 and Sm8650Platform sources from the UniXNU-sm8650-common SoC feed and the UniXNU catalog.
  The NX769J kit builder stages Adreno740 in `build/adreno740/nx769j-src`.
  It maps 21 GPU pages (0x15000 bytes) for the 85,360-byte Gen70900 SQE
  payload after stripping the four-byte header. The 77,824-byte A740
  allocation fails the size check before CP initialization.

- `GpuCommand.cpp` mode 10 loads the signed zap shader through the SCM PAS calls and leaves CP secure mode off.
- `GpuPublish.cpp` mode 11 publishes UniXNU's `NativeAdrenoPublish` service and a self-defined `IOAcceleratorES`/`AGXAccelerator`
  (`MetalPluginName NativeAdrenoMetal`), since this kernelcache has no IOGPUFamily. Turnip and the Metal plugin open it.
- `GpuKernelStubs.cpp` answers the few sheng/driver symbols this board does not have (GOP hand-off, log export, DCVS) with "not available".
- `execReport()` prints the live GPU/ring/SMMU state every heartbeat; `nx769j-gpu-nocgc=1` leaves clock gating at reset (a bring-up switch).

The GPU userland (iOS 16 Turnip, the `NativeAdrenoMetal` plugin, `vktest`, `mtltest`) is built on a Mac by
`scripts/build-nx769j-metal.sh` and packed by `scripts/make-nx769j-gpu-addon.py`; see `third_party/data-a-live`.

## Standalone Vulkan probe for iOS 16.5 (20F66)

The mode 11 kernel uses Adreno740 `c6cb924f630e3ce5e173192e29b132400fe9f828`.
Build Turnip in a separate UniXNU checkout at `b04f131da9151182dbb26ce4e638fa8acc2933ac`.
Its 26 Mesa patches target `85fda3b36405bcaea8bffc64aa4f2651dc90770d`.
Use the kernel build's `tree/build/nx769j-gpu/adreno740/NativeAdrenoABI.h` to verify the user client ABI.

In that checkout, prepare `.cache/mesa-work` at the pinned revision with the ordered `patches` in
`scripts/data/adreno-compiler-inputs.json`. Install `scripts/requirements-adreno-compiler.txt` into
`.cache/mesa-venv`. The build also needs the iPhoneOS SDK, Ninja, glslangValidator and Bison 3.7 or later.
Set `BOARD` to this board checkout, `KERNEL_ABI` to the kernel's header, `SIGNED_DIR` to an output directory,
and `TRUST_IN` to the 20F66 payload trust bundle. Run on macOS from the matched UniXNU checkout.

```sh
cmp "$KERNEL_ABI" drivers/Adreno740/NativeAdrenoABI.h
git apply "$BOARD/patches/unixnu/turnip-ios16-target.patch"
python3 scripts/build-turnip-darwin.py --target ios16 --configure-only
ninja -C build/mesa-tu-ios16 src/freedreno/vulkan/libvulkan_freedreno.dylib
bash "$BOARD/scripts/build-nx769j-vktest.sh" .cache/mesa-work/include "$SIGNED_DIR"
cp build/mesa-tu-ios16/src/freedreno/vulkan/libvulkan_freedreno.dylib "$SIGNED_DIR/"
codesign -f -s - --pagesize 4096 "$SIGNED_DIR/libvulkan_freedreno.dylib"
python3 "$BOARD/scripts/make-nx769j-gpu-addon.py" "$TRUST_IN" kernel.macho.gpuaddon kernel.macho.trustcache --vktest-only "$SIGNED_DIR"
```

The payload uses `sheng-gpu-addon=1`, a `GpuAddon` memory-map entry and `data-persist=0`.
Use `pandora_gpu_metal=1` for Turnip's default `IOAcceleratorES` service. The optional
`--direct` build selects `NativeAdrenoGpuPublished` with type 0 instead. Both load
`/System/Library/Extensions/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib`.
The Vulkan-only addon has no Metal executable. Its plist requests a one-shot job as `mobile`;
file lookup alone does not establish registration or execution. On the diagnostic build,
check `NX769J GPU job:` for fixed-name opens and `VKTEST: start` for client entry.

### Guarded readback

The board client fills its 64 KiB allocation with `0xa5a5a5a5` and flushes the mapping before each
transfer or compute test. It waits for the fence and invalidates the mapping before reading. Part 2 expects
4,096 fill words and four update words at byte offset 32,768. Part 4 expects 4,096 shader outputs.
The remaining words must retain the canary, including the gap between the two transfer regions.

| CDC field | Meaning |
| --- | --- |
| `correct` | Target words with the expected value (4,100 for transfer, 4,096 for compute) |
| `untouched` | Target words still containing the canary |
| `wrong` | Target words containing another value |
| `guard_changed` | Words modified outside the requested output regions |

A clean readback has zero in the last three fields. On failure the client prints the byte offset,
expected value and observed value of the first mismatch. A submit, wait or invalidate error stops the client
before the next stage reuses its resources. See [the Arcturus comparison](../../docs/ARCTURUS-GRAPHICS.md).

### Earlier standalone image (before bundle placement)

The standalone probe booted from slot A with RAM Data on iOS 16.5. The full 96 MiB `boot_a` readback
matched SHA-256 `cc5c1c69d5aecf7fb5dcf5729d75422c5e8ff9e92dc1346390d006ba79104594`.
XNU loaded three external trust modules and APFS logged the OwnerData mount. The final GPU heartbeat
in the 986,919-byte CDC capture reported stage `fc` and zero client opens at 165.37 seconds.
This capture did not establish client launch, `dlopen` or Vulkan submission.
Local artifacts are `out/gpu-turnip-20f66/boot.cdc` and `out/gpu-turnip-20f66/verified.json`.

The diagnostic kernel prints `NX769J GPU addon:` before starting launchd. Data stage 4 indicates that
XNU verified the writable APFS mount. For a fresh seed, the three entries should add up across `written`
and `same`, with `failed 0`. A lookup errno of 0 means the kernel resolved that exact path. Compare the
source plist under `/private/var/ngpu/daemons` with its mounted path in `/System/Library/LaunchDaemons`.
The stage-5 mount check now uses `org.unixnu.nx769j.vktest.plist` instead of the old probe label. `VKTEST: start` is the first client-side checkpoint.

### December 13 guarded A750 transfer and launch trace

The 96 MiB A-slot image at `out/gpu-ib-20261213/` reached the iOS 16.5 lock screen. The complete
`boot_a` readback matched `2e7b340cccedcaad9e90f40b4f99852e9e74d811a66a70690c7f3005d97b1509`.
The GPT, `misc`, `devinfo` and `boot_b` were compared with the saved baseline. No Android data,
userdata, GPT or B-slot partition was written. The payload kept `data-persist=0` and mounted
OwnerData from RAM.

The kernel client submitted two guarded 16 x 16 indirect transfers. Fences 4 and 5 retired;
each pass read back 256 expected pixels with `untouched 0 wrong 0 guard_changed 0`. Reusing
the GPU address with a changed blue channel passed, and the client closed with `live 0`.

The final heartbeat had `RBBM_STATUS 00000001`, `rptr/wptr 9b/9b` and raw SMMU FSR `0x400`.
The pinned Adreno740 `NativeAdrenoGpuContext::endFault()` masks `0x600` as context-format
fields before testing fault bits. Therefore `0x400` is the AArch64 context format, not a bus
fault. `scripts/nx769j-cp-fault.py` now follows this rule, decodes full Type-7 PM4 headers,
and self-tests the observed heartbeat plus real fault cases.

The kernel's built-in `checkCpSwitch()` already creates a process VM, maps its NOP buffer,
submits through that table, reads TTBR0 back, restores the kernel table and destroys the VM.
`GpuPublish.cpp` now reports the existing aperture, five step statuses, fence and ASID
lifecycle counters. Boot with `sheng-gpu-ttbr=2` to force the CP table-switch path and require
all five steps to return zero, a retired fence, and zero live VMs. This kernel-side proof is
not an `IOServiceOpen` or user-process Vulkan submission.

On this earlier image the addon did not start `vktest`: launchd opened its `launchd.plist`, but the trace saw
no open of `org.unixnu.nx769j.vktest.plist`, no executable entry and no GPU client open. File
lookup in the mounted addon only proves the files exist. Later diagnostic launches are not evidence that
the iOS 16.5 registry discovered this plist.
The CDC capture is `out/gpu-ib-20261213/device/boot.cdc`; the verified lock-screen image is
`out/gpu-ib-20261213/device/panel.png`.

### December 13 addon diagnostics

Revision `9aeac21` booted the guarded client package on slot A. The 96 MiB readback matched
`65fd719a98233d152bc1edabd348db068c2e4d7629d7e0307b50e8c6241a4e71`.
The local capture directory is `out/gpu-hardware-20261213/`. `boot.cdc` contains 930,333 bytes.
`late.cdc` adds 155,233 bytes. The verified `panel.png` shows the 1116 x 2480 iOS lock screen.

- APFS mounted the OS, SystemCryptex and RAM OwnerData. All three files were written. Both plist
  paths, the executable and the dylib resolved with errno 0 before launchd started.
- The CP wrote `05e9a750`. The idle ring reached fence 3 with FSR `0x400`. The client counters
  were still zero at 498.80 seconds. Neither capture contained `VKTEST:`. Path lookup leaves
  job discovery, execution and library loading unconfirmed.
- Both HID services opened. The Goodix 9916R recorded no contacts or resets in the boot capture.
  Two injected key edges preceded the HID open. Three key sampling faults and a 1,172 ms worst
  interval need investigation. The battery scan found no consistent voltage pair in 180 peripherals.

## NX769J Vulkan readback on 20F66 (2026-12-13)

`GpuPublish.cpp` disables write combining for native system BOs before attaching the submitter.
Only `nx769j-gpu-wc=1` opts in. `nx769j-gpu-diag=1` reports cache operations and the first
stalled fence. `nx769j-gpu-ccu=0` omits both CCU invalidations for comparison only.

The WC comparison held the kernel (`f3fdff1838d9d729f2cd16b8e774f84b0fdb4512ebc6befded745b375ec77082`),
CCU=1, PMGR=4, TTBR=2, Turnip, client and RAM OwnerData fixed. Run
`python scripts/nx769j-capture-report.py out/cdc-wd-20261213/<run>/boot.cdc` on each local capture.

| Run | Transfer (4,100 words) | Image clear / compute | Triangle | RPTR/WPTR | VM created/closed |
| --- | --- | --- | --- | --- | --- |
| `vk-wc/wc0-repeat` | correct, guards intact | 4,096 / 4,096 correct | 2,016 green, 2,080 black | `1c3/1c3` | 3/3 |
| `vk-wc/wc1` | correct, 144 guard words changed | 4,096 / 4,096 correct | fence 10 timeout | `1a4/1c3` | 3/2 |

WC=1 first changed byte 21,952 from `a5a5a5a5` to zero. Both IB remaining counts were zero.
The `0x584`-byte IB head was unavailable (`e00002c7`). The ring pointer does not identify a
failing instruction. Earlier CCU comparisons both failed at fence 7. These runs establish a
working BO policy for the probe, not the cache attributes of every mapping.

`vk-default/auto` repeated all five stages without a WC argument. The driver reported
`wc-enabled 0 system-wc 0`, 7 waits, 0 timeouts, 2/2 clients, 3/3 VMs and 110 maintenance calls
covering 60,992 KiB. The old diagnostic library lookup failed with errno 2; the real client
opened the bundle library successfully. No Metal client or display-compositor test ran.

| Local artifact | SHA-256 |
| --- | --- |
| `vk-default/kernel.macho` | `cd570dc103f6a302a8a11d2561f07646c614200aadae04ee1de91e574b4d673e` |
| `vk-default/auto/boot.img` and full `boot_a` readback | `0d10086cf288101b221e92e91f9aadffadc3ca40ba3d116d8ea4ffda37e47866` |
| `vk-default/auto/boot.cdc` | `6b6f6e97f99af4d93917a955daa3f412199a2dffbac7ed96ff6edaaef051b8a6` |

Following [UniXNU's GPU guide](https://github.com/UniXNU/LLM-Docs/blob/f4385a3a222e8a4018b65b0d0b40a9aeddc87959/en/m2v/GPU_DEVELOPMENT_GUIDE.md),
measure client readback, IOSurface output and panel delivery separately. Do not transfer sheng
clock or frame-rate targets to this board.

## Standalone Metal blit on 20F66 (2026-12-13)

Use the pinned inputs listed in `scripts/build-nx769j-metal.sh` on macOS. The default `full`
test requires Apple MetalToolchain. To test the public Metal buffer API without compiling MSL:

```sh
NX769J_METAL_PROBE=blit bash scripts/build-nx769j-metal.sh "$UNIXNU"
python3 scripts/nx769j-metal-output-chain.py --out .cache/gpu-user/out
python3 scripts/make-nx769j-gpu-addon.py "$OWNER_TRUST" test.addon test.trustcache
python3 scripts/nx769j-metal-addon-manifest.py --addon test.addon
```

Use a clean metal2vulkan checkout. LLVM 19 needs `nocapture` for the two AIR fixtures. The
recipe translates the attribute on stdin and checks the smoke shaders with `spirv-val`.
The plugin hides internal Rust v0 symbols. The packer checks all product hashes, includes the
resource seal and verifies the reconstructed bundle after signing Turnip. Use the paired addon
and trust cache. The measured 64 MiB FAT had 2,471,936 bytes free after removing debug symbols
with `xcrun strip -S` on a copy of the linked kernel **before** the 20F66 prelink. Preserve
local PMGR symbols and check the prelinked method table. Do not strip the prelinked image.

The default client list is `vktest,mtltest`. The diagnostic launch runs `vktest` in place of
bluetoothd for this boot. It starts `bin/mtltest` after Vulkan. This package has no launchd
plist. The daemon lookup returned errno 2 as expected. All eight addon files were written.
`MTLCreateSystemDefaultDevice()` returned `NativeBridgeMetalDevice` on Turnip Adreno 750.
The client filled 16 KiB at offset 4096, copied it to offset 32768 in a second 64 KiB shared
buffer and checked every byte of both buffers after command completion.

| Check | Device result |
| --- | --- |
| Vulkan | Five stages passed, 2016 green and 2080 black pixels |
| Metal blit | 16384 bytes, zero fill, copy or guard errors, spawn and exit 0 |
| GPU heartbeat | 4/4 clients closed, 5/5 VMs destroyed, 25 waits, 0 timeouts, 16 unowned waits, fence 0xc |
| Boot | OS, SystemCryptex and RAM OwnerData mounted, 8 CPUs available, 4 DVFS domains reported |
| Input and display | No physical key or touch events. Two synthetic edges delivered. backboardd created 1125 x 2436 surfaces. No panel capture. |
| CDC | 792779 bytes, 21 watchdog acknowledgements, no observed panic, returned to 9008 by request |

Local evidence: `out/cdc-wd-20261213/metal/final/auto/`. Eight QEMU entry checks and the full
96 MiB boot_a readback matched `061f84cd1fdbd5efed32b7dec7320a03c270b4c16b5b7f7a42b689e2a9a60b2f`.
`boot.cdc` SHA-256: `a2e772e776311c6a4cb31aab907f941df88e44ee0c16444029817394a2c9b650`.
The device logged six unanswered capability queries, including `gpuCoreCount` and
`maxComputeThreadgroupMemory`. Blit does not validate those answers, Metal shader dispatch,
IOSurface rendering, compositor use or presentation. Keep the compositor off the client list.

## Metal AIR and IOSurface on 20F66 (2026-12-13)

Set `NX769J_METAL_PROBE=air` in the blit recipe. This mode uses the already loaded AdrenoMetal
bridge and its embedded `runtime_examples` fixture. It does not require the Apple MSL compiler.
The blit runs first. The client then translates `scale_and_offset`, `colored_vertex` and
`colored_fragment` through metal2vulkan. It checks the following results after completion:

| Stage | Device result |
| --- | --- |
| Compute | All 4096 floats matched `3*i+2`. Both 256-byte guards stayed intact. |
| Private BGRA8 | 64 x 64, 256-byte rows. 2016 green, 2080 black, 0 wrong. |
| Shared BGRA8 IOSurface | 1125 x 2436, 4608-byte rows. 2016 green, 2738484 black, 0 wrong. All 108 padding bytes per row stayed intact. |

The large surface matches the observed backboardd layout. The pass clears the full target and
uses a 64 x 64 viewport. The CPU checks every pixel and padding byte under a read lock. This is
one process reading its own work, not a panel capture or a full-screen triangle benchmark.

The first run completed compute and the private draw. System Policy denied `mtltest` an open of
`IOSurfaceRootUserClient`, before surface submission. The child exited with wait status `0x100`.
The next run changed only the signed `mtltest` among the seven build products and regenerated the
addon and trust cache. `air`, `xproc`, `stream` and `full` sign for the surface user client. `vktest` and
`blit` still use only `AGXDeviceUserClient`. No system policy or kernel change was needed.

On retry, SweetSurface created surface 3, `MTLAIR: PASS compute private surface` preceded child
status 0, and Vulkan also passed. The next GPU sample showed 12 submits, 26 IBs, fence 0xf,
4/4 clients closed and 5/5 VMs destroyed. Of 29 waits, 17 used `observeFence` with no live job.
The timeout count and last refused fence were zero. The issued/completed fields are timeout
snapshots in `NativeAdrenoSubmit.cpp`, not totals. CDC recorded 22 watchdog acknowledgements,
no panic and a requested return to 9008. OS, SystemCryptex and RAM OwnerData mounted. Eight CPUs
and four DVFS domains reported. There were no physical key edges or contacts in this capture.

Both images passed the eight QEMU entry tests and full boot_a readback. Local evidence under
`out/cdc-wd-20261213/` includes `auto/verified.json`, `auto/boot.cdc`, `auto/trial.log` and `qemu.log`:

| Directory | boot_a SHA-256 | CDC SHA-256 |
| --- | --- | --- |
| `metal-air` (denied) | `c2deef17808095f4ea959e7e378e0dc8cf07350869e1933679a48f12af9a9100` | `a649f77c015d16a7f553d7a6da326c184f3e046e84b22ad2e1ac74421fddb207` |
| `metal-air-surface` (passed) | `7956e782b6862251d4e053e82f1cccd1285938d1c5b2359c43740b8b6e50fcd9` | `e1d351fe78b934f9e2a0fb3f1d596ef99d30361d277e0e5fa9c13350ee6dd650` |

The [upstream review](https://github.com/UniXNU/LLM-Docs/blob/f4385a3a222e8a4018b65b0d0b40a9aeddc87959/en/m2v/GPU_DEVELOPMENT_GUIDE.md#3-second-pass-source-review-focus-areas)
distinguishes surface seed changes from GPU writes. The following test covers cross-process reuse. AIR loading does not exercise Apple metallib containers. The client
list still excludes backboardd and SpringBoard. Test actual panel delivery separately.

Replay a single raw capture with `python3 scripts/nx769j-milestone.py PATH/boot.cdc` or
`python3 scripts/nx769j-capture-report.py PATH/boot.cdc`. The blit and AIR verdicts both require
a clean `mtltest` exit. The failed control reports a matched blit readback but a nonzero child
status and a separate AIR surface failure. An earlier blit-only image cannot pass AIR. The
report joins the observed same-PID memory-status pair and inline container-cache text, then
checks the exact A750 class and all counters. Keep the original capture for review.

## Cross-process Metal reads on 20F66 (2026-12-13)

Set `NX769J_METAL_PROBE=xproc` in the blit recipe. Keep the two default clients. The signed
`mtltest` runs blit and AIR first. It retains the green BGRA surface and spawns the same
executable as a reader with the surface ID. SweetSurface selector 4 serves `IOSurfaceLookup`.
The reader creates one shader-read texture and its own queue. Each side waits for GPU
completion before signalling the other over a socket pair. Each signal has a 12 second limit.

The writer clears to black and draws a blue, red and then green triangle. The reader runs
`invert_texels` on the top-left 64 x 64 pixels and copies the private RGBA result back.
It also blits the entire BGRA source and checks its CPU mapping under a read-only lock
after GPU completion. Both 4608-byte row layouts must keep all 108 padding bytes intact.
No CPU writes follow the AIR initialization. This test covers serialized ID lookup and
one persistent Metal texture. It does not identify which internal image layout the bridge
selected or test concurrent presentation, Mach port transfer or GPU generation tracking.

On NX769J, writer 157 and reader 176 shared surface 3. The initial and all three observed
seeds were 1. Every shader, blit, CPU and padding mismatch count was zero. Both processes
exited successfully. The next heartbeat reported 6/6 clients closed, 7/7 VMs destroyed,
63 fence waits and zero timeouts. The first Vulkan run passed. Another Vulkan launch began
before capture ended, so the aggregate Vulkan verdict is partial. No panel or input test ran.

The OS, SystemCryptex and RAM OwnerData mounted. Eight CPUs and four DVFS domains reported.
The capture contains 19 watchdog ACKs and no observed panic. CDC requested EDL and the
host confirmed 9008 at the same USB location. All eight QEMU entry tests passed. Only the
GPU addon and trust cache changed inside the FAT. The full 96 MiB readback matched.

Local evidence under `out/cdc-wd-20261213/metal-xproc/` includes `qemu.log`, `auto/verified.json`,
`auto/trial.log` and `auto/boot.cdc`.

| Artifact | SHA-256 |
| --- | --- |
| boot_a | `99773f43face33979ae48c73c6a5e3b7bd25e90229afa68398b4982de6442003` |
| CDC | `9a31be3cd47dbe751085628028b022ecd4a71d5e71b097a9978387c6ef15b42f` |

## Sustained shader reads and Mach import on 20F66

Set `NX769J_METAL_PROBE=stream` in the same recipe. Keep the existing kernel, RAM Data
and `vktest,mtltest` clients. Check the signed addon and run the QEMU entry tests before
collecting a complete CDC run. The three-frame `xproc` control runs first. Two new readers
then use the same surface, first by ID and then by Mach send right. Each reader imports one
shader-read texture. The Mach path uses `IOSurfaceCreateMachPort`, preserves the other
registered task ports and requires an empty third slot. The writer restores its ports
after spawn. The reader clears its inherited slot, calls `IOSurfaceLookupFromMachPort`
and drops the send right before use. The numeric ID only checks identity on this path.

Each exchange waits for GPU completion on both sides. A ten second alarm bounds the
commit and wait in each process. The writer draws 32 different triangles with red values
1 through 32, green 90 and blue 165. The reader runs `invert_texels` and copies only its
private 64 x 64 output to a shared buffer. There is no CPU lock or direct blit of the
source in either stream. Every output pixel is checked against an independent reference.
The inverted red sample at the origin must step from `fe` to `df` without repeats.
The earlier control caught a 1/255 intensity mistake in the first build because both
its full blit and its CPU comparison disagreed at all 2016 triangle pixels. The second
build exposed a typo in the stream reference: green 90 inverts to 165, not 170. The
third build computes each expected channel separately. The host checked all 35 colors
before the device run.

[UniXNU LLM-Docs](https://github.com/UniXNU/LLM-Docs/blob/f4385a3a222e8a4018b65b0d0b40a9aeddc87959/m2v/GPU_DEVELOPMENT_GUIDE.md)
explains why an unchanged CPU seed alone cannot establish a valid cached GPU copy.
`MTLWORK` samples changed bridge counters before and after import and at the first and
last reads. These deltas are process-wide. No delta does not prove a direct alias.
This probe tests serialized visibility, not concurrent access, the newer generation ABI,
Apple metallib loading, system composition or panel scanout.

### Stream hardware result (20F66, d1964d4)

Replay `out/cdc-wd-20261213/metal-stream-v3/auto/boot.cdc` with
`scripts/nx769j-milestone.py`. Writer 92 and control reader 175 used surface 3.
Readers 179 (ID) and 190 (Mach) each imported once, kept seed 1 and matched
131072 pixels over 32 frames. Both returned the exact red sequence `fe` through
`df`. All three readers and the launcher reported zero status. The previous two
runs fail replay. A standalone `xproc` capture remains partial for streams.

The four packaging reports passed 15, 10, 5 and 7 checks. Eight QEMU entry cases
passed. FAT had 2455552 bytes free. The full 96 MiB readback matched the candidate.
The capture contained 21 watchdog ACKs. Requested EDL returned to the same USB
location. The run did not test watchdog expiry, screenshots, the two gauge scan
checkpoints or key presses. The console still reported a denied `AGXDeviceUserClient`
open for `backboardd`.

| Artifact | SHA-256 |
| --- | --- |
| Previous boot_a backup | `232c5287256f032a78d305c76bdc4ecafb067146712e099d9e517a5570b41d96` |
| boot_a and readback | `5f10d78c24f75cb82afb16d5f0149f16954e2e487851adb04fb534d1d8753cdd` |
| GPU addon | `11dbae7ba306e74606daa772eed0504c1b9da3f1df9c32898c031bf5b9a76431` |
| Trust cache | `5dbe93dfa31a5c1690007cc151aa920caed118724c30d40541cd0b27837b8546` |
| CDC (798485 bytes) | `7ada60ed136078004b7838785d247aacfd695ae1bb3fd8cca631c37f6854028d` |

### System QuartzCore shader replay

Build with `NX769J_METAL_PROBE=quartz` using the stream inputs and the default
`vktest,mtltest` clients. After the stream controls, the client calls the same
part 9 replay as the full data-a-live test. The device loads
`/System/Library/Frameworks/QuartzCore.framework/default.metallib` at runtime.
No MetalToolchain or copy of this file is needed on the build host.

Collect the `MTLQC` records through the launcher status. The replay requires both
`fixed_vert_lph_spc` and `fixed_frag_lph_cph`. It uses 4 vertex and 58 fragment
constants from the captured fixtures. Each indexed quad targets two BGRA8 attachments
with writes disabled on the second. The first is cleared blue. Red fill, captured
black fill and white over red ASTC must each match all 4096 pixels within three
levels per channel. The readback buffer is poisoned before every submission.
The lightweight client bounds the replay with a 30 second alarm. These offscreen
checks leave the system compositor and display policy unchanged.

Replay each `auto/boot.cdc` under `out/cdc-wd-20261213` with
`python -X utf8 scripts/nx769j-milestone.py PATH`. Check `gpu QuartzCore`:

| Run | Result | Observation |
| --- | --- | --- |
| `metal-stream-v3` | PARTIAL | No system shader replay in this build. |
| `metal-quartz` | FAIL | Red covered 3104 pixels. The other 992 stayed blue. |
| `metal-quartz-v2` | PASS | Red, black and ASTC each matched 4096 pixels. Both stream readers passed and the launcher exited zero. |

The captured vertices follow the perimeter. The first index list shared edge
1-2 instead of diagonal 0-2. `scripts/test_nx769j_metal_quartz.py` reproduces
992 holes and 1056 double hits. With indices `0,1,2,2,3,0` each pixel centre
is covered exactly once. The library (1014208 bytes, 141 functions), shader
constants and colour tolerances did not change.

The second run passed 37 product checks and eight QEMU entry tests. Its full
96 MiB `boot_a` readback matched the candidate. The separate CRC-checked
1116 x 2480 frame showed boot logs. The console had not recorded a swap when
capture stopped. Neither this image nor a successful offscreen test establishes
that backboardd used the GPU. The host requested EDL and saw 9008 at USB 1-2.2.

| Local artifact (`metal-quartz-v2/`) | SHA-256 |
| --- | --- |
| `auto/before/boot_a.img` | `bd5808744af834ebc8c84a63a089bf68ead24b81b9f4152ed1b60d407d6fac1e` |
| `auto/after/boot_a.img` | `bb456ad5fee8bdb85a6fa8a58b62b68e2b25b0f77fec128fe4eb95019b1b6890` |
| `auto/boot.cdc` | `caaefade047cae326cd5ba717c5df95fc0621e9074d36e0240314a0ca45b5220` |
| `auto/screen.png` | `c336f4440a32f3cd129ab5264249fe287d53ea69bfd706e4e3f9e1acfc04f996` |

## System client control (20F66)

`metal-backboard-control` added `backboardd` to the addon client list. It
kept the same kernel, signed executables and trust cache. Eleven standalone
rounds passed, including the three QuartzCore draws. CDC also recorded
`IOUC AGXDeviceUserClient failed MACF in process pid 55, backboardd`.
The CRC-checked frame showed the lock screen after 16 distinct swaps. The
framebuffer still copies on the CPU. A client list, an accelerator service
and aggregate job counts do not prove compositor access or GPU presentation.

Follow the evidence split in [UniXNU LLM-Docs](https://github.com/UniXNU/LLM-Docs/tree/f4385a3a222e8a4018b65b0d0b40a9aeddc87959):
check discovery, client open, process-owned submission and retirement, then
surface presentation and visible output separately. The sheng A740 and
macOS bundle contracts are not 20F66 ABI definitions.

With `nx769j-gpu-diag=1`, `NX769J GPU jobs` reports accepted submissions,
completed retirements and recovery drops for `backboardd`, `SpringBoard`,
`vktest` and `mtltest`. Each stage includes its last PID and fence. Recovery
that drops a guilty job or runs a NOP does not count as successful work.
These counters cover the native submitter only. Zero jobs do not establish
whether a process discovered the plugin, and positive jobs still need a
separate link to the surface presented on the panel.

| Local artifact (`metal-backboard-control/auto/`) | SHA-256 |
| --- | --- |
| `after/boot_a.img` | `64179f2615424a5a41090bcb2283bca00d5bc0cfbe264826901bbf73b466aa26` |
| `boot.cdc` | `650885e37c38872a78ad8cb381d49829e5c2ea84793c86eb4f0aa23925aa3f0f` |
| `screen.png` | `21bec93bb8dc22d6517384131bdf731a34086df49179da3d0120aa64f1f2d7f5` |

## Panel-owner control (20F66)

Replay `out/cdc-wd-20261213/panel-owner/auto/boot.cdc` with the adjacent
`screen.cdcshot` via `scripts/nx769j-milestone.py --sidecar`. The console
alone ends at 40 Vulkan and 1450 Metal retirements. The last counters between
validated RGB records are 44/44 and 1595/1595, with no drops. Neither
backboardd nor SpringBoard submitted a native job. The backboardd MACF denial
persists despite eleven successful probe rounds and a visible home screen.
A job owner is not a presented surface. No system GPU acceleration is claimed.

## Four-client Quartz trial on 20F66

On macOS, use the signed products from `scripts/build-nx769j-metal.sh` and
an owner trust bundle without a previous GPU module. Run from the board root.

```sh
python3 scripts/make-nx769j-gpu-addon.py "$TRUST_IN" system.addon system.trustcache --system-clients
python3 scripts/nx769j-metal-addon-manifest.py --addon system.addon --require-compositor
```

`--system-clients` selects the Sheng service-scoped `*` policy for NativeMetal V2 clients.
It is mutually exclusive with `--clients` and `--vktest-only`. The default
remains `vktest,mtltest`. The checker exits nonzero for a missing file,
malformed archive or inconsistent manifest. `--require-compositor` also
requires both system names. This checks the plugin list only. Verify
IOKit open results, completed GPU jobs and displayed surfaces separately.

The [two matched boots](../../docs/SM8650-BRINGUP.md) each had one completed
SpringBoard job. IOKit denied the backboardd open on both boots. Repacking
the original signed Quartz products with `--system-clients` on macOS
reproduced the tested addon and trust cache byte for byte.

## Reference port results (not this build)

The following tests were reported by `UniXNU-NX769J` at `841a86ace1caa36c0528fbf6133df36acc41b516`.


On the device Turnip enumerates the Adreno 750 and client connections work. **Image clear and compute dispatch render
correctly** (`vktest` part 3 and part 4, 0 of 4096 words wrong). Two failures were reported at that revision:

- **Graphics draw hangs** (`vktest` part 5). The submit succeeds but the fence never signals: the CP runs the draw and
  wedges at the colour-cache (CCU) flush in the submit epilogue (`execReport`: `RBBM_STATUS 00800005`, GPU busy, `cp-int` bit 0).
  Compute does not touch the CCU and completes. This is the blocker for GPU desktop composition, which is Metal render passes.
  The `hwInit` here matches the sheng A740 reference, so the difference is the A750 (gen7_9_1) CCU/cache behaviour.
- **Buffer fill/update returns wrong data** (`vktest` part 2): the fence signals but the CPU reads a wrong pattern, a data or
  cache-coherency problem distinct from the part 5 hang.

### Accelerator discovery on 20F66

The houji accelerator records `MetalPluginName` lookups before client
creation (lonzzi/UniXNU-houji, 99beb10). The pinned Adreno740 accelerator
uses all three string overloads of `copyProperty`. NX769J keeps the board's
existing IOAcceleratorES provider and records both plugin property names for
the same four owners as the job counters when `nx769j-gpu-diag=1`.

Read `NX769J GPU discovery` together with `NX769J GPU jobs` and the IOKit
open result. `name` and `class` count direct property queries. Bulk registry
reads can miss both counters. `plugin` counts driver returns for type 0x4147.
`created` counts successful returns with a client. IOKit still checks that
client before giving the caller a connection. `status` is the most recent
plugin driver result. `other` and `type` show the count and last type of
other requests. A zero status without a request has no meaning. Counts are
sampled independently. Require a completed job from the system process and
a matching presented surface before crediting GPU composition.

### Graphics hang: ruled out

Narrowed by elimination against houji (same SM8650 / Adreno 750, which reaches GPU composition through a vendor UEFI handoff). None of these is the cause:

| Lead | Test | Result |
| --- | --- | --- |
| Clock gating | `nx769j-gpu-nocgc=1` (clocks always on) | every submit hangs, even the clear/compute that pass; CGC must stay on |
| GBIF bus interface | write `GBIF_QSB_SIDE`/`GBIF_CX_CONFIG` from the kernel | wedges the bus; GBIF is firmware/GMU owned |
| Missing hwInit registers | compare with houji `GpuGen7Table.h` | every shared register matches |
| Ring submit epilogue | diff `NativeAdrenoRing` | `CCU_INVALIDATE_DEPTH`/`COLOR` fence sequence is byte-identical to houji |
| Memory-path clocks | read the GCC branches | `gcc_gpu_memnoc_gfx` and `gcc_ddrss_gpu_axi` are both voted on |
| GPU voltage/frequency | vote the highest OPP (`nx769j-gpu-perf`) | part 5 still hangs |

The reference identified GMU-managed HFI startup state as a possible difference from houji.
The register comparison does not establish a cause.

Clock gating must stay on: `nx769j-gpu-nocgc=1` makes even the image clear and compute hang. The reference results are in that repository's
`docs/DEVICE-EVIDENCE.md` (`gpu1`..`gpu3`, and the `gpu11`..`gpu16` user-path runs). That test did not show GPU composition.
