# Board display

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
