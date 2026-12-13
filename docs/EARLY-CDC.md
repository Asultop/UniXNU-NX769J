# Early USB diagnostics on NX769J

The 24A446 normal boot image starts the USB console after `ExitBootServices`
and before CPU0 branches to XNU. The first data a host can receive includes
DarwinBoot's kernel and video addresses, entry words, EL1 registers, boot
arguments and observer location. A green square alone only records the loader
handoff. The console cannot report an earlier UEFI failure.

## Build the loader

Use the [standalone defconfig](../README.md#ios-2701-kernel-diagnostics) for
`MH_EXECUTE`. The measured build used UniXNU `0ae5817064e64896e2bdb1b73ec5bbce6d7d68ff`,
DarwinBoot `59fcf5d493a579d1a8a81b758a06686ff23f3910` and LLVM from Android
NDK `28.2.13676358`. The test loader also carried the board's USB firmware
observation patch. From this checkout, use a private DarwinBoot source copy
and a new staging directory outside it.

```sh
PATCH="$PWD/patches/drivers/DarwinBoot/nx769j-usb-firmware-observation.patch"
git -C "$PRIVATE_DARWINBOOT" apply "$PATCH"
python3 scripts/build-nx769j-early-cdc.py --llvm-bin "$LLVM_BIN" \
  --binary "$WORK/observer.bin" --darwinboot "$PRIVATE_DARWINBOOT" \
  --stage "$WORK/loader-early"
```

Apply the observation patch once. The script stages `DarwinBootPkg`, applies
`nx769j-early-cdc.patch` and embeds the observer. Put `$WORK/loader-early`
before any other DarwinBoot checkout in EDK II `PACKAGES_PATH`. Rebuild the
normal board FD with `-D NX769J_POWER_ON_MENU=1 -D NX769J_CDC_HAL=1`. Check
that `FVMAIN.Fv` fits `0x410000` bytes, `SILICIUM_UEFI.fd` is `0x300000` bytes
and the extracted DarwinBoot EFI contains the observer binary. Follow the
[normal image procedure](UEFI-FIRMWARE.md#build-and-check-the-image-locally).
Use a separate output path for each candidate and run the entry and both
menu checks in QEMU before handset testing.

The normal menu supplies `cpus=1 nx769j-cdc=1 nx769j-cdc-wd=1 nx769j-cdc-early=1`.
DarwinBoot allocates 48 low pages for code, stack and DMA, locates the unique
64-byte-aligned `NX27LOG1` mailbox in a writable kernel segment, then starts
MPIDR `0x100` with PSCI. The phone route uses a 2 GiB XNU window in high RAM
and the `0xe3940000` framebuffer. The Android action does not start CPU1.
The eight CPU nodes remain in the ADT. XNU must leave CPU1 and DWC3 to the
observer until an explicit ownership transfer exists.

CPU0 publishes ordered milestones, early exception registers and a 64 KiB
console ring. The observer can run through a CPU0 panic. A CPU1 fault, an
unbounded MMIO stall or a SoC hang can still prevent the software watchdog
from running. The observer does not implement the 20F66 screenshot or key
injection commands. Record panel observations separately.

## Capture one attachment

Use Python with pyserial. Run `python scripts/probe-usb-console.py` to list
USB serial functions. Start capture before reset and give each run a new file.
The phone used USB `1-2.2` on this host. Match the actual port location on
other hosts. `1209:316d` with serial `NX769J-24A446` is CDC. `05c6:9008` is EDL.
COM numbers can change.

```sh
python scripts/probe-usb-console.py --usb-id 1209:316d --location 1-2.2 \
  --build 24A446 --early --watchdog --verify-watchdog-return \
  --seconds 95 --out boot-fed.cdc
python scripts/probe-usb-console.py --usb-id 1209:316d --location 1-2.2 \
  --build 24A446 --early --verify-unfed-return --seconds 105 --out boot-unfed.cdc
```

Run these on separate boots. The fed test sends one token every three seconds,
requires its ACK within six seconds and stops after four ACKs. The second test
keeps DTR asserted without writing a FEED. It requires the observer's 45/15
second banner. The initial lease starts before enumeration, so opening late
can fail the timing check. Both tests require a fresh 9008 on the same USB
path. A serial error or a reset screen alone cannot establish this.

For continuous capture use `--watchdog` without the verification switches.
Keep feeding until the capture deadline. To request EDL immediately, close
the capture handle while the lease is live and run
`python scripts/request-nx769j-edl.py --port COM20` using the current CDC port.
Check for `NX769J EDL REQUESTED`, detachment and the new 9008 function.

`--early` accepts the DarwinBoot marker as evidence of handoff. Without it,
`--build 24A446` requires the XNU IRQ marker. The detector separates inserted
CPU1 checkpoint and ACK frames from XNU text while retaining every raw byte.
A panic or early exception returns 1 even when the reset test succeeds.
The boot result and the recovery measurement are independent.

## Phone evidence

These local runs used the normal dual-boot image. Each changed image had
an independent backup, QEMU checks, a `boot_a`-only install and a full 96 MiB
readback. Repeated runs of image 04 only re-read the GPT and `boot_a`, then
reset. The hardware tests did not resize a partition or write `userdata`.

| Local run under `out/ios27/` | Raw bytes | ACKs | Last observation | Same-path 9008 |
| --- | ---: | ---: | --- | ---: |
| `hw-early-01` | 1223 | 4 | image rebased | 15.283 s after ACK |
| `hw-early-02` | 1421 | 4 | static_if fault | 15.474 s after ACK |
| `hw-early-03` | 12716 | 4 | corecrypto POST panic | 15.464 s after ACK |
| `hw-early-04` | 14678 | 4 | Image4 panic | 15.478 s after ACK |
| `hw-early-04-manual` | 14657 | 3 | Image4 panic | 0.571 s from EDL request |
| `hw-early-04-no-feed` | 14574 | 0 | Image4 panic | 45.094 s from open |
| `hw-early-04-lease` | 14574 | 0 | Image4 panic | 45.087 s from open |
| `hw-early-04-recheck` | 14692 | 4 | Image4 panic | 15.474 s after ACK |

In the second unfed run the observer inserted `NX769J EARLY panic` inside
the IRQ marker. A raw substring assertion failed after the verified return.
Offline replay recovered the complete marker. The final fed run reported
both markers and the panic on the live attachment.

The fault in run 02 had `ESR=0x96000004`, `ELR=0xfffffff007358bec` and
`FAR=0x002000000019a230`. Standalone XNU had chained fixups and an empty
`__thread_starts`. The native defconfig restored threaded starts. Run 03 used
`.unstripped.noctf` and failed POST with `-2074`. Run 04 used the sealed
`.unstripped`, passed all POST tests and reached `kernel_bootstrap_thread`
with interrupts enabled. USB then recorded the following failure.

```text
panic(cpu 0 caller 0xfffffff007c20478): image4 interface not available @kern_trustcache.c:592
```

This diagnostic kernel contains no IPSW drivers. The Image4 interface was
absent when `trust_cache_init` ran. The system root, user space, UFS, touch,
physical keys, iOS display, SMP and GPU remain unverified on 24A446.

| Local artifact | SHA-256 |
| --- | --- |
| `hw-early-04/after/boot_a.img` | `0ba4785d30d2d04c02f68ae4dda2d30bccb2e11b8897383ae6fb02df09a94d39` |
| `early04/kernel.macho` | `64cf11ea74b224368cd763e578035cbc35a7624c61faf9d2963388344e5f886d` |
| `early04/dual.fd` | `0defc6086caa7d39f2945bd3a24f7171c0731cb4eb99700acb20219e144ce497` |
| `early04/observer.bin` | `6c69d0196d40dcaab4f110d5fffc9a3acd534645a1e18b9bba3f3ef73a94a6ce` |
| `hw-early-04-recheck/boot.cdc` | `b52c507648b03a6f3214db52ef7fd385bc4fd2aa15533e0d6edeee075a3b8595` |

Preserve the pre-24A446 dual-boot backup at `out/ios27/hw-native-01/before/boot_a.img`
(`50ad50182b5dec09ccdaee5b47f28613db6a3f4084caba292f0488274ea494f7`) and
Tango Android at `out/android-restore-20261211-080401/after/boot_a.img`
(`5934e1c72fdf76a24cf6ebf85ba3bdfde0584e8bbd27c0e02b0eb7a4170d5110`).
These files and USB captures stay outside Git.
