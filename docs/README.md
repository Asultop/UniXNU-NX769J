# NX769J documentation index

The repository documents several generations of board bring-up. Use the current
records first; treat the older files as provenance, not as current status.

## Current status and hardware evidence

- [24A446 progress](NX769J-24A446-PROGRESS.md) tracks the installed R358
  kernel, the R346 physical fallback and open hardware work.
- [Resident handoff](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md) lists the
  exact boot pair, CDC capture and incremental build inputs.
- [Aligned HFSX transfers](NX769J-HFS-ALIGNED.md), [direct scanout](NX769J-DISPLAY-DIRECT-AUDIT.md)
  and the [Spotlight updater](NX769J-SPOTLIGHT.md) cover recent handset results.
- [Startup timing](NX769J-BOOT-PIPELINE.md) measures overlapping reads
  and signature checks for the PID 1 cache.
- [Processor set handoff](NX769J-PSET-HANDOFF.md) and [orderly shutdown](NX769J-ORDERLY-EDL.md)
  describe scheduler and storage behavior across those boots.
- [Display wakeups](../package/display/ProducerWake.md), [buffer allocation](NX769J-GPU-BO.md)
  and the [writer trial](NX769J-METAL-WRITER.md) cover the motion measurements.
- [Calendar refresh](NX769J-CALENDAR-REFRESH.md), [biomed](NX769J-BIOMED.md)
  and [battery sources](nx769j-qbg-audit.md) explain remaining daily use issues.
- [Cooling input checks](NX769J-COOLING-RECHECK.md) cover delayed local
  power admission and the GPU request worker.

- [NX769J-R25.md](NX769J-R25.md) records the signed storage overlay and Android charging evidence.
- [NX769J-R24.md](NX769J-R24.md) separates the R24 build from the last installed image.

- [STATUS-NX769J.md](STATUS-NX769J.md) is the generated objective summary.
- [NATIVEMETAL-IOS27-USERLAND.md](NATIVEMETAL-IOS27-USERLAND.md) is the
  authoritative NativeMetal user-space and device-run record through run 17.
- [NATIVEMETAL-IOS27-HARDWARE.md](NATIVEMETAL-IOS27-HARDWARE.md) preserves the
  early run 3 hardware baseline and should be read with the userland record.
- [EARLY-CDC.md](EARLY-CDC.md) records CDC, watchdog and EDL evidence.
- [IOS-ROOT-STORAGE.md](IOS-ROOT-STORAGE.md) records storage, RamBlock and root
  volume evidence.
- [Resident Data](NX769J-DATA-PROVISION.md) and [migration sessions](NX769J-HFS-GROWTH-EDL.md)
  describe the physical HFSX, bounded checks and archived recovery material.
  Use [post-mount preservation](NX769J-HFS-POSTMOUNT.md) for the current volume.
- [NX769J-PIPELINE.md](NX769J-PIPELINE.md) documents the release state machine,
  fixed log queries, handoff contract and guarded device workflow.
- [HOST-VERIFY.md](HOST-VERIFY.md) records host-side checks.

## Build, flashing and recovery

- [Build Frame 09 and 10 from a clean checkout](NX769J-FRAME-BUILD.md) with the private 24A446 input kit and test the resulting menu in QEMU.
- [UEFI-FIRMWARE.md](UEFI-FIRMWARE.md)
- [FLASHING.md](FLASHING.md)
- [CDC-SCREENSHOT.md](CDC-SCREENSHOT.md)
- [BRING-UP-CAPTURE.md](BRING-UP-CAPTURE.md)

## Hardware and SoC references

- [NX769J-ANDROID-HARDWARE-REFERENCE.md](NX769J-ANDROID-HARDWARE-REFERENCE.md)
- [NX769J-HYPEROS4-FIRMWARE-REVERSE-ENGINEERING.md](NX769J-HYPEROS4-FIRMWARE-REVERSE-ENGINEERING.md)
- [SM8650-BRINGUP.md](SM8650-BRINGUP.md)
- [SM8650-COMMON-EVIDENCE.md](SM8650-COMMON-EVIDENCE.md)
- [official-board-hardware.md](official-board-hardware.md)

## Graphics and Metal

- [Frame 09 Prelink](NX769J-FRAME-09.md) compares two pairs of unattended Frame 07 and 09 handset boots.
- [Fuxi reference](NX769J-FUXI-REFERENCE.md) maps driver differences and groups the four boot captures by time.
- [Frame 08 Prelink](NX769J-FRAME-08.md) records the combined build, host timings and QEMU checks.
- [NX769J performance plan](NX769J-PERFORMANCE-PLAN.md) links the
  [code comparisons and proposed changes](NX769J-PERFORMANCE-CODE-DIFFERENCES.md)
  to their source locations and validation steps.
- [NATIVEMETAL-IOS27.md](NATIVEMETAL-IOS27.md) describes the selected pins,
  build path and NativeMetal client/kernel boundary.
- [SM8650-METAL-REFERENCES.md](SM8650-METAL-REFERENCES.md) records external
  Metal implementations and what is safe to reuse.
- [GPU-NATIVE-METAL.md](GPU-NATIVE-METAL.md) and
  [METAL-FRONTEND-PLAN.md](METAL-FRONTEND-PLAN.md) are historical design
  records.
- [NX769J-GOP-SWAP-CONSUMER.md](NX769J-GOP-SWAP-CONSUMER.md) records the NativeGOP WAIT/completion path and the remaining IOSurface kernel-use requirement.
- [gpu-cx-eligibility.md](gpu-cx-eligibility.md) records GPU power prerequisites.

## Handoff and historical notes

- [NX769J-GPU-TOUCH-IOS27-HANDOFF.md](NX769J-GPU-TOUCH-IOS27-HANDOFF.md) is a
  transfer note from an earlier state. It is not the current status.
- [NX769J-TOUCH-EDGE-IOS27.md](NX769J-TOUCH-EDGE-IOS27.md) records the touch
  edge investigation.
- [ARCTURUS-GRAPHICS.md](ARCTURUS-GRAPHICS.md) is reference material.
- The generated `out/` directory is intentionally excluded from Git. Retain
  raw CDC captures, boot-image hashes and panel frames there when they are
  needed for audit.

## Repository hygiene

`3rd/`, `3rds/`, `.cache/`, `plan/`, `build/`, and `out/` are local-only
reference or generated trees. Do not commit vendor firmware, downloaded
checkouts, build products, raw captures or local virtual environments.
