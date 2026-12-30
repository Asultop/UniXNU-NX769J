# Frame 08 Prelink on NX769J

[Performance plan](NX769J-PERFORMANCE-PLAN.md) · [Source comparisons](NX769J-PERFORMANCE-CODE-DIFFERENCES.md) · [Frame 07 control](NX769J-FRAME-07.md)

**Frame 08 is an offline build for iOS 27.0.1 (24A446, D94AP).** It combines
CPU, GPU, display and verified root read changes in one image. The strongest
host result is a reduction in repeated checks under the GPU submit lock.
VM lookup timings are mixed. There are no handset frame rate, boot time,
power or storage latency results for this image. The [Frame 09 trials](NX769J-FRAME-09.md)
cover a later candidate with a different VM index.

The board base is `f3f61cde9fcc6c4dbfc935ad17e4ef37f261367d` with local
changes. The [builder](../scripts/build-nx769j-frame.py#L81-L137) applies
the Frame 07 patches first. Select `--frame08` for the changes below.
The default build still selects Frame 07. Both use the R429 compositor48
pair, NativeMetal and the 24A446 system inputs. R379 is historical.

## Changes by execution path

| Path | Frame 07 | Frame 08 and remaining cost |
| --- | --- | --- |
| [EPSS observer](../package/cpu/FrameObserver.patch) | Health and governor code repeat table validation and base row selection. Touch evaluates a copy of the demand policy. | Compute one inventory result and base row per domain per sample. Touch selects the admitted ceiling, clears the low counter and increments the hint count. Hardware reads, thermal limits, supply checks, L3 restoration and read-only domain 0 stay in place. |
| [VM methods](../package/gpu/FrameLookup.patch) and [handle index](../package/gpu/FrameLookup.h) | Build the index before filtering mappings in four Method 21 paths. | Build it on the first eligible lookup. A completely filtered walk skips construction. The readiness check adds work on dense walks. Full handle comparisons, duplicate order, 64 buckets and the 232-byte size bound remain. |
| [Publisher](../scripts/build-nx769j-frame.py#L88-L94) | A fence query repeats the live route check under the submit lock even for an audited mapping. | Apply the pinned GopV2 `timing430/proof.patch` to the perf426 publisher. Reuse the page audit for the same mapping serial. Audit misses under the lock and reject a missing proof. Read the live route outside the lock and fetch current fence progress on every successful query. |
| [DPU10 scanout](../package/display/FrameScanout.patch) | A declined post clears the staged key and reacquires the key lock to check outstanding pins. | `withdrawStaged` clears the key and checks live, reserved and preview keys under one lock. Wake the GPU outside it. Two-pipe confirmation and prior buffer lifetime rules remain. |
| [Root read cadence](../package/storage/FrameCadence.h) | After eight cancellations, try a helper every eight groups. | Space attempts by 8, 16 and then 32 groups until a helper runs. Verify both halves locally between attempts. A newly available helper can go unused for up to 31 groups. DMA, page checks, error order, Data writes, FUA and final sync remain unchanged. |

No new automatic policy switch or retry was added. The signed client still
uses its existing queue and completion policy. The CPU and GPU clock limits
are unchanged. Producer scheduling, physical Data latency and panel faults
remain open questions.

## Host evidence

The [Frame tests](../scripts/test_nx769j_frame.py) and selected regressions
passed 48 tests. The [report tests](../scripts/test_nx769j_frame_report.py)
passed four more. The nested fixture counts below describe coverage within
those suites and separate checks.

- **GPU and display.** In `logs/proof.log`, 600 queries on three stable
  mappings required 3 checks under the submit lock, down from 600. Both
  versions performed 600 outer checks and 600 progress reads. The revised
  fixture rejected the lost second route read on a miss. Import and export
  checks passed for the R429 and R430 publisher fixtures. The Frame 08
  staged source matches the revised R429 fixture. `logs/smmu.log` contains
  the stream walk and 33 display SMMU cases.
- **VM.** The original, Frame 07 and Frame 08 methods produced identical
  4,988,312-byte traces in 805 cases. These include collisions, repeated
  handles, invalid ranges, cache operations and deferred pins.
- **CPU and storage.** `logs/regression.log` covers observer admission,
  thermal behavior and L3, plus 564 ordered read, DMA, error and close
  cases. In 546 synthetic orderings of the R399 counts, the new cadence
  avoided 4,199–4,223 of 4,368 scheduling pairs relative to attempting
  every group. This count does not measure the improvement over Frame 07.

### Lookup cost

The [microbenchmark](../package/gpu/tests/FrameLookup.cpp) times setup and
queries together on x86-64 WSL. Each value is the median ns per batch
across 11 rounds with alternating order, 32-byte entries and alternating
hit and miss keys. The zero-probe case measures setup only. Mapping walks,
device cache maintenance and GPU execution are outside the timed region.

| Entries | Tracked | Probes | GCC 07 | GCC 08 | Clang 07 | Clang 08 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 | 8 | 8 | 25.09 | 16.59 | 23.57 | 25.04 |
| 8 | 8 | 8 | 28.22 | 19.18 | 27.26 | 28.30 |
| 32 | 32 | 0 | 38.21 | 1.94 | 42.85 | 1.24 |
| 32 | 32 | 2 | 41.48 | 31.38 | 46.02 | 46.36 |
| 32 | 32 | 32 | 78.37 | 72.64 | 81.97 | 85.43 |
| 80 | 64 | 4 | 86.59 | 74.40 | 89.09 | 92.10 |
| 160 | 128 | 128 | 450.03 | 497.61 | 483.51 | 587.62 |

**The dense case regressed on both compilers.** Clang also showed higher
medians in every nonempty case. The gain for zero probes depends on how
often the filters discard the whole walk. Record eligible probes per method
and total method time on arm64e. A focused follow-up can move initialization
to the first surviving mapping and run the remaining loop without a readiness
branch. Keep the same operation trace as the correctness check.

## Image and verification

The reviewed output is `D:/Unixnu-build/out/dpsk-frame-08-final`.
The working build is `~/unixnu-out/nx769j-frame-08-final` in Ubuntu 24.04.
Use `release/board-inputs.json` for the 12 board source and test hashes.

| File | SHA-256 |
| --- | --- |
| `candidate/boot.img` | `851838aa0b82fc767186c994a565c5cdda502adacb73b1250345836165af0c90` |
| `release/kernel.macho` | `86d5358f1cfd7dfd232edf91df613b210313289e71b2f4bf1efba236e238fa6d` |
| `release/uefi/normal.fd` | `f1a5212b35e0c25f2e9d2cb640305f30b5143949cfd842b1c447fe81228843b5` |
| Required `vendor_boot_a`, excluded from this package | `8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906` |

- [Dependency verification](../scripts/build-nx769j-frame.py#L138-L175)
  checks 666 distinct inputs across six compile commands. The publisher
  uses the perf426 drain header. A header-only edit in a temporary fixture
  failed verification. See `logs/source-check.log`.
- [The packer](../scripts/pack-nx769j-frame.py#L40-L85) checks 79 members
  and 15 archives. Only `libNX769JGpu.a`, `libNativeLegacyDisplay.late.a`
  and `libShengUfs.a` changed. Only `NativeUfs.late.o` changed among 13 UFS
  members. `logs/compare-members.log` shows identical `GpuPower.o` machine
  code despite a different object digest. The observer, VM, publisher and
  DPU objects have changed `__text` sections.
- The strict fileset contains 55 entries. All 213 required native symbols
  were present. No unresolved imports, missing targets or stubs remained.
  `logs/kernel.log` still records 49 inherited double-bind conflicts, absent
  search directories and an ignored arm64 `libcc_kext.a`. Runtime self-tests
  remain pending.
- Independent verification passed for Frame 07 and Frame 08. The complete
  Android v4 image is 100,663,296 bytes. Only the sparse kernel member of
  the payload FAT differs from R429. `candidate/repack.json` records
  `offline_only=true` and `hardware_tested=false`.
- `qemu-final/verified.json` binds the final boot digest to seven passing
  menu and payload cases in `logs/menu.log`. They cover Android, TWRP, EDL,
  XNU and rejection of invalid XNU, provider and kernel inputs. The fixture
  does not exercise phone drivers. Both porting checks cover 15 areas.

## Reproduction

Use the [Frame 07 prerequisites and regression commands](NX769J-FRAME-07.md#reproduction)
and the GopV2 `timing430` and `cadence21` inputs. Run from the board root
in WSL with `NX769J_GPU_TREE` set as in Frame 07. Use fresh build directories.

```bash
export PYTHONPATH="$PWD/scripts"
python3 -B -m unittest -v test_nx769j_frame_report
python3 -B ../UniXNU-NX769J-GopV2/package/display/gopv2/timing430/test.py
tmp=$(mktemp -d)
for compiler in c++ clang++; do
  "$compiler" -std=c++17 -O2 -Wall -Wextra -Werror package/gpu/tests/FrameLookup.cpp -o "$tmp/lookup"
  "$tmp/lookup"
done
export PYTHONPATH="$PWD/../UniXNU-NX769J-GopV2/scripts:$HOME/unixnu-out/r285-latch/test-deps"
w="$HOME/unixnu-out/nx769j-frame-08-rebuild"
o="/mnt/d/Unixnu-build/out/dpsk-frame-08-rebuild"
python3 -B scripts/build-nx769j-frame.py --frame08 --out "$w"
python3 -B scripts/pack-nx769j-frame.py --build "$w" --out "$o"
python3 -B scripts/pack-nx769j-frame.py --build "$w" --out "$o" --verify-only
python3 -B scripts/nx769j_frame_report.py "$o" --control out/dpsk-frame-07
```

Use the [Windows menu command](NX769J-FRAME-07.md#reproduction) with
`$o = "D:/Unixnu-build/out/dpsk-frame-08-final"` and a fresh QEMU output.
The [launcher](../scripts/test_nx769j_frame_menu.py) registers only the
reviewed boot and display digests with the matching compositor in the test
process. A rebuild with different digests needs a new review of that pair.

## Evidence still needed

The [report](../scripts/nx769j_frame_report.py) writes JSON. Without a
capture, `logs/report.json` contains `capture: null`. Add `--capture RUN`
for a closed `RUN/handset-cdc` record and `RUN/handset/install-record.json`.
It checks the boot, kernel, client, installation binding and partition
readback. The historical R429 fixture yielded 39 timestamped scan records
under its own identity. Against Frame 08 the command exited with an error
in `logs/negative-capture.json`. Missing counters stay unknown.

For each image record boot, physical Data mount, SpringBoard, touch, side
keys, CPU and L3 readback, both VIG pipes, displayed frame gaps, GPU drain,
UFS verification overlap, final sync and shutdown. Capture failures and
the affected interval for investigation. Compare matched runs using the
[validation order](NX769J-PERFORMANCE-PLAN.md#validation-order).
