# NX769J battery measurements beyond BCL

**Neither package confirms a way for XNU to get a fresh second battery
reading without ADSP or hardware writes.** SMEM item 81 could provide a
passive boot snapshot if retained. Boot firmware reads current from QBG.
Saved XNU logs identify QBG and leave its measurement registers untested.
This comparison used only local files and saved captures.

Even an SPMI read requires an MMIO command write to the arbiter's observer
window ([`read8`](../package/keys/Nx769jKeys.cpp), line 155). The command
issues no PMIC write. A fresh ADC conversion also writes PMIC registers.
Android requests battery properties from ADSP.

## Inputs and offsets

`O` and `H` mean `D:/FastBOOT/NX769J/Official/9008/` and
`D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/`. `A` is the saved
`out/menu-hardware-20261211-175320/android-abl.dtb`. Offsets, addresses,
PPIDs and channel selectors are hex. Paired image offsets follow O/H order
and count bytes from the named file's start. FDT offsets point to node names
unless marked as values.

| Image | O | H |
| --- | --- | --- |
| `vendor_boot.img` base DTB | 2 at `8b5cac` | 2 at `8d1cac` |
| `dtbo.img` MTP overlay | 16 at `310c8a` | 15 at `28a90f` |
| `uefi.img` PmicDxe (P), outer FFS / decompressed FFS | `50f60 / 2090f8` | `50f60 / 2090f8` |
| `uefi.img` QcomChargerDxeLA (Q), same convention | `18d540 / 145e80` | `18d5b0 / 145e80` |

Use [the DT parser](../scripts/nx769j_stock_fdt.py) with A and zero-based
`select` as in [the board comparison](official-board-hardware.md). For
`project`, limit `focused` to both BCL banks, `bcl-soc`, VADC, the
`qcom,pmic_glink*` trees including ADSP RPMsg, and `i2c@a94000`. After
resolving references, all 60 nodes per set matched A excluding `phandle`.

P and Q offsets refer to the PE `payload` from
[the UEFI parser](../scripts/extract-uefi-drivers.py) via
`flatten(collect(image))`. Their respective `.text` sections match across
packages. `xbl.img` contains an AArch64 ELF at `2f574`. File offsets
`30574` and `c5574` map to VAs `14825000` and `148bd000` respectively.

REA `inspect-pe-resources` identified both Q payloads as PE32+ with
empty resource directories. The offsets below come from local image and
instruction analysis. REA supplied the payload identity only.

| Q | SHA-256 | REA evidence |
| --- | --- | --- |
| O | `842a4ef5b1146e42dca2a97ed3e34449789f83ef40260351236b3824bd140192` | `ev_6b9fbd884d4cbfcffd8ad914b0f27aada3ae8c68a2644b55ed27faf938def962` |
| H | `7bb739835e38ee40b8c1251b3de6ae00ba087ed3fb9fb5b142295f9d5ac1a138` | `ev_a080afd0d4562d4bfcd58f93eb4257fa2f759158ab3f1713f5078b3527ae39f4` |

## Two cells and the midpoint

Both `xbl_config.img` files contain matching FDTs at `cb18` and `1353c`.
In `/sw/pmic/pm/charger`, `charger-pmic-index = 7`, `batt-2s-option = 1`
and `ibat-via-ext-sense = 1` have values at `10708, 107c8, 109e8` in the
first tree and `20a5c, 20b1c, 20d3c` in the second. The following entries
under `/sw/pmic/adc/vadc/spmi-vadc/vadc_ch_cfg` all specify SID 7.

| Name | `hw-channel` | `scaling-factor` | First / second tree |
| --- | --- | --- | --- |
| `VBATT` | `8f` | 1:3 | `11614 / 21968` |
| `VBATT_2S` | `8f` | 1:6 | `116dc / 21a30` |
| `VBATT_2S_MID` | `96` | 1:3 | `117a8 / 21afc` |
| `VPH_PWR` | `8e` | 1:3 | `10d64 / 210b8` |
| `BATT_THERM` | `44` | 1:1 | `10fe8 / 2133c` |

`xbl.img` selects `VBATT_2S` or `VBATT` at `4107c–410a4` and divides the
result by 1000 at `410d8–410e4`. The two names share one input. The
midpoint has its own selector. Its wiring and use remain unverified.
`out/power-on/trial5/before-abl.log` records 16 kΩ at `1306`, 7854 mV
and −9925 mA at `1331`, then `BatteryVoltage: 7855` at `318d`. The voltages
fit a two-cell series pack. The log gives no cell split or current calibration.

In `super.img` (H decompressed from `super.img.zst`), `vendor_a` starts at
`1c7300000/179400000`. In extracted `/vendor/build.prop`, both set
`ro.vendor.feature.zte_charger_2s_battery=true` at `5b33/7e75` and
`ro.vendor.feature.zte_feature_charger_adsp=true` at `5aa3/7de5`.
H also carries a `Xiaomi/houji` vendor fingerprint at `2b6`.

## QBG and saved charge data

`out/deepseek-device-20261212-183830/boot.cdc` shows type and subtype
`0d 05` at PPID `074f +4/+5` (file `2c98f`) and `0d 06` at `074e` (`2c84b`).
XBL reads these bytes at `79a88–79aac`. Its dispatch at `79710–7972c` uses
table byte `bbc05` for type `0d` and checks subtype `05` at `797d8–797e8`.
P names `pm_qbg_driver.c` at `2b6f0`. Registration replaces the initial
`4f00` base with the enumerated base (XBL `7b1bc–7b1e0`, P `25af8–25b20`).
The little-endian tables at XBL `ca5d0` and P `31918` agree.

| Quantity | Firmware read for SID 7, base `4f00` | Evidence |
| --- | --- | --- |
| IBAT | Two bytes at `4fc4`. Table `+2c` gives `c0`, plus twice slot 2. External sense selects a runtime multiplier. | XBL `42864–42884`, `411a8–41264`, `7b06c–7b0a4`, `7b118–7b148`. P `15fbc–15fc0`, `258e0–25934`. |
| Power-on open-circuit voltage | Table `+2a` gives `80`. P reads `4f80` and conditionally `4f82`, floors each included value at 3000 mV and sums them when both apply. | P `1616c–16264`, `25874–258c8`, `pon_ocv` strings `294bc–2950b`. |

The `074f` dumps cover `00–1f` and `a0–bf` (file `2c98f, 7a12e, 7a1d0`).
XNU access to `80–83` and `c4–c5`, read side effects and current updates
without ADSP remain unverified. The [older gauge claim](PMIC-ARBITER.md)
for `0060:a0` lacks corroboration. That window reads all zero at `3e381`.
The scan reports zero consistent voltage pairs across 180 peripherals at
`8fbc2`, consistent with [the bring-up record](SM8650-BRINGUP.md).

Q also checks saved SDAM data at `ae14–af3c, af88–afc8` (names at
`1950a–195cf`). Relative offsets `+2f`, `+35`, `+70` and `+37` hold RTC,
cell 0 OCV, optional cell 1 OCV and MSOC. Validation includes an age check.
These fields describe a previous sample.

## Passive boot record

Q's `ChargerPlatform_SaveChargeInfoToSmem` (`160b8`) looks up item **81**
(`51` hex) and can allocate 32 bytes on a miss (`3b30–3c4c`). It sets
version 1 and both SBL fields to −1 on allocation. The 32-bit mV/SOC pairs
are SBL entry `+04/+08`, UEFI entry `+0c/+10` and UEFI exit `+14/+18`
(`3c18–3cc8`, strings `16153, 161b2`). Both UEFI SOC fields can also be
−1 (`35e0–3608`, `36a8–36c0`). Q also copies a flag at `+1c` (`3c44–3c48`).

**Saving is conditional.** In both packages, Q's `TakeAction` dispatch
(`34fc–3528`, table `14e70`) reaches the two direct save calls for actions
3 and 14 (`3728, 38d0`). Q can select 3 when charger firmware loading is
unnecessary (`2514–2564`). On the first query, `QcomChargerApp` (inner FFS
`378658`) branches to cleanup for 3 or 9 (PE `1a1c–1ae0, 20f8–2174`),
skipping `TakeAction` (protocol `+28` at `1e44–1e58`). A later action 3 can
reach the save. The earlier `out/power-on/trial5/before-abl.log:326`
records the load decision. RAM28 has no trace of the action taken.

### RAM28 read count

Both `xbl_config.img` trees in O and H specify SMEM v12, TOC v1 and 12
nonempty private partitions under `/sw/smem`. XBL (`636fc–6373c, 63830–639e8`)
builds 15 TOC entries including the TOC itself, global at index 13 (offset
`1000`, size `b2000`) and a reserved entry. Q maps hosts `fffe/fffe` to
the global heap and walks uncached then cached allocations (`7e94–7ec0`,
`8150–82bc, 8544–8584`). Both `SmemDxe` payloads check the same host pair
and item canary (inner FFS `3505e8`, PE `320c–3228, 3040–304c`). The layout
matches `QcomSmem.c` in `3rds/UniXNU-sheng/package/` and
[houji-lonzzi](official-adsp.md#d94ap-survey).

`D:/UniXNU-NX769J/24A446/hw-ram28/console.log:461–466` shows the private
AP/ADSP scan ending at `19f010` as expected, then `BAT boot rc=-2 reads=76`.
The saved `ram28/development.macho` requests the global pair and item 81
(`bd6194–bd61cc`). With that layout the original reader (`cfc15ed`) takes
18 reads for a missing global partition. Reaching the global item list takes 31
(3 TOC words, 14 host pairs, 3 entry fields, two 5-word partition checks
and one count recheck). **76 = 31 + 15 × 3** fits 15 item headers without
item 81. A synthetic replay reproduced these counts. RAM28 lacks a raw
SMEM dump. The cache split and the reason for the absence remain unknown.

### Survey results

`3rds/nx789j-hakios-ios26/dualboot/uefi/BootManagerLib/` uses the same
layout in `DualBootHandoff.h:172–182` and a UEFI lookup in
`XnuLoader.c:861–882`. NX769J reserves 2 MiB at `81d00000`
([board DTS](../dts/nx769j.dts), lines 62–66). The [RAM survey](../package/battery/adsp/Survey.cpp)
checks global host pair `fffe/fffe` independently of AP/ADSP items 443,
429 and 478–480. [BootBattery](../package/battery/adsp/Survey.h) allows
2048 aligned word reads, including the final 5-word partition recheck
on an item miss. A replay of the 15-header miss now takes 81 reads.
The failure line includes SMEM-relative `global` and `last` offsets and
validated `uncached` and `cached` header counts. For `rc=-2`, `reason`
distinguishes `global-missing`, `item81-missing` and `item81-no-voltage`.
No fallback searches other partitions or addresses.

Success requires version 1, size 32, two matching reads of words 0 through
6, a stable partition header and at least one voltage in 1–12000 mV.
Word 7 stays unread. SOC must be in 0–100% and have a valid voltage at the
same stage. The voltage filter is a sanity check only.
`NX769J BAT boot rc=0` reports SBL entry, UEFI entry and UEFI exit in
order. A missing or implausible value is `-1`. A nonzero return code
means no snapshot. Confirm presence and retention on the handset before
using any pair to compare boot stages. This record never changes EPSS or
publishes charging state.

## Android ADC and charger paths

Decompress the legacy LZ4 ramdisk at `vendor_boot.img+1000`. The offsets
below point to ELF data under `lib/modules/` in the unpacked `newc` archive.
All four match their respective `vendor_dlkm` copies byte for byte.
Instruction offsets are relative to `.text`. Resolve calls with `.rela.text`.

| Module | Archive O/H | `.text` in ELF O/H |
| --- | --- | --- |
| `bcl_soc.ko` | `95c80/95db8` | `1210/1210` |
| `qcom-spmi-adc5-gen3.ko` | `12f0cbc/131dfac` | `14b8/14b8` |
| `qti-glink-adc.ko` | `15f3fb4/161881c` | `1198/1198` |
| `qti_battery_charger.ko` | `16066a0/162af08` | `2368/2408` |

A places the two [BCL banks](official-bcl.md) at `bcl@4700` on PM8550 SID 1
and PM8550B SID 7 (`27cd4, 2940c`). Neither node assigns a cell or defines
a pack multiplier. `bcl-soc` at `294dc` consumes the battery supply's
capacity (`bcl_soc.ko` `2c0, 2d4`).

### Local ADC

The [ownership note](PMIC-OWNERSHIP.md) misses DTBO fragment 10.
`/soc/qcom,spmi@c42d000/qcom,pmk8550@0/vadc@9000` (`315b3e/28f7c3`,
A `2a59c`) exposes ADC5 Gen3 at `9000, 9100` on SID 0. Its 29 channels
omit SID 7 midpoint `796` and battery thermistor `744`.

| ADC input | Selector | Node in A |
| --- | --- | --- |
| `pm8550b_vbat_sns_qbg`, pre-scaling 1:3 | `78f` | `2ab08` |
| PM8550 and PM8550B `vph_pwr` | `18e, 78e` | `2a8d0, 2aab0` |
| PM8550B `chg_temp`, `iin_fb`, `ichg_fb` | `710, 717, 7a1` | `2b1b0, 2b1fc, 2b240` |

The AP tree supplies no per-cell mapping or signed pack-current scale.
The `78f` pre-scaling differs from XBL's `VBATT_2S` on the same input.

In `qcom-spmi-adc5-gen3.ko`, raw and scaled reads both start a conversion
(`23c8, 238c`). The driver
writes seven bytes at `+4f` and triggers at `+e5` (`224, 254`), waits
(`264`) and reads two bytes at `+5c` (`29c`). XBL also writes configuration
and trigger registers (`7aea0–7aef0, 7ad3c–7ad5c`). Result bytes alone
cannot establish channel or freshness.

### Remote measurements

`vendor_boot.img` names `PMIC_RTR_ADSP_APPS` (`8dc134/8f8134`),
`msm/adsp/charger_pd` (`8dc168/8f8168`, property start)
and `qcom,battery_charger` (`8dc19c/8f819c`). Both `modem.img` files specify
instance 74 in `image/battmgr.jsn` (`9b, be`). A's SMB1502 devices `68, 69`
and their input current, charge current and die temperatures are under
`pmic_glink_log` (`2f3f4–2f6c8`). `qti-glink-adc.ko` sends and waits
(`51c, 530`). Both paths require [ADSP transport](official-adsp.md).

The [battery IDs](official-vendor-drivers.md) for capacity, voltage, current
and temperature remain 4, 7, 9 and 12. In `qti_battery_charger.ko`,
`battery_property_id` starts at `.BTF+544` in O and `.BTF+6b0` in H
(`.BTF` at `19a63/1aaa5`).
O ends at `BATT_PROP_MAX = 39`. H adds **`BATT_2S_DETAVBAT` (40)**,
string at `1c9d3`. `battery_2sdetav_show` (`5e70–5ee4`) sends a 24-byte
GET through `pmic_glink_write` (`3f0`) and formats one cached integer.
Its units, polarity and relationship to the two cells remain unverified.

In both `modem.img` FAT filesystems, `image/adsp_dtb.b01` contains a default
FDT at `11c` with `charger_cfg` and `gauge_cfg` at `5924, 5eb8`.
`image/adsp.b20` diagnostics mention `vcell1, vcell2` (`16ba4/16eb4`),
`fg_bq27z561.c` (`51054/55d24`), BQ28Z610 cell data (`52430/571e8`),
SH366003 (`52600/573b8`) and SC8571 ADC enable (`4ecc8/54494`). These
strings establish neither the fitted gauge nor an AP bus address.

### Reference ports under `3rds/`

- `UniXNU-houji-ios27-hannana26/dts/houji.dts:13586–13590` also declares
  `78f` at 1:3. `UniXNU-houji-lonzzi/kernel/overlay/iokit/Kernel/houji-ufs-root/battery/HoujiBattmgr.c:4–7,24–28`
  uses remote GETs.
- `UniXNU-sheng/package/ShengBattmgr.c:17,25–29` requests two gauges via
  board GETs and uses battery ID 13 for temperature. NX769J assigns 13 to
  technology. The NX769J evidence establishes no matching dual-gauge API.
- `nx789j-hakios-ios26/patches/xnu-12377/added/bsd/dev/hakios_dada_gauge.c:2–10,93–95`
  drives GPIOs for Xiaomi dada's I²C gauge at `55`. A disables `i2c@a94000`
  (`4abe8`) and lists no gauge there.
