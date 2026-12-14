# UniXNU-NX769J

UniXNU device repository for the **nubia RedMagic 9 series** — RedMagic 9 Pro,
9 Pro+, 9S Pro and 9S Pro+ — codename **NX769J**, on the Qualcomm **SM8650**
("pineapple", Snapdragon 8 Gen 3).

UniXNU boots iOS and macOS on non-Apple ARM64 hardware through UEFI. This
repository describes one board: its hardware values, component selection,
firmware and partition policy. Shared code lives in
[UniXNU](https://github.com/UniXNU/UniXNU) and in the component repositories.

| | |
| --- | --- |
| Board | nubia RedMagic 9 Pro / 9 Pro+ / 9S Pro / 9S Pro+ |
| Codename | `nx769j` (NX769J) |
| SoC | Qualcomm SM8650 "pineapple", Adreno 750 |
| Base board | Qualcomm Pineapple QRD (`qcom,pineapple-qrd`) |
| Default profile | `ios-27.0.1-24A446`, ARM64e, public XNU 12377.121.6, `iPhone17,2` / D94AP |
| Fallback profile | `ios-16.5-20F66`, ARM64, XNU 8796.101.5, `iPhone10,3` / D22AP |
| Display | 1116x2480 at 480 dpi |
| Boot | Android 14 ABL, v4 normal power-on image, UEFI menu and Android handoff |
| Storage | UFS, A/B, userdata on f2fs |
| Touch | Goodix 9916R |
| Porting record | [`porting.toml`](porting.toml) |

## iOS 27.0.1 kernel diagnostics

The [D94AP profile](os-profiles/ios-27.0.1-24A446/profile.toml) boots XNU on
CPU0 and starts the [USB console and watchdog](docs/EARLY-CDC.md) on CPU1
before kernel entry. The strict fileset resolved all imports without stubs.
On NX769J it passed corecrypto POST, loaded the AppleImage4 and AMFI policies,
loaded both external trust caches and started APFS. The [read-only UFS test](docs/IOS-ROOT-STORAGE.md#24a446-read-only-root-media)
verified the signed OS and SystemOS policies, selected `disk3s1` and mounted
`Rave24A446.D94OS`. The initial UFS test stopped at root authentication in `bsd_init.c:1107`.
CPU1 still answered over USB and returned the phone to 9008 after FEED stopped.
The dedicated `unixnu` partition now holds 24A446. The complete previous
32 GiB partition and matching boot image are backed up. Adreno and persistent
Data are disabled. With volatile Data, the [timed GOP samples](docs/EARLY-CDC.md#d94ap-ram-run-13)
show the swipe prompt. SpringBoard later aborted on that run. The operator
reached the Home Screen on [run 19](docs/EARLY-CDC.md#d94ap-ram-runs-18-and-19),
with only Settings and Phone visible. [Later trials](docs/EARLY-CDC.md#d94ap-ram-runs-20-to-22)
check the application union and wallpaper layers separately from rendered pixels.
Seven logical CPUs run XNU. Physical CPU1 handles USB and watchdog recovery.
The secondary CPU startup assertion from run 13 did not recur in the
[three run 14 boots](docs/EARLY-CDC.md#d94ap-ram-run-14).
[Run 15](docs/EARLY-CDC.md#d94ap-ram-run-15) recorded the moving gesture bar
and two GOP clears on the device clock. The last image preceded the first
clear by 16.37 seconds. Do not time the prompt from screenshots alone.
[Run 16](docs/EARLY-CDC.md#d94ap-ram-run-16) captured native 1116x2480 images,
two physical upward strokes and power-key callbacks. The QuartzCore abort
from run 11 recurred in backboardd. Both UI services restarted.
[Run 17](docs/EARLY-CDC.md#d94ap-ram-run-17) separated six short text-band
intervals from one long gesture-bar interval. All four EPSS windows reported
state and load. The highest sampled CPU temperature was 96.1 C. These were
read-only measurements, not a verified cooling policy.

The standalone build below omits the IPSW drivers and panics at
`trust_cache_init` with `image4 interface not available`. Use the strict
fileset build for further bring-up. Both builds returned to 9008 on the
initial watchdog timeout, after feeds stopped and on explicit CDC-EDL.

The [normal power-on menu](docs/UEFI-FIRMWARE.md#normal-boot-volume) reads
a 128 MiB FAT32 volume in RAM. The complete Android v4 image still occupies
96 MiB. Never write `payload.img` directly to a partition. Recovery and the
20F66 normal boot path retain their 64 MiB volumes.

From a UniXNU checkout with this repository at `../UniXNU-NX769J`, install
the matching profile before resolving the board. Keep separate build outputs
for the two targets.

```sh
D=../UniXNU-NX769J
P=ios-27.0.1-24A446
mkdir -p "profiles/os/$P"
cp -R "$D/os-profiles/$P/." "profiles/os/$P/"
./unixnu fetch -D "$D" --os "$P"
./unixnu defconfig nx769j_ios27_native_defconfig -D "$D"
./unixnu status --json -D "$D"
./unixnu tree -D "$D"
./unixnu build kernel --skip-prelink -D "$D"
```

Keep `--os` off the following `payload` command too. An explicit OS selects
`nx769j_ios27_defconfig` again. That target uses chained fixups for a fileset.
The standalone `MH_EXECUTE` uses threaded starts and the sealed `.unstripped`
file. Follow the [firmware and capture procedure](docs/EARLY-CDC.md) to
pair this kernel with DarwinBoot.

For the separate strict fileset build, use the decompressed D94AP kernelcache.
Check the current `kernel.json` and `kernel.failed.json` before packaging.
A failed run can leave an older `kernel.macho` in the same directory.

```sh
./unixnu defconfig nx769j_ios27_defconfig -D "$D"
./unixnu status --json -D "$D"
./unixnu tree -D "$D"
./unixnu build kernel -D "$D" --kernelcache "$D94AP_KERNELCACHE"
```

### Supervised D94AP RAM desktop

Use `nx769j_ios27_ram_defconfig` instead of `nx769j_ios27_defconfig` for
the strict fileset with volatile OwnerData, seven XNU CPUs, CDC, Goodix,
side keys and the CPU display. The matching 24A446 OS and SystemOS windows
must already exist on the dedicated `unixnu` partition. Keep them read-only.
This test does not provision a daily-use phone.

For the supervised RAM build, put the matching `gmu_gen70900.bin` in
`$D/.cache/gpu-firmware/` on the build Mac. Export the absolute file path
before building the kernel. The [GMU preparation step](package/gpu/README.md#24a446-gmu-memory-preparation)
uses the shared stock image in private memory. The GPU stays read-only.

```sh
export NX769J_GMU_IMAGE="$(cd "$D" && pwd)/.cache/gpu-firmware/gmu_gen70900.bin"
```

Use the original clean 1 GiB packed seed. On the build Mac, supply the
`Wallpapers` directory of `iOS_17~iphone.wallpaperCollection` from the
matching iPhone image. Omit `--wallpapers` to leave stock assets in place.
Use new output paths and retain the resulting hashes.

```sh
./unixnu defconfig nx769j_ios27_ram_defconfig -D "$D"
./unixnu status --json -D "$D"
./unixnu tree -D "$D"
./unixnu build kernel -D "$D" --kernelcache "$D94AP_KERNELCACHE"
sudo python3 "$D/scripts/build-nx769j-storage-desktop.py" --unixnu "$PWD" \
  --source "$CLEAN_DBR" --output "$DESKTOP_DBR" --lite --wallpapers "$WALLPAPERS"
```

Use the same DBR file for `unixnu payload --data-ramdisk` and the
[power-on packer](docs/UEFI-FIRMWARE.md#normal-boot-volume) `--data-seed`.
The kernel exposes the sealed staged applications before mounting Data.
The optional wallpaper overlay replaces individual animation directories,
not the collection metadata. No app or wallpaper binaries are tracked here.
Check the [supervised capture](docs/EARLY-CDC.md#capture-through-a-kernel-fault)
and [native samples](docs/CDC-SCREENSHOT.md#24a446-supervised-previews).

## iOS 16.5 fallback status

The base board description and image build chain have host evidence at the
revisions recorded in [`docs/HOST-VERIFY.md`](docs/HOST-VERIFY.md). CPU, display,
HID/touch, KeyStore and Adreno 750 sources have since been imported from the
reference NX769J repository. The macOS QEMU build compiled the archives, linked XNU
and emitted a 20F66 prelink candidate. The device owner reported reaching the
iOS Home Screen on December 12, 2026; the exact image for that run is not yet pinned.

| Milestone | State |
| --- | --- |
| Board and image chain | host-verified at the revisions in `docs/HOST-VERIFY.md` |
| CPU, display, HID/touch, KeyStore and SoftwareAES archives | compiled and linked on macOS QEMU |
| Adreno 750 kernel and iOS userland | CP initialization, scratch write and fence 3 observed on the handset. The [standalone Vulkan probe](package/gpu/README.md) is installed on RAM Data. No client open was observed. |
| NX769J display | Lock screen captured on revision `9aeac21`. Home Screen reported by the device owner. For the opt-in capture procedure and its verification limits, see [CDC panel capture](docs/CDC-SCREENSHOT.md). |

Reference-repository hardware runs reached the iOS 16.5 lock screen, started
all eight CPUs, and exercised Goodix touch and Adreno 750 command processing.
Those runs are not evidence for this checkout. The reference GPU still has a
graphics-draw hang and a buffer fill/readback issue; see
[`package/gpu/README.md`](package/gpu/README.md). The prelink candidate also
remains unqualified: `instruction_relocation_complete`, `abi_qualified`,
`loadable` and `runtime_qualified` are false in the recorded plans.

### Historical 20F66 images

The generic boot image below exceeds the handset's 96 MiB boot partition.
Keep it separate from the ordinary power-on menu images.

All four are reproducible from the inputs below. Sizes and hashes are from a
build on Linux with CLANGPDB.

| Image | Bytes | What it is |
| --- | --- | --- |
| `SILICIUM_UEFI.fd` | 3145728 | the UEFI firmware volume, in the `uefi-nx769j` checkout |
| `payload/payload.img` | 218103808 | the FAT payload: menu config, kernel, ADT, trust cache, Data seed |
| `userdata/userdata-root.img` | 8357150720 | the OS and SystemOS windows |
| `boot/boot.img` | 220344320 | BootShim + FD + payload + firmware DTB, for `fastboot boot` |

### What the build needs that no repository can hold

Four inputs come from the device's flash package or from the restore image, and
neither is redistributable. Each has an extraction script and a recorded hash.

| Input | Script | Recorded in |
| --- | --- | --- |
| 52 vendor UEFI DXE drivers | `scripts/extract-uefi-drivers.py --image uefi.img --layout ../uefi-nx769j` | `proprietary-files.txt` |
| Firmware DTB | `scripts/extract-firmware-dtb.py --vendor-boot vendor_boot.img --tree 2` | `proprietary-files.txt` |
| Unique chip ID | read from the device, then passed as `--unique-chip-id` | [`device-inputs.md`](device-inputs.md#chip-id) |
| OS trust cache | bundle both IPSW trust caches with `scripts/make-ipsw-trust-bundle.py` and pass the result as `--trust-cache` | `os-profiles/ios-16.5-20F66/profile.toml` |

Two more are read out of what the build already produces: the root volume UUID
comes from `userdata-root.img` via
[`scripts/extract-root-volume-uuid.py`](device-inputs.md#root-volume), and the
root windows' verified-root policy bundle is still to be signed into the local
ignored cache. See
`porting.toml`.

Every area states its own scope and next step in [`porting.toml`](porting.toml).

Board values that no public NX769J source provides were read from a physical
device over read-only adb and recorded in
[`device-inputs.md`](device-inputs.md), with the command behind each value.

| Value | Status | Recorded in |
| --- | --- | --- |
| `userdata` first/last LBA, block size | **dedicated unixnu** 115613440 / 124002047 / 4096 | `board.toml` `[userdata]` |
| Splash reservation | **measured** `0xe3940000` / `0x2b00000`, `cont_splash_region` | `dts/nx769j.dts`, `board.toml` `[[bootimg.dtb_node]]` |
| Panel geometry | **measured** 1116x2480 | `porting.toml` display area |
| DRAM base and SKU | **measured** base `0x80000000`, 16 GiB unit | `dts/nx769j.dts` `memory` |
| OS window APFS volume UUID | **read** `97A3EB1A-5218-4936-BC85-9574EC2C8CC9` | `board.toml` `payload.adt.root_match_volume_uuid` |

Re-run the commands in [`device-inputs.md`](device-inputs.md) before writing
anything to a device: the recorded GPT extents describe one unit at one point
in time, and a different SKU or a repartitioned device has different bounds.
[`scripts/collect-device-inputs.sh`](scripts/collect-device-inputs.sh) is the
same procedure in runnable form.

## iOS 16.5 fallback

This port runs **iOS 16.5 (build 20F66)**, not iPadOS. The ADT forges an
**iPhone X** identity (`iPhone10,3` / `D22AP`).

XNU 8796 is the iOS 16 kernel. The profile pins
`xnu-8796.101.5` (`aca3beaa3dfbd42498b42c5e5ce20a938e6554e5`), the earliest
open-source drop of the 8796 train and the closest to Darwin 22.5.0. The
community iOS 16 ports — `dipa-studio/ios-sweet` and the `ios-topaz` family —
build the same train.

### Where the profile lives

Install [the fallback profile](os-profiles/ios-16.5-20F66/profile.toml) under
`UniXNU/profiles/os/ios-16.5-20F66/`. Select `--os ios-16.5-20F66` for each
command that resolves the board. A fetch for this profile can change the lock
file. Keep the published lock aligned with the default 24A446 build.

`[ipsw]` and `[kernel.prelink]` are inherited from that profile rather than
repeated in `board.toml`, so the values below are edited in one file.

### What is filled and what is not

The prelink ABI is version bound. None of these values can be copied from the
iPadOS profile — the 16.5 kernelcache puts `AppleMobileFileIntegrity` at
`0xfffffff004e2b640` where 17.7.11 has `0xfffffff005ab4ae0`, and it does not
contain `com.apple.iokit.IOHIDEventDriver` at all.

`scripts/extract-ipsw-pins.py` reads every value below out of the restore image
and reproduces them.

| Field | Value | Status |
| --- | --- | --- |
| `ipsw.chip_id`, `ipsw.board_id` | `32789` (0x8015), `6` | **filled** from `BuildManifest` |
| `[ipsw.sha256]` OS | `64354ba3…` for `096-04088-077.dmg` | **filled** |
| `[ipsw.sha256]` SystemOS | `2279bf44…` for `096-04666-078.dmg` | **filled** |
| `kernel.prelink.kernelcache_sha256` | `e6fa7559…` | **filled** — the decompressed arm64 slice |
| `kernel.prelink.early_security_init` | `…=0xfffffff004e2b640` | **filled** from `__PRELINK_INFO` |
| `kernel.prelink.roots` | 30 bundle identifiers | **filled**, each verified present |
| `payload.trust_cache_sha256` | the DarwinBoot bundle built from both IPSW trust caches | **filled** |
| `adt.product.bytes.product-id` | `fd079b298144a7deb4d7c87fef3eb474d8f0e7eb` | **filled** from the real D22AP device tree |
| `ipsw.url` | member name | restore images are not redistributable; pass `--ipsw` or `UNIXNU_IPSW` |
| `payload.text_fixups` | — | **open** — from the dyld shared cache inside the OS image |

The `/product` values come from `Firmware/all_flash/DeviceTree.d22ap.im4p` in the
restore image, which is the real board device tree — the same source the
community iOS 16 ports use. Three of them correct what would otherwise be
copied from the iPadOS profile:

| Property | This profile | Would have been |
| --- | --- | --- |
| `artwork-device-subtype` | `2436` (iPhone X panel height) | `2732` (the iPad's) |
| `compatible-device-fallback` | `iPhone9,2` | `iPhone10,6` |
| `kern.maxvnodes` | `10000` | `66560` |

`payload.text_fixups` is the one field still open. It lives in the dyld shared
cache inside `096-04088-077.dmg`, not in the IPSW container, and it keeps a
placeholder so the payload step fails loudly rather than silently dropping the
fixups. The fixups only matter once
`patches/xnu/native-text-fixup.patch` is rebased onto `xnu-8796`.

### The patch rebase

The original 64-patch rebase was recorded as applying strictly, in order, onto
`xnu-8796.101.5`. Seventeen NX769J runtime patches from the reference port have
since been added. A build patch also records each C, C++ and assembler
invocation with Clang `-MJ`. The ArmCpu sleep interface brings the series
to 83 patches. The macOS QEMU build applied this series and linked XNU. The series is in
[`patches/xnu/`](patches/xnu/series) and `board.toml` selects it on its own,
because the shared `arch:`, `soc:` and `os:` series still target
`xnu-10063.141.1`.

| Result | Count |
| --- | --- |
| shared patches in the four series (arch 56, SoC 2, OS 1, XnuPrelink 2) | 61 |
| dropped entirely | 2 |
| rebased into the device series | 59 |
| added for this train | 5 |
| NX769J runtime additions from the reference port | 17 |
| Clang compile record generation | 1 |
| ArmCpu platform sleep interface | 1 |
| **current total in `patches/xnu/series`** | **83** |

The rebase record reports 54 of the rebased patches unchanged, 2 needing a
re-anchored hunk and 2 with a hunk dropped because the include line it rewrites
does not exist in 8796. The five additions are the arm64 kpc backend xnu-8796
does not ship, the IORPC `kernelContent` field the interface generator expects,
and three build fixes for upstream clang (`-ftrivial-auto-var-init` companion
flag, `uio_stackbuf_t` alignment and the `KALLOC_TYPE_IS_COMPATIBLE_PTR`
pointee type).

The two dropped patches, `pgz-aligned-validation` and
`published-freezer-condition`, patch code that xnu-8796 does not have and that
no other patch in the series creates. `zzx-pmap-sync-64bit-pa` was split: its
`osfmk/arm64/sptm/` half is dropped because that directory does not exist in
8796, and its `osfmk/arm/pmap/` half is kept.

The two prelink patches apply to 8796 unmodified and are renamed
`xnu-8796.101.5-*`, since `XnuPrelink` ships them only under `xnu-10063` names.

One thing worth knowing before touching this series: a patch can depend on an
earlier one creating its target code, so testing one in isolation against a
clean tree reports "target absent" for patches that are in fact needed. The
series was regenerated by replaying it in order. Details, the reproduce
commands and the upstream targets are in
[`os-profiles/ios-16.5-20F66/patch-rebase.md`](os-profiles/ios-16.5-20F66/patch-rebase.md).

## Prerequisites

Host tools from [Requirements](https://unixnu.com/guide/requirements), plus a
checkout of [UniXNU](https://github.com/UniXNU/UniXNU) and of
[UniXNU-sm8550-common](https://github.com/UniXNU/UniXNU-sm8550-common) as the
SoC source. There is no `UniXNU-sm8650-common`; see
[`porting.toml`](porting.toml) for why the SM8550 repository is used and what it
does not cover.

## Build the 20F66 fallback

From the UniXNU checkout:

```sh
D=../UniXNU-NX769J
P=ios-16.5-20F66
mkdir -p "profiles/os/$P"
cp -R "$D/os-profiles/$P/." "profiles/os/$P/"
./unixnu fetch -D "$D" --os "$P"
./unixnu defconfig nx769j_defconfig -D "$D" --os "$P"
./unixnu status --json -D "$D" --os "$P"
./unixnu tree -D "$D" --os "$P"
python3 scripts/porting-record.py check --device ../UniXNU-NX769J
```

Then follow [Building](https://unixnu.com/building) in order: kernel, package,
firmware, payload, userdata when required, then boot image. Output lands in
`out/nx769j/ios-16.5-20F66/<config>/` and this repository's `package/`
appears there as `kits/nx769j`.

Copy `local.toml.example` to the ignored `local.toml` for machine-specific
source overrides.

## Installing alongside Android

The test phone now has a dedicated 32 GiB `unixnu` partition. The board uses it for the OS and SystemOS image. See [the root storage report](docs/IOS-ROOT-STORAGE.md#nx769j-dedicated-root-partition). The shared image builder may still print `fastboot flash userdata`. That command would target Android.

On a phone with the original GPT, writing the OS images into Android `userdata` destroys `/data`,
which is its user data partition. Android keeps its system images but no longer
boots to a usable state. To keep the stock system bootable, install into a
separate `unixnu` partition instead, using the
[dual-system partition](https://unixnu.com/porting/dual-system-partition) tool.

That tool shrinks the F2FS `userdata` filesystem and carves `unixnu` from the
end of the partition. It preserves `userdata`'s start, type, GUID and
attributes and leaves `metadata`, `super`, `boot` and every other partition
untouched. The whole procedure runs from userspace: host Python over ADB, with
the recovery shell doing the writes.

NX769J satisfies the layout requirements that can be checked offline:

| Requirement | NX769J |
| --- | --- |
| Filesystem F2FS, 4096-byte blocks | Logical sector size is 4096 (measured). `recovery.fstab` mounts `/data` as f2fs; confirm the live filesystem and F2FS section geometry with `partition.py inspect` |
| Compatible TWRP with root ADB | Several NX769J TWRP device trees exist |
| Kernel supports `F2FS_IOC_RESIZE_FS` | Stock kernel 6.1; validate the recovery kernel on the device |
| `userdata` is the last occupied partition, free GPT entry present | **Satisfied** — `userdata` is `sda12`, ends on the last usable sector, and 12 of 32 GPT entries are used (measured) |
| Encryption is direct userdata or one mapping backed only by userdata | **Unverified** — NX769J has a separate f2fs `metadata` partition; a stacked mapping makes the tool refuse |

### Verify the stock system still boots

Do this before writing any image. Back up `userdata` and `metadata` offline
first; the tool provides no automatic retry or rollback, and restoring the GPT
does not undo the F2FS relocation.

```sh
# 1. Back up, then inspect. Read-only; writes nothing to the device.
python3 scripts/dual_sys/partition.py inspect

# 2. Preview the split. Writes only host files and recovery /tmp.
python3 scripts/dual_sys/partition.py plan \
  --size-gib 32 --helper out/dual_sys/f2fs-shrink --output out/dual_sys/preview

# 3. Apply, then restart recovery and verify the new layout.
python3 scripts/dual_sys/partition.py apply \
  --size-gib 32 --helper out/dual_sys/f2fs-shrink --output out/dual_sys/applied
python3 scripts/dual_sys/partition.py verify --plan out/dual_sys/applied/plan.json

# 4. Prove the stock system still boots.
adb reboot system
```

Step 4 is the verification that matters: if Android reaches its lock screen,
the system partitions were never touched. If it does not, stop and have the
device maintainer assess the captured recovery state before anything else.

`unixnu` stays unformatted after the split and may still hold old `userdata`
bytes. Before writing an image, confirm the flash command targets `unixnu` and
not Android's `userdata`.

## Component selection

`board.toml` lists the complete selection, because arrays replace the inherited
ARM64, SoC and OS arrays.

Selected: `ArmDTPlatform`, `ArmCpu`, `SoftwareAES`, `XnuPrelink`, `DarwinBoot`,
`ShengUfs`, `VirtioMmioBlock`, `VerifiedRoot`, `GopFramebuffer`,
`AppleKeyStoreState`.

Not selected, and why:

| Component | Reason |
| --- | --- |
| `Adreno740`, `AdrenoMetal`, `Sm8550Platform`, `AdrenoPM4`, `AdrenoFirmware`, `ArmSmmu4K` | The catalog stack targets Adreno 740 or an iPadOS 17 ABI. An experimental Adreno 750 archive is included separately and remains unqualified; its pinned Linux and proprietary firmware inputs are not committed |
| `ShengHidInput`, `ShengNovatekTouch`, `QcomGeniSpi` | Written for the Novatek NT36532E. This board has a Goodix 9916R |
| `Ath12kWifi` | Declares `os_abi` `nw_abi platform interface`, which matches no ABI in the selected `ios-16.5-20F66` profile |

## Documentation

| Topic | Documentation |
| --- | --- |
| Porting | [Porting](https://unixnu.com/porting/), [steps](https://unixnu.com/porting/steps), [device repository](https://unixnu.com/porting/device-repository) |
| Hardware | [Device tree](https://unixnu.com/porting/device-tree), [SoC support](https://unixnu.com/porting/soc-support) |
| Drivers | [Adaptation order](https://unixnu.com/porting/drivers), [component catalog](https://unixnu.com/reference/components) |
| Images | [Prelink](https://unixnu.com/concepts/prelink), [payload](https://unixnu.com/concepts/payload), [boot chain](https://unixnu.com/concepts/boot-chain) |
| Verification | [Building](https://unixnu.com/building), [bring-up](https://unixnu.com/porting/bring-up), [log capture](https://unixnu.com/porting/log-capture) |
| Record | [Porting records](https://unixnu.com/porting/records), [`porting.toml`](porting.toml) |
| Package and flash | [`docs/FLASHING.md`](docs/FLASHING.md) — assemble the image and start it with `fastboot boot`, including which steps write to the device |
| UEFI firmware | [`docs/UEFI-FIRMWARE.md`](docs/UEFI-FIRMWARE.md) — the `uefi-nx769j` platform package design: the SM8650 SoC selection, every board value with its provenance, and the vendor inputs still to extract. New and changed files are staged under [`firmware/`](firmware/) |
| Sibling port | [UniXNU-nx729j](https://github.com/2713385115/UniXNU-nx729j) — RedMagic 8 Pro+ (NX729J, SM8550), same brand and one generation back. Its UEFI firmware boots on hardware and its `boot.img` reaches `fastboot boot OKAY`. It carries a `NativeGoodixTouch` driver, which is the driver family this board's input area needs, and its porting notes record build pitfalls that apply here. |
