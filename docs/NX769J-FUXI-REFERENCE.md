# UniXNU-fuxi reference for NX769J

[Frame 09 handset results](NX769J-FRAME-09.md) · [Code review](NX769J-PERFORMANCE-CODE-DIFFERENCES.md) · [Source map generator](../scripts/nx769j_frame_reference.py)

Use [UniXNU-fuxi](https://github.com/UniXNU/UniXNU-fuxi/tree/b829e4611f431234f549d4842f41e7b2c2e3e2c7) to check the path from the board selection to the work performed
by each driver. The reference arrived during the Frame trials. The new
host fixture executes Fuxi code directly. The offline report applies its
sampling cadence to already closed captures. Neither changes the phone image.

## Pinned checkouts and coverage

| Local path | Revision | Scope |
| --- | --- | --- |
| `3rds/UniXNU-fuxi` | `b829e4611f431234f549d4842f41e7b2c2e3e2c7` | Xiaomi 13, SM8550, V57AP, iOS 27.0.1 / 24A446, 21 pinned driver repositories |
| `3rds/UniXNU-sm8550-common-fuxi` | `69cbd21c3b1172c7f5263ac5720302331170791c` | Separate checkout at the Fuxi feed revision. Preserves the existing SM8550 checkout. |
| Board and prepared inputs | `f3f61cde9fcc6c4dbfc935ad17e4ef37f261367d` plus local changes | NX769J, SM8650, D94AP, [Frame 09 digests](NX769J-FRAME-09.md#what-ran) |

`out/dpsk-frame-09/reference/sources.json` indexes all 1,535 tracked files
across 23 repositories. The generator checks HEAD, each gitlink and each
reference blob, tolerating CRLF expansion. It stores hashes, paths and
zero-context diff ranges. Each range gives the reference start and count
followed by the NX start and count. Zero count marks insertion or deletion.

- 599 pairs have equal content after line-ending normalization.
- 135 changed pairs contain 2,521 line ranges.
- 801 files have no selected counterpart. They remain in the inventory.
  This includes board-specific drivers. Absence from a pair does not
  establish a missing feature.
- The generator aligns 17 selected roles explicitly. Other files require
  matching relative names in the selected tree. A textual match in the
  prepared tree cannot prove an object was linked or a path executed.
  The trace below covers the selected performance paths. The inventory
  provides mechanical coverage for the rest.

In the table, `F` is `~/unixnu-out/nx769j-frame-09` and `P` is
`~/unixnu-out/prelink-revival`. `C` is
`out/prelink-revival/compositor48/final-source/drivers/NativeMetal`.
The source map records the absolute path for each pair.

## Follow a frame and a read

| Step | Fuxi source and action | NX769J source, difference and decision |
| --- | --- | --- |
| 1. Board and packaging | [Profile and components](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/board.toml#L3-L72) select SM8550. [Boot image](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/board.toml#L127-L139) permits 192 MiB and uses header v4. | [CPU domains and GPU overrides](../dts/nx769j.dts#L182-L227) belong to SM8650. The regular intermediate uses v0. [Frame packaging](../scripts/pack-nx769j-frame.py#L90-L145) uses the 96 MiB v4 carrier. Keep the NX slot, memory map, partition layout and panel wiring. |
| 2. Objects selected | [Legacy build](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/scripts/build-fuxi-legacy-display-27.py#L323-L326) and [driver assembly](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/scripts/build-fuxi-legacy-display-27.py#L548-L560) combine board probes and shared drivers. | [Frame staging](../scripts/build-nx769j-frame.py#L81-L106) patches sealed inputs. [Archive replacement](../scripts/build-nx769j-frame.py#L243-L265) puts the observer in the display archive. Changing the ordinary board tree alone can miss this path. |
| 3. Wake and idle | [ArmCpu idle](https://github.com/UniXNU/ArmCpu/blob/eac4e926033109c84d7afade4a66c56671a1d46e/ArmCpuPsciIdle.h#L69-L114) uses long idle streaks and an active renderer veto. | `P/core30/drivers/ArmCpu/ArmCpuPsciIdle.h` matches. Exercise the decision on the host. Keep the NX idle configuration. A shared helper does not qualify SM8550 collapse states on this board. |
| 4. CPU and L3 | [Table selection](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/package/CpuFreqProbe.cpp#L159-L228), [busy and limits](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/package/CpuFreqProbe.cpp#L1266-L1323) and [L3 transitions](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/package/CpuFreqProbe.cpp#L1418-L1451) combine framing, busy per mille and a delay before lowering L3. | `F/ObserverEpss.cpp` lines 417–489 samples supply, reuses rows and applies [per-domain limits](../package/cpu/AdaptiveEpss.h#L11-L41). NX uses percent. Keep domain 0 read-only. Log eligibility by domain before tuning L3. All four runs logged zero writes. |
| 5. Submit and retire | [NativeMetal fast wait](https://github.com/UniXNU/NativeMetal/blob/100be55dc19f8387753a0dee00e3eee9fc9fedf5/rust/backend-xnu-adreno/src/lib.rs#L932-L972) feeds the [wait entry](https://github.com/UniXNU/NativeMetal/blob/100be55dc19f8387753a0dee00e3eee9fc9fedf5/rust/backend-xnu-adreno/src/lib.rs#L5866-L5889). [The VM walk](https://github.com/UniXNU/Adreno740/blob/851872521eaa6851c70b3e9a6141aafb4b5a48df/NativeAdrenoVm.cpp#L1654-L1677) tests handles and access. | `C/rust/backend-xnu-adreno/src/lib.rs` lines 1043 and 6406 use a different client revision. In `F/NativeAdrenoVm.cpp` lines 1010, 1115, 1176 and 1253 the [lazy index](../package/gpu/FrameProbe.h) limits the inner walk. Count surviving mappings and chain length before expanding the index again. |
| 6. Vote | [DCVS sampling](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/package/GpuPowerProbe.cpp#L3073-L3155) uses a [rolling window](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/package/GpuDcvsPolicy.h#L177-L234) and [thermal limits](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/package/GpuDcvsPolicy.h#L343-L475). Slow samples age out at 50 ms. | `F/GpuPower.cpp` lines 719–733 call [Bandwidth::demand](../package/gpu/FrameBandwidth.h#L25-L56). It checks two fresh retirement deltas, supply and temperature before changing memory bandwidth at the render OPP. Preserve the SM8650 table. Log elapsed work, repeated polls and rejection reasons together. |
| 7. Fence and latch | [Surface fence](https://github.com/UniXNU/Adreno740/blob/851872521eaa6851c70b3e9a6141aafb4b5a48df/NativeAdrenoPublish.cpp#L2108-L2126) reads progress. [Latch plan and completion](https://github.com/UniXNU/GopFramebuffer/blob/94af491449d34c9bfea33aedc6fbd6008250aa8c/NativeLatchSchedule.h#L37-L95) schedule an initial wake 300 µs early and poll at 150 µs. A coarse overshoot clears the phase anchor. | `F/NativeAdrenoPublish.cpp` lines 1174–1206 check a mapping proof before page audit. `P/runtime429/display-c/NativeLegacyDisplay.cpp` lines 2683 and 2771 use the same latch helper. Measure the fence and wake separately. Copying the latch header would change no lines. |
| 8. Compressed scanout | [DPU9](https://github.com/UniXNU/QcomDsiDcsDisplay/blob/90c3f9be3624da4d267a48329e20f353c764c3e4/src/QcomDpu9FuxiScanout.cpp#L464-L491) records data and metadata status and clears stale addresses when leaving UBWC. | `F/HoujiDpu10Backend.cpp` lines 661–723 acknowledge one indication per class and recheck both pipes and frame identity. Lines 938 and 953 [withdraw a declined key](../package/display/FrameScanout.patch). Track the VIG1 producer and surface generation. Keep DPU10 clear ordering and pin ownership. |
| 9. Publish storage | [SourceStorage](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/package/SourceStorage.cpp#L184-L245) orders RAM and UFS. [NativeUfs](https://github.com/UniXNU/ShengUfs/blob/d9cdb02ce0f9a601224612cbbc791dc71c101801/NativeUfs.cpp#L3395-L3533) binds the provider and root layout. | `P/radio_native422/Nx769jSourceStorage.cpp` line 21 enters `nxStartRootMedia`. `F/ufs/NativeUfs.cpp` lines 3044–3146 prepare root media. Retain the NX manifest, the existing Data volume and sync fencing. |
| 10. Wait for completion | [Wait policy](https://github.com/UniXNU/ShengUfs/blob/d9cdb02ce0f9a601224612cbbc791dc71c101801/CompletionWait.h#L17-L35) drops the spin budget at six busy slots. [The caller](https://github.com/UniXNU/ShengUfs/blob/d9cdb02ce0f9a601224612cbbc791dc71c101801/NativeUfs.cpp#L1143-L1153) checks interrupt and blocking conditions. | `F/ufs/NativeUfs.cpp` lines 1052–1058 already inline the same cutoff. The prepared header omits the helper. Avoid adding a second queue-depth test. Capture queue depth at issue and completion. |
| 11. Verify and copy | [Window read](https://github.com/UniXNU/ShengUfs/blob/d9cdb02ce0f9a601224612cbbc791dc71c101801/RootWindowRead.h#L20-L54) holds a lock across read, page verification and copy. | `F/ufs/RootWindowRead.h` lines 31–57 add a paired lease and DMA overlap. `F/ufs/Nx769jPrelinkRootPair.h` lines 104–139 call [the cadence policy](../package/storage/FrameCadence.h). Measure wait, execution and local work for each half. Keep the first failing page and final drain checks. |
| 12. Observe and exit | [Snapshots](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/package/LegacyDisplayProbe.cpp#L736-L787) group touch, UBWC, fence, GPU and latch observations. [Root queue](https://github.com/UniXNU/ShengUfs/blob/d9cdb02ce0f9a601224612cbbc791dc71c101801/RootQueue.h#L14-L60) controls admission and takeover. | [Frame report](../scripts/nx769j_frame_report.py#L66-L110) bins timed observations and keeps untimed evidence separate. [Capture binding](../scripts/nx769j_frame_report.py#L220-L240) checks the image and readback. Check GPU drain, UFS sync and a new 9008 arrival independently. |

## Time windows

The report uses GOP activation as time zero. It groups the first minute
into six 10 s intervals and later activity into 30 s intervals. Each entry
shows printed rows, highest sampled CPU OPP per domain, observed GMU
bandwidth indices and the latest cumulative UFS sample. A missing sample
leaves the state unknown. Windows can be partial. Reported latch rows are
sampled. They cannot be used to calculate FPS.

| Trial | Scan rows in [0,10), [10,20), [20,30) s | Timed data ACKs in [60,90), [90,120), [120,150), [150,180) s | Timed / total recoveries |
| --- | --- | --- | --- |
| 07 first | 16, 18, 5 | 2, 7, 0, 7 | 11 / 11 |
| 09 first | 14, 17, 8 | 10, 9, 6, 5 | 20 / 21 |
| 07 repeat | 16, 17, 6 | 13, 5, 10, 2 | 19 / 19 |
| 09 repeat | 14, 17, 8 | 10, 11, 19, 16 | 45 / 46 |

All 156 scan rows were printed in the first 30 s. All 132 timed data
acknowledgments occurred at least 60 s after activation. Every sampled
latch in those four later windows reported UBWC. Two more acknowledgments
and two more recovery messages have confirmed echoes without reliable
timestamps. They contribute only to totals. This timing separates the scan
from the later VIG1 observations. It cannot identify the original writer
or attribute either result to one changed unit.

## Host checks

[FrameReference.cpp](../package/gpu/tests/FrameReference.cpp) includes
the pinned Fuxi DCVS, ArmCpu, GopFramebuffer and ShengUfs headers. Its
synthetic 578 MHz example follows two idle 100 ms samples with two 8 ms
bursts in 16 ms periods. Fuxi estimates 500 per mille and 578 MHz from
the first burst. The NX bandwidth request becomes eligible on the second.
After a 32 ms gap, Fuxi retains 375 per mille and NX clears eligibility.
The two outputs control different resources. The fixture also exercises
duplicate polling, the supply and thermal cutoffs, the active renderer
idle veto, a coarse latch overshoot and UFS queue depths 0 through 32.

The separate Fuxi fixture run passed 18 of 19 checks with GCC, ASan and
UBSan. The passing set covers ArmCpu idle and sleep, GPU IFPC and DCVS,
thermal policy, five GOP cases, two DPU9/DSI cases and six UFS cases.
`RootLayout` requires `-lcrypto`. A temporary host copy of
`RootWindowRead.cpp` line 80 used `uint64_t(0)` for consistent initializer
types. The reference tree stayed clean.

[boot_reset_host.c](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/package/tests/boot_reset_host.c#L103-L108)
failed the first read at line 105. Three instrumented attempts returned
`rc=1` before reading the byte. [br_wait](https://github.com/UniXNU/UniXNU-fuxi/blob/b829e4611f431234f549d4842f41e7b2c2e3e2c7/package/BootResetCore.h#L53-L68)
exhausted the poll count. The simulator sleeps between service passes.
Timing is a hypothesis. Keep the failure open and leave the NX reset
path unchanged. No reset fixture was run on the handset.

## Reproduce the comparison

Run in WSL at the board root after preparing the [Frame inputs](NX769J-FRAME-09.md#reproduction).
Use the two pinned checkouts above. The ordinary build has no Fuxi dependency.

```bash
x=3rds/UniXNU-fuxi
tmp=$(mktemp -d)
python3 -B scripts/nx769j_frame_reference.py "$tmp/sources.json"
g++ -std=c++17 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-pie -no-pie \
  -isystem "$x/package" -isystem "$x/drivers" package/gpu/tests/FrameReference.cpp -o "$tmp/reference"
"$tmp/reference" > "$tmp/policy.csv"
```

Local evidence in `out/dpsk-frame-09/reference/` includes `sources.json`,
`policy.csv`, `windows.json`, `windows.log`, `fuxi-tests.sh`, `fixtures.log`
and `boot-diag.log`. The host fixture runner expects the Fuxi directory
as its working directory and exits nonzero on a failed check. Each
`logs/device.json` contains the run's `capture.gop_windows` array.
