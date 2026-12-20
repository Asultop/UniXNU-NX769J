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
The CPU still performs conversion for that format. Report the source format,
the DPU latch count and observed panel quality separately.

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
