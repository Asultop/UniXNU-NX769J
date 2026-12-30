# UEFI firmware design for NX769J

This is the design for `uefi-nx769j`, the Mu-Silicium platform package that
`./unixnu build firmware --uefi ../uefi-nx769j` builds. It states what the
package must contain, where every value comes from, and which values are still
open. The machine-readable part lives in [`board.toml`](../board.toml)
`[firmware]`; the files to place in the Mu-Silicium checkout are staged under
[`firmware/`](../firmware/).

The active power-on and UniXNU build path documented here targets 24A446.
Older profile-specific sections are retained as historical evidence.

Read it alongside [UEFI firmware](https://unixnu.com/porting/uefi-firmware),
which specifies the integration contract this design has to satisfy.

## Normal boot volume

For the 24A446 diagnostic target, the normal power-on menu reads a 128 MiB
FAT32 volume from RAM. ABL decompresses the bundle containing the Android
kernel, entry code, BootShim, UEFI and FAT. The saved Android v4 boot header
and the 96 MiB `boot_a` geometry stay in use. The build works on local files
and needs no change to the GPT, `userdata`, `unixnu`, `vendor_boot` or
recovery. **Never flash the raw FAT, FD, kernel or generic boot image.**

The menu selects UniXNU after eight seconds. Its second entry hands control
back to the original Android kernel with the saved header, FDT and initrd.
Recovery still uses the framed 64 MiB volume described below.

### Capacity limits

The entry accepts a 64 or 128 MiB volume at offset `0x02b21000` from the
Linux Image base. The large volume requires `NX769J-FAT-RAM02` at boot info
offset 144 and matching support in the entry and `Nx769jPowerOnFatDxe`.
Both check the declared length, 512-byte sector count and FAT signature.
Block I/O is read-only. A 128 MiB volume ends at LBA 262143.

On the recorded Tango layout the uncompressed 128 MiB bundle ends at
`0xb2ba1000`, including ABL's `0x80000` gzip load offset from `0xa8000000`.
That leaves 71.93 MiB before the observed FDT at `0xb7390000`. The initrd
occupies `[0xb7591000, 0xb7ffe780)`. Verify the live layout again after an
Android firmware change. A 208 MiB volume would overlap this FDT.

The packer checks the other limit after compression. The 4096-byte v4 header
plus the page-rounded gzip stream and transport DTB must fit the maximum
reported by `avbtool` before appending the footer. This was 100593664 bytes
on the 100663296-byte backup. The final file fills the partition. Free space
in the table measures how much larger a future build can be.

| Input | FAT free (MiB) | Gzip + DTB (MiB) | Space before AVB limit (MiB) |
| --- | ---: | ---: | ---: |
| Strict 24A446 fileset on NX769J | 37.554 | 41.669 | 54.258 |
| Native 24A446 diagnostic image | 103.560 | 23.315 | 72.613 |
| Incomplete 89.328 MiB fileset, sizing only | 37.554 | 41.662 | 54.266 |
| Same sample with 20F66 GPU addon | 28.742 | 50.403 | 45.523 |
| Same sample with GPU addon and 20F66 Data seed | 27.272 | 50.978 | 44.949 |

The last three rows measure allocation and compression in a temporary copy.
That earlier fileset had 15 unresolved references in nine components.
The strict build in the first row resolved them all. Both diagnostic builds
exclude the GPU addon and Data seed. Measure both limits again after adding
drivers. DXE drivers have a separate 3 MiB firmware limit. The original host
fixture left 2213712 bytes in `FVMAIN_COMPACT`. Check the FDF and build log
after each change to the firmware.

### Build and check the image locally

1. Build the [24A446 kernel](../README.md#ios-2701-kernel-diagnostics).
   From the UniXNU checkout, run `./unixnu payload -D "$D"
   --trust-cache "$TRUST_CACHE" --unique-chip-id "$PLATFORM_SEED"` with the
   D94AP bundle and the private board seed. Keep `payload.img`, `payload.json`
   and `kernel.json` from the same build. For the strict build pass
   `--kernel "$WORK/kernel/kernel.macho"` to `./unixnu payload` and compare
   both kernel hashes in `payload.json` with `candidate_sha256` in `kernel.json`.
   The diagnostic menu excludes Data.
2. Rebuild the board entry with `python3 scripts/build-power-on-entry.py --llvm-bin
   "$LLVM_BIN" --libfdt "$LIBFDT" --out "$ENTRY"`. Build the menu with
   `UNIXNU_EDK2="$EDK2" bash firmware/menu/build-selector.sh --power-on
   "$UNIXNU" "$UEFI/Binaries/nx769j"` and the board FD with
   `NX769J_POWER_ON_MENU=1` and the [staged observer](EARLY-CDC.md#build-the-loader).
   Use the normal DXE driver and the `High_RAM`
   descriptor. The recovery FD cannot publish this volume.
3. From the device repository, use Python 3.11 or later with `pyfatfs`
   (tested with 1.1.0). Supply the pinned Android kernel backup, BootShim,
   transport DTB, captured ABL FDT and an unused output path. `$WORK` is
   `out/nx769j/ios-27.0.1-24A446/nx769j_ios27` for the fileset or its sibling
   `nx769j_ios27_native` for the standalone kernel.

```sh
python3 scripts/build-power-on-image.py \
  --boot "$TANGO_BACKUP" --entry "$ENTRY" --shim "$BOOTSHIM" --fd "$FD" \
  --dtb "$TRANSPORT_DTB" --abl-fdt "$ABL_FDT" --fdt-address 0xb7390000 \
  --fat "$WORK/payload/payload.img" --payload-report "$WORK/payload/payload.json" \
  --kernel-report "$WORK/kernel/kernel.json" --avbtool "$AVBTOOL" --out "$BOOT_IMAGE"
python3 scripts/test_power_on_capacity.py -v
python3 scripts/test_power_on_image.py --boot "$BOOT_IMAGE" --abl-fdt "$ABL_FDT" \
  --llvm-bin "$LLVM_BIN" --qemu "$QEMU_AARCH64"
```

The packer checks the digest of every listed payload file, the D94AP ADT
and the kernel report. A fileset needs the pinned donor, selected roots,
initializer and complete mapping with no missing or stubbed targets.
It verifies the AVB hash footer with algorithm `NONE`, decompresses the
result and reconstructs the original Android kernel byte for byte. This
does not establish a manufacturer signature. The legacy flash helper rejects
oversized and raw inputs locally. It does not check live partition boundaries,
make a backup or verify a device readback.

### Host evidence and remaining checks

The saved 128 MiB diagnostic candidate has SHA-256
`3dde9b01bb66ff69e56f854297591e7ff5017507b3a60b05a9873eeda8c5b229`.
Repacking the same inputs reproduced the file. A fresh ADT has a new random
seed. The 64 MiB compatibility candidate with fixed FAT timestamps has SHA-256
`f0d44f8f6ae8bd602585df6d0aba629249f0252d0da6e416ed0377d88b85e4dd`.

QEMU passed 11 entry cases at 128 MiB and 10 at 64 MiB, including the last
word after relocation, Tango entry and rejection of invalid lengths and
BPBs. A separate EFI fixture exercised the board Block I/O functions at the
last sector, rejected reads past it and rejected writes. With the diagnostic
menu, DarwinBoot validated its inputs and reached the boot services exit.
The Android fixture checked the restored header, registers, FDT and initrd.

The two hashes above belong to host fixtures. A later [observer image](EARLY-CDC.md#phone-evidence)
booted through ABL and reached both the DarwinBoot and XNU CDC markers on
NX769J. Its 3 MiB FD has 2200312 bytes free in `FVMAIN_COMPACT`. Physical
menu input and Android boot completion remain unverified for this image.
The [strict fileset](EARLY-CDC.md#strict-fileset-on-nx769j) used the same FD.
The 96 MiB `boot_a` readback matched the QEMU-tested image. Its UniXNU action
reached the APFS media wait on the phone. QEMU checked the Android return path.
An Android desktop boot with this image remains unverified.
No storage, iOS display, touch or GPU result from 20F66 qualifies 24A446.

## Recovery image and menu actions

Normal power-on on the restored NX769J selects slot A. The HyperOS4 firmware
contains `LinuxLoader` in `abl.img` (SHA-256
`670c302f8059926626efc4ad5c88c82bec76a7de92ae2c385a5590243b04b1d5`).
The saved Tango `boot_a` has a 37,089,200-byte arm64 kernel and an empty
ramdisk. `init_boot` supplies the generic ramdisk and `vendor_boot` supplies
the vendor ramdisk and DTBs. The stock and TWRP v4 recovery images have a zero
kernel size. In the extracted LinuxLoader, RVA `0x1a128` checks for a v3 or
later header, then `0x1a130` reads the kernel size at offset 8. A zero size
enters the path that logs `Recovery partition has no kernel`. TWRP therefore
uses Tango from `boot_a` with the recovery ramdisk from `recovery_a`.

The intended A-slot `recovery_a` image is `TWRPNX769J.img`. It is 104,857,600
bytes with SHA-256
`cbd81f25fa8b6746e26eb2eaf5deec9a13ab1e08965b18fda867cc601030df6b`.
Its v4 header declares no kernel and a 48,973,166-byte legacy-LZ4 ramdisk with
CRC32 `0x209f0dd8`. The December 17 full `recovery_a` readback matched those
bytes. The earlier custom UniXNU recovery-menu image and the 35,622,088-byte
Android-15 recovery are not TWRP targets.

The normal 96 MiB `boot_a` image carries the UEFI menu. Its actions are:

| Entry | Normal boot | TWRP initrd present |
| --- | --- | --- |
| Android | Hand Tango the active Android kernel, FDT and initrd. | Clear the recovery request and cold-reset to Android. Do not launch TWRP under the Android label. |
| TWRP | Write the PMK8550 recovery reason, verify readback and cold-reset. ABL then boots `recovery_a`. | Hand the exact TWRP initrd and Tango kernel to Linux. |
| EDL | Run the checked SMCCC/Cookie/SCM sequence. | Same action. |
| UniXNU | Start the selected XNU kernel through DarwinBoot. | Same action. |

The recovery image recognizer accepts only the pinned TWRP ramdisk length and
CRC. Keep the app, `Nx769jPowerOnFatDxe`, the firmware volume and the normal
boot image together. Mixing the menu with an older recovery driver leaves
Android and TWRP indistinguishable.

Build the primary FV application in the board firmware workspace. It uses the
phone icon for Android and keeps the volume and power key hints on screen.

```sh
UNIXNU_EDK2="$EDK2" bash firmware/menu/build-selector.sh --recovery \
  "$UNIXNU" "$UEFI/Binaries/nx769j"
```

Build the board FD using the probe configuration with
`-D NX769J_RAM_PROBE=1 -D NX769J_RECOVERY_MENU=1`. The following commands
build a host-only custom recovery menu from that FD, the existing NX769J
BootShim and transport DTB, and three verified CDC payload files. `KERNEL_SHA`
identifies `kernel.macho`.

```sh
uv run --no-project --with pyfatfs==1.1.0 --with 'setuptools<81' python scripts/build-ram-probe-payload.py \
  --mode recovery-menu --payloads "$PAYLOADS" --cdc-kernel-sha256 "$KERNEL_SHA" \
  --out stage-recovery --qemu-fd "$FD"
uv run --no-project --with pyfatfs==1.1.0 --with 'setuptools<81' python scripts/build-recovery-menu-image.py \
  --fd "$FD" --shim "$SHIM" --dtb "$TRANSPORT_DTB" --fat stage-recovery/initrd.fat \
  --avbtool "$AVBTOOL" --out stage-recovery/NX769J-recovery-menu.img
uv run --no-project --with pyfatfs==1.1.0 --with 'setuptools<81' python scripts/verify-menu64-payload.py \
  --recovery-esp stage-recovery/qemu-esp.img --out recovery-qemu-check
```

`NX769J-recovery-menu.img` is not a substitute for TWRP. Do not install it over
`recovery_a` when the normal menu's TWRP entry must boot `TWRPNX769J.img`.
Installing a recovery menu in the normal boot path can create a reset loop.
The physical checks for this port are recovery-key entry, Android from TWRP,
TWRP from the normal menu, EDL, and UniXNU. QEMU can check navigation and
handoff selection but cannot establish ABL partition selection or an Android
desktop boot.

The host-built candidate on December 11, 2026 was 104,857,600 bytes, SHA-256
`b67a8acaa3da3255c9877fc64bbf680de0a9c7e32cd40f9c26b9097053b3ad1f`. The Windows QEMU run used the primary application from
that FD and the matching menu. Volume-key equivalents moved focus from Android
to UniXNU and back. Enter selected Android and requested a reset. The timeout
selected Android and the UniXNU entry reached DarwinBoot `ExitBootServices`.
QEMU loaded its own ESP. ABL recovery selection and the framed recovery
ramdisk handoff are handset checkpoints.

## Ordinary power-on after the recovery installation

On December 11, 2026 the handset's LUN 4 primary GPT matched the previous EDL read. The active `boot_a` hash was `5934e1c72fdf76a24cf6ebf85ba3bdfde0584e8bbd27c0e02b0eb7a4170d5110`. The original `recovery_a` occupied 25,600 sectors of 4,096 bytes at LBA 313990. Its full backup had SHA-256 `75b30836a9d16a105e7648f9f4e8ff39c822a6b83ebd7b0a4fa0a2b615c6361a`. The bootloader command in `misc` was empty. The toolbox wrote the dedicated recovery candidate and its full 100 MiB readback matched `b67a8acaa3da3255c9877fc64bbf680de0a9c7e32cd40f9c26b9097053b3ad1f`.

After an ordinary EDL reset the owner observed the phone start Android directly. ADB reported `sys.boot_completed=1`, slot `_a`, HyperOS `OS4.0.0.10.XPACNXM` and kernel `6.1.118-Tango-Dragon-AsulTop-1.1.4`. User 0 reached `RUNNING_UNLOCKED`, `/data` was read-write F2FS, and three previously recorded file hashes matched. The recovery-key path and the Android menu action still require independent observations. The original recovery backup matches the host file `twrp/recovery.img`.

The [ordinary power-on menu design](superpowers/specs/2026-12-11-nx769j-power-on-menu.md) uses the active boot entry and preserves the Android initrd for a direct kernel handoff. The recovery menu's cold reset would return to the ordinary boot entry and show the menu again if installed there.

## Installed A-slot entry probe

`NX769J_RAM_PROBE=1` selects the reduced DXE volume by default. The list in
`Include/Probe/` retains HII before USB keyboard binding, the FAT ramdisk stack,
SimpleFb and DarwinBoot. The complete driver list remains available with the
EDK II build option `-D NX769J_RAM_PROBE=0`.

On 2026-12-11 the full driver build reached DXE on the handset. The first
reduced build reached the UniXNU application and displayed `System selector
returned: Access Denied` when its EFI entry tried to launch a second selector.
The screen repeatedly redrew. The exact EFI call returning that status was
not captured. The direct probe uses the application and loader already in the
firmware volume. Its root configuration is `firmware/menu/ram-probe.toml`.

Build the physical FAT with the three pinned 20F66 files from the halted probe.
Pass an unused output directory. Add `--qemu-fd <board.fd> --seven-zip <7z>`
to produce a separate QEMU ESP with the same menu and probe.

```sh
uv run --no-project --with pyfatfs==1.1.0 --with 'setuptools<81' python scripts/build-ram-probe-payload.py --payloads <probe-payloads> --out <output-directory>
```

The 64 MiB `initrd.fat` belongs in the single vendor ramdisk of the v4
`vendor_boot_a` test image. The menu offers an eight-second countdown to the
XNU entry probe. The second entry, `shutdown`, asks `Power off the device?`
and requests a firmware shutdown on confirmation. Restoring HyperOS from a PC
is a separate procedure.

In QEMU the direct menu reached the probe's `WFE` at `0x4b8114e4` without
input. Manual shutdown selection and confirmation produced `action: shutdown`
and the VM exited. The handset write for this revision covered `vendor_boot_a`
alone. Both A-slot partitions were read back before the normal reset. The
expected panel checkpoint is a 24 by 24 blue square at the lower right.

On the handset the direct probe displayed `DBI dump table info not found,
Status = (0x0)`. In the reduced FD, `EnvDxeEnhanced` registers the callback
at RVA `0x163c` with `gEfiEventExitBootServicesGuid`. A null table lookup at
`0x16a8` takes the logging branch. After the print at `0x16e8`, execution
continues to the firmware milestone call at `0x16fc`. The message places the
handset in the exit callback. Confirm kernel entry separately with the blue
square. For the current probe, its top left is at `(width - 84, height - 48)`.

On the same handset the owner then saw two squares near the lower right.
DarwinEnter paints the left square green after ExitBootServices. The code at
the instrumented 20F66 kernel entry paints the right square blue and waits in
`WFE`. This confirms the handoff through kernel entry on the physical phone.
The owner also observed that the volume and power keys did not change the
selection before the eight-second timeout in the USB-keyboard-only build.

The RAM probe now includes `Nx769jKeysDxe` and Silicium `KeypadDxe`. On bus 0
of the SPMI arbiter (EE 0) it samples PON at SID 0, PID 0x13 for power and
volume down, and active-low PM8550 GPIO6 at SID 1, PID 0x8d for volume up.
These are the inputs in the HyperOS 4 DTBO. The board reuses `ShengSpmiKeys.h`
from `UniXNU/uefi-sheng` revision `4e782bdcb040f3e5b1754b7f11f28a75e1a98871`.
The controller publishes the console-input marker and the keypad protocol.
KeypadDxe supplies SimpleTextIn and SimpleTextInEx on that handle.
The adjacent `Test/keys_host.c` checks APID lookup, eight sampled key
combinations, power-key debounce and channel errors using fixed registers.
Compile and run it with a host C compiler.

On the handset tap volume down during the countdown. The highlight should
move to `shutdown` and stay there past eight seconds. Tap volume up and check
that it moves back to UniXNU. To test power, select `shutdown` again and tap
power once for the confirmation dialog. Release and tap power again to confirm.


## Historical 20F66 kernel record

On December 11, the owner confirmed working volume and power input in the menu
with the `44faf81` FD. The two squares in the entry-hold image are its terminal
checkpoint. The `kernel-progress` menu uses the same FD and its second entry
still powers off the phone.

Prepare the three inputs for `--mode kernel-progress` in a separate directory:

1. Copy the prelinked 20F66 kernel with SHA-256
   `9cb56674e395d6b78745e505c3d8a4c8b3def8576e11993801d0902c6d552a6e`.
   In UniXNU `0ae5817064e64896e2bdb1b73ec5bbce6d7d68ff`, run
   `UNIXNU_UEFI="$PLATFORM" python3 scripts/patch-xnu-entry-probe.py "$INPUTS/kernel.macho" --no-reset --panic-screen`
   on that copy. The blue square precedes the original first CPU branch. The
   magenta square precedes the write to `SCTLR_EL1`. Once mapped, the console
   can replace both squares with text.
2. Apply `patches/unixnu/adt-manifest-properties.patch` to a separate checkout
   of that UniXNU revision. Regenerate the probe ADT with the same board DTB,
   merged 20F66 profile, handset chip ID and `payload.adt.owned_memory_size`
   of `0x10000000`. Call `unixnu.devicetree.generate` with `data=False` and
   `trust=True`. This serializes the profile's existing properties into the
   one `/chosen/manifest-properties` node. The previous generator left it empty.
   Save the 15,156-byte tree as `kernel.macho.adt`.
3. Use the unchanged `kernel.macho.trustcache` from the entry-hold image.

```sh
python scripts/build-ram-probe-payload.py --mode kernel-progress --payloads "$INPUTS" --out "$IMAGES" --qemu-fd "$FD" --seven-zip "$SEVEN_ZIP"
python scripts/verify-ram-progress-payload.py --esp "$IMAGES/qemu-esp.img" --out "$NEW_LOG_DIR"
```

The packer checks all three file hashes. The handset FAT contains those files
and the menu. With `-v debug=0x8` the linked `NativeUfs::start` returns before
accessing the controller. This payload carries no root volume.

On Windows QEMU, both `_arm_init` and `_kernel_bootstrap` executed. The original
probe ADT then produced `failed to read boot nonce hash`. The regenerated ADT
advanced to `CPU configuration in device tree is invalid` at
`AppleARMCPU.cpp:111`. The latter panic reproduced with two virtual CPUs and
with eight virtual CPUs and GICv3. Capture the handset's own first panic line
and frames to compare. The shutdown entry also exited QEMU on confirmation.

The first continuing 96 MiB `vendor_boot_a` image read back after the A-slot write has
SHA-256 `5a0916989bea96d6c6f6fd9486101a53251f42d969571dd4db28c4856da54c30`.
The before and after `boot_a` hashes match at
`c4bd9e369db9c6fce4805d4ccc1262960822dd620cd99382c5382adc31e20014`.
The owner read a panic on that handset at `OSMetaClass.cpp:896`. The kernel and
`com.apple.iokit.IOHIDFamily` both registered `IOHIDEventService`. The actual
installed profile in the build guest still selected six extra Apple roots.
Copying a directory onto an existing profile directory had left a nested copy.
Refresh the active profile before a local build and check the installed file:

```sh
profile=ios-16.5-20F66
mkdir -p "$CORE/profiles/os/$profile"
cp -R "$DEVICE/os-profiles/$profile/." "$CORE/profiles/os/$profile/"
cmp "$DEVICE/os-profiles/$profile/profile.toml" "$CORE/profiles/os/$profile/profile.toml"
```

Re-prelinking the identical native executable with the repository profile
reduced the executable closure from 30 to 24 kexts. The new Mach-O has zero
IOHIDFamily entries in `__PRELINK_INFO` and retains the built-in
`IOHIDEventService::gMetaClass`. The prelink wrapper now rejects a closure that
would reintroduce this duplicate. The new `vendor_boot_a` read back as
`8a5c6b0851e2e1465b23adc92e7cc5268da76e42cb53ef1aedb81ed53a17d875`.
On December 11 the owner reported `AMFI: No PMGR?` at
`ConfigurationSettings.cpp:152` on that image. XNU passed the HID registration
failure. The 64 MiB FAT contains only the menu, kernel, ADT and trust cache.
Its 256 MiB kernel memory window contains no packed root volume.

### PMGR and the reference lock screen

`3rd/UniXNU-NX769J` at `841a86ac`, `docs/DEVICE-EVIDENCE.md` lines 131-162,
records the same PMGR panic. Its `nopmgr` experiment skipped the developer-mode
PMGR lookup and next reached `IOFindBSDRoot`. The reference later supplied the
OS and SystemOS volumes and writable Data. Its route to SpringBoard also used
the PAN fix, board display and watchdog, a larger memory window and the 4 KiB
page fix. The `skipsetup` run reached the lock screen. `touch3` recorded Goodix
touch. These are observations from the reference handset. Its UFS windows
occupied Android userdata and cannot be used in this handset's test layout.

The installed 20F66 kernel contains ApplePMGR. Its executable and AMFI's
executable both match their original hashes in the prelink report. The native
kernel has no `_sheng_pmgr_run` symbol. Adding `pmgr=2` to the menu alone would
leave the platform provider absent. The sheng builder checks a different
ApplePMGR executable hash and class ABI. A native provider for this image must
match the 20F66 nub and publish it before AMFI requests it. Revision 14 waited for root media before this panic. A root wait by itself
cannot establish a successful PMGR match.

### USB during the same boot

The Windows host saw `05c6:9008` on COM6 after forced EDL entry. The reduced FD
contains XhciDxe, UsbBusDxe and UsbKbDxe. The running image's prelink list has
no Apple USB stack and its ARM serial console has no Qualcomm DWC3 backend.
The reference handset used panel photographs for early panics.

The HyperOS4 `vendor_boot.img` base tree 2 has `qcom,msm-id = <0x22d 0x20000>`.
DTBO entry 15 matches the recorded Pineapple MTP board ID `<8 0>` and v2 SoC.
For host inspection, `fdtoverlay` accepted a copy of this single overlay after
removing its exported `/__symbols__` node. Some vendor symbols contain multiple
paths. The copy retains the fixups and local phandles. This identifies the
firmware configuration, separate from measuring the state left by the loader.

| Resource | Value from the base tree and overlay |
| --- | --- |
| DWC3 core and role | `0x0a600000`, `snps,dwc3`, OTG, `usb-role-switch` |
| USB2 path | `hsphy@88e3000`, PM8550B `eusb2-repeater@fd00` |
| DMA | `apps-smmu@15000000`, USB stream ID `0x40`, mask `0` |

`3rds/nx789j-hakios-ios26` at `9432f600` has a polled CDC device implementation
in `usbcdc/usb/Dwc3.c`. The 20F66 `startup.o.json` compiler invocation built
this file for `arm64-apple-ios16.5.0` with `DWC3_ENABLE_NCM=0` and
`DWC3_ENABLE_MTP=0`. The object defines `dwc3_start`, `dwc3_poll` and
`dwc3_queue`. The compiler emitted warnings, including two integer conversions.
The compile covered only the portable core. The SM8750 PHY
sequence and its fastboot handoff assumptions require separate qualification on
SM8650 following an EDL reset.

The upstream `QcomXnuUsbDebug` Darwin 22 patches at `e2e2b7c7` target XNU
8796.141.3. On a scratch copy of this port's patched 8796.101.5 source,
`git apply --check` accepted the console and msgbuf patches. The worker patch
failed in `bsd/kern/bsd_init.c` and the early-log patch failed in
`osfmk/arm/arm_init.c`. Validate the board clocks, peripheral role, PHY and DMA
mapping before enabling the device controller. Hook XNU output before AMFI and
poll the endpoint with a bounded deadline in panic context.

Run the host reader before reset. With no arguments it lists USB serial ports.
Once a diagnostic build declares a console VID and PID, pass `--usb-id VID:PID
--out xnu-boot.bin --seconds 120`. Add `--port COMn` to select the console on a
dual-port build. The receiver saves raw bytes as they arrive and stops on
disconnect. A pseudo-terminal test on the build Mac captured both test lines
byte for byte, including a NUL and CRLF. The Windows inventory left the EDL
port available to the toolbox.

```powershell
uv run --no-project --with pyserial==3.5 python scripts/probe-usb-console.py
```

Accept live kernel output when Windows saves a marker emitted by XNU after
`ExitBootServices` while the handset is still in that boot. The next checkpoint
is the panic line and frames received before forcing the phone into EDL.

### Historical verified CDC commits for iOS 16.5 (20F66)

Use `1851712938768fcd2252959e07d6a5eef6c3e043` for the revision 21 source tested on NX769J.
Commit `4f55d07c6d81533219d4c88829dca11f536d1d63` records the matching image digest and USB transition in the [revision 21 handset record](#stock-edl-reset-from-the-panic-console-revision-21).

| Commit | CDC milestone |
| --- | --- |
| `f79f01f` | Windows enumerates the console on COM7 and receives the first 165-byte AMFI panic capture. |
| `b012276` | XNU buffers early console output and sends the full panic panel, including frames and VM page counts. |
| `ae8aa92` | The panic console accepts the two-step EDL request from the host. |
| `882c2e0` | The Windows sender drains the final serial call trace before polling USB enumeration. |
| `1851712` | The stock HyperOS4 reset sequence takes the handset from the XNU panic console to Qualcomm 9008. |

### Historical 20F66 CDC probe

The single-port transport in `package/usb` derives from the MIT-licensed
`usbcdc/usb` core at `nx789j-hakios-ios26` revision `f67420f` and the
read-only SMMU and clock checks at `9432f600`. The board archive replays
`startup.o.json`. The opt-in menu passes `nx769j-cdc=1`. The current probe
starts after interrupts are enabled in `kernel_bootstrap_thread`, before
`mac_policy_initmach`. On a qualified controller it services EP0 for up to
12 seconds or until the host consumes its boot marker. A worker takes over
and the panic path can poll for another five seconds.

For the instrumented image, apply `patches/unixnu/nx769j-cdc-panic-screen.patch`
using `git apply` in the separate UniXNU checkout at `0ae5817064e64896e2bdb1b73ec5bbce6d7d68ff`.
Run `scripts/patch-xnu-entry-probe.py` from that checkout on a copy of the
prelinked kernel with `--no-reset --panic-screen` and the same `UNIXNU_UEFI`
as the progress probe. Use `--mode kernel-cdc` with the handset packer.
The QEMU checker takes `--kernel-checkpoints <arm_init> <kernel_bootstrap>`
from that exact kernel's symbol table. The FAT has the menu, kernel, ADT
and trust cache. It contains no root volume.

Start the host receiver before sending the normal reset:

```powershell
uv run --no-project --with pyserial==3.5 python scripts/probe-usb-console.py --usb-id 1209:316d --out xnu-boot.bin --seconds 120
```

On December 11, 2026 the first CDC image reached AMFI on the handset with
no matching Windows serial function in the 120-second capture. In that
image the CDC call followed `mac_policy_initbsd` and the panel lacked a CDC
stage field. The second installed image moved the call earlier. Its USB bus
trace recorded EDL disconnecting and returning with no intervening device.
The third installed image added the bounded startup poll and printed the
stage on the first line. The owner read `cdc=0x0000000000000409`.
The 120-second receiver saved no bytes. Its `vendor_boot_a` read back as
`13397052a87dbac5770dc284cc2334ecc582db082ec874f798ec74e606a9942f`.
All three writes targeted `vendor_boot_a`. `boot_a` read back as
`c4bd9e369db9c6fce4805d4ccc1262960822dd620cd99382c5382adc31e20014`.

`0x409` is `QusbNoExplicitStream`. The clock, peripheral role and halt
checks passed. The non-secure SMMU reported no matching entry for USB SID
`0x40` and faults unmatched streams. The probe returned before arming event
DMA. The 12-second poll was never reached. The firmware DT specifies an IOVA
pool with base `0x90000000` and size `0x60000000` for this USB controller.
A translated domain must establish device access to the owned DMA buffer.

The following image prints the SMMU identification and match counts when it
hits `0x409`. Its `vendor_boot_a` read back as
`2aae0c6ecd5c5b6a13a029b0bc734efbd311eed7725c9c3d1c151e3d35383ebd`.
The panel on this handset showed the following values. The Windows serial
receiver completed its 120-second window with zero bytes.

```text
cdc=409
id0=4c017e6b id1=60000047
id2=5111 cr0=240406
valid=1 slots=6b
```

The controller reports stage 1 translation, 4 KiB pages, 36-bit output
addresses and 71 context banks. One of 107 match slots is valid. The probe
found zero matches for USB. Slot counts describe the matching table. They do
not identify a context bank or ASID owned by USB. The reduced firmware lacks
`HALIOMMUDxe`. The current XNU CDC startup path has no DMA-domain allocator.

The host replay uses the captured capability words, a synthetic unrelated
entry, and the pinned `ArmSmmu4K` kit (`83969cd874503e65997ff7639f7dcf3d0a92cd17`).
It reproduces the refusal, builds an inactive table for IOVA `0x90000000`
through `0x90007fff`, checks every entry and encodes the stage 1 context.
The payload still requires a board-owned stream, bank and ASID, published
tables, fault handling and an active mapping before DWC3 can use that IOVA.
Run the replay from the device checkout:

```sh
kit="$UNIXNU/kits/ArmSmmu4K"
cc -std=c11 -Wall -Wextra -Werror -Ipackage/usb -I"$kit" \
  package/tests/Nx769jCdcDma.c package/usb/QcomUsbQualify.c \
  "$kit/ArmSmmu4K.c" "$kit/ArmSmmu4KContext.c" -o /tmp/nx769j-cdc-dma-test
/tmp/nx769j-cdc-dma-test
```

### CDC revision 6 on NX769J

The December 11 A-slot test used `4707d15`, the 20F66 RAM payload and the
reduced firmware. Full partition readback matched the following SHA-256 values.

| Partition | SHA-256 |
| --- | --- |
| `boot_a` | `f5b0042819d4bd5f7bd44ee534ac856baa4597afcae3b0121ee2e8b832c6fafc` |
| `vendor_boot_a` | `f60c5073b871e7b5d8b480675c78b16d3383ad18dfc0434086dceba245494d2f` |

The owner transcribed these hexadecimal values from the handset panel.

```text
cdc=409 id0=4c017e6b id1=47 id2=5111 cr0=200406 valid=1 slots=6b fw=17
```

DarwinBoot ran the probe (`0x10`), scanned the HOB list (`0x01`), found a
nonzero Qualcomm handoff pointer (`0x02`) and located DTBExtn (`0x04`). The
HAL IOMMU lookup produced no interface (`0x08` clear). XNU reported one valid
entry among 107 and zero USB matches. Keep the IDR1 and CR0 readings from each
boot together. The reported IDR1 high bits differ between revisions 5 and 6.

Windows armed the receiver before reset at 04:38:11 China Standard Time.
PnP recorded EDL removal at 04:38:12 and reattachment at 04:40:01. The
120-second receiver timed out at 04:40:11 without seeing `1209:316d`, opening
a serial port or creating a raw capture file. The host received zero bytes.
The build log, panel transcript above and Windows logs describe separate checks.
The run directory is `out/cdc-sm8650-bringup/revision6/`.

### CDC firmware test with the HyperOS4 HAL

Build the reduced firmware with `-D NX769J_CDC_HAL=1`, the board DXE trace
patch and `patches/drivers/DarwinBoot/nx769j-usb-firmware-observation.patch`
applied to DarwinBoot `59fcf5d`. Use the revision 6 CDC payload. The extra
switch selects the stock `HALIOMMUDxe` through its DXE dependencies. Its PE32
SHA-256 is `058514c0832aeedcdae40d7ccd9efed1799e80890513c32e2ea3a0c292614ea3`.
The default switch is zero. The original `UsbConfigDxe` stays outside this test.

The DXE dispatcher saves the HAL's return status in a board configuration
table. DarwinBoot consumes it before `ExitBootServices`. The stock HAL
publishes its protocol before parsing `/soc/iort`, so the driver return has
a separate bit. DarwinBoot also uses the two DTBExtn methods used by the
stock parser to open paths and read 32-bit properties. It checks `USB0`,
its mapping and the referenced Apps SMMU against the board firmware.

| Added `fw` bit | Observation during this boot |
| --- | --- |
| `0x20` | The live XBL tree agreed on the USB input ID, SID, ID count, flags, DMA width, owner phandle and MMIO base. |
| `0x40` | The dispatcher recorded a return from the HAL entry point. |
| `0x80` | The recorded HAL status was `EFI_SUCCESS`. |

`fw=ff` would establish all eight firmware observations. The CDC test still
needs the USB domain to translate the eight console pages through handoff.
Start the Windows receiver before reset.

```powershell
python scripts/probe-usb-console.py --usb-id 1209:316d --seconds 120 --out handset.bin --require-xnu-marker
```

The receiver checks
for `NX769J XNU 20F66 kernel_bootstrap_thread irqs on` in one attachment.

### CDC revision 7 on NX769J

Firmware `fef692b` booted with the revision 6 vendor payload. The full
`boot_a` readback was `1807ce4322d8a1658747d813001814d3c7934e92df8cd246c509efa9cc99d518`.
The only Firehose write descriptor named `boot_a`. Full readback of
`vendor_boot_a` matched revision 6. QEMU executed `_arm_init` and
`_kernel_bootstrap` and exited on menu shutdown using its generic firmware.

```text
cdc=409 id0=4c017e6b id1=47 id2=5111 cr0=200406 valid=1 slots=6b fw=ff
```

The handset panel confirms the live USB route, published HAL protocol and
successful HAL entry. XNU still found zero matching streams. From 04:59:49
to 05:01:49 China Standard Time the Windows receiver captured zero bytes.
PnP recorded EDL removal during this window and no CDC attachment.

The stock `UsbConfigDxe` attach call at PE RVA `0x43b8` uses `USB0`,
input ID `0x03000000` and mask zero. `HALIOMMUDxe` reads IDR1 at runtime
to address context registers. For example its SCTLR writer at RVA `0x229c`
uses `base + (2 << NUMPAGENDXB) * page_size + bank * 4096`. For bank zero
the two panel IDR1 readings give offsets `0x2000` and `0x80000` respectively.
The Android register region alone cannot settle which address the HAL uses
before exit. A same-boot UEFI measurement is needed before domain attachment.

### CDC revision 8 handoff measurement

Revision 8 carries the same XNU kernel and vendor payload as revision 7.
DarwinBoot samples the non-secure Apps SMMU global registers at `0x15000000`
when all eight firmware checks pass. The sample precedes `ExitBootServices`.
XNU reads the same registers during CDC startup. Record the full `fw`, `id1`
and `cdc` fields from one panel before resetting the handset.

| `fw` bits | Meaning |
| --- | --- |
| 7:0 | Revision 7 firmware checks |
| 15:8 | UEFI IDR1 total context banks |
| 23:16 | UEFI IDR1 stage 2 context banks |
| 27:24 | UEFI IDR1 bits 31:28 (page size and page index width) |
| 28 | UEFI read the expected IDR0 and IDR2 |
| 29 | UEFI found no matching entry for SID `0x40` and unmatched streams fault |
| 30 | UEFI found a valid entry matching SID `0x40` |

Use the HyperOS4 XBL image, its merged Android device tree and the two
hexadecimal panel values to decode the observation:

```sh
python scripts/check-nx769j-usb-iort.py xbl_config.img merged.dtb --panel "$fw" "$id1"
```

If bit 28 is clear, the panel has no qualified UEFI geometry sample. When
bits 29 and 30 are both clear, the UEFI stream state is undetermined. The
probe reads the matching table and leaves domain allocation to a later build.
A stream match alone does not establish DMA access to the CDC buffer.

The GR0 host replay covered both previously observed IDR1 values, a masked
stream match, an unrelated entry, a disabled SMMU and an unexpected IDR2.
QEMU reported `fw=11`, traced `_arm_init` and `_kernel_bootstrap`, and exited
with status zero on menu shutdown. The handset candidate uses Android boot
header v4. Its full 96 MiB SHA-256 is
`a4d38b71ccc9fb4c85f0fc6d57472d994776c31d6303a5dbd999d9f26bd7b2f9`.
Only DarwinBoot changed among the named firmware members. The candidate's
AVB hash descriptor verified with algorithm `NONE` for the unlocked handset.

### CDC revision 8 on NX769J

The owner transcribed these hexadecimal fields from the same boot of `57027ae`:

```text
cdc=409 id0=4c017e6b id1=60000047 id2=5111 cr0=200406 valid=1 slots=6b fw=360047ff
```

UEFI observed the expected ID registers, zero matching entries for USB SID
`0x40`, and faults enabled for unmatched streams. XNU found the same stream
state with one valid entry among 107 slots. Both samples give 71 context banks
and a bank-zero offset of `0x80000`. This offset equals the span advertised
in the XBL SMMU node. Android reports a `0x100000` register window. These
measurements identify the addressing geometry but do not assign a bank to USB.

The Windows receiver ran from 05:15:45 to 05:17:45 Shanghai time on December
11, 2026. PnP recorded the EDL disconnect. No `1209:316d` serial function
appeared and the receiver captured zero bytes. The single write targeted
`boot_a`. Full readback matched the candidate above and `vendor_boot_a`
matched revision 7 byte for byte. The logs are under
`out/cdc-sm8650-bringup/revision8/` (`capture.log`, `pnp.log`, `edl/verified.json`).

The DMA replay above also exercises the revision 8 register values and a
separate synthetic entry translating the exact USB SID. The latter returns
`QusbStreamTranslated`. The current XNU driver returns on that status before
calling `dwc3_init`, which presently receives the CPU physical address of its
arena. A translated implementation needs an owned USB0 domain, eight mapped
4 KiB arena pages retained through the handoff, and a verified device address
for DWC3. The replay exercises inactive tables only.

### CDC revision 9 on NX769J

The diagnostic kernel ports the private stage-1 DMA domain from the NX789J
`usbcdc/soc/QcomUsbDmaDomain.c` at `9432f600`. The SM8750 profile prefers a
different DMA mode. The NX769J adapter maps its eight owned buffer pages at
`0x90000000` when the USB stream is absent and the observed 1 MiB window
agrees with IDR1. Domain state and tables remain in kernel static storage.
The DWC3 core receives the installed IOVA. Install failures use stage
`0x10000 | (phase << 8) | result` and display the failing register offset,
expected value, readback, operation, bank and slot.

For kernel-only iterations rebuild the CDC archive, relink and prelink the
kernel, then pass its SHA-256 to `scripts/build-ram-probe-payload.py` with
`--mode kernel-cdc --cdc-kernel-sha256`. Reuse the previously tested ADT,
trust cache and firmware. Check the live GPT target, write and read back just
`vendor_boot_a`, arm the host receiver and send reset. This run used a
60-second serial window. `out/cdc-sm8650-bringup/revision9/` contains the
build, Firehose readback and host capture logs.

The complete `vendor_boot_a` readback was
`964ec6be1e5bc367e9add1b60744b175b8213b827ab293b93003c18bcb0b1112`.
The owner read `cdc=603`. The driver reached DWC3 initialization and returned
`-3` at either the halt wait or the device soft-reset wait. Windows captured
zero bytes. This stage does not identify which DMA branch was taken.

### CDC revision 10 on NX769J

The USB2-only console selected the UTMI clock in QSCRATCH before DWC3
initialization. The handset displayed `cdc=6c2 reg=c704 value=40f00000
cfg=d hs=10100000 pipe=80000001 domain=1`. Device halt completed. Bit 30 of
DCTL was still set after the device soft-reset wait. The private DMA domain
was active at the time of the timeout. The PIPE branch sample at GCC offset
`0x39068` records the register value only.

The full `vendor_boot_a` readback SHA-256 was
`8fec31b8b7a429d59fc5ffcfd30688805e2d646f79a995e45c27901e12ae4cbf`.
Windows saw EDL disconnect and no `1209:316d` during the 60-second capture.

### CDC revision 11 on NX769J

The merged HyperOS4 DT connects `hsphy@88e3000` to TCSR clock 4 (`ref_clk`).
The Pineapple clock driver sets bit 0 at `0x01f40000 + 0xb1118`.
Upstream SM8650 describes the same register at `0x01fc0000 + 0x31118`.
The kernel requests that gate before the QSCRATCH clock switch. It preserves
other bits and the inherited enable state. While a device reset is pending,
the console leaves the selected clocks in place.

The panel reports `0x506` if mapping the register fails and `0x507` if its
enable request fails readback. At `0x6c1` or `0x6c2`, `ref0` and `ref1` are
the inherited and timeout gate values. `bcr` is GCC_QUSB2PHY_PRIM_BCR,
`wait` is DSTS or DCTL respectively, and `u2` and `u3` are GUSB2PHYCFG(0)
and GUSB3PIPECTL(0). A set gate bit confirms the enable request only. The
PM8550B repeater, RPMh source clock and analog supply state require separate
observations. The full `vendor_boot_a` readback SHA-256 was
`d55542649af955de856e93942ed1fad8eb5cd0aa442b01365bc51a8681833cd0`.
Windows observed the EDL disconnect after reset. The 60-second capture ended
with zero bytes and no matching USB serial port.

The owner reported `cdc=6c2 ref0=0 ref1=1 bcr=1 wait=40f00000 u2=102400
u3=30c1002`. The USB2 reference gate accepted the enable request. The
primary USB2 PHY block reset was asserted when DCTL.CSFTRST timed out.

### CDC revision 12 on NX769J

After requesting the reference clock, the kernel reads GCC_QUSB2PHY_PRIM_BCR
at GCC offset `0x12000`. If bit 0 is asserted, it holds reset for 100 us and
clears that bit before switching QSCRATCH to UTMI. An already released PHY
continues running. The driver restores an inherited asserted reset on failure
only when the controller is halted and DCTL has no pending device reset.

`0x508` reports a failed reset release. At that stage `bcr0` and `bcr1`
show the values before and immediately after the request. At `0x6c1` or
`0x6c2`, `bcr1` is sampled again at timeout alongside `ref`, `wait`, `u2`
and `u3`.

The handset displayed `NX769J CDC controller start=0` as its last visible
line. DWC3 initialization and the RUN_STOP write completed. About 30 seconds
after EDL disconnected, Windows reported `USB\DEVICE_DESCRIPTOR_FAILURE`
(Code 43, placeholder `0000:0002`) on the same hub port. The CDC capture
ended with zero bytes. The `vendor_boot_a` readback was
`d954ba1ea24717bbc0f47d7f1541d0691ef5cad82fa18596ade27f3af8aadb72`.

### CDC revision 13 on NX769J

The console posts an EP0 OUT SETUP transfer before setting RUN_STOP. A bus
reset keeps an outstanding SETUP, while a disconnect retires the endpoint
resources. CONNECTDONE sets the link packet size and starts SETUP only if it
is needed. A host register replay observed one SETUP at attach and one new
SETUP after disconnect and reconnect.

The bootstrap thread prints `poll begin`, `poll 1s`, and `poll end` or `poll
failed` during the bounded enumeration window. Each line includes DSTS, pending
event bytes, processed event count, last event, last SETUP, active endpoints
and poll error. `worker started` marks the return to the normal boot path.

The full `vendor_boot_a` readback was
`ab563c025a3a0f6e44b219167a10496eeb3dc48daf5a5e0620e0fe785bb601d6`.
Windows opened COM7 (`1209:316d`, serial `NX769J-20F66`) and saved 165 bytes
from a single attachment. The capture contained `cdc=0x0000000000000921`,
`AMFI: No PMGR?`, `ConfigurationSettings.cpp:152` and four frames. The
bootstrap marker was absent. The SHA-256 of `revision13/handset.bin` under
`out/cdc-sm8650-bringup` is
`abfbfdb8583264b58c771335a5ec027dc6e83950f3b9fe81d99c1e8bf63d6ec2`.

The Windows pyserial backend applies DTR before its open-time receive purge.
The console sends queued bytes as soon as the host asserts DTR. The receiver
now opens with DTR low and raises it after `open()` returns. The host replay
in `scripts/test_probe_usb_console.py` reproduces loss of the first message
with the old ordering. A fresh handset boot is required to attribute the
missing revision 13 marker to this race.

### CDC revision 14 on NX769J

The diagnostic kernel saves early XNU console writes in 128 KiB of RAM. The
poll owner drains published bytes once Windows opens the CDC port. A full
buffer reports the number of lost bytes. The separate panic buffer holds up
to 2047 bytes and retains newlines, frames and VM counts. UEFI menu drawing,
DarwinBoot graphics and the entry squares precede this console.

Firehose wrote `vendor_boot_a` and verified its full 96 MiB readback as
`93040c443dbcc6952a8fad1e22c136ec24cde86fc99b01585beeda771f2ffb93`.
The 60-second reader was armed before reset. Windows opened COM7 and received
23,261 bytes, starting with `vm_cache_geometry_colors` and including
`controller start=0`, the bootstrap marker at byte 11900, `poll begin`,
`poll end` and `worker started`. The same capture contains the AMFI panic at
`ConfigurationSettings.cpp:152`, four frames, `pages=0x000000000000b69b` and
`free=0x0000000000009f47`. `Waiting on ... IOMedia` preceded this panic.
The kernel identified itself as Darwin 22.4.0. The raw capture is
`out/cdc-sm8650-bringup/revision14/handset.bin`, SHA-256
`20b604eb33a479142b95586887aa0a1254a0e6c21f3eaa78dca7e1557c391e0e`.

### CDC revision 15 on NX769J

The RAM menu passes `nx769j-pmgr=1`. After `bsd_bufferinit()` the probe
installs publication notifications for the matching parent, driver and nub,
requests `com.apple.driver.ApplePMGR`, then samples the loaded classes.
QEMU reached the early kernel checkpoints and stopped before the BSD hook.

On the handset, Firehose wrote only `vendor_boot_a`. The complete 96 MiB
readback matched `31e5d97c71ec45fb5e8db9627567241efe5a090e9e1deee33e56e45b728d2140`.
After reset Windows observed `05c6:9008` disconnect and `1209:316d` attach.
The raw capture at `out/cdc-sm8650-bringup/revision15/handset.bin` is 24,023
bytes, SHA-256 `a51e84890ff4ce8500e0c6b809ca008bb73e4d9aa458132ef299f9808dd4c469`.
It contains the bootstrap marker and `load=0x0`. The post-load counts were:

| Class | Owner | Size | Instances |
| --- | --- | --- | --- |
| `AppleARMIODevice` | `com.apple.driver.AppleARMPlatform` | `0xd8` | 0 |
| `AppleBringUpPMGR` | `com.apple.driver.ApplePMGR` | `0x36938` | 0 |
| `ApplePMGRNub` | `com.apple.driver.ApplePMGR` | `0x740` | 0 |

No matching publication was logged before the `ConfigurationSettings.cpp:152`
panic. The `IOMedia` wait preceded the panic. The capture ends with four stack
frames and both VM counts. The EDL wrapper exceeded its 135-second child wait.
The receiver subsequently closed the log with the byte count above.

The packaged ADT has no PMGR child. `ArmDTPlatform` publishes its `arm-io`
children as `IOPlatformDevice`. The 20F66 `AppleBringUpPMGR` personality
matches an `AppleARMIODevice` named `pmgr1,bring-up`. Its always-on state
methods have no backing storage in this implementation. The NX769J vendor DT
lists Qualcomm RPMh controllers and an AOSS QMP controller. A board provider
needs a qualified state backend with defined ownership and reset persistence.

The XNU CDC function has a bulk OUT endpoint and a receive ring. The board
console does not consume the ring. Its panic hook polls for up to five seconds
and the renderer then parks the CPU. A PC cannot request EDL through this
revision after panic. Physical 9008 entry remains the tested recovery path.

### CDC panic recovery on NX769J (revision 16)

The `kernel-cdc` menu enables `nx769j-panic-edl=1`. Once the panic renderer
hands over its message, the polling CPU continues serving USB while it owns the
controller. This requires working CDC and an available poll owner at the time
of panic. Earlier failures still require the hardware keys. The host can close
the capture handle and reopen the same console later.

The same flag also accepts the request from a running system, and
`nx769j-edl-request=1` enables it without the panic console. The normal CDC
worker recognises the exact line `NX769J EDL PREPARE`, drops any display
request it holds and hands the controller to the same exchange, so a handset
sitting on the Home Screen reaches EDL without the hardware keys. The console
still interprets only that line. A host that asks and then stops talking gets
the controller back after 20 seconds and the system keeps running.

After saving the panic log, run the following with Python and pyserial:

```sh
python scripts/request-nx769j-edl.py
```

The sender identifies `1209:316d` and serial `NX769J-20F66`. It requests a
challenge, echoes it in a separate command and waits for the console to detach
and a fresh `05c6:9008` attachment at the console's USB location. A USB reset, DTR drop, RX overflow or expired challenge invalidates
the exchange. The device sends an acknowledgement before issuing the reset.
Transport or firmware failures do not count as successful EDL entry.

The HyperOS4 vendor ramdisk supplies `qcom-dload-mode.ko` (SHA-256
`ef8c059376c273759479192b48f9de76639bc4274a2ca0fea6fbc62799a52c97`)
and `qcom-scm.ko` (`e75d82354fcb7f13c2f97a18230d5ef6c74c331e69c2d24b51246f0b836fadee`).
The first requests mode 1 for `edl` and sets the warm reboot flag. The second
prefers the SCM boot service and falls back to secure I/O on the DT-selected
mode register. The address resolves to `0x01fd9000` in the vendor DT. The
revision 16 board code checked `PSCI_FEATURES` for `SYSTEM_RESET2` and used
`SYSTEM_RESET` when firmware reported it unsupported. If reset returns, the backend attempts
to restore the old mode and reports the failing stage on the console. The
command accepts no address, partition or user-supplied firmware argument.

On NX769J, the 96 MiB `vendor_boot_a` readback matched revision 16
(`d610aef5db9b0200b3c6908fcbd7ea2ea008c331e102ada730ed62e2a3311ad8`).
COM7 captured 24,023 bytes through the AMFI panic. After the reader closed,
the sender reopened COM7, exchanged the challenge and received `PSCI FEATURES`.
PnP kept the console on USB location `1-2.2`. The built `Nx769jCdc.o` contains
the barrier but no SMC instruction. The Darwin assembler treated the rest of
the inline assembly line as a comment. No firmware query or reset occurred.

### CDC reset instruction check (revision 17)

The firmware-call wrapper and the virtual counter reader use separate assembly
lines. The CDC archive build checks the ARM64 text section of its kernel
object. FAT assembly checks the linked executable text of the EDL kernel too.
Both checks rejected the revision 16 binaries. The packaged revision 17 kernel
contains `dsb sy`, `smc #0`, `isb` in sequence and `isb` followed by a read of
`CNTVCT_EL0`. A firmware failure now queues its function ID and raw return
value for the sender. The 96 MiB candidate SHA-256 is
`d78292958fe316225af225ba6c049452609ddb33e99ce74d2f9a776fdfb858bc`. The final FAT kernel and boot argument were read back on the host.

On the handset, the full `vendor_boot_a` readback matched that digest. COM7
captured 24,049 bytes through the AMFI panic and then acknowledged the EDL
request. The SCM calls armed mode 1 and read it back. The 64-bit warm reset
returned `0x00000000ffffffff` (PSCI `NOT_SUPPORTED`) even though the feature
query returned zero. The mode restoration call returned zero. Windows kept
COM7 at `1-2.2` throughout the request. The capture and command transcript
are `revision17/handset.bin` and `revision17/return-edl.log` under
`out/cdc-sm8650-bringup/`.

### Panic reset fallback (revision 18)

When a warm reset is unsupported, the panic console tries the 32-bit warm
reset interface after the 64-bit interface, then `SYSTEM_RESET`. A denial
stops the sequence. If execution returns, the backend attempts to restore
the previous download mode. Host tests cover both feature queries, reset
returns and rollback. The 96 MiB `vendor_boot_a` candidate has SHA-256
`4bd95f7f3ee18155dba2d204ea002fb671391d3df28406ab45f2b577737fbe03`.

For a handset test, capture the panic, release the serial handle and send the
request. Keep the cable connected and leave the hardware keys alone during
this exchange. The sender reports the handset acknowledgement separately and
requires a new `05c6:9008` attachment at the original USB location after CDC
detaches. If the same console returns, the sender reports that outcome.

On NX769J, the full partition readback matched the revision 18 candidate.
The first COM7 capture contained 24,049 bytes through the AMFI panic. After
`EDL REQUESTED`, PnP recorded CDC detaching and the same interface returning
28.524 seconds later at `1-2.2`. A second capture of 24,243 bytes contained a
new XNU bootstrap marker and another AMFI panic. No `05c6:9008` appeared in
the return window. The trace does not identify which reset call took effect.
The command transcript, `pnp.log`, `handset.bin`, and `after-reset.bin` are in
`out/cdc-sm8650-bringup/revision18/`.

### Observing the last reset call (revision 19)

The panic console queues `CALL <function> <arg1>` before each logical SMC and
polls bulk IN for up to 250 ms. `SMC <function> <status>` records a returned
call. The sender prints complete records as they arrive, including records
split over two USB reads. The last `CALL` without a return identifies the
last observed attempt. The USB attachment and the next boot log establish
where the phone actually went. The 96 MiB candidate SHA-256 is
`db21f83c376b745026a2ad1bdbe280337e4286e2384f9209e3d74d90ab2c485e`.

Revision 19 ran twice on the NX769J. On the first request the sender logged
the acknowledgement and PnP recorded CDC detaching for 21.452 seconds before
returning at `1-2.2`. For the retry, the host drained incoming serial bytes
before enumerating USB devices. The captured call sequence was:

| Call | Handset result |
| --- | --- |
| SCM download mode write and readback | Both returned zero. Execution continued past the mode-1 check. |
| 64-bit warm reset | Feature query returned zero. Reset returned `0x00000000ffffffff`. |
| 32-bit warm reset | Feature query returned zero. Reset returned `0x00000000ffffffff`. |
| `SYSTEM_RESET` | Last call observed. The console detached and returned at the same location. |

The next 24,241-byte capture contained a new bootstrap marker and the same
AMFI panic. Neither request produced an observed 9008 attachment. The raw
retry exchange is `out/cdc-sm8650-bringup/revision19/retry-wire.bin`, SHA-256
`b5c492f40fd87a4c2f1c0d88eb088eeba3e18f0147a1673a704c72501ba568e5`.
`retry-edl.log` contains the decoded exchange and `after-retry.bin` the next boot.

### Unsupported warm reset on NX769J (revision 20)

The panic handler restores the previous download mode and reports
`PSCI WARM UNSUPPORTED` over the existing CDC connection when both warm
interfaces are unsupported. A host test replays the call order from revision
19 and requires the restoration call immediately after the failed warm resets.
The macOS kernel build and FAT verification passed. The 96 MiB candidate is
`2e00be75bf406e41475636ec8bb35ce61f81da23669d0e120a786365026c6da0`.
This behavior has host coverage. On-device EDL entry remains open.

The HyperOS4 `abl.img` contains ZTE's `LinuxLoader` (module SHA-256
`cc6f7f171b5a199ad8fd97c4da222128a4a94289eff591b3cb5cca101f61d202`). At
RVA `0x398e4` it prepares a UEFI `ResetSystem` call, passes reset type 3 and
the UTF-16 `EDL` string, and calls the runtime service at `0x398fc`. In the
stock `uefi.img`, `ResetRuntimeDxe` (module SHA-256
`c2407de0c1eb57241e4f9b1cbbf5f322aed91a881c26d133c4127fbb0b8b3fdb`)
compares that string at RVA `0x3520` and branches to the EDL case at `0x355c`.
These are static observations from the two firmware images. The board-built
FD contains `ResetSystemRuntimeDxe` from the Mu build. Calling the stock
handler from the running XNU panic context still requires a verified runtime
provider and valid mappings across the UEFI handoff.

### Stock EDL reset from the panic console (revision 21)

The HyperOS4 platform configuration in `uefi.img` sets `DloadCookieAddr` to
`0x01fd9000`. In the `ResetRuntimeDxe` EDL case, flags `0xb` select these
operations in order. Offsets are RVAs in the stock module identified above.

| RVA | Operation |
| --- | --- |
| `0x3c04` | Write zero to `DloadCookieAddr` through secure I/O. |
| `0x5ab0` | Request `TZ_CONFIG_HW_FOR_RAM_DUMP` with argument descriptor 2 and values 1 and 0. The SCM32 wrapper at `0x5f28` repeats the SMC on positive status. |
| `0x3c98` | Write 1 to the configured cookie address. |
| `0x3330` | Exit UEFI boot services if still active. DarwinBoot has already completed this step before XNU starts. |
| `0x359c` | Load `0xc3000922` and issue `smc #0` at `0x39c8`. The handler sets no argument registers for this call. |

The board backend uses the SCM64 secure I/O calls exercised from XNU in
revision 19 and the stock SCM32 convention for RAM dump configuration. It
saves the cookie before the first write and checks for mode 1 before the
final reset. If a preparation call fails or the reset returns, the kernel
restores the saved cookie and verifies the readback. The stock routine has
no corresponding read or restore operation for RAM dump configuration. A
returned reset or rollback error is reported on the panic console. The host
checks for a new `05c6:9008` interface at the original USB location.

On December 11, 2026, the full 96 MiB `vendor_boot_a` readback matched the
revision 21 image, SHA-256
`702b7b445b74e867565bac6c97782583e73f5257344e72744c474c038d9afb41`.
COM7 captured the 20F66 bootstrap and the `AMFI: No PMGR?` panic. The first
capture window ended before the panic. Reopening the port received the
214-byte trailer with `pages=` and `free=`. The combined 24,085 bytes have
SHA-256 `92002edda12e1e710f321c5c36a129fa1eed151166eebfdbc769b83ff8910aeb`.

After the capture handle closed, `scripts/request-nx769j-edl.py --port COM7`
received a challenge and acknowledgement. Both writes, the RAM dump call and
the cookie reads returned zero. The last wire record was `CALL 00000000c3000922`.
Windows recorded removal of `1209:316d` at 07:52:18.472 UTC+8 and arrival of
`05c6:9008` at 07:52:18.938 UTC+8. The sender identified the new interface as
COM6 at the original USB location `1-2.2`. The 639-byte request trace has
SHA-256 `44bda7a267faf6e26b667119660fc6d7e95e21950bfc6f216fe7d6ae91b33dd6`.

## What already exists

The starting point is not a blank port. Two things are already written and
verified on hardware, one generation back:

| Artifact | Where | Why it matters here |
| --- | --- | --- |
| `Platforms/ZTE/nx729jPkg/` | [`UniXNU/uefi-sheng`](https://github.com/UniXNU/uefi-sheng), branch `sheng` | A complete platform package for a nubia RedMagic — same brand, same vendor, one SoC generation back. Its `boot.img` reaches `fastboot boot OKAY` on hardware. |
| `Silicon/Qualcomm/LanaiPkg/` | same | Mu-Silicium's SM8650 SoC support. **This board is Lanai**, not Kailua. |
| `Resources/DTBs/nx729j.dtb` | same | The pattern for the firmware DTB `unixnu bootimg --dtb` consumes. |

`nx729jPkg` is `Platforms/Qualcomm/qrd8550Pkg` — the Pineapple QRD base board
this board is derived from — with board identity, framebuffer geometry and a
unique platform GUID substituted. `nx769jPkg` is the same derivation again.

### NX769J is a Lanai part

The SoC package is the one decision that is easy to get wrong, because Mu-Silicium
names SoC packages by Qualcomm platform codename rather than by `SM8xxx` part
number. The mapping is in each package's `*Pkg.dsc.inc`:

| Package | SMBIOS processor | Part numbers |
| --- | --- | --- |
| `WaipioPkg` | Snapdragon 8 Gen 1 | SM8450 |
| `KailuaPkg` | Snapdragon 8 Gen 2 | SM8550-AB / -AC |
| **`LanaiPkg`** | **Snapdragon 8 Gen 3** | **SM8650-AA / -Q-AA / -AB / -Q-AB / -AC** |
| `PalawanPkg` | Snapdragon 8s Gen 3 | SM8635 |
| `KaanapaliPkg` | Snapdragon 8 Elite Gen 5 | SM8850 |

Two independent sources agree that NX769J is Lanai:

1. The device's own firmware revisions, recorded in [`device-inputs.md`](../device-inputs.md):
   baseband `5.0.c3-00030-LANAI_GEN_PACK-1.46586.20` and trustzone
   `TZ.XF.5.0-07512.2-LANAIAAAAANAZT-1.46586.1`.
2. `LanaiPkg.dsc.inc` declares `SM8650-AA` and friends, and its GIC PCDs are
   `PcdGicDistributorBase|0x17100000` and `PcdGicRedistributorsBase|0x17180000`
   — the distributor and redistributor bases measured on this board.

So the DSC includes `LanaiPkg/LanaiPkg.dsc.inc`, not `KailuaPkg/`. Note that
`nx729jPkg` — being an SM8550 board — includes `KailuaPkg`; that single line is
the main SoC-level difference between the two packages.

## The package

```
uefi-nx769j/                        a Mu-Silicium checkout, branch nx769j
  Resources/
    Configs/nx769j.toml             NEW      firmware and boot image parameters
    DTBs/nx769j.dtb  nx769j.dts     NEW      firmware DTB, from the device
  Platforms/ZTE/nx769jPkg/          NEW
    nx769j.dsc
    nx769j.fdf
    nx769j.dec
    DeviceBuild.py
    Include/APRIORI.inc  DXE.inc  RAW.inc
    Library/MemoryMapLib/           NEW      the board memory map
    Library/ConfigurationMapLib/    NEW      the SoC configuration map
  Binaries/nx769j/QcomPkg/Drivers/  NEW      vendor DXE drivers, from the device
```

Everything not marked NEW comes from Mu-Silicium, either directly or by copying
`nx729jPkg` and renaming. `firmware/` in this repository holds the files that
are new or changed, ready to lift across.

## Values and where they come from

`Resources/Configs/nx769j.toml`:

| Key | Value | Source |
| --- | --- | --- |
| `boot_shim.requires_kernel_header` | `true` | Inherited from `nx729j.toml`. The ABL checks the ARM64 header at the start of the image. |
| `uefi_fd.base` | `0xA7100000` | Inherited. `sheng`, `qrd8550` and `nx729j` all use it; the UEFI stack PCD in the DSC sits at `0xA760D000`, just above a `0x300000` FD. |
| `uefi_fd.size` | `0x300000` | Inherited. Must equal the built FD size or `firmware.py` refuses it. |
| `boot_image_kernel.kernel_compression` | `"gzip"` | Inherited. BootShim and the FD are gzipped into the kernel field. |
| `boot_image_kernel.append_dtb` | `true` | Inherited. The firmware DTB is appended to the kernel field. |
| `boot_image.header_version` | `4` | **From `nx729j.toml`**, and this is the one place the sibling differs from `sheng`/`qrd8550`. NX769J is an Android 14 ABL board with `BOARD_BOOTIMG_HEADER_VERSION := 4`, exactly like nx729j. |

The remaining `boot_image` keys (`base`, `kernel_offset`, `tags_offset`,
`pagesize`) are not in `nx729j.toml`; `board.toml [bootimg.image]` supplies them.
See the header-version note there for why `unixnu bootimg` still writes a v0
header and what to do if the ABL rejects it.

`Platforms/ZTE/nx769jPkg/nx769j.dsc`, by class of value:

| Setting | Value | Source |
| --- | --- | --- |
| `PLATFORM_NAME`, `OUTPUT_DIRECTORY`, `FLASH_DEFINITION` | `nx769j` / `Build/nx769jPkg` / `nx729jPkg/nx769j.fdf` | Derived from `nx729jPkg`; `fd` in `board.toml` must match `OUTPUT_DIRECTORY`. |
| `PLATFORM_GUID` | new GUID | **Must be unique** — not nx729j's `DF09B1B0-…`. |
| `SOC_TYPE` | `2` | `LanaiPkg.dsc.inc`: `2` = `SM8650-AB`, Snapdragon 8 Gen 3 @ 3.30 GHz, 8 cores. See the open item below. |
| SoC include | `LanaiPkg/LanaiPkg.dsc.inc` | See above. |
| `PcdSystemMemoryBase` | `0x80000000` | **Measured** on this board — lowest System RAM range and `gunyah_hyp_region@80000000`. |
| `PcdCPUCoresStackBase` | `0xA760D000` | Inherited from nx729j/qrd8550. Above the FD at `0xA7100000`+`0x300000`. |
| `PcdCPUCorePrimaryStackSize` | `0x40000` | Inherited. |
| `PcdFrameBufferWidth/Height/ColorDepth` | `1116` / `2480` / `32` | **Measured** on this board from `card0-DSI-1`, and identical to what `nx729jPkg` uses. |
| `PcdSmbiosSystemManufacturer` | `"ZTE"` | nubia is ZTE's brand; matches `nx729jPkg`. |
| `PcdSmbiosSystemModel` / `…BoardModel` | `"RedMagic 9 Pro"` | Board name. |
| `PcdSmbiosSystemRetailModel` | `"nx769j"` | Codename. |
| `PcdSmbiosSystemRetailSku` | `"RedMagic_9_Pro_nx769j"` | Follows the `nx729jPkg` convention. |
| `PcdPlatformType` | `"LA"` | Inherited. |
| `MemoryMapLib`, `ConfigurationMapLib` | `nx769jPkg/Library/…` | Board specific; see below. |
| `AcpiTables.inf` | `nx769j/AcpiTables.inf` | Board specific. |

`Platforms/ZTE/nx769jPkg/nx769j.fdf` is `nx729j.fdf` with `nx729j` replaced by
`nx769j` throughout. It places `Include/APRIORI.inc`, `Include/DXE.inc` and
`Include/RAW.inc` in `FV.FvMain`, and pulls `QcomPkg/Extra.fdf.inc` and
`SiliciumPkg/Common.fdf.inc`. The commented-out `DeviceTreeBlob` block in the
FDF is left commented: this port appends the firmware DTB to the boot image
rather than embedding it in the FD.

## Required UniXNU integration

[Required integration](https://unixnu.com/porting/uefi-firmware#required-integration)
names six modules that must appear in the DSC `[Components]` **and** in the FDF
firmware volume:

| Module | Purpose |
| --- | --- |
| `UniXNUPkg/Application/UniXNU/UniXNU.inf` | Boot menu and configuration reader |
| `UniXNUPkg/Driver/UniXNUDxe/UniXNUDxe.inf` | Firmware boot option registration |
| `DarwinBootPkg/Driver/DarwinBoot.inf` | XNU loader |
| `UniXNUPkg/Driver/UniXNURamDiskDxe/UniXNURamDiskDxe.inf` | Publish the FDT initrd as a block device |
| `MdeModulePkg/Universal/Disk/DiskIoDxe/DiskIoDxe.inf` | Disk access for the filesystem driver |
| `FatPkg/EnhancedFatDxe/Fat.inf` | Expose the payload's FAT filesystem |

`nx729jPkg/Include/DXE.inc` already carries the last two, plus
`PartitionDxe` and `EnglishDxe` (the FAT driver's Unicode collation service).
The first four are **not** in the nx729j package and have to be added here. They
resolve through `PACKAGES_PATH`, not through the Mu-Silicium tree:

```
{uefi}:{uefi}/Platforms/ZTE:{tree}/package:{tree}/drivers/DarwinBoot:{edk2}:…
```

`{tree}/package` is this repository's `package/`, which supplies UniXNUPkg;
`{tree}/drivers/DarwinBoot` supplies DarwinBootPkg. That is what `board.toml
[firmware].packages` lists.

Two library mappings are required for the shared RAM-disk driver:

```ini
HobLib|MdePkg/Library/DxeHobLib/DxeHobLib.inf
FdtLib|MdePkg/Library/BaseFdtLib/BaseFdtLib.inf
```

`UniXNURamDiskDxe` must be **embedded in the firmware volume**, not loaded from
the payload: the payload is the thing it has to discover.

## Payload discovery path

The Android bootloader places the FAT payload in RAM and writes
`/chosen/linux,initrd-start` and `linux,initrd-end` into the firmware FDT, each
a 32- or 64-bit big-endian address. The range must hold complete 512-byte
sectors and stay reserved while UEFI runs.

Mu-Silicium SEC preserves the incoming FDT address as a `UINT64` in the
entry-argument HOB `DAEE82E6-8090-4E72-BFB9-78C13CD4E359`. `UniXNURamDiskDxe`
reads that handoff and publishes Block I/O; DiskIoDxe and FAT then expose
`EFI_SIMPLE_FILE_SYSTEM_PROTOCOL`, which lets UniXNU read
`\EFI\UniXNU\unixnu.toml`. The NX769J builders select the active menu from
[`firmware/menu`](../firmware/menu/README.md) and bind its XNU entry to the
values in `board.toml` `[payload]` and the selected build report.

If the menu appears without the `xnu` entry, work through the five checks in
[payload discovery](https://unixnu.com/porting/uefi-firmware#payload-discovery),
starting with `boot/boot.json` reporting a nonzero `ramdisk_bytes`.

## Required services

| Service | Consumer |
| --- | --- |
| `EFI_GRAPHICS_OUTPUT_PROTOCOL` | UniXNU menu, DarwinBoot framebuffer handoff, XNU console |
| `EFI_SIMPLE_TEXT_IN_PROTOCOL` | UniXNU menu input |
| `EFI_SIMPLE_FILE_SYSTEM_PROTOCOL` | Configuration, payload and kernel files |
| `EFI_BLOCK_IO_PROTOCOL` | Userdata partition and block slices |
| `EFI_SERIAL_IO_PROTOCOL` | Logs on boards with a UART |
| `EFI_FIRMWARE_VOLUME2_PROTOCOL` | UniXNUDxe boot option registration |

The vendor DXE drivers in `Binaries/nx769j/` supply storage (`UFSDxe`) and the
platform services. Display comes from the GPU drivers; this board has Adreno 750
with no qualified driver, so **GOP is the display path and the firmware is what
publishes it** — see the display area of [`porting.toml`](../porting.toml).

## Vendor inputs

A Mu-Silicium port needs the vendor UEFI DXE drivers for the board. `nx729jPkg`
lists them from `Binaries/nx769j/QcomPkg/Drivers/…`, and the `Binaries`
submodule points at [`Project-Silicium/Device-Binaries`](https://github.com/Project-Silicium/Device-Binaries).

The set `nx729jPkg/Include/DXE.inc` uses, and therefore the set this board needs
an equivalent of:

| Driver | Role |
| --- | --- |
| `EnvDxe` | Environment and board configuration |
| `ShmBridgeDxe`, `TzDxe` (`ScmDxeCompat`, `TzDxeLA`) | TrustZone and shared-memory bridge |
| `ChipInfoDxe`, `PlatformInfoDxe`, `IPCCDxe` | SoC identity, platform info, inter-processor communication |
| `DALSYSDxe`, `HALIOMMUDxe`, `HWIODxe`, `I2CDxe`, `TLMMDxe` | Hardware access layer, IOMMU, bus access |
| `PmicDxe` (`PmicDxeLa`) | PMIC |
| `UFSDxe` | Internal storage — the block path XNU's root depends on |
| `CmdDbDxe`, `PwrUtilsDxe`, `RpmhDxe`, `NpaDxe`, `ULogDxe`, `VcsDxe` | RPMh power and logging |

`APRIORI.inc`, `DXE.inc` and `RAW.inc` between them name **52** modules, and all
52 come out of the device's own `uefi.img`. That image is an outer firmware
volume holding only SEC and a platform configuration, with the DXE drivers in
gzip-compressed nested volumes inside it. Twelve carry a UI section name that
differs from the INF name the DSC uses — `I2CDxe`'s module is called plain `I2C`,
`TLMMDxe`'s is `DALTLMM` — so
[`scripts/extract-uefi-drivers.py`](../scripts/extract-uefi-drivers.py) maps
them by name rather than guessing by prefix. The expected set is read out of the
three include files rather than kept in step with them, because `APRIORI.inc`
names one module that `DXE.inc` has commented out.

```sh
python3 scripts/extract-uefi-drivers.py --image uefi.img            # list
python3 scripts/extract-uefi-drivers.py --image uefi.img --layout ../uefi-nx769j
# referenced by Include: 52 recovered, 0 not in the image, 0 without a module body
```

`--layout` writes `Binaries/nx769j/QcomPkg/Drivers/<family>/<name>.inf`, the
`.efi` and its `.depex`, and the three raw files under `Binaries/nx769j/RawFiles`.
Every module is a prebuilt binary wrapped in an EDK II INF; the wrapper's GUID is
derived from the INF name, and it does not have to be the one Device-Binaries
picked.

**They are not redistributable**, so `uefi-nx769j` cannot ship them and every
build machine runs the extraction. [`proprietary-files.txt`](../proprietary-files.txt)
records the hash of each extracted module, so a truncated or wrong extraction is
caught before EDK II runs.

`preflight = ["scripts/check-nx769j-firmware.py"]` exists to make a missing or
wrong vendor binary fail before EDK II runs rather than mid-build. With the
extraction done it reports `52/52 present`; `--require-vendors` makes a missing
one fatal.

## Memory map

`Library/MemoryMapLib/MemoryMapLib.c` is the board's UEFI memory map and is the
most hardware-specific file in the package. It is rebuilt from this board's own
firmware device tree, not carried over from nx729j.

Each of the 36 fixed-address reservations has a descriptor named after its node,
and the 13 regions UEFI lays out for itself -- `FD Reserved`, `UEFI FD`, `UEFI
FD Reserved`, `Info Blk`, `MMU PageTables`, `Log Buffer`, `UEFI Stack`, `SEC
Heap`, `Sched Heap`, `FV Region`, `UEFI RESV`, `Kernel`, `DXE Heap` -- stay
where nx729jPkg puts them. Those fit this board's free band exactly apart from
two gaps the map does not claim: 80 MiB at `0xa1f80000` and 1 MiB at
`0xd7cc0000`. Neither is reserved by the device tree either, so leaving them out
of the map costs capacity rather than safety.

Where the two boards differ:

| Region | nx729j's map | NX769J | |
| --- | --- | --- | --- |
| DRAM base | `0x80000000` | `0x80000000` | agrees — `PcdSystemMemoryBase` |
| Firmware volume | `0xA7100000` / `0x300000` | same | agrees — `uefi_fd.base` / `.size` |
| UEFI stack | `0xA760D000` / `0x40000` | same | agrees — `PcdCPUCoresStackBase` |
| `HYP` | `0x80000000` / `0x00A00000` | `0x80000000` / `0x00E00000` | **differs** — `gunyah_hyp_region` |
| Contiguous splash | `0xB8000000` / `0x2B00000` | `0xE3940000` / `0x2B00000` | **differs** — `splash_region`, `cont_splash_region` |
| `DXE Heap` | `0xBAB00000` | `0xB8000000` / `0x1FCC0000` | **differs** — nx729j's splash address is ordinary RAM here |
| `gpu_microcode_region` | absent | `0x9B09A000` / `0x2000` | now reserved |
| `ramoops` | absent | `0xD7E00000` / `0x200000` | now reserved, and no longer under `TZApps` |

The reservation list is complete. It comes from `vendor_boot.img` in the device's
flash package, whose `dtb` field holds six device trees; four are Pineapple
variants with byte-identical reservation sets. `scripts/extract-firmware-dtb.py`
prints them and the full table is in
[`device-inputs.md`](../device-inputs.md#fw-dtb).

The mapping is checked rather than reviewed:

```sh
python3 scripts/check-memory-map.py --dtb Resources/DTBs/nx769j.dtb -v
# check-memory-map: 64 descriptors, 37 fixed reservations, 37 covering one, 0 unexplained
```

37 rather than 36 because `board.toml [[bootimg.dtb_node]]` adds the contiguous
splash region to the boot image's device tree, and the script reads that table
too. `scripts/test_check_memory_map.py` covers the four ways the map can be
wrong: an uncovered reservation, two entries fighting over one range, an entry
covering nothing, and an entry reaching outside DRAM.

`Library/ConfigurationMapLib/ConfigurationMapLib.c` is the SoC configuration map
and is shared with every Lanai board; it follows `nx729jPkg`'s.

The splash reservation is the one that bites: it is inside the DRAM window this
port hands to XNU (`[payload] dram_size = 0x80000000`), so the firmware map and
the ADT must both exclude it, or the framebuffer is overwritten under the boot
menu.

## Build

```sh
git clone https://github.com/UniXNU/uefi-sheng uefi-nx769j
cd uefi-nx769j && git checkout -b nx769j
# lift firmware/ across, then:
git submodule update --init --depth 1 -- \
  Common/Mu Common/Mu_OEM_Sample Silicium-ACPI \
  Silicon/Silicium/OpensslPkg/Library/OpensslLib/openssl

cd ../UniXNU
./unixnu defconfig nx769j_defconfig -D ../UniXNU-NX769J
./unixnu build firmware --uefi ../uefi-nx769j
```

`firmware.py` then runs the preflight, builds BaseTools if `GenFw` is absent,
applies `Resources/MuPatches/Gic-Spurious.patch` to the edk2 tree for the build
and reverts it afterwards, runs EDK II `build -p Platforms/ZTE/nx769jPkg/nx769j.dsc
-a AARCH64 -b <target> -t CLANGPDB`, and checks the output is exactly `0x300000`
bytes at `Build/nx769jPkg/{target}_CLANGPDB/FV/SILICIUM_UEFI.fd`.

`SOURCE_DATE_EPOCH` is pinned to the Mu-Silicium commit time, so the same
sources give the same firmware.

The command has been run to completion on this package:

```text
== firmware: uefi-nx769j
== firmware: initializing submodules of the Mu-Silicium checkout
+ python3 …/check-nx769j-firmware.py
+ git -C …/mu_basecore-8f10084c apply …/Resources/MuPatches/Gic-Spurious.patch
+ build -p Platforms/ZTE/nx769jPkg/nx769j.dsc -a AARCH64 -b DEBUG -t CLANGPDB
         -n 16 -D FD_BASE=0xa7100000 -D FD_SIZE=0x300000 -D FD_BLOCKS=768 …
== firmware: …/Build/nx769jPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd
```

| Output | Value |
| --- | --- |
| FD | `Build/nx769jPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd` |
| Size | 3145728 bytes = `0x300000`, exactly `[uefi_fd] size` |
| SHA-256 | `93c8eece14da9189536ee7880b5bf268a2b2987b68aedbebc64526bb7ce3ab4d` |

That is the firmware volume inside `boot.img`, and `boot.json` records the same
`fd_sha256`, so what was packed is what was built.

### Current menu application

`build-ram-loader.py` no longer pins the whole R24 FD or leaves its embedded
menu application in place. It validates a 3 MiB transport with two root FFS
files, a 42-file compressed `FvMain` and 40 loaded images. It then replaces the
application GUID `9B665204-A133-47A2-9396-9E2B370A4E25` with the current
`Nx769jPowerOnMenu.efi` before replacing DarwinBoot. Every unrelated FFS record
must remain byte-identical and the nested module count must not change.

Build and insert the application independently with:
~~~sh
bash firmware/menu/build-selector.sh --power-on "$HOME/unixnu/UniXNU" out/r38-menu
python3 -B firmware/menu/integrate-fd.py --core "$HOME/unixnu/UniXNU" \
  --base /path/to/accepted/normal.fd --menu out/r38-menu/Nx769jPowerOnMenu.efi \
  --out out/r38-menu/normal.fd --report out/r38-menu/menu-fd-report.json
~~~

## Verification

| Check | Method |
| --- | --- |
| Firmware volume size | `firmware.py` compares the output with `[uefi_fd] size` |
| Shim header | `unixnu bootimg` checks `ARM\x64` and the base and size fields |
| Boot image parts | `unixnu bootimg` unpacks the image and compares every part |
| Menu | The serial log contains `UNIXNU:` lines |
| Payload | The menu lists the `xnu` entry and DarwinBoot logs the handoff |
| Framebuffer | GOP geometry is `1116x2480x32`, matching the measured panel |

## Open items

Everything below is unresolved and stated as such rather than filled with a
plausible value. What has been closed — the memory map, the firmware DTB and the
vendor DXE drivers — is described above with the command that closed it.

| Item | Status | How to close it |
| --- | --- | --- |
| `SOC_TYPE` | Set to `2` (SM8650-AB, 3.30 GHz, 8 cores). The RedMagic 9 Pro is the 3.30 GHz bin and this board reports 8 CPUs (2×A520 + 5×A720 + 1×X4), so it is not a 6-core Q variant. | Read the prime core's max frequency from the device; `SOC_TYPE` `2` vs `4` distinguishes 3.30 from 3.40 GHz. |
| `PcdCPUCoresStackBase` | Inherited from `nx729jPkg`, and `MemoryMapLib` puts `UEFI Stack` at the same address. | Check it against the Lanai memory map and the splash reservation before the first boot. |
| Silicium-ACPI tables | The SoC tables are Kailua's, which is SM8550: `APIC`, `GTDT` and `PPTT` describe Kailua's cores where this board has two A520, five A720 and one X4. Silicium-ACPI has no Lanai set. XNU reads the Apple device tree rather than ACPI, so this does not affect the XNU boot. | Build a Lanai table set, or drop the tables from the DSC if XNU is the only target. |
| `early_security_init` | Unset. `extract-ipsw-pins.py` used to emit AMFI's kmod stub address, which is not what the hook calls. | Reversing task; see the packaging area of [`porting.toml`](../porting.toml). |
| Boot on hardware | The handset reached DXE and the reduced firmware rendered the UniXNU menu error described above. | Follow [bring-up](https://unixnu.com/porting/bring-up) and the current 24A446 records in [`README.md`](../README.md) and [`HOST-VERIFY.md`](HOST-VERIFY.md). |

## Related

- [`docs/FLASHING.md`](FLASHING.md) — archived 20F66 build and flash procedure
- [`README.md`](../README.md) — active 24A446 build overview
- [`porting.toml`](../porting.toml) — the firmware area's scope, evidence and completion criteria
- [`README.md`](../README.md) — board overview and the non-destructive install path

## Ordinary power-on trial on December 11, 2026

The normal menu uses `boot_a` on the active A slot. ABL supplies its ordinary Android FDT and initrd on each boot. The firmware exposes a separate 64 MiB FAT from the kernel image. Volume up and down select an entry, power confirms, and an idle menu selects Android after eight seconds. The Android action exits boot services and jumps directly to the installed Tango kernel. The XNU action loads the existing 20F66 CDC probe through DarwinBoot. Its menu arguments leave native UFS and persistent Data disabled. A successful probe can still stop before iOS userspace.

This implementation keeps the Tango Image in place. Its saved 64-byte header, the entry shim, FD and FAT follow its full `0x02720000` runtime extent. The bundle ends at `0xaeb21000`. In the original Android boot, `/proc/iomem` reported reservations starting at `0xaffff000`, `0xb7390000` and `0xb7591000`. The latter two match the page extents of the 854,803-byte FDT and the live initrd. The shim checks the actual incoming FDT and CRCs the kernel, FDT and initrd before starting SEC. The Android action checks the CRCs again before exit. It restores the original Image header from a separate executable page after exiting boot services.

Build the primary FV application with `firmware/menu/build-selector.sh --power-on` and use `-D NX769J_RAM_PROBE=1 -D NX769J_CDC_HAL=1 -D NX769J_POWER_ON_MENU=1` for the board FD. The shim build takes the NDK LLVM `bin` directory and the `libfdt` directory from dtc v1.7.2. Use a fresh output path for each build. The following host commands use the verified recovery FAT, stock BootShim, transport DTB and active-slot backup.

```sh
python scripts/build-power-on-entry.py --llvm-bin "$NDK_BIN" --libfdt "$LIBFDT" --out entry.bin
uv run --no-project --with pyfatfs==1.1.0 --with 'setuptools<81' python scripts/build-power-on-image.py \
  --boot "$ORIGINAL_BOOT" --entry entry.bin --shim "$SHIM" --dtb "$TRANSPORT_DTB" \
  --abl-fdt "$ANDROID_FDT" --fdt-address 0xb7390000 --fd "$NORMAL_FD" \
  --fat "$ROOT_RECOVERY_FAT" --root-kernel-sha256 "$ROOT_KERNEL_SHA256" \
  --avbtool "$AVBTOOL" --out boot-menu.img
python scripts/test_power_on_image.py --boot boot-menu.img --abl-fdt "$ANDROID_FDT" \
  --llvm-bin "$NDK_BIN" --qemu "$QEMU_AARCH64"
```

Windows AArch64 QEMU executed the packed shim against the handset FDT and rejected overlapping and truncated fixtures before FD entry. The diagnostic Android Image checked the restored header, FDT, initrd sentinel, x0 through x3, interrupt mask and MMU state. In the EFI menu test, manual Android selection and timeout both entered the production handoff. A host-only DXE fixture forced a stale map key. The retry exited boot services and the diagnostic Image ran. Selecting XNU reached DarwinBoot's input validation and exit from boot services.

The toolbox wrote `boot_a` at LUN 4, LBA 112006, for 24576 sectors of 4096 bytes. The full readback matched `06dee008c2891894408f78d8ddbf2892072b59a5bd01c685f933fcfc6739fb0d`. The immediately preceding backup matched the running Tango image `5934e1c72fdf76a24cf6ebf85ba3bdfde0584e8bbd27c0e02b0eb7a4170d5110`. The toolbox then sent an ordinary reset. The handset stayed at the first splash. The owner saw no UEFI menu and used the hardware keys to enter EDL. Windows enumerated COM10 (05c6:9008) at 19:10:58 +08:00. The host saw no Android ADB or XNU CDC between ordinary reset and EDL. The halt stage is unknown.

### First-splash diagnostics

The toolbox read `logfs` while the handset was in EDL. Its `UefiLog1.txt` records an ordinary A-slot boot, a 526 ms kernel decompression, a completed device-tree update and an ExitBootServices log flush at 3788 ms. The log carries no candidate image digest. Its last line precedes execution of the board entry.

The next `boot_a` readback matched `b573e33955856ad7d7e6bf6153f16898f75c76639cda2ab1c5c46cf8c98f2e47`. The toolbox sent an ordinary reset. The entry draws eight white tiles from left to right at row 900 of the inherited splash. Count the tiles visible before SEC takes over the panel. If the menu appears, select Android or allow the eight-second timeout. Record a new boot ID and `sys.boot_completed=1` for Android. Select UniXNU on a separate boot and record CDC output for that path.

| Visible tiles | Last completed checkpoint |
| --- | --- |
| 0 | No visible entry evidence. Panel visibility and execution before the first store remain unresolved. |
| 1 | Board entry ran at the address selected by ABL. |
| 2 | The runtime entry address passed the placement check. The b573e339 build accepted only the linked address. |
| 3 | Incoming FDT address passed bounds and alignment checks. |
| 4 | Bundle signature, file size and exception level passed. |
| 5 | The live FDT passed the full structural check. |
| 6 | DRAM coverage and firmware reservations passed. |
| 7 | The Android initrd extent passed. CRC calculation follows. |
| 8 | All three CRCs were recorded. The fixed placement enters BootShim directly. The gzip placement first copies the bundle to its canonical address. |

The QEMU fixture enables strict alignment, reads back the emulated splash pixels for the four rejection cases, and checks all eight tile positions on the successful Android trampoline path. The firmware CRC loop uses aligned eight-byte loads for the kernel, FDT and initrd. The FDT and initrd alignment checks precede those loads.

After reset, the owner saw white tiles on the left of the physical panel and the device stalled before the menu. The exact tile count was not reported. The host observed the EDL disconnect at 19:21:52 +08:00 and no ADB or CDC during the capture. This establishes execution of the board entry on ordinary power-on.

### ABL gzip placement

The stock `LinuxLoader.efi` used for this comparison has SHA-256 `cc6f7f171b5a199ad8fd97c4da222128a4a94289eff591b3cb5cca101f61d202`. Its gzip test at RVA `0x6fe90` sets the boot parameter flag at offset `0xd2` through the caller at `0x9ffc`. On the 64-bit path the branch at `0xa240` takes gzip images to the `+0x80000` addition at `0xa27c`. A raw Image with a nonzero runtime size supplies its own text offset at `0xa25c`. The original Tango Image has text offset zero. The old host fixture loaded the already-decompressed image at the raw Tango base.

A QEMU replay of the stock gzip placement reproduced the entry halt with the b573e339 image. The corrected entry accepts `0xa8000000` and `0xa8080000`. It validates the live FDT, reservations and initrd against the entire source and destination region before relocation. Under the shifted placement, a small stackless copy routine runs from the checked FD destination at `0xa7100000`. BootShim then replaces it with the real FD. The emulator executed the handoff for both placements, checked the last word of the copied FAT, and rejected an initrd placed only in the shifted source tail. The real load address still requires direct handset evidence.

The full `boot_a` readback for this revision matched `5cd9af4c7e12eac50669e29d4c1991c83e14175e9583f22d3f2719c5f0c70460`. The toolbox sent an ordinary reset.

The owner confirmed that ordinary power-on with this revision displayed the UEFI menu. Selecting Android reached the firmware exit messages `DBI dump table info not found, Status = (0x0)` and `App Log Flush: 0ms`. HyperOS did not start. The same DBI callback ran on the earlier XNU boot that reached kernel entry. These messages locate the exit sequence. They do not identify an Android kernel panic.

### Android handoff after menu selection

The entry saves the SCTLR supplied by ABL at the incoming exception level. The DXE exit path writes the saved header and trampoline back to physical memory before the trampoline restores that register. The pinned ArmCacheMaintenanceLib implements whole-cache writeback and invalidation as an assertion. The EFI regression caught the assertion before this handset trial. The previous trampoline changed only M, C and I in the secondary firmware's SCTLR. The current trampoline gives Tango the control state recorded before SEC ran. The FDT, initrd and original Image header still come from the same ordinary ABL boot.

A second row of white tiles starts at `(40, 1600)`, below the initial entry markers. Observe this row after selecting Android.

| Lower row | Last observed event |
| --- | --- |
| No tile | No visible evidence after the exit callback. |
| 1 tile | `ExitBootServices` returned success. The range writebacks and call into the detached page follow. |
| 2 tiles | The detached page is executing. |
| 3 tiles | The trampoline restored the Tango header and synchronized instruction fetch. |
| 4 tiles | The CPU restored the original SCTLR. The trampoline is about to branch to Tango. |

The host fixture alters the secondary SCTLR and verifies its restoration. A second run executes the installed Tango entry at `0xaa334000` and observes the subsequent Linux entry at `0xa9d0a178` in the QEMU trace. This test substitutes a diagnostic for the physical board FD. A completed Android boot requires a new handset boot ID and `sys.boot_completed=1`.

The manual, timeout and stale-map-key EFI tests passed with the range writebacks. The candidate SHA-256 is `4d6578778c2335fef397d0b6565095a798196fbd1eb22ef8f12c6c657dbbe59f`. The first installation attempt stopped before programming. Windows exposed `19d2:0112` with device problem code 28 and had no `05c6:9008` serial port. The preceding full readback had matched the menu image `5cd9af4c`.

On December 11, 2026 the reconnected COM10 handset accepted the candidate. The toolbox read back all 96 MiB of `boot_a` with SHA-256 `4d6578778c2335fef397d0b6565095a798196fbd1eb22ef8f12c6c657dbbe59f` and issued an ordinary reset at 19:50:03 +08:00. ADB enumerated at 19:50:42 and reported `sys.boot_completed=1` at 19:50:59. Slot `_a` ran HyperOS `OS4.0.0.10.XPACNXM` with `6.1.118-Tango-Dragon-AsulTop-1.1.4`. Its new boot ID was `3fd8a391-71a1-412d-b1d6-23f338ec1eb2`. Android mounted `/data` read-write as f2fs on `/dev/block/dm-50`. The owner also confirmed entry into Android.

The ordinary power-on menu lists UniXNU first and Android second. An eight-second timeout selects UniXNU. Volume down and Power select Android. The 20F66 entry opens the dedicated `unixnu` root with `native-ufs-root=1`. With boot image `14df0b8f`, CDC recorded both volumes and the OS root mount. See [dedicated root storage](IOS-ROOT-STORAGE.md#nx769j-dedicated-root-partition).

The dd3a36a8 boot image uses the same Android entry, shim, board FD and Tango kernel as the Android-verified 4d657877 image. The FAT carries the 20F66 kernel that mounts both signed root windows and runs launchd. The latest handset run exercised the UniXNU timeout. The earlier handset run verified HyperOS boot.

### Historical 20F66 PMGR factory and the Sheng comparison

The [official Sheng provider](https://github.com/UniXNU/UniXNU-sheng/blob/632d260efe314b07a481d260367b4d4984a2c4b2/package/ShengPlatformPower.cpp) has separate lifecycle and publication modes. Its release build requires `pmgr=2`. The [upstream checker](https://github.com/UniXNU/UniXNU-sheng/blob/632d260efe314b07a481d260367b4d4984a2c4b2/scripts/check-sheng-pmgr-observation.py) measures bounded QEMU execution, not this handset.

The phone profile pins the decompressed D22AP cache to `e6fa75598f47b5a9460a60913e2ac8e4cd6cd60eb475bb31da65b68ffbcfdad5`. In that cache the stock driver calls the nub factory with a description and provider. The factory is at `0xfffffff00568b3dc` before the board's collection slide. Its initializer checks the provider type and stores the pointer at nub offset `0x88`. The original `AppleT8015PMGR` constructor installs the table at `0xfffffff006ebb228`. Slots 311 and 312 use register offset `0xd0030` on die 0; the read reaches a 32-bit load from a mapped register. The bring-up class returns all ones and ignores the write. Do not use it as a state backend or apply the Apple offset to Qualcomm MMIO. The NX769J Android DTB (`48eb7ad0…6145a`) identifies consumers for all eight PMK8550 SDAM devices: OCP, reboot/alarm state, power-on logs, PWM, haptics or USB mode. Unlisted offsets are not a board allocation.

`nx769j-pmgr=3` adds a private lifecycle test to the catalogue checks. It neither calls PMGR start nor publishes a service. On the handset the stock factory returned the right class bound to the supplied provider (`typed=1 bound=1 attached=0 registered=0`). After release both counts returned to baseline. Stock `keybagd` and `usermanagerd` completed, then `ConfigurationSettings.cpp:152` reported `AMFI: No PMGR?`. No first present was recorded. A real state backend with defined ownership and reset behavior is still needed before publication.

Only the 96 MiB dual-boot `boot_a` was programmed. Its full readback was `3bd029a22355bc4df5c545f1bc9c66864103dbd4f795b24ea38c7a8fe831714d`. The 185,360-byte `out/power-on/xnu-first/lockscreen/panel-observation/pmgr-native/hardware/cdc.bin` hashes to `456cb52d5198f57bd9d1cf9d5a3446f7312beff2362851768f846db577f73109`. CDC returned the handset to EDL. Android was not booted in this run. Data remained in RAM.

### Historical 20F66 RAM state provider

On December 13, 2026 the unmodified 20F66 PMGR and AMFI executables reached
the lock screen with `nx769j-pmgr=4 data-persist=0`. This is an opt-in RAM
test. Modes 1 through 3 remain diagnostic. Mode 4 requires explicit RAM Data.
The provider owns one atomic 32-bit word, initially zero. It does not retain
state across resets or use Qualcomm MMIO, PMIC storage or disk. CPU idle,
clock, reset and other unsupported PMGR operations panic if called. This is
not a hardware power manager or a persistent Data configuration.

The probes archive defers the C++ initializer until ApplePMGR loads. Its
builder needs `llvm-objcopy` on PATH. The board prelink check verifies six
original bindings against the pinned cache, slide and module extents. It
checks the 324-entry provider against native IOPMGR. The original nub reads
slot 311 and writes slot 312, not the slots in Sheng's other OS profile.
Before publishing, the board writes a test word through the original nub,
reads it back and restores zero. It then attaches the provider to
ArmDTPlatform and the nub to the provider. A lookup must return that same nub.
Require `PMGR RAM roundtrip=1`, `published class=ApplePMGRNub` and
`PMGR RAM discovered=1` before checking for a first present and SpringBoard.

Kernel SHA-256: `aef8ec5ae8191b8689810f9f20e1842a930112a6b21a1442510f7ff06be449dc`.
The eight QEMU image entry checks passed, including Tango. The full 96 MiB
`boot_a` readback was `2046edf0774655d70e0e5feee84a60c488b1209ede59ac3f00b69efe77198051`.
The previous `30ac0caf` image was backed up. No other partition was written.
The menu kept the eight-second UniXNU default and Android second. Android
was not selected on either boot.

Local evidence is under `out/cdc-wd-20261213/`. Console counts exclude the
separate CRC-verified 8,303,040-byte RGB transfers. Both sessions returned
to 05c6:9008 at USB 1-2.2 by an explicit CDC request. Neither log contains
a detected panic.

| Session | CDC bytes / ACKs | First present | Screenshot |
| --- | --- | --- | --- |
| `pmgr-ram` | 888755 / 35 | 86.095 s | Apple logo |
| `pmgr-ui` (readback and reset only) | 1137284 / 87 | 84.589 s | iOS lock screen |

The second boot mounted the OS, SystemCryptex and RAM OwnerData. SpringBoard
created a 1125 x 2436 surface at 163 s. Console timestamps reached 309 s.
The lock-screen PNG hashes to `42c5e4da994ba1cb55e74b84e8aa18709e1fc9c1a8ba70523a0205170b34694f`;
the log hashes to `63f6d58cc8ca31030ea6d69f418d87656315ce147849557cc4a01b9964329a87`.
This is not evidence of a physical gesture, hardware-composited frames or
working media services. The log records a `mediaserverd` exit with status 0xb.
