# NX769J power in 9008

**Neither package exposes a standard read-only power query in the Firehose
command table.** Enumeration and an ACK cannot confirm input power, battery
current or charging. The loaders contain low-voltage recovery and shutdown
code. Whether protection runs while the phone waits in 9008 remains unknown.
The packages do not establish the ROM's pre-programmer Sahara behavior.

## Firehose

Under `D:/FastBOOT/NX769J/`, `Official/9008/` and `HyperOS4/Firmware/Firmware/`
contain identical `prog_ufs_firehose_sm8650_ddr.elf` files (1,553,396 bytes,
SHA-256 `01e4f38fd9ffff2056baffde8123ebe966feb6279f2be71bf831729ba66954d9`).
Offsets are hexadecimal from the start of each file. The programmer contains
separate AArch64 ELFs for early boot (`2f574`) and Firehose (`10d154`).

The dispatcher (`117c10-117c98`) and supported-functions log (`117e00-117e58`)
walk 16 entries of 16 bytes each at `14c6ac`. `nop` reports
build, chip and function information. `configure` returns transport settings.
`getstorageinfo` describes storage. `power` requests reset or shutdown
(`11684c-116974`). None reports VBUS, VBAT, IBAT, charge state or SOC.

The USB and storage code contains three misleading diagnostics.

- The USB enumeration test at `12baf0` calls `13dd8c`, which always returns 1.
  This bypasses the `Pmic_error_or_VBUS_LOW` branch.
- The USB wait loop compares against 6860 (`13ff78`, `13ffb0-13ffec`). Both
  the voltage and status helpers (`10e914`, `10e918`) branch to `10e91c`,
  which returns zero without filling either output. This comparison cannot
  establish a measured voltage or a working 6860 mV cutoff.
- The UFS battery helper (`14184c` to `141870`) returns 3. The caller skips
  the low-battery Gear 1 comparison (`1356ec-135730`).

## Early boot

The programmer's FDT at `163bf4` differs from both `xbl_config.img` trees
at `cb18` and `1353c`. Corresponding trees match across packages. Values
below come from `/sw/pmic/pm/charger`. Both paths specify `batt-2s-option = 1`.

| Property | Programmer | Both XBL trees |
| --- | ---: | ---: |
| `uv-oc-2s-threshold` | 5800 | 5800 |
| `loader-dbc-threshold` | 3000 | 2800 |
| `dbc-sdp-thd-inc` | 100 | 100 |
| `core-dbc-threshold` | 3300 | 3000 |
| `ibat-via-ext-sense` | 0 | 1 |

Paired offsets below refer to the programmer and `xbl.img`, respectively.
`sbl1_hw_pre_ddr_init` calls the PMIC service at `3a378-3a37c`. Its callback
(table slots `c880c / c780c`) conditionally enters charger initialization.
`VBAT`/`IBAT` and `CHG_STS` are boot log formats (`b79bb`, `b7aee` in the
programmer). No Firehose reply was found for them.

With 2S selected, VBAT below **5800 mV** enters recovery
(`42e04-42e78 / 42e98-42f18`).
Recovery failure can call shutdown (`4316c-43184 / 4321c-43234`).

The loader loop selects the loader threshold (`3d578` returns 1), optionally
adds 100 mV, then doubles the result for 2S. The voltage test requires more
than 6000 or 6200 mV in the programmer and 5600 or 5800 mV in XBL
(`42894-42940 / 427e0-42890`).
These conditional boot checks cannot establish the live PMIC cutoff.
`pon/uvlo-config/config-value = 0` skips the override at `3ec48` in both.
The [earlier UVLO event](official-reset-evidence.md) and [BCL trial limits](official-bcl.md)
cannot establish charging in 9008.

Both `uefi.img` files carry the same `QcomChargerCfg.cfg` (inner FFS `31d328`).
`SWFlashMinBattVoltageMv = 3400` and `EmergencyShutdownVbatt2s = 4000` (lines
70 and 142) belong to UEFI. `QcomChargerDxeLA` selects the emergency key at
`4544-4568` and `4e74-4eac`. Neither value establishes a 9008 threshold.

## Method and limits

REA 6.4.0 rejected the outer ELF architecture on this Windows host. The
[REA PE records](official-battery-sources.md#inputs-and-offsets) identify the
charger drivers only. I mapped each nested ELF by load segment, traced the
AArch64 references with Capstone and `out/ios27/battery-sources/xa.py`, and
parsed the FDTs and nested UEFI volumes with the board scripts. No device
connection, protocol traffic or runtime measurement was involved.
