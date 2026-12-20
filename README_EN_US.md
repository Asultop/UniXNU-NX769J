# UniXNU-NX769J

[简体中文](README.md) · **English (US)**

UniXNU-NX769J is an iOS port for the **nubia REDMAGIC 9 series**. Built on UniXNU, it boots the XNU kernel through UEFI and runs iOS directly on phones powered by Qualcomm’s Snapdragon 8 Gen 3.

This repository covers boot support, the device tree, drivers, graphics, and storage for the NX769J. The port keeps Android installed and lets users choose between iOS and Android at startup.

## Device information

| Item | Specification |
| --- | --- |
| Target models | REDMAGIC 9 Pro, 9 Pro+, 9S Pro, and 9S Pro+ |
| Codename | NX769J |
| Processor | Qualcomm Snapdragon 8 Gen 3 (SM8650) |
| GPU | Adreno 750 |
| Display | 1116 × 2480, up to 120 Hz |
| Touch controller | Goodix 9916R |
| Storage | UFS with A/B partitions and a dedicated APFS Data volume |
| Target OS | iOS 27.0.1 (24A446) |
| Kernel | XNU 12377.121.6, arm64e |

## Port status

The NX769J boots iOS to the Home Screen on physical hardware. The Lock Screen, wallpaper, Control Center, and Settings all render on the device. Touch gestures and physical buttons work.

**NativeMetal V2** drives the Adreno 750 for hardware rendering, GPU color conversion, and triple-buffered direct scanout. R82 enabled **120 Hz** display mode and averaged about **68 FPS** during Home Screen swipes.

The port is experimental. Charging, wireless connectivity, cellular service, audio, camera support, and compatibility with some apps remain works in progress.
