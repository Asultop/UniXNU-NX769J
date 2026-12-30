# Host and device verification

This file records host builds, QEMU checks and NX769J device runs. Entries name
their commands, source revisions, images and outputs where available.
`porting.toml` owns each area's current status and evidence. Device observations
apply only to the board, OS profile, image and checkpoints recorded for that run.
The active target is 24A446. Older profile-specific entries are historical
records, not current build instructions. A boot milestone or host test does not
establish unrelated hardware behavior.

## Frame 09 and Frame 10

Use the [24A446 Frame build guide](NX769J-FRAME-BUILD.md) for the Linux input kit, isolated XNU build, image checks and candidate-specific QEMU test.

## Trust-cache handoff on QEMU virt

On 2026-12-10 a Windows AArch64 QEMU `virt` run used EDK II, `cortex-a72`,
two CPUs, ramfb and a read-only FAT ESP. The ESP contained the contents of
payload `86e6d072...`, plus `UniXNU.efi` as `EFI/BOOT/BOOTAA64.EFI` and
`DarwinBoot.efi` from `SILICIUM_UEFI.fd` as a configured driver. The board
ADT, kernel, Data seed and `-v serial=3` were the same in all three runs.

| RAM | `kernel.macho.trustcache` | Last loader observation |
| --- | --- | --- |
| 2 GiB | Original IM4P, 66,265 bytes | `boot refused: Compromised Data` |
| 2 GiB | 20F66 bundle, 67,740 bytes | `boot refused: Out of Resources` |
| 4 GiB | Same bundle | `inputs validated; exiting boot services` |

The 4 GiB run reported `owned=0x80000000` and no XNU serial line within
60 seconds. The payload builder copies its trust-cache input verbatim.
DarwinBoot reads a module count, offsets and version 2 modules. Building the
bundle from the two restore-image members in manifest order produced SHA-256
`d29198a360894248df37b1aab9c470596903048c7333c732e7d7a7f251dbbd5c`.
The host FAT image with the corrected sidecar had SHA-256
`64eb99eae72bd8c70f4e0f6780021a2032a4dde1704a7e9ce025157ddb61f1cc`.
Readback matched the original kernel, ADT, menu and Data seed.
See the [archived build commands](FLASHING.md#1-build-the-parts).

## Historical iOS 16.5 kernel build on macOS QEMU, 2026-12-10

The guest ran macOS 26.7.3 and Xcode 26.6 (17F113). The 221 tracked build
inputs checked in its board snapshot matched `aeb964345e528044a43341f0a92e300365b0421a`.
UniXNU was at `0ae5817064e64896e2bdb1b73ec5bbce6d7d68ff`, with ArmCpu
`7620b651`, SoftwareAES `e060206f` and XnuPrelink `34c80648`. The build used
XNU 8796.101.5 and an empty VerifiedRoot policy table.

This historical build used the decompressed iPhone10,3/6 20F66 kernelcache
with SHA-256 `e6fa75598f47b5a9460a60913e2ac8e4cd6cd60eb475bb31da65b68ffbcfdad5`.
Its profile, source pins and output paths are recorded below as provenance.
Current build instructions target 24A446 and live in the repository README.

The incremental kernel build exited **0** after final link and prelink. Its
object tree held 856 `*.o.json` and 120 `*.cpo.json` compile records. The GPU
builder audited 37 arm64 objects targeting iOS 16.5. `nm` found definitions
for `_arm64_platform_sleep_hook`, `_native_keyevents_allocate`,
`_native_aks_device_id` and `_nx769j_keystore_publish` in the linked kernel.

Artifacts under `$OUT/nx769j/ios-16.5-20F66/nx769j/` follow.

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837.unstripped` | 19,229,160 | `9be8e49553052d7e221d49c81e521145b0a257ecf0c528f0bbbdf3f4dca343f9` |
| `kernel/kernel.macho` | 57,196,544 | `3cb2f8e126cc6f94bca37b9e9296a20123a3cfa503e1c788c9f7026f5e06261d` |
| `tree/build/nx769j-gpu/libNX769JGpu.a` | 2,630,024 | `2750dd00966b83417816f7a000779100bffb1bf1d959cea66b5b6bb2740e17e9` |

`kernel/kernel.json` lists 24 components and reports `loadable`,
`instruction_relocation_complete`, `register_dataflow_qualified`,
`abi_qualified` and `runtime_qualified` as false. Device boot, storage I/O,
display, input and GPU execution still require hardware tests.

## Earlier Linux verification

Host: Linux (WSL 2, Ubuntu 24.04), Python 3.12, the UniXNU Linux toolchain at
`~/.local/unixnu-linux` for `clang`, `lld-link` and `lzfse`, `dtc` and `mtools`
from the distribution.

## Revision

The steps below ran at device-repository commit
[`dd97bc4b307f77df2f6189b7c92881133cc24ac3`](https://github.com/Asultop/UniXNU-NX769J/tree/dd97bc4b307f77df2f6189b7c92881133cc24ac3).
The inputs they read are pinned elsewhere and unchanged by this file:

| Input | Pin |
| --- | --- |
| XNU | `xnu-8796.101.5` at `aca3beaa3dfbd42498b42c5e5ce20a938e6554e5` |
| Restore image | `iPhone10,3,iPhone10,6_16.5_20F66_Restore.ipsw`, sha256 `c1091c40…7d52f2` |
| OS member | `096-04088-077.dmg`, sha256 `64354ba3…a3f290` |
| SoC source | `UniXNU-sm8650-common` at `0ecf7ae0e65eae5f1771edf2c94d93b09b3cf0ef` |
| Mu-Silicium | `UniXNU/uefi-sheng` branch `sheng`, `nx769jPkg` staged from [`firmware/`](../firmware) |
| Vendor DXE drivers | 52 modules from `uefi.img`, sha256 `862c3c1a…900e804`, each pinned in [`proprietary-files.txt`](../proprietary-files.txt) |

## Resolution

```sh
./unixnu status --json -D ../UniXNU-NX769J
python3 scripts/porting-record.py check --device ../UniXNU-NX769J
```

| Result | Value |
| --- | --- |
| Patch series | resolves to the 64 entries of `patches/xnu/series`, in order |
| Components | every selected component resolves to a pinned revision |
| Record | `nx769j: 13 structured areas checked` |
| Repository | `scripts/check-repository.py` reports the structure consistent |

## Firmware

```sh
./unixnu build firmware -D ../UniXNU-NX769J --uefi ../uefi-nx769j
```

| Result | Value |
| --- | --- |
| Output | `Build/nx769jPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd` |
| Size | 3145728 bytes = `0x300000`, exactly `[uefi_fd] size` |
| SHA-256 | `b06906387e20df18f2eef45267ccc11160af4b3ed8e30887a4b1c6d4df7a4fbc` |
| Preflight | `scripts/check-nx769j-firmware.py` reports `52/52 present`, tree consistent with `board.toml` |

The log exporter is in the volume: `AdvancedLogDxe.inf` builds as its own FFS,
`GenFfs` names it `8D4E7F50-3A2C-4C9A-9E1B-50C4C8472D41`, and
`FV/FVMAIN.inf` lists it, so it rides in the compressed `FvMain`. A byte scan of
the FD does not find its GUID or name for that reason; the FV manifest is what
shows it.

## userdata root image

```sh
./unixnu build userdata -D ../UniXNU-NX769J --ipsw <restore.ipsw>
```

| Result | Value |
| --- | --- |
| Output | `out/nx769j/ios-16.5-20F66/nx769j/userdata/userdata-root.img` |
| Size | 8357150720 bytes (7.78 GiB) in a partition of 494387671040 bytes |
| SHA-256 | `818e4e37bc9061ac8f5a2103234adb1c1b945fa1f2f4255ac148731b9ebf2631` |
| OS window | `096-04088-077.dmg`, 5628790272 bytes at `0x100000`, sha256 `484abb49…2021c8` |
| SystemOS window | `096-04666-078.dmg`, 2726297600 bytes at `0x14fa00000`, sha256 `2279bf44…afdd3` |

This image is what `scripts/extract-root-volume-uuid.py` reads, and it is
byte-identical across runs: the two windows are copies of pinned members and the
header is the same every time.

## Payload (historical IM4P build)

The commands and hashes below describe the earlier artifact that failed the
QEMU loader check. Current 24A446 instructions are in the repository README.

```sh
./unixnu build payload -D ../UniXNU-NX769J --unique-chip-id $NX769J_CHIP_ID \
  --uefi ../uefi-nx769j --ipsw <restore.ipsw> --trust-cache <096-04088-077.dmg.trustcache> \
  --data-ramdisk <nx769j-data.dbr>
```

`--unique-chip-id`, `--trust-cache` and `--data-ramdisk` are all command-line
inputs and none of them is in the configuration, which is why the payload hash
changes even when the sources do not.

| Result | Value |
| --- | --- |
| Output | `out/nx769j/ios-16.5-20F66/nx769j/payload/payload.img` |
| Size | 218103808 bytes (208 MiB) |
| SHA-256 | `8f5d75ffda6cf8b25ddb2847a461c70c615b58fc10ad8cdae957f46851d9f497` |
| Data seed | `scratch-data.img` 970848 bytes, sha256 `e13f93e046ad2d60e8d3be706577be2d207df0c303b52682a2b54b6ad18da2bc` |
| Prelinked kernel | `kernel.macho` sha256 `2458882f89378ac7ead0cfd422d3201e088acdf2a1b4520ba199ff7cbe1819ef` |
| Trust cache | `df0f60fd05b7c312ad0fddb5c85d8adf97b487e8500518337bc4cbde3ca73ea7`, one of the two the profile pins |
| Menu | `EFI/UniXNU/unixnu.toml` lists `xnu` with `initrd = "Payloads/scratch-data.img"`, then `reset`, `shutdown` and `tools` |

## Boot image

```sh
./unixnu bootimg -D ../UniXNU-NX769J --uefi ../uefi-nx769j \
  --dtb ../uefi-nx769j/Resources/DTBs/nx769j.dtb \
  -o out/nx769j/ios-16.5-20F66/nx769j/boot/boot.img
```

| Result | Value |
| --- | --- |
| Output | `out/nx769j/ios-16.5-20F66/nx769j/boot/boot.img` |
| Size | 220344320 bytes |
| SHA-256 | `834403f3ba08c1e6da5a68eb738a97ac3a74478f60eec36e3a4bc67dd86a6a44` |
| Header | `ANDROID!`, `header_version` 0, `pagesize` 4096, kernel at `0x8000`, tags at `0x1e00000` |
| Packed FD | `fd_sha256` `b06906387e20df18f2eef45267ccc11160af4b3ed8e30887a4b1c6d4df7a4fbc`, the firmware volume above |
| Packed DTB | `dtb_sha256` `f336a7d70c72b8d4ac9c02c843b58bb49111903da154b012f8ff3c26dc7d38c7` |

`unixnu bootimg` round-trips the image and fails if any part does not match its
input, so the run is itself the check.

## Local WSL rebuild (2026-10-30)

Everything after the kernel was rebuilt on the same WSL 2 host from the source
content of device commit
[`6368b7e1abb7941b67819458327915160c7d8892`](https://github.com/Asultop/UniXNU-NX769J/tree/6368b7e1abb7941b67819458327915160c7d8892):
the package, the firmware, the payload and the boot image. The kernel was not
rebuilt because no source it consumes changed. Neither the Data seed nor the
trust cache is redistributable, so both were recovered from the earlier
`payload.img` and checked against their pins before the payload was rebuilt.

```sh
O=out/nx769j/ios-16.5-20F66/nx769j
mcopy -o -i $O/payload/payload.img ::/EFI/UniXNU/Payloads/scratch-data.img /tmp/seed/nx769j-data.dbr
mcopy -o -i $O/payload/payload.img ::/EFI/UniXNU/Payloads/kernel.macho.trustcache /tmp/seed/trust.cache
./unixnu build package -D ../UniXNU-NX769J
./unixnu build firmware -D ../UniXNU-NX769J --uefi ../uefi-nx769j
./unixnu build payload -D ../UniXNU-NX769J --uefi ../uefi-nx769j \
  --data-ramdisk /tmp/seed/nx769j-data.dbr --unique-chip-id $NX769J_CHIP_ID \
  --trust-cache /tmp/seed/trust.cache
./unixnu bootimg -D ../UniXNU-NX769J --uefi ../uefi-nx769j \
  --dtb ../uefi-nx769j/Resources/DTBs/nx769j.dtb
```

| Result | Value |
| --- | --- |
| Source revision | `6368b7e1abb7941b67819458327915160c7d8892` |
| Package | `package/Build/Out/AARCH64-DEBUG/` holds `UniXNU.efi`, `UniXNUDxe.efi`, `UniXNURamDiskDxe.efi`, `HelloPayload.efi`, `SampleDriver.efi` and `XnuTest.efi` |
| Recovered seed | 970848 bytes, sha256 `e13f93e046ad2d60e8d3be706577be2d207df0c303b52682a2b54b6ad18da2bc`, the artifact pin |
| Recovered trust cache | 66265 bytes, sha256 `df0f60fd05b7c312ad0fddb5c85d8adf97b487e8500518337bc4cbde3ca73ea7`, one of the profile pins |
| Prelink input | `kernel.macho` 55644160 bytes, sha256 `745031c99ee043466bd8cceee02a1cb6f39f11c953a35a54f94d8ee6cb15d46a` |
| Firmware | 3145728 bytes, sha256 `eb584204748483f23b4bac53984a6b0c5d8e759503d46f0948ee05b59e954dad`, still exactly `[uefi_fd] size` |
| Payload | 218103808 bytes, sha256 `86e6d0729e288c4934d8f345a060b1b0f6cb631f476dd521a6b633f9cedace4c` |
| ADT | sha256 `a4bf1837f5899a4e8a41895b1c880fab16f15fb0c074f3be96b22f27ace5c101`, from `device-tree/hardware.dtb` sha256 `bbfce77a854fe0ba8cd8ed3abb73860ac3cf03baa465f802259532f5d194d81a` |
| Boot image | 220344320 bytes, sha256 `02ef041a8ad0c4ebe4df40dc2c9ddeda9802e78532ec092b336aa9cd6a8ef6ac` |
| Header | `ANDROID!`, `header_version` 0, `pagesize` 4096, `ramdisk_bytes` 218103808 |
| Packed FD / DTB | `fd_sha256` `eb584204748483f23b4bac53984a6b0c5d8e759503d46f0948ee05b59e954dad` / `dtb_sha256` `f336a7d70c72b8d4ac9c02c843b58bb49111903da154b012f8ff3c26dc7d38c7` |
| Round trip | passed |

The firmware volume this run built differs from the one the earlier boot image
packed (`eb584204…` against `b0690638…`), so the image was repacked to carry
the firmware this run produced. That is the reproducibility question below, not
a stale image.

## What these results do and do not show

They show that the four build steps run to completion against the pinned inputs,
that the firmware volume is exactly the size the board declares, and that the
image packed into `boot.img` is the firmware that was built. They do not show
that anything starts, and they do not qualify the kernel:
`emit_prelink.py` still records `instruction_relocation_complete`,
`abi_qualified`, `loadable` and `runtime_qualified` as false.

Two of the outputs are not byte-reproducible and should not be expected to be:

| Output | Reproducible | Why |
| --- | --- | --- |
| `userdata-root.img` | yes | copies of pinned members in a fixed header |
| `SILICIUM_UEFI.fd` | **no** | three builds from identical sources gave `f5c3bc8f…`, `b0690638…` and `eb584204…` |
| `payload.img`, `boot.img` | **no** | the ADT carries `random-seed` of 64 random bytes, and it carries the FD |

The firmware is supposed to be reproducible — `firmware.py` pins
`SOURCE_DATE_EPOCH` to the Mu-Silicium commit time — so the differing FDs
are an open question rather than an accepted property. Every run was
incremental against a reused `Build/` directory, which is the first thing to
rule out: build twice from a clean `Build/` and compare.

## The Data seed

Built on a hosted macOS runner, because every step needs `hdiutil`:
`.github/workflows/data-seed.yml` runs `scripts/build-data-seed.py` on
`macos-26` and uploads the seed as an artifact.

| Result | Value |
| --- | --- |
| Workflow run | [41026291337](https://github.com/Asultop/UniXNU-NX769J/actions/runs/41026291337) |
| Device revision | `ed45ee86452bc50735625fcf124fa2911d364ef9` |
| Artifact | `nx769j-data-seed`, 567485 bytes |
| Artifact sha256 | `589fb90de70a9d5b5e367464a66674c659c7bd32ee93ced445ead9f2f77136bd` |
| Data volume UUID | `DA9A01BC-22A9-47B0-8EA0-27B3C35E37E4` |
| Size | 256 MiB container, a RAM seed |

The volume UUID is new on every run: the seed is formatted from scratch each
time, so it is recorded here rather than pinned anywhere. Whether the kernel
needs it configured depends on the block driver that publishes the seed window;
take it from this table, not from a previous run.

Two things about the artifact are worth knowing. It is uploaded **unencrypted**,
because the `ARTIFACT_PASSPHRASE` secret is not set and the workflow refuses to
invent one; it holds files taken from the iOS restore image. And downloading an
artifact needs a token even for a public repository. `gh` does it:

```sh
gh run download 41026291337 -R Asultop/UniXNU-NX769J -n nx769j-data-seed -D out/seed
```

That produced `nx769j-data.dbr`, 970848 bytes, sha256
`e13f93e046ad2d60e8d3be706577be2d207df0c303b52682a2b54b6ad18da2bc`, matching the
report the run wrote. It holds 36 files and 589907 bytes of the iOS 16.5 OS
volume's initial `/private/var`, in a 256 MiB container. The seed's own
provenance is `os_launchd_sha256`
`4c61512d19b9a55a6ddad27e23b88fc5008fbf77d0c0b5e6bdd7c7d90cef3e06`, which is the
launchd of the iOS 16.5 OS image and not the iPadOS one UniXNU's fixture pins.

### Published

`gh repo edit Asultop/UniXNU-NX769J --add-topic unixnu` added the topic the
[device list](https://unixnu.com/devices/) searches on. The catalog workflow
that generates the device page runs twice a day on its own and cannot be
dispatched from here: `gh workflow run sync-devices.yml --repo UniXNU/UniXNU`
returns 403, which is a different repository's admin boundary rather than a
configuration problem.

### How the run got there

Nine runs failed before it produced anything, and job logs need repository
access, so each one was diagnosed from the run page's annotations instead. In
order: the cache key contained a comma, `tee` masked the script's exit code, the
seed was made at 32 MiB and then grown, `packed_ramdisk.py` was missing because
`drivers/DarwinBoot` is a UniXNU submodule that `actions/checkout` does not
initialise, the copy loop called `Path.symlink` where the method is
`symlink_to`, and finally the log redirect ran before `out/` existed so the
script never started. The `::error::` reporting and the per-step `ERR` trap that
named each of the last four are in the workflow and stay there.

## SM8650 source migration, 2026-12-15

- Host: macOS 26.7.3 container at 127.0.0.1:2222, Xcode clang, 8 jobs.
- `./unixnu status --json` resolved 98 patches for the 24A446 RAM profile with
  `UniXNU-sm8650-common` at commit `0ecf7ae0e65eae5f1771edf2c94d93b09b3cf0ef`.
- `./unixnu build kernel -j 8` produced `nx769j_ios27_ram/kernel/kernel.macho`
  with sha256 `89b601d0eeb96e57fd8b4e02d3c2261e794c5a31aa37b119c44a76c3d9f8b4b1`.
  The build host normalized the Windows autocrlf CRLF copies of the SM8650 patch
  files to the LF blobs stored in the pinned git index. The D94AP prelink __DATA
  window required staging the ShengUfs `gScratch` buffer as a wired
  `IOMallocData` allocation instead of a 128 KiB BSS array.
- `dtc -I dts -O dtb -i <sm8650>/dts dts/nx769j.dts` completed with rc 0 and the
  two existing `simple_bus_reg` warnings for `/soc/hwlock` and `/soc/display`.
- Host checks: 162 tests OK (5 skipped), `scripts/check-gpr-host.py` PASS 37
  checks, `scripts/nx769j-milestone.py --selftest` ok,
  `scripts/check-repository.py` consistent, and `porting-record.py check`
  reported 13 structured areas checked. The hardware validation below supersedes this migration-only status.

## SM8650 shared kernel and NX769J device validation, 2026-12-16

- Host: macOS 26.7.3 ARM container (Xcode clang, 8 jobs) at 127.0.0.1:2222.
- The pinned `UniXNU-sm8650-common` commit
  `c385d9ce97b2ba3b72735e52c4622289f16c2572` was built with
  `NX769J_GMU_IMAGE=<device>/.cache/gpu-firmware/gmu_gen70900.bin` (SHA-256
  `9685f62c42543befcaee68d25355e16bf55cdb0d573bddcc9f6633f59eec3f72`).
  `kernel/kernel.macho`, 93913088 bytes, has SHA-256
  `5e36f81f012d5006f4dffbb4e7a69e7eaac3def94f7676766521b015fc6f99ea`.
  `kernel.json` reports `format=MH_FILESET`, `mapping_complete=true`,
  `allow_missing=false`, `missing={}`, `stubbed={}`.
- `payload/payload.img`, 134217728 bytes, has SHA-256
  `6ba64e844db4277023519780816ffa96a1ab960ff18e9777fda4edf55e542c2e` and
  pins the same kernel hash. The complete `boot-24A446.img` candidate,
  100663296 bytes, has SHA-256
  `d59615b105997452999b3195095d9b038efc6c1a89b0c7a4b7a54f0ea3c969e1` and is
  an Android v4 image with AVB verification and the same payload.
- Host checks: `scripts/test_power_on_capacity.py` 15 PASS;
  `scripts/test_power_on_image.py` 11 PASS; `scripts/check-sm8650-platform.py`
  in WSL passed all shared-platform checks; `scripts/nx769j-9008-loop.py
  --selftest` ok.
- Two hardware cycles (`out/sm8650-loop/hw-run1/summary.json`, `passed=true`)
  backed up and verified the full 96 MiB active `boot_a`, reached handoff, XNU
  IRQ, SpringBoard and backboardd, and returned via CDC-EDL to fresh `05c6:9008`
  COM10 at `1-2.2` in 0.449 s and 0.440 s with 116 watchdog ACKs each.
- Final boot (`out/sm8650-loop/hw-final3/final/final.json`): candidate readback
  matched, `handoff=true`, `xnu_irq=true`, `springboard=true`, `backboardd=true`,
  `fault=null`, `ui_loop=null`, `cdc_edl_sent=false`, detached probe PID 261292
  alive; the device enumerated as CDC `1209:316d` (COM20) after the run.

## Host suite gate, 2026-12-17

`python scripts/check-host-suite.py --quiet` runs the aggregate repository
selftests, the GPR and SM8650 platform checks, the partition checks and every
`test_*.py` fixture that exercises a production path under `package/`. The
Windows workspace completed 37 host commands with zero failures. The aggregate
selftest reported 100 ok, 5 skipped and 0 failed. The package fixtures include
the NX769J battery ABI and NativeMetal render-worker scheduler checks.

The suite excludes `test_nx769j_power_menu.py`, `test_power_on_image.py` and
the menu/FAT verifier because those require a newly built boot image, ABL FDT,
QEMU or payload artifacts. Run them after image assembly. Run the host suite
before a device build, and keep device boot, storage, display, input and GPU
checkpoints separate from this host-only result.

The `host-checks` job in `.github/workflows/build.yml` runs the same suite on
Ubuntu with the SM8650 submodule and UniXNU shared kits present.


## Integrated hardware-domain gate, 2026-12-18

`python scripts/check-host-suite.py --selftest` validates the aggregate runner.
`python scripts/check-host-suite.py --matrix` maps repository tests to storage,
GPU, display, power, network, recovery and camera. `--strict-domains` is the
acceptance gate and currently reports `test_nx769j_recovery_initrd.py` and
`test_nx769j_camera.py` missing.

`python scripts/check-partition-safety.py` separates writable OS targets from
read-only recovery metadata. It reports `boot_a` and the validated active boot
slot as write targets, and `PrimaryGPT` and `misc` as read-only control targets.
`python scripts/test_partition_safety.py` passes seven cases, including rejected
Android, unknown and control-partition writes and an accepted control-partition
read. `python scripts/check-repository.py .` reports the repository structure
consistent.

A full `python scripts/check-host-suite.py` run reached 39 of 40 host commands.
The only failure was `test_nx769j_storage_services.py`, whose implementation
contract was still being changed by the storage work. Host success is therefore
not yet an acceptance result.


The later integrated run completed 46 host commands with zero failures. The
storage service contract passed after its implementation was updated. This is
still host-only evidence. The strict matrix remains open for
`test_nx769j_recovery_initrd.py` and `test_nx769j_camera.py`, and QEMU,
pre-flash, full readback and device checkpoints remain mandatory.


The final explicit host-domain run completed 52 commands with zero failures.
`python scripts/check-host-suite.py --strict-domains` reports `strict domain
coverage ok`. The aggregate runner now explicitly includes
`test_nx769j_camera.py` and `test_nx769j_recovery_initrd.py`; relying only on
source-text discovery had omitted the camera test once. The six camera tests
and Recovery initrd tests are therefore part of the 52-command result. This
still does not replace QEMU, image readback, panel, storage, radio, charging or
camera device checkpoints.

## Resident skip-setup RAMFS, r223, 2026-12-23

Host: `python -B -m unittest scripts.test_nx769j_resident_prereqs -v` passed
nine tests, including the skip-setup seed checks. The resident APFS archive
was rebuilt with `scripts/build-nx769j-resident-apfs.py`, then relinked,
HID-embedded, packed, prepared and packaged. Pair check and QEMU
`cpu-contract` / `native-xnu` passed.

Device, 24A446 resident skip-prelink kernel
`b33f1d5d3e53d7883ce8ed2cad73ea3972b5ebcf29555340587251f7f9ec9c0a`:
only LUN4 `boot_a` and `vendor_boot_a` were written. Readback matched
`boot.img` `99158f45c20f720904ec183f199f9ed9e6500986e259d661997cfe9df81eacd4`
and `vendor_boot.img`
`0576b8de29c9c749e2560c4727229daeac772ed9d30a0e83bd8d32b35df7e09d`.
`recovery_a` and GPT hashes were unchanged. CDC capture
`D:\Unixnu-build\out\r223-skip\handset-r223\cdc.raw` printed
`NX769J skip-setup preferences written` at 38.277 s. Setup did not launch
through 336 s. SpringBoard pid 30 started at 116.311 s. Digitizer HID
registered. A later contact produced HID report 3, 2 presses and 2 lifts.
PRESENT reported `panel_hz=120`; the highest window was `fps_milli=98534`.
Screenshot and GOP preview did not complete. Host and QEMU results do not
establish panel pixels.

## Resident OwnerData UUID and GPU present, r225, 2026-12-23

Host: `PYTHONPATH=scripts python -B -m unittest scripts.test_nx769j_resident_prereqs -v`
passed eleven tests, including the OwnerData UUID split and the GC-target
present path. The resident APFS and display archives were rebuilt, then
relinked, HID-embedded, packed, prepared and packaged. Pair check and QEMU
`cpu-contract` / `native-xnu` passed.

Device, 24A446 resident skip-prelink kernel
`6b912dec8a32fa9012b7bcaafd136dec81bdb5a7f8256cfcfc3fc90555b2c574`:
only LUN4 `boot_a` and `vendor_boot_a` were written. Readback matched
`boot.img` `9edf8f6a6af207a08a8c5b26ec913ffbc1c0f2118f959ab1810f8d51c654bf07`
and `vendor_boot.img`
`b7c0dbbfc4dc09bf985c322caf989b5069ec9d039cf20e41bf2fe45e5dcd98fe`.
`recovery_a` and GPT hashes were unchanged. CDC capture
`D:\Unixnu-build\out\r225-ufs\handset-r225\cdc.raw` printed
`NX769J OwnerData checkpoint=27751 valid=1` at 26.326 s and
`/dev/nxdata blocks=1048576 writable=0`. Skip-setup preferences were written
at 26.801 s. Setup did not launch through 384 s. SpringBoard pid 29 started
at 106.297 s. iconservicesagent created 168x168 surfaces from 243.203 s.
HID report 3 arrived at 299.875 s, with 2 presses and 2 lifts by 373.015 s.
PRESENT reported `panel_hz=120`; two windows reached `fps_milli=120027` and
`fps_milli=119602`. GC replies continued through 1800. DIRECT leasing stayed
off. Screenshot and GOP preview did not complete. Host and QEMU results do
not establish panel pixels.

The previous r224 image validated OwnerData, then reserved DIRECT splash
slots. The handset mapped slot 0, GPU submit returned `kIOReturnNotPermitted`,
and GC stage 14 stopped later composition. r225 keeps the OwnerData UUID
split and restores the GC-target conversion plus CPU copy to GOP.

## Resident AKS identity and lock screen, r243, 2026-12-24

Host: `python -B -m unittest scripts.test_nx769j_keystore scripts.test_nx769j_kernel_abi scripts.test_nx769j_nativemetal`
passed, with the kernel ABI apply test skipped because `UNIXNU_TREE` was unset.
Pair check and QEMU `cpu-contract` / `native-xnu` passed before the A-slot write.

Device, 24A446 resident kernel
`d2be5f8dd8a5294cc2c9856ee8f9c669cd3950d065aeb945cc41c7247770760c`:
only LUN4 `boot_a`
`45277e3e8a5a73f821ab522acbb1142750d238ef67d90a273a998d39b37aa880` and
`vendor_boot_a`
`c575ea15e6d0cdab4a575cd03bdf3494343610a94e16bc802647fd49569efd3c` were written.
Readback matched. `recovery_a` and GPT hashes were unchanged. The live CDC
capture is
`D:\Unixnu-build\out\r243-r89-corpses\handset-cdc-live\cdc.raw`, 1,481,400 bytes.
SpringBoard pid 29 started at 251.147 s. Seven cores stayed ready. DIRECT
mapped slot 0 and latched `confirmed=1` at 337.658 s. PRESENT reached
`offers=4022 fps_milli=120531 panel_hz=120`. Wallpaper seed files were 100 and
layers `0x3ff`; one PNG and one CAML open occurred. GOP frames show the Apple
logo, then a black lock screen with the date, clock and swipe-to-open.
`driverkitd`, `locationd` and `fileindexerd` did not start. `securityd` still
filled the five-corpse budget, and ClockPosterExtension died with "Too many
corpses being created." AKS logged unsupported selectors 107, 31, 8, 32 and
57. The handset returned to 9008 at COM33 on USB 1-2.1. Host and QEMU results
do not establish wallpaper pixels or liquid glass.
