# NX769J documentation index

The repository documents several generations of board bring-up. Use the current
records first; treat the older files as provenance, not as current status.

## Current status and hardware evidence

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
- [HOST-VERIFY.md](HOST-VERIFY.md) records host-side checks.

## Build, flashing and recovery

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

- [NATIVEMETAL-IOS27.md](NATIVEMETAL-IOS27.md) describes the selected pins,
  build path and NativeMetal client/kernel boundary.
- [SM8650-METAL-REFERENCES.md](SM8650-METAL-REFERENCES.md) records external
  Metal implementations and what is safe to reuse.
- [GPU-NATIVE-METAL.md](GPU-NATIVE-METAL.md) and
  [METAL-FRONTEND-PLAN.md](METAL-FRONTEND-PLAN.md) are historical design
  records.
- [gpu-cx-eligibility.md](gpu-cx-eligibility.md) records GPU power prerequisites.

## Handoff and historical notes

- [NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md)
  is the current resident SpringBoard transfer note through r207. The handset
  still stops at the lsd abort loop.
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
