# SM8650 shared-platform evidence for NX769J

This note records the firmware, source and host-test evidence used to complete
`UniXNU-sm8650-common` and wire it into NX769J. It follows the REA evidence
rules: shipped artifacts are observations, upstream source is a derived
reference, and values that no available source or register read establishes are
listed as unknowns.

## Firmware inputs

The Official Android 14 payload and extracted 9008 images are used as SM8650
evidence and as the recovery baseline. The working boot chain keeps the
Hash-pinned HyperOS4 firmware inputs in `proprietary-files.txt`; the two
firmware sets are not interchangeable.

| Artifact | Size | SHA-256 |
| --- | --- | --- |
| Official `payload.bin` | 6414336525 | see payload manifest; CrAU v2, 38 partitions, build UKQ1.230917.001 (Android 14, 2024-02-23) |
| Official `vendor_boot.img` | 100663296 | `c479245c1623d8ed1f41697c44c71a42251b6b1350d5d9a59d2fe0f45f60b1b4` |
| Official `dtbo.img` | 8388608 | `9fecb376b61a343a3d07a87b1a3bdae5f4d85b40bd90b3396183398fd67c91b4` |
| Official `uefi.img` | 2904064 | `a22f44633ce6e861e650fdc745fead1b2e50120c12e889d506d022f6ce84bd53` |
| Official `abl.img` | 253952 | `5ab167491ccda6cee74995fdbb131006f5051d7a43bd6dec4c246c51c76a17d2` |
| Official `xbl.img` | 1101824 | `eb625e3a7d2d2b9cc73a1eca2f0c5bcd8dc8344d8001bd61d14faa2af9bca0b8` |
| Official `boot.img` | 100663296 | `a73db91b4b4bf10a84e54abc79ac8e46dc130d2605e526430c8287a41dda0978` |
| Official `prog_ufs_firehose_sm8650_ddr.elf` | 1553396 | `01e4f38fd9ffff2056baffde8123ebe966feb6279f2be71bf831729ba66954d9` |
| HyperOS4 `vendor_boot.img` | 100663296 | `8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906` |

The firehose programmer hash matches the HyperOS4 copy. The vendor_boot, dtbo,
uefi, abl and boot image hashes differ between Official and HyperOS4, so bytes
from one set are not mixed into the other's boot inputs.

## SM8650 DTB observations

The Official `vendor_boot.img` is a v4 image with six DTBs. DTB index 2 is
`Qualcomm Technologies, Inc. Pineapple v2 SoC` at offset `0x8b5cac`, size
585254, SHA-256
`cf6d934481ab63ccbd9c59c65f0cce95e4fa7e824de6c7627eee82bc7fdb5d01`.
The HyperOS4 vendor_boot DTB index 2 has the same platform values (size 585232,
SHA-256 `f336a7d70c72b8d4ac9c02c843b58bb49111903da154b012f8ff3c26dc7d38c7`).

| Node path | Observed properties |
| --- | --- |
| `/soc/apps-smmu@15000000` | compatible `qcom,qsmmu-v500`; reg `0x15000000/0x100000`; `#iommu-cells = <2>`; vendor lists 64 ms(i) interrupt entries (not copied into the shared DTSI) |
| `/soc/clock-controller@100000` | compatible `qcom,pineapple-gcc`, `syscon`; reg `0x100000/0x1f4200`; `#clock-cells = <1>` |
| `/soc/clock-controller@aaf0000` | compatible `qcom,pineapple-videocc-v2`, `syscon`; reg `0xaaf0000/0x10000`; `#clock-cells = <1>` |
| `/soc/qcom,qupv3_2_geni_se@8c0000` | compatible `qcom,geni-se-qup`; reg `0x8c0000/0x2000`; `iommus = <&apps_smmu 0x423 0>`; status `okay` |
| `/soc/qcom,qupv3_2_geni_se@8c0000/qcom,qup_uart@898000` | compatible `qcom,msm-geni-serial-hs`; reg `0x898000/0x4000`; `interrupts-extended` includes GIC SPI 461 (`0x1cd`); wakeup byte `0xfd` |
| `/soc/qcom,qupv3_2_geni_se@8c0000/qcom,qup_uart@89c000` | compatible `qcom,geni-debug-uart`; reg `0x89c000/0x4000`; GIC SPI 462 (`0x1ce`) |
| `/soc/rsc@17a00000` | Three 64 KiB DRVs at `0x17a00000`, `0x17a10000` and `0x17a20000`; GIC SPIs 3-5; DRV2 TCS offset `0xd00` |
| `/soc/rsc@17a00000/drv@2` | HLOS `qcom,bcm-voter`, Pineapple RPMh clock controller, DCVS MC4/SH5 and active TCS configuration |
| `/soc/qcom,spmi@c42d000` | Version-7 arbiter windows `cnfg/core/chnls/obsrvr/intr`; GIC SPI 1; channel and execution environment 0 |
| `/soc/qcom,spmi-debug@10b14000` | PMK8550, PM8550, four PM8550VS, PM8550B, PM8550VE, PMR735D and two PM8010 instances on SIDs 0-13 |
| `/soc/qcom,cpufreq-hw` | Four EPSS domains at `0x17d91000` through `0x17d94000`; CPU domains 0,0,3,3,3,1,1,2 |
| `/soc/tsens0@c228000` to `tsens2@c22a000` | Paired TM/SROT windows with 15, 16 and 13 channels |

The vendor node name for UART14 is `qcom,qup_uart@898000`; Linux uses
`serial@898000` and `qcom,geni-uart` with the same register and SPI 461.
The shared DTSI lists both compatible strings.

## Linux source pin

`soc.toml` pins `torvalds/linux` commit
`741be8d29b7ed4f9410ff8e70589e93b816f150a`. The evidence files and SHA-256:

| File | SHA-256 | Used for |
| --- | --- | --- |
| `arch/arm64/boot/dts/qcom/sm8650.dtsi` | `b66f908bbf18b58c65cf5297e2623a3c1f67af4542838b256f54ec821c9fd205` | source pin, GCC and video node names, CPU/UFS/GPU baseline |
| `drivers/clk/qcom/gcc-sm8650.c` | `5564665b3c1c314f3feba3b955e41ef056d1a588345a4a051e92117b8a9819d4` | `gcc_qupv3_wrap2_s6_clk_src` at `0x1e760`, parent map 10 index 6, UART rates, video branch offsets |
| `drivers/clk/qcom/videocc-sm8550.c` | `b52d7940a8260347b786ab54c7fdf4cc50990bad110de3db25b5dd73ab921d8a` | SM8650 branch: MVS0 rate table, PLL0/PLL1 defaults, critical CBCRs including `0x8150` |

SM8650-specific deltas from the SM8550 source that are enforced by the host
tests:

- UART14 interrupt is GIC SPI 461, not the SM8550 value 493.
- GCC register size is `0x1f4200`.
- Video MVS0 rates are 588/900/1140/1305/1440/1600 MHz; PLL0 is programmed for
  the selected rate and PLL1 defaults to 840 MHz (L=0x2b, alpha=0xc000).
- `VIDEO_CC_SLEEP_CLK` CBCR is at `0x8150`; `0x8140` stays untouched.
- QUP DMA IOVA is now a caller argument. `SM8650_QUP_DMA_IOVA` is only a
  suggested domain-local base, not a board physical address.

## REA record and limits

- `rea-wsl` opened Official `abl.img` (SHA-256
  `5ab167...6a17d2`). `binary_overview` returned evidence
  `ev_f7ed1eeeef415fcbff8a2f15bc4138680fc78626af77c5abf2e0b8f617348def`:
  ELF32 ARM, one analyzed procedure, zero defined strings, segments at
  `0x9fa00000` and ELF headers. The target has no informative string inventory
  or decompiled boot-slot path; this artifact alone does not establish the
  fastboot command table.
- The HyperOS4 ABL fastboot command table and the bank/DTB handoff are recorded
  in `docs/NX769J-HYPEROS4-FIRMWARE-REVERSE-ENGINEERING.md`. Official
  `vendor_boot.img` and `abl.img` hashes are recorded here for version
  comparison.
- `rea-wsl` opened Official `uefi.img` (ELF, SHA-256
  `a22f4463...84bd53`), but Ghidra overview failed twice with
  `execution_failure`; `rea-wsl` rejected ARM32 `xbl.img` and the firehose
  programmer as unsupported architecture. These are recorded provider limits,
  not conclusions about the images.
- Firmware-derived constants in the kits come from the DTB extraction and the
  Linux source pin above; no decompiler-produced value is used without that
  cross-check.

## Host verification

`scripts/check-sm8650-platform.py` compiles the production SM8650 kit files
unchanged against register models and runs them. It currently covers:

- UART14 exact-rate programming and bounded timeout.
- QUP2 DMA page tables, isolation, preserved existing SMMU routes, invalid
  arguments and exhausted-selection diagnostics.
- Apps SMMU bank/ASID/slot selection, route/readback/rollback and unroute.
- SM8650 video rate table, PLL0/PLL1 values, sleep CBCR `0x8150`, controller
  and hardware power sequencing, and PLL timeout.
- The kernel-side `Sm8650Gcc.c` compile path and both shared votes against a
  minimal host IOKit lock declaration.

Observed command and result:

```
wsl python3 scripts/check-sm8650-platform.py
PASS: SM8650 UART14 exact rates and bounded clock timeout; QUP2 DMA isolated tables and preserved storage/touch routes
PASS: SM8650 apps SMMU bank, ASID and slots picked, routed, refused when taken, unrouted
SM8650 video clocks: configure, controller/core on, hardware mode, off: ok
...
PASS: sm8650 shared platform host checks
```

`dtc -I dts -O dtb -i dts -i 3rds/UniXNU-sm8650-common/dts dts/nx769j.dts`
compiles with warnings only for the intentional unitless `hwlock` and virtual
`display` nodes and for the vendor-shaped unit addresses `drv@2` and
`channel@0`, which have no register property of their own.

`scripts/check-nx769j-power-dts.py` compares the compiled board DTB with the
Hash-pinned HyperOS4 vendor DTB. It checks TCSR, IPCC, AOSS, the RSC interrupt
map and DRV2 TCS layout, the SPMI arbiter windows and interrupt route, and all
eleven PMIC SIDs. `package/cpu/tests/check_tsens_dtb.py` independently checks
the EPSS domains, CPU affinities and three TSENS banks.

## Open items

- Physical SM8650 ID registers for the apps SMMU and the chosen QUP2 IOVA are
  not measured in this change; the kits validate them at runtime and the host
  models cover the register paths.
- QUP DMA, UART14 and VideoCc remain host-verified operations until a board
  driver calls them on hardware; the NX769J boot path keeps its existing
  storage, display, GPU and CDC drivers.
- The full applications-SMMU interrupt list and PMIC population remain board
  firmware data. The shared DTSI describes the RSC and SPMI controllers while
  each board supplies the PMIC children and regulator consumers.

## Hardware validation on NX769J

The SM8650 shared tree plus the NX769J 24A446 board changes were built on the
macOS 26.7.3 container (Xcode clang, 8 jobs) with the GMU image at
`device/.cache/gpu-firmware/gmu_gen70900.bin` (78588 bytes, SHA-256
`9685f62c42543befcaee68d25355e16bf55cdb0d573bddcc9f6633f59eec3f72`).

| Artifact | Size | SHA-256 |
| --- | --- | --- |
| `kernel.macho` | 93913088 | `5e36f81f012d5006f4dffbb4e7a69e7eaac3def94f7676766521b015fc6f99ea` |
| `payload.img` | 134217728 | `6ba64e844db4277023519780816ffa96a1ab960ff18e9777fda4edf55e542c2e` |
| `boot-24A446.img` (96 MiB Android v4) | 100663296 | `d59615b105997452999b3195095d9b038efc6c1a89b0c7a4b7a54f0ea3c969e1` |

`kernel.json` reports `format=MH_FILESET`, `mapping_complete=true`,
`allow_missing=false`, `candidate_written=true`, `missing={}`, `stubbed={}`.
`payload.json` records the same kernel SHA-256 for `kernel_sha256` and
`payload_kernel_sha256`, the RAM disk SHA-256
`ac37c25070fda5c3ae24776a28de61cefe6c93beee10c994b12d0dc02348dbf2`, and
`hardware_tested=false` at packaging time.

Before hardware runs, `scripts/test_power_on_capacity.py` passed all 15 tests,
`scripts/test_power_on_image.py` passed all 11 packed-image/QEMU cases, and
`scripts/check-sm8650-platform.py` in WSL passed the UART14/QUP2 DMA, apps SMMU,
video clock and GCC host models.

Two physical cycles used `scripts/nx769j-9008-loop.py` with the active boot
slot resolved from live LUN 4 GPT. Both rounds backed up and verified the full
96 MiB slot, wrote only `boot_a`, matched the full readback to the candidate,
reached UEFI -> UniXNU -> CDC (`1209:316d`, serial `NX769J-24A446`), logged
handoff, XNU IRQ, SpringBoard and backboardd, and returned to fresh same-path
9008 (`COM10`, USB `1-2.2`). `out/sm8650-loop/hw-run1/summary.json` records
`passed=true`:

| Round | Old slot SHA-256 | Readback | Watchdog ACKs | CDC-EDL -> 9008 | CDC raw SHA-256 |
| --- | --- | --- | --- | --- | --- |
| 01 | `0ab7636153420dfecaefd0374eaf0497449104da7509e41b3622fec91d50e0c9` (original boot_a) | `d59615b105997452999b3195095d9b038efc6c1a89b0c7a4b7a54f0ea3c969e1` | 116 | 0.449 s | `30f41cf70ae220faed206a69bcd652f7be2ac7f1bc2975787a3965c9145e1340` |
| 02 | `d59615b105997452999b3195095d9b038efc6c1a89b0c7a4b7a54f0ea3c969e1` (round 1 image) | `d59615b105997452999b3195095d9b038efc6c1a89b0c7a4b7a54f0ea3c969e1` | 116 | 0.440 s | `087a3751f219025648d65149258bbf78b4271841c09eeefbe3db3227f781ca69` |

The first round backup is the original boot_a blob. Round 2 consequently
backed up the already verified candidate. Both captures recorded the new
storage path: `NX769J ADSP modem ok=1 step=6 family=2 reads=18 calls=46`,
`plan status=0 loads=55 bytes=24231064 zero=43396913 config=56464`,
`split status=0 image=0 program=0 files=58 hashed=56 bytes=24299936 reads=6183
calls=1462`, and `stage alloc=1 loads=56 copied=24287528 zero=43396913
sealed=1 meta=1,1 submitted=0`. The monitored GPU inventory reported `GMU
plan=0 ext=77808 tcm=540 queues=17 first=60002350 last=60012350 mapped=0`,
`GMU tcm=0`, `GMU tables=0 pages=143 pt=6 ias=39 oas=36`, `GMU clean=1
line=64 held=1`, and `GPU CX status=0 writes=3 wait_us=3 off=7000 value=1
mask=1f7f cx=f822f800 hw=80000202 ahb=0 vote=1`.

The QUP DMA, UART14 and VideoCc kits remain host-model verified only; these
boots used the NX769J board storage, display, GPU and CDC drivers.

## Final iOS 27 boot

`scripts/nx769j-9008-loop.py --image out/sm8650-loop/boot-24A446.img --final-boot`
flashed the verified candidate again, started a detached watchdog feeder and
sent no CDC-EDL. `out/sm8650-loop/hw-final3/final/final.json` records
`handoff=true`, `xnu_irq=true`, `springboard=true`, `backboardd=true`,
`fault=null`, `ui_loop=null`, `cdc_edl_sent=false`, and `probe_alive=true`
(PID 261292). The device remained enumerated as CDC `1209:316d` (COM20) after
the run.
