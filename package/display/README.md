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

`LegacyDisplayProbe.cpp` attaches once, after IOBSD and IOCoreSurfaceRoot
are present. It uses the existing `/arm-io/disp0` service, not an additional
`display-subsystem` child. The expected firmware scanout is 1116 by 2480
at `0xe3940000`, stride 4464, depth 32, no rotation. The default IOSurface
can have a larger stride. The CPU path copies the visible rectangle only.
Refresh selection now runs before the provider starts. `Nx769jPanelRefresh.cpp`
sends the complete Magic9 timing-switch packet set, measures the interface
frame counter and falls back to the complete 60 Hz set if 90 or 120 Hz cannot
be confirmed. `nx769j-panel-hz=0` disables switching; 60, 90 and 120 select a
mode explicitly. The generated arrays in `Nx769jPanelModes.h` come from the
authenticated ABL and dtbo timing nodes. This path is host tested and still
requires a device run.

The GopFramebuffer direct path is enabled by default only when the display SMMU
provider publishes `native_ufs_dpu_map` and its ready state. It targets the
SM8650 single VIG and falls back to the CPU copy without that mapping. iPadOS
27 RGhA defaults to the encoded interpretation (`fb-half=2`), matching the
reference hardware result; `fb-half=1` remains available for a linear source.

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
