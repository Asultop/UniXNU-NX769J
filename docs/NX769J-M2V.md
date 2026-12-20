# NX769J AdrenoMetal on iOS 27.0.1 (24A446)

The branch uses the NX789J AdrenoMetal frontend and metal2vulkan with the
Turnip Darwin backend. The plugin bundle still exports
`NativeAdrenoMetalDevice`. Turnip opens the NX769J NativeAdreno ABI 2
service on Adreno 750 (chip ID `0x43051401`). Keep the NX769J GMU, firmware,
SMMU, OS profile and screen geometry. Historical NativeMetal V2 logs
describe different images.

## Build and verify

1. Use the source archives and NX789J patch directory described in
   [the frontend builder](../scripts/build-nx769j-m2v-frontend.sh).
   Run its `prepare` command on Linux, then `build` and `test` on the Mac.
   Use the same public reference revision for the frontend and Turnip.
2. Build Mesa 85fda3b with [the Turnip builder](../scripts/build-nx769j-turnip-ios27.sh)
   on the Mac. Supply the ABI header from the kernel build, the reference
   GPU patches and a new output directory. The small build fits the FAT.
3. Run [the board packer](../scripts/build-nx769j-metal2vulkan.py) on the Mac
   with `sign --base CONTROL --plugin PLUGIN --turnip DYLIB --out SIGNED`.
   For R54 add `--interface-namer STOCK_PLIST` with the unmodified 24A446
   `/System/Library/SystemConfiguration/InterfaceNamer.bundle/Info.plist`.
   CONTROL holds the R45 GPU addon and owner trust bundle. The packer checks
   the pair, signs the library before the bundle, reconstructs the archive
   for signature verification and retains the existing probe, poster clients,
   WCN7850 firmware and signed storage service files.
4. Use `image --source R45_BOOT --signed SIGNED --output OUT/boot.img
   --report OUT/repack.json --avbtool AVBTOOL`. To update XNU, also pass
   `--kernel adapters.macho --loader LOADER_DIR`. Use the same expanded Mach-O
   for the combined link report and DarwinBoot's `--wifi-kernel` argument.
   The embedded loader checks the hash after reconstructing the sparse kernel.
   Verify all FAT members, the Android v4 envelope and the AVB footer.
5. Run `python tools/nx769j_pipeline.py test --profile m2v`. The profile's
   build and package checks verify pinned artifacts. Local build paths and
   compiler versions can affect their hashes. Keep CDC logs outside Git.

## Hardware checkpoints

| Image | Evidence |
| --- | --- |
| R43 0864d732 | SpringBoard opened Turnip Adreno 750. The original GOP transfer still copied RGhA. |
| R44 64ddd985 | Rejected before CDC. The retained DarwinBoot pinned the previous kernel. Do not install this image. |
| R44b 1892ad47 | A matched loader reached CDC. The two VIGs used 558 columns each with source X positions 0 and 558. The video timing engine was disabled in command mode. |
| R45 0593507a | TE and frame counters advanced. CTL0 accepted the paired flush and confirmed slots 0, 1 and 2. |
| R46 56ba5ec1 | SpringBoard opened the GPU35 frontend port. The DPU confirmed 120 latches. The first 120 half-float transfers averaged 142804 microseconds including cache maintenance. |
| R47 ac14c950 | The first boot returned to 9008 after backboardd started, with no first-frame record. A full readback and reset without a flash then reached SpringBoard and 120 confirmed latches. The first 120 half-float transfers averaged 53113 microseconds. |

The DPU pages start at 0xe43d0000, 0xe4e60000 and 0xe58f0000. A scanout page
has 1116 by 2480 visible BGRA pixels and 4464 bytes per row. Preserve the boot
buffer and both VIG source offsets. A switch requires the flush bits to clear,
both addresses to match and the selected frame counter to advance. The original
RGhA source uses 8960 bytes per row. Its 32 padding bytes must be skipped.
R45 through R48 performed this conversion on the CPU. The R49 and later
presenter builds offer RGhA to a GPU worker and copy the resulting BGRA bytes
to an idle display page. The CPU converter is retained for failed offers.

R47 recorded `output=BGRA stride=4464 source=RGhA pitch=8960` on the
second boot. The new read-only source mapping follows the original GOP
cache policy after the GPU fence. Both the frontend and driver changed
between R46 and R47. These samples include different interactions and do
not measure the frame rate. Of the first 120 copies, 102 still exceeded
33 ms. Keep the R46 image available while checking R47 cold starts.

The public NX789J tree omits intermediate sources, including the original
GPU28 Rust archive. [The patch replay](../patches/m2v-frontend/gpu35.py)
records the selected frontend changes. Local compatibility work and host
tests do not establish parity with an NX789J release. Check wallpaper,
Control Center and Settings on the phone after each rendering change.

## Historical renderer

The separate NativeMetal V2 WAIT_SWAP and COMPLETE_SWAP experiment and its
IOSurface use-count fixtures were archived outside this branch before R47.
The G1 and GPU35 builds use the AdrenoMetal command-buffer and Turnip paths.
The old renderer binary and its trust entry are absent from these addons.

## R48 rate experiment

Build the diagnostic plugin on the Mac from the R47 source and object tree
with `bash scripts/build-nx769j-m2v-bench.sh R47_BUILD OUT`. Use its unsigned
plugin for the normal signing step. The production frontend build omits this
experiment. The diagnostic plugin runs once per SpringBoard process, starting
20 seconds after Metal device creation.

Each format gets a private command queue and a shared 1116 by 2480 texture.
After a green warmup, clear and store alternating blue and red frames. Wait
for each completion before submitting the next frame. Measure three batches
of 24 frames. Read the first pixel of the warmup and the last pixel of the
last frame outside the timed batches. Require both comparisons, 72 completed
frames, nonzero elapsed time and a successful result. This measures a simple
offscreen workload including delivery of callbacks. It excludes UI shading,
composition, scanout conversion and DPU latch time.

Run `python scripts/nx769j_display_rate.py CAPTURE` on one raw attachment.
The display work loop measures consecutive confirmed frames, excludes blanks
and separates gaps over 500 ms, format changes and counter-source changes.
The first latch establishes the baseline. Each RATE record reports sums in
microseconds for completed intervals. Cache maintenance, pixel conversion,
post-conversion work and latch wait are measured separately. The remainder
includes producer waits, idle time, scheduling and mapping. The counter rate
is the advancement of the DPU frame register, independent of how many new
buffers it accepted. It cannot identify the OLED refresh rate on its own.
The longer GOP intervals include idle time. Use matched gestures and keep
the offscreen benchmark outside the interaction sample.

### Handset results for R48 7947d968

The first start returned to 9008 before the first rendered frame. A full
readback matched the candidate. The second boot used the same image and
completed the benchmark. BGRA8Unorm took 743593 us for 72 frames (96.83/s).
RGBA16Float took 872177 us (82.55/s). All four sampled pixels matched.
The BGRA batches ranged from 58.70 to 194.05 frames/s, so the mean does
not guarantee any particular deadline.

After the benchmark ended, 73 active intervals starting after 157 seconds
of uptime occupied 12.526 seconds in total (5.83 new latches/s). The DPU
counter advanced at 30.18 Hz. The mean interval was 171.59 ms, with 7.86 ms
of source cache maintenance, 49.61 ms of RGhA conversion, 1.07 ms of other
work before posting and 19.22 ms waiting for latch confirmation. The other
93.84 ms occurred outside these stages. The frame samples cannot attribute
that remainder to the GPU alone. Every measured interval exceeded 16.67 ms.

The handset returned to 9008 during interaction. The last CDC messages
included a watchdog beat with trip=0 and a touch event. No panic or explicit
EDL request was recorded. The boot partition was restored from the full R47
backup. Treat R48 as a diagnostic image with unresolved resets.

## R49 to R51 GPU conversion and display timing

Use `bash scripts/build-nx769j-m2v-present.sh R47_BUILD GOP_FRAMEBUFFER_DIR OUT`
on the Mac. Sign the resulting plugin with the matching Turnip library.
The image command takes `--gpu-convert --paired60` with a new kernel,
DarwinBoot directory and signed addon. The build defaults to the R51 worker.
Use `NX769J_PRESENT_VERSION=49` or `50` to replay an earlier worker.

The backboardd worker imports a page-aligned 11071488-byte shared target.
It checks a 16 by 8 red and blue test before accepting real swaps. The
kernel waits for completion before transferring the visible 11070720 bytes
to a splash slot. This retains a CPU copy. An unanswered offer expires after
250 ms. R49 disabled conversion after one timeout. R50 and later keep the
target unavailable until the late completion is discarded. A failed worker
continues on the CPU path. Look for GC fallback, drained and failure in CDC.

Only the measured dual-pipe Magic9 handoff is eligible for the auto-refresh
interval change. Check the old and new MDP counter rate over 250 ms, leave
the panel commands and clocks alone, and restore the old interval if the
new rate does not match. R50 and R51 both measured 15 increments over
approximately 251 ms. This is a display controller measurement.

### R51 handset sample

Image `0a35a0089d387ca8254a543effed03ce8361f131f5327d880976b32dafd20af2`
on 24A446 used an Adreno 750 and a 1116 by 2480 paired scanout. In the
captured 169 active frame intervals all 169 used GPU conversion, with
6.94 new frames per second and 60.34 MDP increments per second. A separate
cumulative sample of 176 GPU replies had 176 valid timestamp pairs.

| Frame stage | Mean ms |
| --- | ---: |
| Previous latch to validation, clamped for overlap | 37.881 |
| Queue and fence | 2.137 |
| Conversion request through worker return | 90.823 |
| Destination mapping and source cache maintenance | 0.803 |
| BGRA copy and postprocessing | 1.580 |
| Waiting for the next confirmed latch | 10.920 |

The GPU timestamp interval averaged 3.276 ms. The worker measured 88.587 ms
from commit to completed return. Global driver cache counters increased by
70.458 ms, 553.519 MiB at submit and 497.366 MiB at completion per sampled
worker interval. These cumulative counters include concurrent work and may
overlap the GPU. Do not add them to the table above. The next test should
attribute cache work to each VM and submitted buffer set before changing
the noncoherent memory policy.

Goodix recorded 1086 reports with mean poll-to-HID time 0.556 ms and peak
0.927 ms. Across 37 frames correlated with fresh motion, the last delivered
touch preceded validation by 46.175 ms and latch by 158.038 ms on average.
This measures event age, without proving which event produced a given pixel.
The timestamp excludes any sensor delay before the poll.

### R52 through R54 job access

Build the presenter with `scripts/build-nx769j-m2v-present.sh`. The render
server selects inline encoding after configuration. A queued surface write
drains its submission in the same batch. Both paths wait for GPU completion
before scanout. The final CPU copy to the splash pages remains in use.

Turnip snapshots the OBS3 imported-memory list before asynchronous submission.
Method 19 carries at most 60 page ranges. The kernel pins the resolved imports
until retirement and reacquires only writable ranges. Missing or incomplete
lists use the legacy maintenance path. The native BO index covers host-visible
allocations independently of the import list. R53 also excludes private system
allocations after initial publication until their first CPU mapping. A later
token release never demotes a CPU-visible allocation.

Run `python scripts/nx769j_display_rate.py CDC_RAW` on one attachment.
The ACCESS row records cumulative driver totals for submit and acquire.
Compare `walked` with `full`, the sum of the mapping table high-water marks
for the same jobs. This comparison measures entries visited, not elapsed time.
Keep the per-client full-fallback counters separate.

R52 `4dd40405` measured 6.70 FPS over 233 active intervals in windows with
fresh touch. Across 5323 scoped submissions, the index reduced visits by
42.6 percent. Driver-owned buffers still accounted for 271.63 MiB per submit.
The first two Preferences launches ended with watchdog code `0x8badf00d`.
The optional Preferences helper did not resolve the InterfaceNamer wait.

### R54 network enumeration

R53 restored the stock IONetworkStack match and returned to 9008 twice
before the first swap. R54 uses the same native kernel with the prior
dependency policy. The read-only bundle overlay changes WaitStackTimeout
to 8 seconds and WaitQuietTimeout to 5 seconds. Stage 6 verifies the mounted
plist and visibility of the original signature resources. Check early
Preferences interaction and exit codes separately. This change creates no
network interface and does not signal readiness on behalf of configd.

### R54 handset checkpoint

Image `d535f9c9200e9421fd54bdd55c0c0adfc4221ee3b1a3489ad3d72498c2d50b6b`
reached SpringBoard after a verified boot_a write. The operator confirmed
immediate scrolling on the first Settings launch. The log shows activation
at 150.96 s with no Preferences exit through 192 s. Data reported 1048576
blocks of 4096 bytes and 692880 available. The capacity UI is unverified.

| Metric | R52 | R54 |
| --- | ---: | ---: |
| Intervals in windows with recent touch | 233 | 237 |
| Frames per second in those windows | 6.70 | 18.94 |
| Mean conversion round trip in those windows, ms | 102.13 | 16.21 |
| Mean latest HID age at latch, ms | 160.74 | 42.91 |
| Frames with a correlated HID sample | 104 | 86 |

These runs used different gestures and window lengths. All 316 paired R54
intervals used GPU conversion. In a separate cumulative sample, all 320
timestamp pairs were valid. GPU execution averaged 3.196 ms, commit through
completion 16.553 ms, and concurrent driver cache work 11.941 ms. The submit
index visited 32262 entries versus 63544 slots in a high-water scan.
