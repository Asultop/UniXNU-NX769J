# Resident GPU buffer allocation timing

## R376 scoped physical comparisons

The optional [0017 overlay](../patches/drivers/Adreno740/main-9bf91609/0017-submit-pair.patch)
uses `NX769J_GPU_ALIAS_PROOF=1` together with `NX769J_GPU_IMPORT_ALIAS=1`.
The old submission path compared the same physical segments during alias
closure and again when checking for a prior publish. One stack object
can reuse the last complete equality result between these two operations
while the same GPU lock protects both prepared imports. The check repeats
eligibility, object, descriptor, span storage, count and size checks.
The publish pass still checks the requested range, direction and earlier
successful operation. No result persists into acquisition or a later
submission. A miss takes the full comparison path.

In the host fixture the two full-range aliases with 5,425 segments
required 5,425 comparisons instead of 16,275. Across 1,080 transactions
the control and candidate produced the same 4,149,427 physical operations
including final cleanup. Fifteen same-slot remaps and nine publish
failures exercised invalidation. The fragmented pair took 27.052 µs
against 37.214 µs in the software model. Different backings took
28.189 µs against 27.152 µs. A contiguous alias took 0.893 µs against
0.859 µs. The handset samples report bytes and hits without individual
segment counts. These host timings cannot predict handset frame rate.

## R369 GPU page-table lookups

The private [ArmSmmu4K overlay](../package/gpu/ArmSmmu4K-same-list.patch)
can reuse a resolved parent path in one 2 MiB window. Exclusive map setup
and the two same-list unmap passes each start with an empty cache. The
arena gate protects stable table pages. Every hit rechecks each parent
descriptor and fails on a mismatch. Capacity retry, publication, leaf
checks, TLB maintenance and reference release retain their original
order. The UFS build uses its own unchanged kit.

For 20,992 scattered pages, the software fixture reduced map lookups from
84,462 to 658 and unmap lookups from 126,446 to 740. The corresponding
descriptor reads stayed at 105,329 and 147,313. Host medians fell from
784.711 to 483.061 µs and 978.915 to 521.659 µs. Aligned 2 MiB blocks
cost 31.129 µs to map against 27.021 µs before. The [tests](../scripts/test_nx769j_gpu_same_list.py)
cover capacity retry and parent changes. These figures exclude device
cache latency and cannot predict UI frame rate.

## R368 single table decision

The experiment adapted a single physical table from Qvanise
`09117101` and Zorn `690d13d0` to fully wired 4 KiB system allocations
with identical logical and backing extents. Host metadata for an 82 MiB
allocation fell from 1,007,616 to 503,808 bytes. R367 and R368 both
validated every page. Each of the three comparable presenter M2 samples
reported 20,992 spans. Total setup took 38.924, 36.816 and 73.366 ms on
R367 and 36.249, 37.662 and 28.616 ms on R368. Wiring dominates the
variance. The extra 82 MiB object during the first horizontal contact
belongs to the other client group.

R368 lost 3.085 confirmed fps and added four long intervals against
R367. Retain the R367 dual tables. The saved R368 patch and receipt
remain available in the private comparison directory. This decision
uses the measured desktop outcome. A single pair cannot isolate the
cause of every late frame.

## R366 and R367 prepared spans

`NX769J_GPU_SYSTEM_SPANS=1` selects
[overlay 0014](../patches/drivers/Adreno740/main-9bf91609/0014-system-spans.patch)
on the 24A446 arm64e mainline driver. The R367 digest starts with
`9542cd93709f`. Keep the historical `NX769J_GPU_PREPARED_RUNS` off.
The two methods use different driver sources and allocation layouts.

A fresh cached system BO of at least 256 KiB can build its logical and
backing tables before acquiring the dispatch lock. The normal 4 KiB
walk verifies every physical segment and the checked CPU routine cleans
the entire zero fill in bounded batches. Adoption requires the exact
call object, descriptor, byte counts, CPU granule, address width and
cache policy. Publication, budget checks, page ownership and deferred
free retain their normal ordering. Grants, imports and 16 KiB CPU
pages keep their existing paths.

R367 discards incomplete metadata before retrying a failed allocation,
walk or maintenance operation under the lock. A rejected handoff never
publishes a partial table. The [95 cases](../package/tests/Nx769jPreparedSpans.cpp)
include metadata failures, failed cleanup retries, pressure, changed
widths, unrelated descriptors and a copied offer. The 82 MiB scattered
case made 20,992 descriptor queries instead of 41,984. It retained the
full 85,983,232-byte clean. Host calls cannot measure cache latency.

For a new GPU archive set `NX769J_GPU_TREE` and
`NX769J_MAINLINE_GPU_OUT` to the selected tree and output. Run
`NX769J_DRIVER_SANITIZERS=1 python3 -B -m unittest scripts.test_nx769j_gpu_mainline`.
The receipt lists the applied patches, ABI and `system_spans`. A future
handset comparison needs the new [M2 and GCPU observations](NX769J-DISPLAY-DIRECT-AUDIT.md#r367-producer-timing).

## Mainline scoped maintenance

`NX769J_GPU_PRIVATE_BO=1` tracks CPU exposure for the full system allocation.
The [first overlay](../patches/drivers/Adreno740/main-9bf91609/0005-private-submit.patch)
ends the private state before returning the first mapping token. A cached
view can persist after a lease has closed. Mapping, unmapping and the
original completion path retain their synchronization. R356 also enabled
`NX769J_GPU_LINES8` inside the original bounded cache batch.

R357 enabled `NX769J_GPU_IMPORT_ALIAS=1`. Its [physical comparison](../package/gpu/Nx769jImportAlias.h)
is local to each scoped job. The [measured contact comparison](NX769J-DISPLAY-DIRECT-AUDIT.md#r356-and-r357-motion)
keeps the GPU retirement and direct scanout clocks separate.

The [ninth overlay](../patches/drivers/Adreno740/main-9bf91609/0009-private-retire.patch)
adds `NX769J_GPU_PRIVATE_RETIRE=1`, which requires the private allocation
tracker. A successful scoped fence on a never-exposed private system BO
may defer CPU cache acquisition. A later CPU mapping must complete the
entire acquisition first. On failure the token stays empty. Explicit job
holds, replay, dropped jobs, diagnostic readers, uncertain aliases and
non-4 KiB CPU pages use normal acquisition. The unmap operation and job
reference release remain mandatory. The [software CP fixture](../package/tests/Nx769jPrivateRetire.inc)
covers 36 method and mode combinations, including a failed acquisition
followed by a retry, CPU exposure during a job and slot reuse.

## R353 mapping attribute checks

R352 selected native BO write-combine 0 at 34.676027 s. Its trusted
submit path still iterated every mapping on every submission. Only
non-system write-combined memory with physical spans can reassert a
pmap attribute. System descriptors hold their cache mode in the memory
entry. The [VM patch](../patches/drivers/Adreno740/nx769j-zzz-ios27-wc-walk.patch)
starts each attachment with no eligible mappings. After taking a
device reference, a non-system write-combined object permanently enables
the original walk until a fresh attachment. The device reference blocks
cache-mode changes. An unsuccessful map can leave the walk enabled.
The fast return follows the null result, attachment and poison checks.

The normal submission barriers, initial IB audits, maintenance, job
ownership and fence waits are unchanged. The [host fixture](../scripts/test_nx769j_gpu_wc_walk.py)
runs the staged VM, memory and table code against a software SMMU. Two
attachments skipped 2,000 empty walks. Ten fallback slot visits covered
a live WC mapping, error propagation and removal. GCC ASan and UBSan
reported no error. The 24A446 range option selects this patch and
[cache unrolling](NX769J-DISPLAY-DIRECT-AUDIT.md) together.

```sh
NX769J_GPU_TREE="$TREE" CXXFLAGS="-fsanitize=address,undefined -fno-sanitize-recover=all -no-pie" \
    python3 -B -m unittest scripts.test_nx769j_gpu_wc_walk
```

## R350b first UPL on a fresh 82 MiB buffer

The selected 24A446 R272 image uses `NX769J_GPU_BO_PREFIX=1` and
`--gpu-bo-walk 1`. The option is off by default. Compile the memory
descriptor, VM pageout, GPU and both display archives from one source
set. The stock 64 MiB UPL limit and the normal 18 MiB second request
remain unchanged.

The driver selects only a new cached system allocation made before the
GPU lock for the current presenter. Both the PID and retained task must
match. The [scope](../package/gpu/Nx769jBoWire.inc) covers exactly one
prepare call on one descriptor and one thread. Concurrent and recursive
requests use the original path. IOKit checks the named entry, offsets,
direction, size and flags. It passes the addresses of its UPL result,
page list and count through the original named-entry request. The VM
claim checks all three identities and can succeed only once.

The [selection predicate](../package/gpu/Nx769jBoPrefix.inc) runs under
the original object lock. It requires an internal, fresh, nonpurgeable
object with no resident or wired pages, shadow, copy, pager, access block
or special cache attributes. It rejects requests with extra flags,
including no-zero-fill. The check also requires the free-page count to
cover the normal free target and 20,992 additional pages. This is an
observation. Concurrent allocations can still cause a wait.

The original empty helper allocates and zeroes exactly 16,384 pages.
It retains the original accounting and error cleanup. The whole-object
resident-list shortcut is never used on a prefix. The last 4,608 pages
still use the regular VM path. IOKit retains its original abort and
release logic if the second UPL fails. Publication requires successful
preparation, cache maintenance and the original driver validation. No
mapping, process memory or old object is retained for another client.

The existing BO `fl` word carries the path in bits 9 and 10.
Bit 8 remains reserved. A zero field has no positive path evidence.
Value 1 means IOKit armed the scope and VM kept the generic path.
Value 2 means the empty helper was selected for that offered descriptor.
Neither value replaces the separate adoption and success checks. Failed
preparation can fall back under the lock and produce no prefix evidence.

### Verification

Use the prepared 24A446 tree for `NX769J_GPU_TREE` and the patched XNU
tree for `NX769J_XNU_WORK`. Run the linked verifier on the same build.

```sh
NX769J_DRIVER_SANITIZERS=1 python3 -B -m unittest scripts.test_nx769j_gpu_bo_prefix
python3 -B scripts/test_nx769j_gpu_wire_empty.py -v
python3 -B -m unittest scripts.test_nx769j_gpu_bo_clean.BatchClean.test_prefix_does_not_change_cache_or_lifetime
```

The scope fixture covers mismatched pointer identities, task and PID
reuse, competing threads, nested prepares, all 32 flag bit changes and
page pressure. The unchanged XNU helper and caller fragments ran 13
allocation, wait and cleanup scenarios with modeled VM primitives.
The staged driver passed 168 cache and lifetime cases. The
[linked instruction check](../scripts/verify-nx769j-bo-prefix-linked.py)
exercised 10 GPU cases, one IOKit handoff and 23 VM cases on R350b.
Its boundary is the first zero-fill call with synthetic state.

R350 was the host-only build before the fan freshness correction.
The R350b test used the same GPU and VM code. Its GPU receipt
records the option and its object receipt binds both include hashes.
The R342 investigation below describes the earlier unmodified VM path.

### R350b handset observations

Two 82 MiB peaks carried `fl=1214`, selecting the empty prefix and
confirming both table adoption and batch cleaning. The smaller peaks
were untagged. All 17 reported tables were adopted and all six peaks
passed their counter and timing checks in `logs/bo-audit.json`.

| Window | KiB | Wire µs | Clean µs | Total µs |
| --- | ---: | ---: | ---: | ---: |
| 350004 | 83,968 | 55,255 | 7,322 | 63,206 |
| 350006 | 83,968 | 25,266 | 4,366 | 29,977 |
| 350008 | 5,192 | 1,436 | 259 | 1,750 |
| 350009 | 1,484 | 419 | 80 | 534 |
| 350010 | 5,192 | 1,427 | 253 | 1,727 |
| 350011 | 676 | 420 | 75 | 545 |

The two large intervals fall on opposite sides of the R349 observations.
They establish actual selection and successful completion. They do not
show a consistent latency gain. No large peak fell inside the four Home
contacts. The first touch-to-latch interval of 99.346 ms still requires
separate investigation.

Use `scripts/nx769j_gpu_bo_audit.py` on a closed 24A446 handset capture.
The script checks the sibling `record.json`, the recorded byte count and
one DarwinBoot lease before processing `cdc.raw`. It prints JSON and never
opens a device. The optional `--ids` list limits the output to scripted
gesture IDs. Each capture has its own ID space.

```powershell
$run = 'D:\Unixnu-build\out\r341-alloc'
$env:NX769J_R341_CDC = "$run\handset-cdc"
python -B scripts/nx769j_gpu_bo_audit.py "$run\handset-cdc\cdc.raw" --walk 1
python -B scripts/test_nx769j_gpu_bo_audit.py -v
```

Use the candidate's recorded `gpu_bo_walk` and `cmdline` to select
`--walk`. The flag checks consistency and cannot change the device.

| Mode | Driver behavior |
| --- | --- |
| Absent or 0 | Original system BO walk. No BO timing rows. |
| 1 | Time the phases and allow the wired span table from the current call. |
| 2 | Time the phases with the original walk. |

R346 used the original walk. Its capture cannot verify adoption from
an audit that requests `--walk 1`. R348 explicitly selects mode 1.
The physical image checker requires the 16 GiB flags, the physical
transport symbols, an orderly shutdown hook, the UFS final fence and
the managed GPU vote. Mode 2 remains limited to the RAM shadow.
Keep the digest and gesture IDs with each comparison.

The R349 first segment contained two 83,968 KiB peaks with flag 190,
20,992 pages and a successful cached span adoption. Window 349002
reported 33.045 ms for wiring and 4.035 ms for cleaning. A separate
physical contact had ID zero, 37.004 ms of wiring and 4.192 ms of
cleaning. Keep that observation outside the scripted window join.
The 81-second CDC gap later in the run precludes whole-run accounting.

The experiment uses pinned Adreno740 revision
`c6cb924f630e3ce5e173192e29b132400fe9f828`. Leave the earlier
`NX769J_GPU_PREPARED_RUNS` switch disabled during this comparison.
The new path moves the normal span table allocation into the existing
prepare call. Its pages remain wired. Only an exact clean of the same
cached descriptor with the same size and attribute can supply the table.
The GPU lock still covers address-width validation and ownership. Imports,
write-combined memory, explicit contiguous requests, object retirement
and the original device and mapping holds retain their existing paths.

## What the records measure

The performance worker records a vote sample before polling the method
meter. GV and GM start and end at slightly different instants. The parser
checks overlap and allows for the independent truncation of each elapsed
millisecond counter. It requires a complete BO interval inside both windows.

| Record | Interpretation |
| --- | --- |
| GV | The three ACK bins count floor, render and touch polls. Fan holds are a subset of supply holds. No bin measures clock residency. |
| GM | `p=1` counts compositor methods. The optional `p=0` row shares the same start, duration and drop counter. The lifetime group combines methods 2 and 4. |
| BO | One longest sampled compositor allocation per window. The sample includes requests of at least 256 KiB and smaller allocations taking at least 2 ms through dispatch. |
| TL b and TL l | A client swap and a confirmation can share an enqueue timestamp. Their interval only establishes temporal overlap with the allocation. |

The BO start and all durations use device microseconds. `kib` describes the
request, `sp` counts resulting physical spans, `q` counts preparation queries
and `rc` is the hexadecimal method result. `n` records adopted tables over
all measured allocations in this window. The flags and durations describe
the single peak. The seven fields in `t` have this order.

| Position | Stage | Scope |
| ---: | --- | --- |
| 1 | limit | Read the client limit under the GPU lock. |
| 2 | create | Create the system descriptor. If no prepared descriptor was offered, this includes the failed preparation attempt. |
| 3 | wire | Run the descriptor's `prepare()` method. |
| 4 | clean | Check length, prepare optional span metadata, query physical segments and clean CPU cache lines. |
| 5 | lock | Enter the GPU lock again after preparation. |
| 6 | dispatch | Dispatch the allocation under the lock and update bookkeeping. |
| 7 | discard | Leave the lock and release unused preparation resources. |

The whole duration `dt` can exceed the sum of seven truncated intervals by
0–6 µs. The flag bits in decimal are 1 for write-combined, 2 for accepted
prepared pages, 4 for full preclean, 8 for an offered descriptor, 16 for
staging the span table, 32 for adopting it and 64 for a contiguous request.
The separate clean patch adds bit 128 for successful batch maintenance
and adoption of the peak's table. For a successful adoption the span count
is positive and no greater than
the preparation query count. The latter cannot exceed the 4 KiB page count.

The parser keeps conflicting echoes, invalid flags and impossible counter
relationships out of the totals. A dropped method, a missing compositor or
vote window, or an out-of-window allocation leaves a gap. A window with no
qualifying allocation may lack a BO row. Zero has no scripted gesture
identity. The code excludes those records from cross-window joins.

A compatible GM method 2 interval can enclose the peak after clock
rounding. There is no shared call ID or caller-thread ID. The meter and
the BO sampler each attempt the accounting lock independently. A peak
alone cannot identify which thread stalled a swap, characterize all
allocations or show an improvement over another boot.

The CLI returns 0 for consistent samples, 1 for failed or partial
observations and 2 for an invalid capture or command line.

## Tracing the wire interval

In the R341 staged `NativeAdrenoMemory.cpp`, `systemDescriptor` records
`made` immediately after `inTaskWithOptions` and `wired` immediately after
`prepare()`. The span walk and CPU cache maintenance occur later. In
the selected 24A446 XNU tree, follow these paths.

1. `iokit/Kernel/IOBufferMemoryDescriptor.cpp` lines 304–318 and 414–455
   choose pageable backing. `iokit/Kernel/IOMemoryDescriptor.cpp` lines
   625–661 create the named entry.
2. `IOGeneralMemoryDescriptor::prepare` at lines 5030–5067 calls
   `wireVirtual`. Lines 4493–4528 prepare UPL bookkeeping. Lines 4633–4664
   bound each request to `MAX_UPL_SIZE_BYTES`, 64 MiB on this profile,
   and call `memory_object_iopl_request`.
3. `osfmk/vm/memory_object.c` line 1320 enters `vm_object_iopl_request`.
   In `osfmk/vm/vm_pageout.c` lines 8893–8945, a full, empty, unshadowed
   VM object can take the dedicated wiring path. A partial-object UPL
   takes the general path. A single aggregate duration cannot identify
   the VM operation that took the most time.
4. The empty-object loop in `vm_pageout.c` lines 8526–8575 grabs each
   page, can wait under memory pressure, inserts and wires it and performs
   the required zero fill. Ordinary BO preparation supplies no
   `kIODirectionPrepareNoZeroFill` flag. Page-grab time, page waits,
   zero fill and scheduler delays all contribute to elapsed wire time.

The board keeps the VM zero-fill and cache maintenance contracts. Confirm
the active inner path and measure elapsed and thread CPU time separately
before changing the allocator.

## R341 device evidence

R341 used `nx-bo-walk=1` and `prepared_runs=false` on 24A446. The
47,516,799-byte closed CDC file contains seven matched GM and GV windows.
Six carry BO peaks. All 21 measured allocations adopted their prepared
table. Every peak has `fl=62` and `rc=0`. R341 predates the batch clean
patch. No window reports a dropped method. Timings below are microseconds.

| Gesture | Peak KiB | Elapsed | Create | Wire | Clean | Lock | Dispatch | Adopted / measured |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 341002 | 83,968 | 50,857 | 146 | 35,185 | 15,287 | 0 | 234 | 1/1 |
| 341004 | 2,048 | 2,528 | 148 | 1,332 | 387 | 0 | 8 | 1/1 |
| 341006 | 83,968 | 53,436 | 131 | 36,869 | 15,520 | 595 | 307 | 4/4 |
| 341008 | — | — | — | — | — | — | — | No BO row |
| 341009 | 83,968 | 54,095 | 130 | 38,567 | 15,159 | 0 | 235 | 8/8 |
| 341010 | 5,192 | 2,548 | 35 | 1,555 | 941 | 0 | 14 | 3/3 |
| 341011 | 676 | 1,983 | 161 | 1,074 | 206 | 0 | 18 | 4/4 |

The three 82 MiB peaks each reported 20,992 preparation queries and
20,992 physical spans. Each span covers one 4 KiB page. Wire and clean
together occupied 98.04–99.32% of each allocation. Two peaks fell inside
the first observed swap with a matched confirmation, in 341002 and 341006.
In 341009 the peak ended before that swap began. In 341010 and 341011 the
other clients reported method 2 maxima of 71,973 and 77,223 µs. The BO
rows describe the compositor alone.

For an 82 MiB single VM object, the fixed implementation requests 64 MiB
then 18 MiB. The source walk below establishes those sizes. The capture
has no per-UPL records, page-wait counters or zero-fill timers.

| R341 artifact | SHA-256 |
| --- | --- |
| boot_a readback | `25d5ee0f1a1ed5ee04c6a27f984b32ca7664b9c61093d58aef2ad7796f07029f` |
| vendor_boot_a readback | `18b4e2de50f65b512750d6e7d23664ce9d143f94a317d9dd32e2785b4feb0c64` |
| cdc.raw | `41ee0f8dc4c4b603b765befa7b5caaacbecaa74a91d9fac61742e6a213ddaadb` |
| BO phases patch | `c017392007e6b907c7fd9806c66f52ca10fd186fe06687829f0cefaffa058d41` |

## Batch clean experiment

The GPU builder applies `nx769j-zzzzzzzzzzzzzzzzzzzz-ios27-bo-clean.patch`
after the phases patch. Rebuild the GPU archive in a fresh output directory.
Only mode 1 can batch a clean. The original descriptor must remain wired
and cached. All physical addresses must fit the sampled GPU output width
and the DRAM aperture. Each reported segment must cover a single page.
The walker defers the first clean until the complete table passes those
checks. An ineligible segment sends the prefix through the original
per-segment calls before the regular walk continues. A failed clean
invalidates the tentative table. The ordinary dispatch can only publish
after a new successful walk and cache maintenance. The ownership bitmap,
CPU leases, GPU retirement and TLB unmap requirements remain in place.

Read `fl=190` as a successful batched clean and adoption. A successful
`fl=62` peak used the individual segment path. Bit 128 applies to the
peak only. The adopted count in `n` includes both cases. A failed attempt
cannot set bit 128. Preserve the default of zero, or use mode 2 to
measure the original walk.

Set `NX769J_GPU_TREE` to the selected build tree and run
`python3 -B scripts/test_nx769j_gpu_bo_clean.py -v`. This host fixture
executes the staged memory code and replaces privileged instructions
in the actual span walker with ordered checks. It covers 162 cases,
including first-page, last-page, handoff and temporary alias failures.

| 82 MiB model, 64-byte cache lines | Mode 0 or 2 | Mode 1 |
| --- | ---: | ---: |
| Bytes cleaned | 85,983,232 | 85,983,232 |
| Physical queries | 20,992 | 20,992 |
| DC CVAC operations | 1,343,488 | 1,343,488 |
| Outer maintenance calls | 20,992 | 1 |
| Preemption-disabled intervals | 20,992 | 328 |
| DSB SY operations | 41,984 | 656 |

The existing walker keeps both barriers on the issuing CPU and caps
each interval at 64 pages. The model establishes coverage and ordering.
The interval and barrier counts above come from host instrumentation.

## R342 device comparison

The two saved reports are `r341-alloc/logs/bo-audit.json` and
`r342-pack/logs/bo-audit.json` under `D:\Unixnu-build\out`. Both 24A446
captures used the same boot arguments, `nx-bo-walk=1`, the R272 Metal
profile, the range walker and `prepared_runs=false`. R342 included the
batch clean patch and HFSX shadow packing. Allocation sizes and ACK
levels can differ even for the same scripted actions.

R342 closed with a matching 47,667,282-byte receipt and an orderly
shutdown. Seven GV and GM windows matched. All six reported allocation
peaks carried `fl=190`, `rc=0` and a full page-by-page span table.
The counters show adoption of 35 of 35 measured tables. Only the six
peaks report which clean path ran. Window 342008 had no BO sample.

| Gesture | Action | Peak KiB | Elapsed µs | Wire µs | Clean µs | Dispatch µs | Adopted / measured |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 342002 | close | 83,968 | 39,365 | 34,832 | 4,163 | 240 | 3/3 |
| 342004 | up | 83,968 | 39,197 | 34,886 | 3,901 | 236 | 2/2 |
| 342006 | home | 83,968 | 39,794 | 35,398 | 4,032 | 233 | 4/4 |
| 342008 | left | — | — | — | — | — | No BO row |
| 342009 | right | 8,720 | 3,925 | 3,382 | 483 | 21 | 21/21 |
| 342010 | left | 5,192 | 2,086 | 1,625 | 264 | 26 | 2/2 |
| 342011 | right | 676 | 1,714 | 931 | 42 | 6 | 3/3 |

Each 82 MiB peak had 20,992 physical queries and 20,992 spans in both
runs. The three R342 peaks fell inside the first observed swaps with
matched confirmations. Dispatch under the GPU lock occupied 233–240 µs.
The following pairs also match on action, contact sample count and ACK
bins. Differences are R342 minus R341.

| Window pair | Contact samples | ACK polls | Clean ms | Clean change | Allocation ms | Allocation change |
| --- | ---: | --- | --- | ---: | --- | ---: |
| 341002 / 342002 | 34 | 49 render | 15.287 → 4.163 | −72.77% | 50.857 → 39.365 | −22.60% |
| 341006 / 342006 | 27 | 43 touch | 15.520 → 4.032 | −74.02% | 53.436 → 39.794 | −25.53% |

Across three same-size peaks per boot, median clean time fell from
15.287 to 4.032 ms, a 73.62% decrease. Median allocation time fell
from 53.436 to 39.365 ms, a 26.33% decrease. These medians also include
341009 (right) and 342004 (up), which lack same-action 82 MiB peers.
This comparison covers observed peaks. The concurrent HFSX change and
the small sample limit causal conclusions about overall UI timing.

The final sampled queue showed 1,544 swaps, 1,544 retirements and zero
timeouts. Shutdown reported GPU parked with 3,199 issued and 3,199
hardware completions. The UFS stop row reported state `0xe57`, drain
and idle both set, and no transfer, sync or hardware errors.

### Bounds and next measurement

The batch path requires the exact current cacheable system descriptor,
at least 256 KiB, a valid GPU output width, full pages in DRAM and a
single unmerged page per query. The first ineligible segment triggers
ordered cleaning of the deferred prefix and restores per-segment handling
for the remainder. A failed batch clears the tentative count. Publishing
still requires a successful locked walk and maintenance. A changed width,
descriptor, size or cache mode rejects transfer of the prepared table.
No submitted or externally exposed buffer enters a reuse pool.

Wire now accounts for 88.49–89.00% of the three 82 MiB peaks. The entire
remaining clean stage spans 3.901–4.163 ms. Further reductions in that
stage alone cannot recover the 34.832–35.398 ms spent inside wiring.
The next measurement should distinguish thread CPU time from elapsed
time during `prepare()`, count UPL requests and sizes, and record page
waits and the actual VM path. This capture cannot isolate zero-fill time.

The R272 `NativeAdrenoMetalV2.mm` source limits individual ordinary
owned buffers to 16 MiB by default on iOS and individual pooled textures
to 32 MiB. The large buffer option excludes the window-server path.
The BO record carries no resource class. Establish the caller and the
request's repeat rate before budgeting any additional wired memory.

| R342 artifact | SHA-256 |
| --- | --- |
| boot_a readback | `a64626cdd36a7f41bdc26a31efa5c3cb7bfb79a74af5cd688007915f96fd55ce` |
| vendor_boot_a readback | `ca1b0287a7c93faa28cf0ccf964c111ca65b8f4e9864dba281c8d2426c48246f` |
| cdc.raw | `5371600f19e29769727912fbee900db2095abae27ad11a1c45476070d7ee30fa` |
| shutdown.raw | `1f310baebf23a678210b58f95b7346552fa0f39a211c02aee0f52c4886edc5ea` |
| logs/bo-audit.json | `11985ee5b1cf5be1a9b86c1ef90f74b759e7eaa70e89918ca51ba7435b648a55` |
| Batch clean patch | `5b8b2ae1aebedd3ccac453b62573adad19ac2f7de0f4c42d164a7875d503e62d` |

## R342 wiring and mapping review

The current path keeps one fresh 82 MiB descriptor. The review found no
verified driver-only change that selects the empty-object fast path
while preserving all mapping, failure and retirement semantics. The
global UPL limit and zero-fill policy remain unchanged.

### Object identity and request sizes

The R342 link list selects `IOBufferMemoryDescriptor.cpo` and
`IOMultiMemoryDescriptor.cpo` from the 24A446 build and
`IOMemoryDescriptor.cpo` from `r245-metal-shadow`. The latter's saved
source matches the R342 release tree byte for byte. Its SHA-256 is
`98d003645abc55aa44129cb38cafd16114bfc05c9a1ac8f956272e70d5e73866`.
The linked VM objects include `memory_object.o`, `vm_memory_entry.o`
and `vm_pageout.o`. The following line numbers use this source set.

1. In `NativeAdrenoMemory.cpp` lines 152–184 the large cached system
   allocation passes a null task, `kIODirectionInOut`,
   `kIOMemoryMapperNone`, `kIOMemoryPageable` and 4 KiB alignment.
   The optional contiguous search stops at 128 KiB.
2. `IOBufferMemoryDescriptor.cpp` lines 277–290, 414–451 and 468–487
   leave `mapTask` null and pass `kernel_task` to the superclass.
   The null argument suppresses the initial task mapping. The superclass
   task alone identifies neither the GPU caller nor a kernel VM object.
   `osfmk/vm/vm_object_xnu.h` lines 451–465 test kernel object identity
   by pointer.
3. `IOMemoryDescriptor.cpp` lines 593–601, 625–661, 693–720 and 768–772
   take the buffer capacity, set `MAP_MEM_NAMED_CREATE` and use a null
   target map. The one aligned range becomes a named entry.
   `osfmk/vm/vm_memory_entry.c` lines 354–368 and 456–477 allocate a
   fresh VM object with `MEMORY_OBJECT_COPY_NONE` and true sharing, and
   return its full size with zero entry and data offsets. This flag
   describes VM copy behavior. There is no cross-task BO pool.
4. `IOGeneralMemoryDescriptor::wireVirtual` at lines 4535–4555 uses the
   persistent entry. Lines 4617–4664 cap each physical request at
   64 MiB and clip it to the remaining entry. Lines 4740–4757 advance
   the page index and descriptor offset. `memory_object.c` lines
   1284–1328 forward the same object and each adjusted offset.

For 342002, 342004 and 342006 the reported 83,968 KiB and 20,992 pages
give this split under the linked code. The times in the device table
cover both calls together.

| Request | Object byte offset | Bytes | Pages | First descriptor page |
| --- | ---: | ---: | ---: | ---: |
| First | 0 | 67,108,864 | 16,384 | 0 |
| Second | 67,108,864 | 18,874,368 | 4,608 | 16,384 |

### Why the first request uses the general path

`osfmk/vm/vm_pageout.c` lines 8893–8945 require offset zero and
`size == object->vo_size` before considering either whole-object fast
path. The first UPL is smaller than the object. The second also starts
at a nonzero offset. Both follow the general path, which can include
fault resolution and deferred wiring work. No timing here separates
those operations.

An empty prefix alone cannot justify broadening this check. The full
helper walks the object's resident queue and indexes by absolute page
offset. A resident page count equal to the request length cannot prove
the pages cover a particular prefix. The empty helper is private to
`vm_pageout.c`. It assumes exclusive object locking, zero resident pages
at selection and no pager, shadow or copy object. Selection excludes
volatile or empty purge states, 32-bit DMA substitution and blocked
access. A no-fault request must fail on the empty path.

The normal BO supplies IO-wire and lite flags with zero fill enabled.
The empty helper still grabs, wires, inserts and zeroes pages, fills the
UPL bitmap and page list, tracks the highest page, and flushes accounting.
The common completion path applies cache attributes and balances activity,
delayed work and priority state. Error cleanup uses the exact inserted
prefix. If a later UPL fails, `wireVirtual` aborts and deallocates earlier
UPLs at lines 4781–4793. A partial retry must preserve all of these rules.

### Why the composite descriptor experiment stopped

`IOMultiMemoryDescriptor.cpp` lines 111–148 and 172–253 retain children,
propagate the pageable flag, prepare each child and forward physical
segment queries with the caller's options. Its `doMap` at lines 292–356
reserves one virtual range and maps children into it with
`kIOMapOverwrite`. The corresponding symbols are present in the R342
kernel. These CPU mappings are independent of the GPU SMMU mapping.

The second child can fail after the first has been mapped. The composite
returns an underrun. The review could not establish complete rollback of
the earlier mapping. In `IOMemoryDescriptor.cpp` lines 6315–6324, the
outer mapping acquires its descriptor only on success. The unmap path
at lines 5811–5818 requires that descriptor. The composite also asserts
successful completion during prepare rollback. These paths lack the
evidence needed to replace the original descriptor.

The GPU wrapper retains one view descriptor per token and removes its
mappings before releasing it (`NativeAdrenoPublish.cpp` lines 267–275,
407–419 and 500–519). The native GPU VM takes device holds before table
publication, checks pending jobs, acquires GPU writes when required and
retires the hold only after a successful table update
(`NativeAdrenoVm.cpp` lines 301–327 and 366–407). A composite would
have to preserve identity across CPU map and unmap, the cache policy
of both child objects and the original failure quarantine. No change
to these paths was made.
