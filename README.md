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
| Target profile | `ios-27.0.1-24A446`, ARM64e, public XNU 12377.121.6, `iPhone17,2` / D94AP |
| Display | 1116x2480 at 480 dpi |
| Boot | Android 14 ABL, v4 normal power-on image, UEFI menu and Android handoff |
| Storage | UFS, A/B, Android userdata on F2FS, UniXNU OS and Data on `unixnu` |
| Touch | Goodix 9916R |
| Porting record | [`porting.toml`](porting.toml) |

See the [documentation index](docs/README.md) for the authoritative current
records. Historical handoff and early bring-up documents are retained there
as provenance and are not current status.

See the [R24 integration report](docs/NX769J-R24.md) for the tested image hashes,
menu behavior and remaining device checks.

## NativeMetal 24A446 status

The [user-space record](docs/NATIVEMETAL-IOS27-USERLAND.md) binds the current
results to exact images. Three probe-only cold boots pass all seven original
render cases. The system-client run 13 adds guarded compute and records 484
backboardd submissions and retirements with zero drops. Panel captures show
the Home Screen with application icons and Calendar widget text. Weather
remains white, Settings interaction is unverified, and final wait attribution
requires the follow-up counters. Full system and application GPU support is
still in progress. Data remains volatile in these supervised GPU trials.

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
32 GiB partition and matching boot image are backed up. The initial diagnostic
configuration disabled Adreno and persistent Data. The supervised NativeMetal
configuration now executes Adreno 750 Metal work, as described below. With volatile Data, the [timed GOP samples](docs/EARLY-CDC.md#d94ap-ram-run-13)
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

The shared [UniXNU-sm8650-common](https://github.com/AsulTop/UniXNU-sm8650-common) tree is checked in as the
 submodule and builds the strict 24A446 fileset with `mapping_complete=true`. It passed two full 9008-to-flash-to-UEFI-to-UniXNU-to-CDC-to-CDC-EDL-to-9008 cycles and a final boot that reached SpringBoard and stayed on CDC with the detached feeder alive. See [SM8650 shared evidence](docs/SM8650-COMMON-EVIDENCE.md) and [host verification](docs/HOST-VERIFY.md).

The [normal power-on menu](docs/UEFI-FIRMWARE.md#normal-boot-volume) reads
a 128 MiB FAT32 volume in RAM. The complete Android v4 image still occupies
96 MiB. Never write `payload.img` directly to a partition. The recovery menu uses its separate 64 MiB volume.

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

## Prerequisites

Host tools from [Requirements](https://unixnu.com/guide/requirements), plus a
checkout of [UniXNU](https://github.com/UniXNU/UniXNU) and of
[UniXNU-sm8650-common](https://github.com/Asultop/UniXNU-sm8650-common) as the
SoC source. The source is pinned in [`feeds.toml`](feeds.toml); its
`sm8650.dtsi` supplies the SM8650 CPU compatibles, and the board overrides in
[`dts/nx769j.dts`](dts/nx769j.dts) cover the GPU, GMU and GPU SMMU nodes.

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
| Compatible TWRP with root ADB | Use `TWRPNX769J.img`; its 100 MiB image has SHA-256 `cbd81f25fa8b6746e26eb2eaf5deec9a13ab1e08965b18fda867cc601030df6b` |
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
| `Adreno740`, `AdrenoMetal`, `Sm8650Platform`, `AdrenoPM4`, `AdrenoFirmware`, `ArmSmmu4K` | The catalog stack targets Adreno 740 or an iPadOS 17 ABI, and no qualified Adreno 750 component exists. An experimental Adreno 750 archive is included separately and remains unqualified; its pinned Linux and proprietary firmware inputs are not committed |
| `ShengHidInput`, `ShengNovatekTouch`, `QcomGeniSpi` | Written for the Novatek NT36532E. This board has a Goodix 9916R |
| `Ath12kWifi` | Requires `nw_abi platform interface`, which is absent from the selected 24A446 profile |

## Documentation

| Topic | Documentation |
| --- | --- |
| Porting | [Porting](https://unixnu.com/porting/), [steps](https://unixnu.com/porting/steps), [device repository](https://unixnu.com/porting/device-repository) |
| Hardware | [Device tree](https://unixnu.com/porting/device-tree), [SoC support](https://unixnu.com/porting/soc-support) |
| Drivers | [Adaptation order](https://unixnu.com/porting/drivers), [component catalog](https://unixnu.com/reference/components) |
| Images | [Prelink](https://unixnu.com/concepts/prelink), [payload](https://unixnu.com/concepts/payload), [boot chain](https://unixnu.com/concepts/boot-chain) |
| Verification | [Building](https://unixnu.com/building), [bring-up](https://unixnu.com/porting/bring-up), [log capture](https://unixnu.com/porting/log-capture) |
| Record | [Porting records](https://unixnu.com/porting/records), [`porting.toml`](porting.toml) |
| Package and flash | [24A446 build overview](README.md#ios-27-0-1-kernel-diagnostics), [normal boot volume](docs/UEFI-FIRMWARE.md#normal-boot-volume), and [device verification](docs/HOST-VERIFY.md#sm8650-shared-kernel-and-nx769j-device-validation-2026-12-16) |
| UEFI firmware | [`docs/UEFI-FIRMWARE.md`](docs/UEFI-FIRMWARE.md) — the `uefi-nx769j` platform package design: the SM8650 SoC selection, every board value with its provenance, and the vendor inputs still to extract. New and changed files are staged under [`firmware/`](firmware/) |
| Sibling port | [UniXNU-nx729j](https://github.com/2713385115/UniXNU-nx729j) — RedMagic 8 Pro+ (NX729J, SM8550), same brand and one generation back. Its UEFI firmware boots on hardware and its `boot.img` reaches `fastboot boot OKAY`. It carries a `NativeGoodixTouch` driver, which is the driver family this board's input area needs, and its porting notes record build pitfalls that apply here. |
