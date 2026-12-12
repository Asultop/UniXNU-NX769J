# NX769J HyperOS4 firmware reverse engineering

This document records the static analysis of the stock NX769J HyperOS4 firmware
package used for the UniXNU iOS 16.5 port. It identifies the boot chain, the
hardware descriptions consumed by Android, the ramdisk and dynamic-partition
contents, and the constraints these place on the UniXNU boot flow.

The scope is the flash package, not a live handset dump. The permanent claims
below use three labels:

- **Observation:** directly reproduced from the named image or extracted data.
- **Inference:** supported by the observation but not proved at runtime.
- **Unknown:** not established by the available evidence.

Static analysis does not prove runtime execution. Handset behavior is cited only
where a separate device capture established it.

## 1. Scope and evidence limits

The inspected package is:

```text
D:\FastBOOT\NX769J\HyperOS4\Firmware\Firmware
```

The analysis used the repository GPT, FDT, boot-image and UEFI parsers, LLVM
`objdump`, and IDA Pro. REA firmware-region extraction was not available because
the host did not have the Linux Binwalk/Unblob provider required by that route.
The LinuxLoader control flow therefore comes from IDA decompilation, not from a
runtime trace.

Important boundaries:

- The package describes the distributed firmware. It does not prove the live
  handset's current GPT, slot state or free space.
- The `super` metadata describes the packaged dynamic partitions. It does not
  prove what is mounted on a running phone.
- The stock Android ramdisk is not the 64 MiB framed FAT used by the custom
  UniXNU recovery-menu image.
- Android `userdata` is outside this analysis. No command in this document
  writes a partition or touches userdata.
- The UEFI inventory is the stock `uefi.img`. The custom Mu-Silicium selector,
  its entries and their runtime behavior are documented separately in
  [`UEFI-FIRMWARE.md`](UEFI-FIRMWARE.md).

The ignored investigation output is retained under:

```text
out\stock-firmware-20261213\
```

The ignored files are useful while the package is present, but the hashes and
observations in this document are the durable record.

## 2. Firmware identity and hashes

Observed Android build identity:

```text
nubia/NX769J/NX769J:14/UKQ1.230917.001/20250331.162825:user/release-keys
```

Observed UEFI source marker:

```text
NX769J_V_SM8650_TARGET_V_TA_20241010_12_USER
```

Key image hashes:

| Image | Bytes | SHA-256 |
| --- | ---: | --- |
| `boot.img` | 100663296 | `33509cf0fdaea23a18c204fd79a837a365eee7bcbe1bbbbaee9129981f0ba087` |
| `vendor_boot.img` | 100663296 | `8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906` |
| `init_boot.img` | 8388608 | `1137e5528d003ef8b32eaf5a41415051637eee11bb2eee7aefb5aea4ecb91bfd` |
| `dtbo.img` | 25165824 | `b4d88ffc5ee95a8d2d77e25f19f0423f0d1d0b94249c318bda360b99fddcb984` |
| `uefi.img` | 5242880 | `862c3c1af2a19364213d11070ee72b371e55d2f2d5c073859599273a1900e804` |
| `abl.img` | 1048576 | `670c302f8059926626efc4ad5c88c82bec76a7de92ae2c385a5590243b04b1d5` |
| `gpt_main4.bin` | 24576 | `853d52316283b0bee35792c5e2a3a4830e323a6e25b7465f4887c745aa5d0fe9` |

## 3. GPT and A/B boot-chain layout

The package contains six LUN GPTs. LUN 4 owns the A/B Android boot firmware.
The following entries are the important boot-path partitions on the distributed
LUN 4 image:

| Partition | First LBA | Sectors | Bytes |
| --- | ---: | ---: | ---: |
| `uefi_a` | 6 | 1280 | 5242880 |
| `abl_a` | 95238 | 256 | 1048576 |
| `boot_a` | 112006 | 24576 | 100663296 |
| `dtbo_a` | 136650 | 6144 | 25165824 |
| `vendor_boot_a` | 281670 | 24576 | 100663296 |
| `recovery_a` | 313990 | 25600 | 104857600 |
| `init_boot_a` | 340102 | 2048 | 8388608 |

Equivalent `_b` partitions occupy the following half of the LUN. `uefi_a` and
`uefi_b` are separate 5 MiB firmware images, so an Android selector and a
UniXNU selector can be tested without changing shared boot resources.

LUN 0 contains `super`, `metadata`, `rawdump` and the `userdata` GPT entry.
The distributed GPT describes `userdata` as a zero-length placeholder; that
must not be used to infer the live device's actual userdata geometry. The
current port keeps all programmed UniXNU images outside userdata.

The physical layout matters operationally:

- `boot_a` is primarily the Android kernel partition, not a generic RAM-boot
  command.
- `vendor_boot_a` carries the Android vendor ramdisk and vendor DTBs.
- `dtbo_a` carries the Android overlay set.
- `recovery_a` can carry a complete alternate entry image, as the current
  dedicated recovery menu does.
- `uefi_a` carries the stock UEFI ELF image that ABL loads.

## 4. Boot images, vendor ramdisk and DTBO

### Android boot images

Observed headers:

| Image | Header | Kernel bytes | Ramdisk bytes | Notes |
| --- | --- | ---: | ---: | --- |
| `boot.img` | Android v4 | 35363328 | 0 | Empty command line; page size is 4096. |
| `vendor_boot.img` | vendor v4 | 0 | 8815839 | 96 MiB partition image. |
| `init_boot.img` | Android v4 | 0 | 2115872 | Generic Android init and snapuserd ramdisk. |

`boot.img` is the stock Android kernel image. It is not the same object as the
saved Tango kernel described in the UniXNU recovery notes, even when both are
placed in the same `boot_a` partition for testing.

`vendor_boot.img` header values:

```text
page size           = 4096
kernel address      = 0x8000
ramdisk address     = 0x1000000
vendor ramdisk size = 8815839
DTB size            = 2764814
DTB address         = 0x1f00000
cmdline             = video=vfb:640x400,bpp=32,memsize=3072000 nosoftlockup bootconfig
```

Observed bootconfig includes:

```text
androidboot.hardware=qcom
androidboot.memcg=1
androidboot.usbcontroller=a600000.dwc3
androidboot.load_modules_parallel=true
androidboot.hypervisor.protected_vm.supported=false
androidboot.console=0
```

The vendor DTB set contains six trees: two Cliffs trees and four
Pineapple/PineappleP-family trees. The relevant base tree is index 2:

```text
model       = Qualcomm Technologies, Inc. Pineapple v2 SoC
compatible  = qcom,pineapple
qcom,msm-id = 0x22d 0x20000
board-id    = 0 0
SHA-256     = f336a7d70c72b8d4ac9c02c843b58bb49111903da154b012f8ff3c26dc7d38c7
```

The base tree exposes the main hardware addresses used by the port, including:

```text
UFS host       /soc/ufshc@1d84000
UFS PHY        /soc/ufsphy_mem@1d80000
USB controller /soc/ssusb@a600000
USB PHY        /soc/hsphy@88e3000
TLMM           /soc/pinctrl@f000000
SPMI           /soc/qcom,spmi@c42d000
Touch SPI      /soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000
Display        /soc/qcom,mdss_mdp@ae00000
```

### DTBO selection

`dtbo.img` has 26 entries. The two SM8650/Pineapple MTP candidates are:

| Index | Offset | Size | `qcom,msm-id` | `qcom,board-id` |
| ---: | ---: | ---: | --- | --- |
| 15 | `0x28a90f` | `0x86461` | `0x22d 0x20000, 0x241 0x20000` | `0x8 0x0` |
| 16 | `0x310d70` | `0x86461` | `0x22d 0x10000, 0x241 0x10000` | `0x8 0x0` |

Index 15 is the SM8650 v2 candidate. Index 16 is the v1 alternative. All 26
DTBO entries and all six vendor DTBs omit `qcom,pmic-id`,
`qcom,pmic-id-size` and `qcom,oem-id`, so those runtime selector values cannot
be recovered from these images.

The LinuxLoader selector walks every entry and scores SoC ID, revision,
foundry, board variant/version/subtype and DDR subtype. The candidate must
match the board-variant eligibility bit. This makes index 15 the strongest
static candidate for a healthy SM8650 v2 MTP, but the runtime-selected index and
the final assembled tree remain unknown.

Hardware consumers described by the candidate overlay include:

- Panel `BF068_RM692H0_Full_Screen_MAGIC9_DSC_FHD_6P8Inch`, 1116 x 2480,
  DSC command mode, with 60/90/120 Hz timings.
- Goodix BRL-D touch at SPI address `0xa90000`, compatible
  `goodix,brl-d`, firmware `goodix_firmware_9916r.bin`, configuration
  `goodix_cfg_group_9916r.bin`, reset GPIO `0xa1`, IRQ GPIO `0xa2`.
- QMP v4 Pineapple UFS PHY and the UFS host reset on TLMM GPIO `0xd2`.
- eUSB2 repeater, role-switch, UCSI connector and WCD939x `usb_mode` nvmem.
- PM8010, PM8550, PM8550B, PM8550VE, PM8550VS, PMK8550 and PMR735D nodes.

This evidence supports Goodix 9916R and BF068/RM692H0 as the board-specific
hardware descriptions. It does not support carrying over the older Novatek
touch assumption from a different reference port.

## 5. Stock UEFI image

`uefi.img` begins with an ELF image. Its embedded firmware volume starts at
offset `0x1000` and is `0x2c2000` bytes. The image contains 158 FFS files,
153 named modules and 52 modules referenced by the board include set. All 52
referenced vendor modules are present in the image.

Relevant stock modules include:

```text
UFSDxe
DisplayDxe
ButtonsDxe
PmicDxe
ClockDxe
XhciDxe
UsbConfigDxe
UsbDeviceDxe
UsbfnDwc3Dxe
NubiaBoardDxe
LinuxLoader
```

The display resources include two ZTE BF068 profiles:

```text
Panel_zte_bf068_rm692h0_6p8_magic9_dsc_cmd.xml
Panel_zte_bf068_rm692h0_6p8_plus_dsc_cmd.xml
```

Both profiles are 1116 x 2480 command-mode panels. The active profile is not
established by the files alone.

The stock UEFI inventory is the source for vendor DXE drivers and hardware
initialization behavior. It does not prove that a custom UniXNU selector uses a
direct Android chainload. The current custom recovery menu's Android path is a
cold reset followed by the normal ABL partition-selection path; see
[`UEFI-FIRMWARE.md`](UEFI-FIRMWARE.md).

## 6. ABL and LinuxLoader

### Fastboot commands

The fastboot command table in `abl.img` contains:

```text
oem enable-charger-screen
oem disable-charger-screen
oem off-mode-charge
oem select-display-panel
oem set-hw-fence-value
oem set-gpu-preemption
oem device-info
continue
reboot
reboot-bootloader
getvar:
download:
oem audio-framework
```

There is no `boot` or `boot:` command. `download:` stages bytes in the fastboot
RAM buffer, but the normal Linux boot path obtains its kernel and ramdisk from
the `boot` or `recovery` partition. This explains the handset result:

```text
fastboot boot "$img"
FAILED (remote: 'unknown command')
```

The table proves that this ABL build does not expose the ordinary fastboot
temporary-boot command. It does not prove that no hidden vendor RAM-boot branch
exists outside the table.

### Linux handoff

Observed control flow in the extracted LinuxLoader:

- `sub_6C10` loads `boot` or `recovery` through the partition I/O helper
  `sub_90B0`.
- It separately obtains `init_boot` and `pvmfw` data.
- `sub_B080` selects and overlays DTBOs.
- `sub_39600` registers kernel, ramdisk and DTB memory ranges.
- Boot services are shut down before the final indirect kernel call.

The usual 64-bit-shaped call passes `(0, 0, dtb_address)` to the kernel entry.
The alternate path passes `(dtb_address, 0, 0)`. `sub_39600` is not a launcher;
it only publishes the ranges used by the final handoff.

### AVB behavior

`sub_1B4A8` evaluates slot verification. The observed branches are:

- When the allow-verification-error state is set and `AvbSlotVerify` returns an
  accepted error, the loader logs an unlocked-state continuation and proceeds.
- When that state is clear, only verification result zero proceeds.
- Other results enter the fatal device-state path.

Static analysis did not prove which policy source produces the allow-error
state. The safe description is conditional AVB tolerance for the inspected
unlocked firmware path, not an unconditional verification bypass.

## 7. Ramdisks, Goodix resources and dynamic partitions

### Vendor ramdisk

The 8,815,839-byte vendor ramdisk uses four legacy-LZ4 frames. Decoding them
produces a 29,778,688-byte newc CPIO archive with SHA-256:

```text
c0e87a8fc023da5d8d415837d9cc6ce6927557abbd0dd43b7cbfcd60e572e7e2
```

The archive has 309 entries excluding `TRAILER!!!`: 299 `.ko` files and 305
file entries under `lib/modules`, including module metadata. It also contains
`first_stage_ramdisk/fstab.qcom`.

Observed first-stage mounts include `system`, `system_ext`, `product`, `vendor`,
`vendor_dlkm`, `system_dlkm`, `odm`, `boot`, `init_boot`, `vendor_boot`,
`dtbo`, `recovery`, `metadata`, `persist`, `userdata`, modem/DSP/Bluetooth and
the NX769J UFS host at `1d84000.ufshc`. This is the Android vendor stack, not
the iOS root policy.

### Init ramdisk

The 2,115,872-byte init ramdisk decodes to a 3,904,256-byte CPIO archive with
SHA-256:

```text
f0ae574a16ee8b48168a124abaa213c0828c204a5cf86f5821456518602e3eee
```

It has 21 entries excluding `TRAILER!!!`. Its important contents are the
Android `init`, `system/bin/snapuserd`, `system/bin/snapuserd_ramdisk`,
`system/etc/init/snapuserd.rc` and `system/etc/ramdisk/build.prop`.

The `0x630` value in the v4 init-boot header is a header-size field. It is not
a page size; the actual LZ4 payload begins at offset `0x1000`.

### Goodix

`zte_tpd.ko` contains the familiar names:

```text
goodix_firmware_9916r.bin
goodix_cfg_group_9916r.bin
goodix,brl-d
```

Neither named Goodix file was found in the extracted `vendor_a`,
`vendor_dlkm_a` or `odm_a` EROFS images. Their origin, version and integrity
hash remain unknown. The live handset later identified the controller as
Goodix Berlin 9916R, so the reference Novatek assumption is not applicable.

### Super LP metadata

The first 1 MiB of `super.img.zst` contains valid LP metadata version 10.2 at
offset `0x1000`. Geometry has a 4096-byte logical-block size, 65536-byte
metadata maximum, three metadata slots at `0x3000`, `0x13000` and `0x23000`,
and valid header/table checksums. The three slots are byte-identical in the
captured prefix.

The active metadata has these A-side extents:

| Partition | Sectors | Bytes |
| --- | ---: | ---: |
| `odm_a` | 202864 | 103866368 |
| `system_a` | 2166360 | 1109176320 |
| `system_dlkm_a` | 23056 | 11804672 |
| `system_ext_a` | 1729216 | 885358592 |
| `product_a` | 8232472 | 4215025664 |
| `vendor_a` | 2880264 | 1474695168 |
| `vendor_dlkm_a` | 50016 | 25608192 |

LP extent sectors are 512 bytes, not the 4096-byte sectors shown by the GPT.
The B-side logical partitions exist in metadata but have zero extents in the
distributed image. The extracted `vendor_a`, `vendor_dlkm_a` and `odm_a` begin
with EROFS magic at offset `0x400`.

This metadata describes the packaged super image only. It does not establish
the current live slot, the current logical-partition allocation, or whether a
partition resize is safe.

## 8. Implications for the UniXNU iOS port

The firmware establishes these constraints:

1. `fastboot boot` is not an available entry mechanism on this ABL. Use the
   partition-backed ABL/UEFI flow or a verified recovery image.
2. `boot_a` is 96 MiB, `vendor_boot_a` is 96 MiB, and `uefi_a` is 5 MiB. A
   UniXNU payload must fit the partition policy it actually targets.
3. The stock vendor ramdisk and the custom 64 MiB framed FAT are different
   artifacts. Do not describe the custom FAT as a stock vendor-boot field.
4. The stock DTBO and DTBs provide hardware guidance for Goodix 9916R, the
   BF068/RM692H0 panel, UFS, UFS PHY, USB/UCSI, TLMM, SPMI and the PMIC
   supply topology.
5. The `super` LP table and Android `userdata` are outside the current
   UniXNU/iOS image writes. Android data recovery and bootability must remain
   independent of UniXNU testing.
6. The firmware package does not prove the live iOS hardware path. A boot image
   reaching SpringBoard is runtime device evidence, not a consequence of this
   static inventory.
7. The current local capture reached iOS 16.5 SpringBoard and verified the
   Goodix 9916R path, display capture and GPU publication. It did not establish
   a real userspace Metal client opening; a lock-screen image alone does not
   prove Metal composition.

The current next hardware checkpoint is therefore not another firmware hash or
another GPT read. It is a real userspace consumer of the published
NativeAdrenoMetal accelerator, with closed-loop CDC observations for process
open, command submission and completion.

## 9. Observations, inferences and unknowns

### Observations

- The package identity is `UKQ1.230917.001`, build timestamp
  `20250331.162825`, with UEFI marker
  `NX769J_V_SM8650_TARGET_V_TA_20241010_12_USER`.
- LUN 4 contains A/B `uefi`, `abl`, `boot`, `dtbo`, `vendor_boot`, `recovery`
  and `init_boot` partitions.
- `boot.img` has a 35,363,328-byte kernel and no ramdisk.
- `vendor_boot.img` contains an 8,815,839-byte ramdisk, a 2,764,814-byte DTB
  region and six device trees.
- The stock fastboot table has no `boot` command; it has `download:` and
  `continue`.
- The stock UEFI image contains the storage, display, button, PMIC, clock and
  USB drivers needed by the board.
- `super` uses valid LP 10.2 metadata; A-side extents are populated and B-side
  extents are empty in the distributed image.
- The Goodix driver names firmware and configuration files for the 9916R, but
  the three inspected extracted EROFS images do not contain them.

### Inferences

- DTBO index 15 is the best static match for a healthy SM8650 v2 NX769J.
- The missing fastboot `boot` command is the direct explanation for the
  observed `unknown command` response.
- The stock DTBO and DTB evidence makes Goodix 9916R and BF068/RM692H0 the
  correct board-specific targets.
- The normal ABL path is partition-backed; a RAM download alone is not a
  supported transient boot mechanism in the inspected control flow.

### Unknowns

- The current live handset GPT and active slot.
- The runtime-selected DTBO index and the final post-overlay device tree.
- Runtime OEM, PMIC, board-subtype and DDR-subtype selector values.
- The active BF068 panel profile and selected timing.
- The origin and version of `goodix_firmware_9916r.bin` and
  `goodix_cfg_group_9916r.bin`.
- Whether any hidden vendor RAM-boot branch exists outside the fastboot table.
- Whether the current iOS userspace opens the published GPU accelerator through
  a real Metal client.

## 10. Reproduction commands

These commands read the package. They do not write a partition.

```powershell
$Firmware = 'D:\FastBOOT\NX769J\HyperOS4\Firmware\Firmware'

Get-FileHash -Algorithm SHA256 `
  "$Firmware\boot.img", "$Firmware\vendor_boot.img", `
  "$Firmware\init_boot.img", "$Firmware\dtbo.img", `
  "$Firmware\uefi.img", "$Firmware\abl.img"

python scripts\extract-firmware-dtb.py `
  --vendor-boot "$Firmware\vendor_boot.img" `
  -o out\stock-firmware-20261213\vendor-dtb.dtb `
  --dts out\stock-firmware-20261213\vendor-dtb.dts `
  --tree 2 --replace

python scripts\extract-uefi-drivers.py `
  --image "$Firmware\uefi.img" `
  --out out\stock-firmware-20261213\uefi-modules
```

The DTBO and super parsers used for this pass retained their output under
`out\stock-firmware-20261213`. Their input invariants are the image hashes in
Section 2 and the LP geometry in Section 7. The LinuxLoader conclusions use
the IDA database and pseudocode under:

```text
out\stock-firmware-20261213\ida\LinuxLoader\
```

The stock UEFI module inventory is recorded in:

```text
out\stock-firmware-20261213\uefi-ffs.txt
```

For the current firmware and post-flash state, use the existing device evidence
and flashing procedures rather than treating these static commands as a
runtime test:

- [`UEFI-FIRMWARE.md`](UEFI-FIRMWARE.md)
- [`IOS-ROOT-STORAGE.md`](IOS-ROOT-STORAGE.md)
- [`FLASHING.md`](FLASHING.md)
- [`BRING-UP-CAPTURE.md`](BRING-UP-CAPTURE.md)