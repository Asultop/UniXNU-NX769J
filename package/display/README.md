# NX769J display integration

The active build uses the Fuxi driver submodules with the D94AP adapter
and SM8650 board providers. See [native link](../../evidence/DEPENDENCY-AUDIT.md)
and [current validation](../../evidence/HDOF.md) for the source list and tests.

## Historical implementation notes

The experiments below describe the previous device implementation.
Their boot arguments and performance results do not qualify this build.

# Board display

## iOS 27.0.1 (24A446)

The resident AppleCLCD build sends one full-screen RGhA surface to
`Nx769jResidentPresenter.cpp`. Before offering the surface to the worker
or reading it on the CPU, the copy loop waits for the first submitted
Adreno fence it observed for that queue head. A busy query can use the
driver's idle proof. A GPU progress notification wakes the worker for
another retirement check. Four 150 microsecond intervals bound the first
wait. Up to two extra 400 microsecond intervals require progress in the
retired prefix. A longer wait keeps the head and its surface references
for the next callback. On the first interactive DIRECT attempt, a
[producer wake](ProducerWake.md) can prompt that callback before the
next VSync. Build the resident presenter and SweetFramebuffer together.
This check covers work already submitted to Adreno. It cannot establish
that an unsubmitted Metal command has finished.

Both the worker and the integer fallback treat RGhA as already encoded.
Use `fb-half=1` only for linear source data. Re-encoding a half value of
0.5 raises the 8-bit output from 128 to 188.

The default worker converts to BGRA in staging memory. The CPU copies the result
to the firmware page. Only an explicit slot-0 completion permits the
one-shot lease probe to flip both VIGs. A successful staging fallback
uses the ordinary copy path. CPU conversion uses the bounded integer
converter and acquires the cacheable source after producer retirement.
Run `python -B scripts/test_nx769j_display_resident.py` for the queue,
late reply and lease fallback checks.

### Resident direct scanout

Rebuild both display archives from the same source tree. Set
`NX769J_RESIDENT_DIRECT=1` for the resident presenter to enable continued
scanout. The boot argument `nx769j-direct=0` selects the original path
in that build. The direct path supersedes the one-shot probe. It needs
three successful staging copies, the measured 120 Hz paired mode, both
VIGs and the 1116 by 2480 framebuffer with a 4464-byte pitch.

The display leases one of three BGRA pages in the reserved splash region
for each full-screen RGhA conversion. The GPU must return the matching
slot tag after its final dispatch. The input IOSurface can then retire
after the post. While a post awaits confirmation the current and pending
pages stay reserved. Only the third page can accept a successor.
The worker checks both addresses, both pitches, the flush bits and an
advanced counter from the same source. It polls a final post even when
the compositor stops enqueueing. A timer alone cannot confirm a flip.

Other formats return to the firmware page through a separate verified
post. A failed mapping, invalid completion or unconfirmed post after
50 ms disables further leases. The worker retains ambiguous pages and
waits for a confirmed restore before resuming GOP output. A missing
hardware edge can therefore stall the queue. A missing GPU response
keeps the input queued. The resident tests exercise rotation, delayed
replies, idle confirmation and recovery.

A temporary loss of either pipe or the 120 Hz mode pauses direct posts.
With one pipe the worker uses the existing CPU fallback once GOP is safe.
An accepted conversion keeps its input and third page until the GPU
returns a matching tag. A mode change discards that conversion and
requires the original producer fence before CPU conversion. An older
post still needs its own hardware confirmation and the separate GOP
restore keeps its normal confirmation rules.

To resume, the copy worker checks the same GOP mapping, both addresses
and pitches, idle flush bits, empty lease and completion state, and a
fresh forward frame edge on one counter at 120 Hz. Staging continues
during this observation. The worker checks the cached mappings and
reserves a fresh slot before logging `DIRECT resumed`. This adds no wait
or flush. A mapping, ownership, reservation, reply or post fault and
the existing 50 ms timeout permanently disable further direct leases.

Read `DIRECT posts` separately from `DIRECT confirmed`. Each sustained
rate window uses 60 confirmed intervals and elapsed device time including
idle periods. Only tracked, confirmed posts emit `TL l`. Check these with
`scripts/nx769j_ui_fps.py` for scripted contacts. Check physical motion
on the panel independently. During direct scanout the full preview and
MINI sample the confirmed page. R313 verified one slot-0 probe and
its restore. R318 later recorded 1109 posts and 1109 confirmations.

### Interactive pacing

R320 recorded 89 moving intervals across desktop contacts 320008
through 320011. The 171 hardware periods gave 62.456 confirmed frames
per second. The corresponding enqueue intervals gave 62.955 per
second. Even the shortest gap between enqueues was 8689 microseconds.
The median conversion took 2735 microseconds. In 42 intervals the
previous confirmation followed the next enqueue by at most 100
microseconds. The older log cannot split queue and observation delay.

When the first check of an interactive post sees a stationary counter
and a stable pair, the copy loop can request one check half a software
period later. It adds no VSync notification. An already converted
successor can resume after the preceding hardware confirmation. New
offers still require the normal cadence, producer and lease checks.
The normal timer remains active if the extra check fails. `RECHECK`
reports successful timer arms, signals and resumes without a fresh tick.
Rebuild both the resident presenter and SweetFramebuffer for this change.

Join `TL b` to `TL l` by the enqueue time in `q` and `swap` respectively.
The client swap number in `TL b` is a different identifier. Only a
confirmed direct frame emits `TL l` and `TL d` with the same `n`.
The detail times mark worker entry, producer readiness, matching GPU
reply and DPU post. The GPU interval ends at the callback. The remaining
time to confirmation includes hardware progress and observation delay.
An interval with missing detail stays unclassified.

The optional final `TL b src` field records the numeric IOSurface ID
from the single active input layer. The queue copies this value before
retirement. No pointer is printed. The eight original fields and the
staging trace stay unchanged. Rebuild `nx769j-display/libNX769JDisplay.a`
for this diagnostic. The same-named archive under `ufs/io` contains the
resident conversion and scanout provider.

`nx769j_display_depth.py` reads a closed main capture. By default it
checks the saved GPU window digest and selects its contacts. Each window
contains four consecutive posted client swaps within one contact. A
missing or zero source ID or a client sequence gap resets the window.
Three distinct IDs in a window establish source rotation for that sample.
The next four swaps may reuse only two sources. Surface creation counts,
confirmed DPU slots and the presenter's one-time CoreAnimation option
readback have separate meanings. None authorizes early retirement. The
retained source still requires the real copy or GPU completion.

`first_enqueue` can describe a swap already in progress at touch-down.
`first_new_begin` requires a recorded SwapBegin at or after touch-down
and an enqueue within the contact. Both timing records use the matching
confirmation when available. These times alone cannot establish which
frame first contains a visual response to touch.

```sh
python3 -B scripts/nx769j_display_depth.py RUN
python3 -B scripts/test_nx769j_display_depth.py
```

`one_job_cp` measures the increment in the 19.2 MHz command processor
counter only when two consecutive producer snapshots differ by one
retired job and the second observation falls inside the current swap.
`retirement_to_enqueue` starts at the CPU callback. Neither measurement
can be added to the swap duration. A zero CP increment or an ambiguous
sample is excluded. R322 had 87 usable intervals with a median CP time
of 3.033 ms and R323 had 79 with a median of 5.331 ms.

```sh
python -B scripts/nx769j_display_pacing.py RUN/handset-cdc/cdc.raw --ids 320008 320009 320010 320011
python -B scripts/test_nx769j_display_pacing.py
```

### Resident mapping and diagnostics

The Resident builder stages the pinned GopFramebuffer presenter under
`resident-gop` in the display output. A mapping failure before delivery
completes only the matching offer with an error after unlocking the gate.
Closing the client invalidates the offer before draining its mapping cache.
A wait timeout leaves the offer in place. Run
`python -B scripts/test_nx769j_display_mapping.py` with
`NX769J_DISPLAY_TREE` pointing at the selected UniXNU tree.

The post-R350b resident pair stops publishing render demand after
the bound WAIT_SWAP client closes successfully and its last handoff
call returns. Unrelated AGX clients cannot end that channel. A late
render retirement cannot restore its producer snapshot. The boot-time
task reference, conversion receipts and held scanout pages remain
available to the normal completion and drain paths. Rebuild
`Nx769jResidentPresenter.cpp` and `GpuPower.cpp` together.
Run `python3 -B scripts/test_nx769j_producer_stamp.py` to check
concurrent retirement, terminal snapshots and CP receipt retention.

BGRA and multi-layer CPU copies wait on one producer snapshot and acquire
the cacheable input rows before reading them. A fence sampled at SwapEnd
can miss later submissions for the same IOSurface. The copy worker takes
the first sample for both paths. The counters in `NX769J QUEUE` distinguish
an idle queue from a head that remains queued while the worker wakes.

Resident `PRESENT` rate windows and completions count staging copies. The cumulative
`waits` and `deferred` fields count producer checks requiring a retry
and checks deferred to another callback. `cpu` counts CPU conversions.
`copy_us` sums staging copy and store barrier time in microseconds.
Use deltas over the same interval. Verify motion separately on the panel.

During a replayed gesture the queue stamps the active token at enqueue.
Only a retired staging copy emits `NX769J TL c`. Use
`python -B scripts/nx769j_copy_timing.py <capture.raw>` on a single boot.
The timestamps are in device microseconds. Each row records the following
events in order.

| Field | Event |
| --- | --- |
| q | Enqueue after any wait for space |
| start | First attempt by the serial copy worker |
| ready | Producer check passed, about to start conversion |
| copy | Converted output available to the copy worker |
| us | CPU stores and barrier complete |
| tries | Number of work loop attempts for this queue head |
| n | Retirement count including frames outside this path |

The producer interval includes waits for later work loop callbacks.
Conversion includes submission, worker time and wakeup. A contact spans
phase 1 through phase 3. Count only frames both queued and copied within
that contact. Report post-lift copies separately. Gaps in retirement
numbers prevent a rate estimate. Only the hardware flip path emits
`TL l`. Neither a copy nor a swipe acknowledgement proves a panel change.

An empty queue at VSync leaves one opportunity for an interactive
single-layer compositor submission during that period. The display lock
protects this state. The software event and timer share the opportunity.
The worker still verifies the head, retains the surface and waits for
retirement. `CADENCE idle_dispatches` counts software signals.

Use `scripts/nx769j_copy_timing.py` to parse physical `MOTION` records
separately from scripted `TL c` intervals. Each physical record covers
up to 30 stores. The reported gap is the maximum between consecutive
stores. The queue, producer, conversion, copy and retirement fields
are totals. Stationary contact and the 250 ms release cooldown also
qualify. The worker cannot close a trailing window until another
retirement occurs. See [CDC previews](../../docs/CDC-SCREENSHOT.md)
for the independent staging and GOP sample streams.

### R271 through R278 resident capture and replay

Use one verified 24A446 boot per directory. Keep the installed image
hashes, NativeMetal V2 addon revision, boot arguments, Data state,
gesture order, original `handset-cdc/cdc.raw` and collector `record.json`
together. The collector alone owns USB. Enable `nx769j-fb=1`,
`nx769j-cdc-early=1` and `nx769j-cdc-wd=1` for previews. Omit
`nx769j-fb-timing=1` when comparing images. The viewer needs Pillow
and only reads the capture. Run the first command to follow a live
capture. For a closed run use the second command with a fresh output
directory. Run the timing tools on the same unedited file.

```sh
python -B scripts/nx769j_gop_live.py RUN/handset-cdc
python -B scripts/nx769j_gop_live.py RUN/handset-cdc --replay --out RUN/replay
python -B scripts/nx769j_copy_timing.py RUN/handset-cdc/cdc.raw
python -B scripts/nx769j_swap_timing.py RUN/handset-cdc/cdc.raw
python -B scripts/nx769j_frame_cost.py RUN/handset-cdc/cdc.raw --output RUN/frame-cost.json
```

Keep each identifier in its own domain.

| Field | Meaning and matching rule |
| --- | --- |
| `TL p/c/s/w id` | Scripted gesture token. Use device times to separate contact and release. |
| `TL s/w swap` | Client swap identifier. Check the token and time interval for reuse. |
| `TL c/s n` | Queue retirement. Join only when the gesture, enqueue and store timestamps also agree. |
| `COST seq` | NativeMetal conversion request. Match by device time, never by equality with a retirement. |
| `FB V3` and `MINI V1` sequence | Each stream numbers its own samples. A missing image can leave a gap. |
| Preview `copy` | Resident preview copy counter including CPU fallback. Pair images by copy within the same boot. |

R271 records selector entry times. Split gaps between consecutive
enqueues into contact, cross-lift and post-lift intervals. Check orphan
records, conflicting echoes and sequence gaps before interpreting a
maximum. A missing `TL w` leaves the wait unknown. GPU job and CP deltas
cover the two `observed` timestamps. They cannot establish all GPU busy
time in the enqueue gap.

For a valid contact divide completed in-contact stores by the full
contact duration in seconds. Keep null rates for fewer than two stores
or an invalid trace. Compare first and repeated swipes separately using
the same action, Data contents and cache state. Report idle throughput
separately. The periodic `PRESENT fps_milli` uses 60 staging completions
and elapsed device time, which can include idle time. Panel Hz, a
single DIRECT latch followed by restore, sustained flips and visible
motion each require separate evidence.

### NativeMetal V2 COST reports

From R272 the backboardd worker samples the first request, every 32nd
request, gaps over 32 ms and changes in compiler-call or timeout counts.
The kernel accepts at most one 48-byte report per outstanding timed
request and at most 120 per rolling second. A report grants no fence
or display ownership. The counters are cumulative unsigned 32-bit
values. `q`, `cold` and `timeout` count AIR queries, compiler calls
including failures and writer timeouts. The other six fields measure
microseconds. Compiler, lock, drain, scheduling, shadow and writer
intervals may overlap. Keep their deltas separate.

Start the association window at the latest of SwapEnd entry, enqueue
and the preceding store when known. End it at the current store.
Use a report only if it is unique in that window. Keep ambiguous
and missing associations explicit. Count only deltas whose endpoints
fall inside the contact. Exclude the initial cumulative total and
possible resets. Report coverage alongside each result. On R272 a
612,496 us selector interval overlapped a 703,715 us sample containing
590,718 us of compilation. That overlap alone cannot assign the entire
delay to compilation. R273 recorded 14 in-contact stores on its first
horizontal swipe versus two on R272. See the
[resident handoff](../../docs/NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md)
for the differing run conditions.

### Strict preview checks and stale views

Require one boot lease. Preserve decoding errors and incomplete counts.
The strict viewer checks V3 geometry, metadata, runs, overlaps and CRC.
R274 failed the V3 CRC at sample 3, row 1634. Keep any separately
recovered images distinct from a successful strict replay. The viewer
requires at least one complete GOP frame to finish successfully.

MINI publishes only after all 320 distinct 144-pixel RGB565 rows pass
their header and payload CRC checks with consistent metadata. A newer
sequence or EOF discards an unfinished image. Check `index.json` and
`mini/index.json` under the selected output directory. Inspect `file`,
`copy`, `sample_us`, `age`, `incoming`, `bad_rows` and `dropped` where
available. Age uses the latest device log timestamp and can stop advancing
when CDC stops. `usb_sending` only indicates recent host receipt of a
partial image. A saved PNG can remain visible indefinitely. Compare
decoded pixel arrays before thumbnail scaling. In staging mode MINI
samples staging and V3 samples GOP. Neither preview proves panel latch.

R274 and R276 ended their MINI streams at copies 12524 and 16748,
at 481.523173 s and 439.805004 s. R275 was host-only. After the idle
plateaus at copies 12526 and 16753, all 134 and 194 additional stores
respectively carried scripted tokens. The token remains active for two
seconds after lift. The final stores occurred before it expired and no
later store triggered sampling. The twelve-frame V3 limit is independent
of MINI. These stale views cannot establish a desktop freeze.

**R278 awaits handset verification.** R277c predates deferred sampling.
Rebuild both `Nx769jResidentPresenter.cpp` and `GopPreview.cpp`.
When immediate sampling cannot proceed, the copy loop records only the
copy number and store timestamp. The next GPU offer revokes the record
under the swap gate. Once interaction ends the CDC worker tries the gate
for each row, checks the same store and idle target, and discards an
interrupted sample. No staging pointer survives the gate.

Each send attempt expires after three seconds. Once the four-second
capture interval has elapsed and interaction is idle, the worker can
retry the complete cached pixels once from row zero with a new sequence.
It retains the original copy and store time. A newer pending store
preempts the retry. The retry does not delay the next capture interval.
Mailbox acceptance cannot confirm host delivery. Verify the complete
row set and CRCs on the host.

On the handset, end a swipe on a static page. Verify the last eligible
copy arrives without another submission, compare its original time with
the store trace and check that the next swipe interrupts transmission.
Repeat with a new conversion during sampling and compare contact timing
against the previous image. Run the host regressions from `scripts/`.

```sh
python -B -m unittest test_nx769j_display_resident test_nx769j_gop_preview test_nx769j_gop_live
python -B -m unittest test_nx769j_copy_timing test_nx769j_swap_timing test_nx769j_frame_cost_kernel test_nx769j_frame_cost_analysis
```

### Notifications and surface lifetime

Each notification type owns its registered Mach send right. Type 0 is
hotplug. Type 5 is VSync and supplies count, Mach timestamp and period in
low and high halves. The 24A446 QuartzCore timer path can run without a
type 5 subscription. Run `scripts/test_nx769j_display_notifications.py`
for port replacement, disable and close tests. The IOSurface bulk and
clear paths use the 24A446 shared fields. Run
`scripts/test_nx769j_display_bulk.py` to check masks and client isolation.

The Resident value store follows the selector split in NX789J
`MiniIOSurface.cpp` with the 24A446 request layout. Selector 9 accepts
one value and key or a dictionary. Selector 10 returns a retained snapshot.
Selector 11 keeps the name and creation properties. Selector 54 records
the bridged keys per connection. Trap 8 takes the keys and surface together
and clears those keys and the bulk fields. Trap 9 only clears bulk fields.
The last removal publishes an empty dictionary so another client sees the
new seed. This interface supports bounded binary property trees and shared
leaves. Shared subcollections and creation-time property inheritance are
unverified. Recompile both SweetSurface and SweetFramebuffer after a layout
change and check both class sizes in the linked kernel.

The event client uses a distinct token and a read-only page for the
shared value. Selectors 36 and 38 create and import the token. Selector 40
registers a listener, 39 requests a threshold notification and 41 removes
the listener. Traps 6 and 7 wait and signal. A wait for `UINT64_MAX`
milliseconds is interruptible and has no deadline. Use the client gate
to cancel unclaimed watches on close. A claimed notification keeps its
reference until the send finishes. Only an unambiguous queue timeout on
an accepted delayed notification permits a bounded retry. Exhaustion
releases kernel references and records failure. Selector 37 and nonzero
creation options are unsupported.

Selector 43 updates the masked detach state at shared offset 0x828 and
the initialization stamp at 0x810. These fields do not establish scanout
completion. The transaction list at selector 58 and traps 11 and 12 still
need a verified producer and consumer contract. Check
`test_nx769j_display_events.py` and `test_nx769j_display_detach.py`
alongside the bulk and surface lifetime tests.

For touch response, read `first_post_down_begin_store_us` from
`scripts/nx769j_swap_timing.py`. It requires both SwapBegin and the store
in the same contact. Inspect `first_post_down.status` when no latency is
available. A store from an earlier swap can be visible in copy statistics
without counting as a new response to touch.

### Lock screen and Calendar

The optional `nx769j-plain-clock=1` boot argument selects the native
non-glass time label on a 24A446 Resident development build. The XNU
adapter appends `-SBDisallowGlassTime YES` only to the exact SpringBoard
executable. Existing arguments take priority. It writes no defaults.
Omit the boot argument for the original appearance. Check the
`CLOCK SpringBoard plain=1` log for argument delivery. A displayed clock
still requires a screen sample with the intended wallpaper.

In the retained 24A446 cache, CoverSheet reads that key in
`CSProminentDisplayViewController._allowsGlassAppearance` at
`0x1b3bf3860` and `CSProminentTimeView._attemptTimeMaterialUpdate`
at `0x1b3bffa24`. Both use the inverse value. The latter gates the
clock label's own `setUsesGlassMaterial:` call. CoreFoundation reads
command-line defaults at `0x1806bd1b0` and skips them for a process
reporting `issetugid()`. The R316 black lock screen already showed
3:59 and then 4:00 with no override. A black background alone cannot
test clock visibility over Mercury.

Compare a saved Calendar timeline and the timestamped PMIC-backed wall
clock from a single boot. These commands only read local files.

```sh
python -B scripts/test_nx769j_display_clock.py
python -B scripts/test_nx769j_display_calendar.py
python -B scripts/nx769j_display_clock_abi.py CACHE --mobilecal MOBILECAL
python -B scripts/nx769j_display_calendar.py --rollback R295/rollback --capture RUN/handset-cdc/cdc.raw
python -B scripts/nx769j_display_calendar.py --timeline FILE.chrono-timeline --capture RUN/handset-cdc/cdc.raw
```

The ABI check takes the retained D94AP `owner-symbols/cache` directory
with its matching symbol index and the original MobileCal executable
from the same build. Use `--mobilecal -` to stream that file from stdin.

The rollback option reads three hashed slices from the R295 acquisition
of R291b. It does not replay the pending journal. The saved Up Next
timeline has three entries, ending at 2026-12-22 07:59:59 UTC, still
December 21 at its saved UTC offset of minus eight hours. A boot after
the last entry establishes the age of the saved timeline only. The
running shadow may have replaced it.

On a supervised desktop capture, compare the widget and icon before
and after opening Calendar and returning Home. In the 24A446 MobileCal
executable, normal launch completion calls `refreshEventWidgets` then
`refreshDateWidgets` at `0x10001bc48` and `0x10001bc50`. The former
includes `com.apple.CalendarWidget.CalendarUpNextWidget`. The latter
targets Month and Date. The event reload passes the native extension
identity and kind to `CHSTimelineController`. A reload request alone
cannot establish that the extension ran or SpringBoard replaced its
snapshot. Leave all widget archives and user settings intact.

The single DIRECT probe admits a post only after the paired address, pitch,
flush and frame checks agree. A skipped probe reports `posted=0`. Only a
posted probe has a restore result. Retain the mapping and page on a late
restore and keep CPU copy as the default presentation path.

The resident queue holds one category-zero IOSurface use for each retained
layer. The shared word at offset 0x18 follows the NX789J T121 convention
of two 32-bit categories. A user client can release only its own holds.
A failed enqueue unwinds the temporary uses. A deferred copy keeps them
until the stores or the separate GPU conversion and post complete.
Retirement drops them before waking SwapWait. The DPU reads the firmware
page or the retained BGRA slot. It never reads that input IOSurface.
Run `python -B scripts/test_nx769j_display_surface_use.py` to check queue
rollback, client teardown, retries and concurrent updates. Verify the
shared layout and the reuse behavior with the 24A446 compositor on device.

### Legacy provider

`nx769j_ios27_ram_defconfig` links the `GopFramebuffer` Legacy provider.
`scripts/build-gop-legacy-display-27.py` uses the D94AP class fixture from
`hannana-26/UniXNU-houji-ios27` at `7f433e5` with the queue accessor from
`UniXNU-sheng` at `639d6a0`. It checks all 379 authenticated virtual slots,
uses the kernel arm64e ABI for assembly and C++, and removes the automatic
constructor. XNU runs the constructor after loading IOMobileGraphicsFamily.
The fileset retains the original IOSurface and IOHIDFamily. The 20F66
replacement classes are not linked.

`Nx769jScanoutMode.cpp` is the single parser and default for `dpu-scanout`.
The default is 0. The R45 experiment explicitly sets `dpu-scanout=2`.
`LegacyDisplayProbe.cpp`
attaches once, after IOBSD and IOCoreSurfaceRoot are present. It uses the existing `/arm-io/disp0` service, not an additional
`display-subsystem` child. The expected firmware scanout is 1116 by 2480
at `0xe3940000`, stride 4464, depth 32, no rotation. The default IOSurface
can have a larger stride. The CPU path copies the visible rectangle only.
The provider validates the mapped GOP, the power domains and VIG0 before
attempting a mode change. The active profile asks for 120 Hz. The DSI FIFO
carries the Magic9 timing commands, including padding for odd word counts.
The driver measures elapsed time around each frame counter sample. It accepts
14 or 15 frames for 120 Hz only in a 120000 to 122222 microsecond window.
An invalid first window prevents a mode change. After a failed mode change,
the driver pauses automatic transfers before sending the 60 Hz commands and
restores the original tear timing and auto-refresh settings. An
unconfirmed rollback leaves direct scanout disabled. The panel still needs
hardware validation. See [DPU handoff checks](dpu/README.md).

VIG0, VIG1 and CTL0 offsets are relative to MDSS at `0x0ae00000`.
The resident lease probe can flip both VIGs to splash slot 0 at `0xe43d0000`,
wait for a paired address match and a frame advance, then restore `0xe3940000`.
A delayed restore keeps the input and reservation until it is confirmed.
The tested command-mode handoff has two 558-pixel slices and one DSI link.
The paired path preserves firmware refresh timing and translation, checks TE
and frame progression, and submits both slice addresses through one flush.
It reserves page zero for the firmware fallback and uses three 64 KiB-aligned
pages in the 43 MiB splash region with `outside-splash-tail=0`.
The following display SMMU path applies to single-pipe configurations.
The display owns the `0x1c00` stream only when its disabled stage-1 context
passes the shared-bank and alias checks. The SM8650 lock serializes
context setup. The page tables cover the firmware splash and scanout slots.
Both direct scanout and GOP copies check Adreno's global fence before reading
the surface. The check works with GPU diagnostics disabled. A busy query keeps
the previous frame visible. If direct scanout is off, the GOP timer stops
polling after 250 ms and leaves the pending swap for a retry or family
cancellation. Global fences cover only work already submitted to the GPU.
The provider can scan out BGRA directly
and converts RGhA into an idle BGRA buffer. R32 fills a blank
frame on an idle page when available. It samples INTF1 after the CTL0
flush write. R36 follows the NX769J DPU 10 frame source. Automatic refresh
or programmable fetch selects the MDP counter at INTF1 offset `0xa4`.
Otherwise the driver uses `0xac`. Both qualification and refresh logs
include the counter offset. A source change during a pending flip requires
a new baseline. Both a normal flip and a return to GOP require a forward
frame delta, the expected VIG0 address and a cleared flush bit. A stationary
counter and a valid line can delay the next check by up to 3.2 ms. The
timer alone cannot establish completion. Failed unmaps
keep their backing pages wired. The color conversion defaults to encoded
RGhA. The observed output still needs a color check on the phone.

The paired integer conversion clears negative half channels independently
before table lookup. Consecutive uniform groups can reuse a converted
pixel pair within one call. The scalar path handles unaligned input, odd
tails and lookup tables with a nonzero black entry. Run
`python -B scripts/test_nx769j_half_copy.py` and
`python -B scripts/test_nx769j_legacy_direct.py`. Measure actual conversion,
cache maintenance and panel cadence on the device.

Use the 24A446 CDC observer to check mapping, registration, client opens,
swap validation, CPU copies and retirement separately. None of these counters
alone identifies visible content. Verify the panel before claiming a lock
screen. See [early CDC](../../docs/EARLY-CDC.md).

For a supervised RAM boot, `nx769j-fb=1` keeps the boot log and CDC status
worker. UEFI output is unchanged. Logo frames allow the boot log strip.
The first completed non-logo surface closes the strip and sends XNU console
text only to CDC. A blank, a rejected transfer and a process exec do not
transfer ownership. Cached full-size BGRA mappings are borrowed before
release. A CPU copy can prepare twice.

The normal RAM profile avoids automatic RGB565 capture and stops sampling
GOP pixels after handoff. For an explicit preview session, also set
`nx769j-fb-preview=1` and omit `nx769j-fb-timing=1`. Timing mode suppresses
the capture queue. Resident capture profiles keep their existing policy.
The status worker reports cadence and first timestamps in device
microseconds. Zero means the callback has not run. Probe time and copy time
are separate and neither represents application FPS.

## iOS 16.5 (20F66)

The built-in IOSurfaceRoot, IOMobileFramebuffer (AppleCLCD) and IOWatchdog that
take the place of com.apple.iokit.IOSurface, IOMobileGraphicsFamily and
AppleARMWatchdogTimer, which the OS profile leaves out of the kernelcache.
`scripts/build-nx769j-display.py` compiles them into the kernel.

## Provenance

These files come from the houji port (Xiaomi 14, SM8650, iOS 16),
`kernel/overlay/iokit/Kernel/arm/` at commit
`c4d962fb22babc434c73d4e1d00147710ab255ec`:

- SweetSurface.h, SweetSurface.cpp
- SweetFramebuffer.cpp
- SweetWatchdog.cpp
- HoujiFrameQueue.h, HoujiSurfaceAcquire.h, HoujiScaleRows.h, SurfaceUseCount.h

They carry no license header, and houji's COPYING.md says its per-file
licensing has not been audited. Their terms are unknown; settle them with the
houji authors before this repository is published.

## Changes for NX769J

- SweetFramebuffer.cpp: the Xiaomi 14 geometry guard is replaced by a check of
  the GOP framebuffer. iOS renders the iPhone X canvas (1125x2436) centred on
  the 1116x2480 panel; `nx769j_canvas=native` uses the panel size instead.
  AppleCLCD publishes canvas-width and canvas-height on its nub.
- DisplayBoard.cpp: the NativeAdreno hooks the houji framebuffer expects.
  The current GOP path copies to the panel on the CPU.

The screen scale comes from `/chosen/display-scale` in the OS profile, not from
these files: MobileGestalt reads it there and FrontBoard asserts when it is 0.

With `sweetfb_noconsole=1`, the first usable layer drains the video-console
writer before clearing the panel and copying the layer. Empty or unusable
swaps do not take the console. Output still reaches CDC, and the debugger can
write to the panel during a panic. Run `python scripts/test_nx769j_display_handoff.py`
for the queued-writer check.
