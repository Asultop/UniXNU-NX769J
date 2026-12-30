# Frame 07 on NX769J

This is the iOS 27.0.1 24A446 D94AP Prelink control. It uses the R429
display, GPU and signed client receipts. It leaves the regular board defconfigs
and source pins unchanged. The [Frame 09 comparison](NX769J-FRAME-09.md)
uses this exact image for two control boots.

## Changes

* `ObserverEpss.cpp` keeps domain 0 read-only. The original 1.4 GHz ceiling
  remains the default for domains 1 through 3. A touch within 180 ms or two
  busy samples during active presentation allow 1.6 GHz. Busy demand enters
  at 80% and holds at 65%. The 1.8 GHz tier requires three demand samples,
  at least 90% utilization, peak below 52 °C and supply above 3700 mV.
  The lower tier requires eight good BCL samples, normal supply above 3650 mV,
  valid topology, thermal clearance and peak below 55 °C to enter or 58 °C
  to hold. Admission closure revokes the extra rows. The model selected the
  1708800 kHz non-turbo row for all three domains at the highest tier.
* L3 uses the shared vote at `0x17d90090`. The worker checks the enabled table
  and preserves the inherited row as a floor. The two boost bounds are 1200000
  and 1555200 kHz. Idle restores the inherited request. A mismatched owner,
  table or readback disables further writes for that session.
* The GMU can raise SH0, MC0 and ACV from index 3 to 4 at the 578 MHz render
  level. The requested bandwidth changes from 8171875 to 10687500 kB/s.
  Two successive retirement deltas of 4 to 32 ms are required. A repeated
  sample cannot renew the vote. Samples expire at 32 ms and the busy tail
  expires at 64 ms. The existing voltage, fan, heartbeat and HFI checks apply.
  An uncertain exchange blocks the queue. The AP RPMh slots are untouched.
* The DPU10 presenter samples both VIG pipes around the same frame counter.
  Each pipe gets at most one RECT0 metadata clear and one decoder clear per
  recovery generation. A stuck metadata error prevents forced replacement.
  Recovery reprograms both pipes including CDP. The previous buffer stays pinned
  until a later clean edge, matching live and staged mapping serials, matching
  addresses and both pipe checks. A preview reference also holds its buffer.
* `NativeAdrenoVm.cpp` indexes Method 21 handles during submit, acquire checks
  and immediate or deferred completion. The local index uses at most 232 bytes.
  Small lists retain the linear walk. Each candidate still checks the complete
  handle in original order, including duplicates. CPU tags, byte ranges, fences
  and writer accounting retain their existing rules. The signed NativeMetal
  client is unchanged.

## Evidence

Board base `f3f61cde9fcc6c4dbfc935ad17e4ef37f261367d` with local changes.
The sealed core is `58fd80fd6f5561f0a1e7397f4828f250f798989c`.
`release/frame.json` records NativeMetal `2ff51c48`, Adreno740 `9bf91609`,
GopFramebuffer `9c23b508` and the other component revisions.
`release/frame-link.json` identifies the four staged sources and archive members.
All paths below are relative to `D:\Unixnu-build\out\dpsk-frame-07`.

| File | SHA-256 |
| --- | --- |
| `candidate/boot.img` | `9f858c2126e961572e81407b9deab6970e59c2e9dad9ec7d4f510591aa957c83` |
| `release/kernel.macho` | `90e396e4a3c5150e02dcc33620bd60ec964e0d0db7642a382203625092a98499` |
| `release/uefi/normal.fd` | `3b24f4d963fab4f1cde05fe145142d15dc26d773fb11c2760d7624aa2534dc24` |

* `logs/regression-final.log` records 46 passing tests. The differential fixture
  checked 43792 lookups and counted 3503360 linear and 174897 indexed handle
  comparisons. These are comparison counts. They exclude index construction
  and do not measure elapsed time. A second test compiled all four original
  and revised VM methods against the same buffer peer. It produced 4988312
  identical trace bytes across 805 cases including duplicate handles,
  conflicting tags, cache ranges, writer counts, overflow and deferred pins.
  `logs/smmu.log` covers 34 display SMMU
  cases. `logs/l3.log` covers L3 table and BCM encoding.
* `logs/kernel.log` records 213 required symbols checked, zero unresolved
  native imports and a strict 55-entry fileset with no missing or stubbed
  targets. The mapper reports 49 double-bind conflicts inherited from the
  baseline. The linker warns about absent search directories and ignores
  arm64 `libcc_kext.a` for arm64e. Runtime self-tests remain pending.
* `logs/copy.log` covers 12 segments, nine non-linear layouts and 81 sparse
  boundaries. `logs/verify.log` covers Android v4, 100663296 bytes, the
  embedded AVB hash footer with algorithm NONE and expanded payload readback.
  Only the sparse kernel FAT member differs from R429. A fresh UEFI and
  packaging replay matched the full boot image byte for byte in `logs/replay.log`.
  `candidate/repack.json` records the required vendor boot digest. The package
  excludes vendor boot and has no device installation step.
* `qemu-final/verified.json` binds the boot digest to a 14 GiB UEFI fixture.
  `logs/qemu.log` records Android, TWRP, EDL, XNU and three XNU rejection
  cases. QEMU tests menu dispatch and payload validation only.
* The independent mainline GPU build used the environment from
  `scripts/test_nx769j_gpu_mainline.py` with a fresh
  `~/unixnu-out/nx769j-frame-mainline-07` output. `logs/gpu-archive.log`
  records 38 arm64e objects. All five tests passed in
  `logs/gpu-mainline-final.log` with that archive, the prepared GPU tree
  and the host assembler. This additional regression archive is separate
  from the one in the signed-client prelink build.
* Both porting checks covered 15 areas. `logs/porting-focused.log`
  checks 16 source and test paths against the prior working record.
  `release/board-inputs.json` lists their SHA-256 digests at verification.

## Reproduction

Use the existing WSL build host. The scripts check local R429 receipts and
need the sibling `UniXNU-NX769J-GopV2` checkout, the R87 prepared tree, the
R136 carrier and seed, the R285 Python dependencies, the R31 Mu toolchain,
the R197 menu, `~/unixnu-out/prelink-revival` and the signed compositor48 pair.
Missing or changed inputs stop the build. Use a fresh output for each run.

```bash
cd /mnt/c/AsulTop/UniXNU-NX769J-DPSK
export NX769J_GPU_TREE="$HOME/unixnu-out/r87-stream-round1/nx769j/ios-27.0.1-24A446/nx769j_ios27_ram/tree"
export PYTHONPATH="$PWD/scripts"
python3 -B -m unittest -v test_nx769j_frame test_armcpu_observer \
  test_nx769j_tb710_dpu test_nx769j_gpu_resident_vote \
  test_nx769j_gpu_{civac,cache_ranges,cache_unroll,prepared_runs,same_list,poll,drain}
python3 -B scripts/test_nx769j_dpu_smmu.py
scratch=$(mktemp -d)
gcc -std=c11 -Wall -Wextra -Werror -c package/QcomRpmh.c -o "$scratch/qcom.o"
c++ -std=c++17 -Wall -Wextra -Werror package/cpu/tests/L3Vote.cpp "$scratch/qcom.o" -o "$scratch/l3"
"$scratch/l3"
export PYTHONPATH="$PWD/../UniXNU-NX769J-GopV2/scripts:$HOME/unixnu-out/r285-latch/test-deps"
w="$HOME/unixnu-out/nx769j-frame-rebuild"
o="/mnt/d/Unixnu-build/out/dpsk-frame-rebuild"
python3 -B scripts/build-nx769j-frame.py --out "$w"
python3 -B scripts/pack-nx769j-frame.py --build "$w" --out "$o"
python3 -B scripts/pack-nx769j-frame.py --build "$w" --out "$o" --verify-only
```

Run the menu fixture from Windows against that same output. The
[Frame menu launcher](../scripts/test_nx769j_frame_menu.py) registers the
reviewed Frame boot and display digests with the runtime429 recipe.

```powershell
Set-Location C:\AsulTop\UniXNU-NX769J-GopV2
$env:PYTHONPATH = "$PWD/tools;$PWD/scripts;\\wsl.localhost\Ubuntu-24.04\home\alivn\unixnu\UniXNU\scripts"
$o = "D:/Unixnu-build/out/dpsk-frame-rebuild"
python -B ../UniXNU-NX769J-DPSK/scripts/test_nx769j_frame_menu.py --boot "$o/candidate/boot.img" --report "$o/candidate/repack.json" --fixture D:/Unixnu-build/out/ios27/volume/Test.efi --qemu "C:/Program Files/qemu" --out "$o/qemu-final" --gib 14 --require-posters
```

## Separate board build

The regular `nx769j_ios27_defconfig` path also builds an ArmCpu archive
before the RELEASE layout reference. The pinned source imports
`arm64_platform_idle_enter_hook` and `arm64_platform_idle_resume_hook`.
Neither is defined in the 24A446 XNU tree. The board now stages its existing
WFI adaptation when building XNU 12377.121.6 with chained fixups on 24A446.
The extra logical CPU0 admission change remains exclusive to Resident.
`logs/cli-idle-check.log` records both missing imports removed with no new
undefined symbols. This build is separate from the four R429 object changes.

The base defconfig omits the GPU archive in its link list. Its archive
step now avoids requesting a Resident DIRECT driver. Explicit GPU builds,
RAM and Resident retain the existing driver checks. The CLI tree selected
AppleKeyStoreState 25b0619f from the shared checkout. Use the board lock
revision 2051df32 in an isolated module directory for this check.

The separate CLI build on core 71222d64 produced the RELEASE reference and
completed all 20 archive steps. Its final DEVELOPMENT link still has 27
undefined symbols including IOBlockStorageDevice methods, verified root,
boot progress, screenshot and power services. See `logs/cli-final.log`
and `logs/cli-unresolved.log`. The default configuration disables source
storage and legacy display. No storage or Data policies were changed.

Run from the UniXNU checkout with its matching OS profile installed.

```bash
export UNIXNU_OUT="$HOME/unixnu-out/nx769j-frame-cli-rebuild"
board=/mnt/c/AsulTop/UniXNU-NX769J-DPSK
./unixnu defconfig nx769j_ios27_defconfig --device "$board"
./unixnu status --device "$board" --json
./unixnu tree --device "$board"
state="$UNIXNU_OUT/pinned/AppleKeyStoreState"
mkdir -p "$state"
git -C drivers/AppleKeyStoreState archive 2051df32d057e101848fee7ed94020df1ddce129 | tar -xf - -C "$state"
./unixnu build kernel --device "$board" -j 12 --local-module "driver:AppleKeyStoreState=$state"
python3 scripts/porting-record.py check --device "$board"
python3 scripts/porting-record.py check --device "$board" --base origin/main
```

## Handset checkpoints

R429 boot `4ef22af31a09` mounted Data and logged VIG1 faults including
`0xcf0001` and `0xff0001` with zero metadata status. It recorded
`PLSTOP scanout=1` and 47470 of 47470 GPU completions at shutdown.
These observations come from `r429-prelink/handset-cdc`. The origin of the
producer faults remains open.

Two [Frame 07 control runs](NX769J-FRAME-09.md#handset-comparison) now cover
startup, lock-screen previews, physical Data and shutdown. Bind any new
capture to its full boot and kernel hashes. Verify boot, physical Data mount, SpringBoard, touch, side keys
and shutdown. Compare the same scenes, panel mode, duration and starting
temperature. Record requested and measured CPU rates separately, L3 restore,
GMU ACKs, both VIG statuses, scanout releases, compositor submit and wait times,
frame pacing, GPU drain and thermal peaks. Keep the original device data and
rollback path available.
