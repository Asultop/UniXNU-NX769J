# Board display

## iOS 27.0.1 (24A446)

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
A failed restore is retried once before the CPU copy resumes.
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

With `nx769j-fb=1`, add `nx769j-fb-timing=1` to skip the RGB565 queue
and conversion. The status worker still reports cadence and first timestamps
in device microseconds. Zero means the callback has not run. A client entry
can fail, and one swap can prepare twice. Logo detection and panel handoff
remain active. Omit the timing flag for screenshot evidence.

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
