# NX769J power-on UEFI menu

## Boot behavior

A normal power-on in slot A must show Android and UniXNU without a recovery key, a PC or an Android reboot request. Volume up and down move the selection. Power confirms it. List UniXNU first and boot it after eight seconds. List Android second. A key press cancels the countdown. Android must reach the existing HyperOS installation. UniXNU selects DarwinBoot and the 20F66 kernel with CDC and a dedicated UFS root. Reaching the iOS lock screen is a separate checkpoint.

## Normal boot image

Use a dedicated v4 `boot_a` image for this mode. Use the Tango kernel and boot header from the installed Android image as inputs and retain the original Android `vendor_boot_a`, `init_boot_a` and `dtbo_a`. ABL constructs the normal boot arguments, bootconfig and initrd on every boot. Carry the board FD, Tango Image and the UniXNU FAT in the kernel member so the FAT never replaces the Android initrd. A persistent slot change or a recovery request would also change the next power-on path. The two menu entries should launch their respective kernels in the current session.

The host sizing experiment used the original Tango Image (37,089,200 bytes), a 3 MiB FD and the 64 MiB FAT. The existing FAT has 9,639,936 bytes free. Staging the kernel outside the FAT at bundle offset `0x02800000` leaves room for Tango's `0x02720000` runtime extent at the front. The uncompressed test bundle was 146,141,104 bytes. Its gzip member plus transport DTB occupied 25,341,686 bytes before the Android header, padding and AVB metadata. The A-slot boot partition is 100,663,296 bytes. This experiment used the previous shim and FD solely to measure capacity.

## Handoff requirements

- The normal-entry shim must advertise the complete ARM64 image size, retain the FDT pointer from ABL in x0 and pass the bundle location through a documented board interface. Validate the loaded bundle and its extents against the actual FDT, initrd, firmware, and reserved-memory ranges before use. Confirm ABL accepts the decompressed size and transport DTB placement.
- Expose the bundled FAT through the existing read-only firmware Block I/O interface. The current recovery driver searches the ABL initrd for a framed FAT. A normal boot supplies the original Android initrd there and needs a different FAT source.
- Android selects a board handoff that stages the original unmodified Tango Image and exits boot services. Preserve the full live FDT and ABL-built initrd including the bootconfig trailer. Use the ARM64 Linux entry contract, with interrupts masked, the MMU disabled, coherent instruction and data caches, x0 pointing to the FDT, and x1 through x3 zero. Validate a detached trampoline and all copy ranges before exiting boot services. Report a preflight failure on screen and return to the menu while firmware services are available.
- On the observed Android boot the FDT was 854,803 bytes and the initrd occupied `[0xb7591000, 0xb7ffe780)`. The board firmware reserves the kernel window at `0xa8000000`. These addresses are from one boot. Read the actual extents at runtime, including the full runtime kernel size from its header. Check the physical load base and the exception level on the handset.
- Keep the installed recovery test entry available during development. The original zero-kernel recovery can depend on the normal boot image for its kernel. Restoring only that recovery while the ordinary boot image contains UEFI needs a separate TWRP test. The verified EDL backup of `boot_a` and the pre-test `recovery_a` is the rollback path to the original pair.

## Memory ownership and failure handling

The packer must check the planned decompression range against the specific ABL load bounds before installation. A shim cannot undo a collision during ABL decompression. For the first build, require the bundle, Tango runtime destination, live FDT and live initrd to be in the board's reserved `Kernel` window, and the three live inputs to be mutually disjoint. The pinned shim must check the real load address and these limits before copying the FD or starting SEC. Check the complete FDT header size and initrd length with overflow-safe bounds. Preserve those ranges across SEC and DXE. The first build keeps the FDT and initrd in place. Reject an incompatible layout before a destructive copy. This also applies if the original FDT lies outside that reserved window. Confirm the real FDT address as part of bring-up.

Allocate separate executable trampoline pages before the final memory map. Prove that the running trampoline, its stack and the map buffer are outside every kernel copy and zero-fill range. Preflight failures in the active menu must suspend automatic selection and leave the on-screen error visible. After the first `ExitBootServices` call, a stale key triggers a bounded memory-map refresh and retry. A terminal failure after that point halts for physical EDL recovery. Verify preflight rejection and the stale-key retry in the host handoff test.

Keep independent host copies of the verified original boot and recovery pair. Physical EDL entry is the rescue path for this trial. If rollback is needed, read back both restored partitions and verify ordinary HyperOS boot and physical-key TWRP entry separately. The new default boot image must also be tested with recovery selection to identify what remains accessible during the trial.

## Acceptance

1. Unpack the normal boot candidate and compare the Tango Image and all UniXNU payload files with their inputs. Verify v4 image geometry, the AVB footer, runtime extents and rejection of a truncated or overlapping bundle.
2. Exercise both menu selections and timeout on the host. Verify the Android handoff with a diagnostic ARM64 guest that checks the FDT, initrd contents, argument registers and MMU state. A reset or a QEMU Linux boot with a different initrd cannot establish handset compatibility.
3. Back up the active boot image, write only the intended boot partition and verify the complete readback. From a normal handset power-on observe the menu, press power on Android and wait for ADB on the same serial. Verify a new boot ID, `_a`, the Tango release, `sys.boot_completed=1` and read-write F2FS `/data`. Repeat a normal reboot and observe the menu again. Select UniXNU separately and capture its DarwinBoot or XNU checkpoint.
