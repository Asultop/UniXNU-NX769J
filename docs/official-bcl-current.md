# NX769J BCL current on RAM39

**`raw=00` leaves current unknown.** All 29 [RAM39](EARLY-CDC.md#d94ap-ram-run-39)
reports in `hw-ram39/boot.cdc` show `valid=0 raw=00 scaled_ma=0` after
removing echoes. SID7 met every prerequisite with valid voltage, revision 4,
`param=47 en=80 irq=10`. The RAM39 [worker](../package/cpu/ObserverEpss.cpp) checks
current once per report, about every five seconds. The 2,764 ticks and
`errors=0` describe the voltage and comparator path. [Guard::current](../package/cpu/Bcl.h) clears `raw`
before reading, so a [failed transaction](../package/keys/Nx769jKeys.cpp)
and a successful zero read look identical.

## RAM40 read result

Count only timestamped `BCL current sid=7` rows. `result=skipped` means the
route or guard did not permit a read. `timeout` and `error` come from the
SPMI observer. `zero` and `rejected` mean a completed transaction returned
`00` and `ff` respectively. Only `result=valid` carries a new signed estimate.
All other results keep `valid=0` and the printed scale is a placeholder.
The worker never replaces a missing sample with a previous reading. The
voltage guard and independent trip logic do not consume current.

## One current register

[Stock DTB 2 and DTBO 16](official-board-hardware.md#inputs-and-identification)
match the saved ABL tree for both `qcom,bcl-v5` nodes at `4700` (fragments
2 and 4). Only SID7 (PPID `0747`) has IBAT consumers. Fragment 5's `pm8550b-ibat-lvl0`
and `-lvl1` share phandle `0c` (DTBO `313b56`, `313c0e`). IDs 0 and 1 set
separate trips at 10000 and 11500 mA but share `bcl_read_ibat` (`360-38c`,
`3d4-3f0`). IRQ and level callbacks reuse it at `1198` and `1350`.

| SID7 address (hex) | Stock `bcl_pmic5.ko` behavior (`.text` offsets in hex) |
| --- | --- |
| `4786` | Sole IBAT read (`b8c-b90`). Errors propagate. `sxtb` sign-extends one byte. `00` returns the sensor's cached `last_val` with success (`b94-bac`, `be8-bf8`, `ccc`). No ready check, retry or second byte. |
| `4701`, `4700`, `470e`, `470f` | Probe reads major, minor, parameter 1 and `bcl_type` (`1fc-294`). `470e[0]` gates VBAT registration on major 4. Only older revisions check `4772` (`2b0-2ec`). |
| `4708`, `4776` | Bits 0-2 report comparator levels (`12ec-1338`). VBAT uses `7f` for a missing sample (`890-8b8`). Neither validates IBAT. |
| `4746`, `474b`, `474d` | The two write sites enable the monitor with `80` (`460`) and program trips (`e0c-eb4`). `470e[2]` selects `474d` over `474c` for trip 1. It never gates the current read. |

Both nodes have `qcom,pmic7-threshold` and lack the [QG, CCM and NVMEM overrides](official-bcl.md#current-channel).
For nonzero codes Android computes `trunc_zero(s8(raw) * 10 * 93753 / 10000)`
mA (`bfc-c2c`, `c88-c98`). `10`, `f0`, `7f`, `80` and `ff` give +1500,
-1500, +11906, -12000 and -93 mA respectively. RAM39 rejects `ff`
defensively. Physical charge and discharge polarity remains unverified.

## Separate ADC enable

The module has no separate IBAT enable operation. The stock `xbl.img`
`PSI2` table (`db828`) specifies the following SID7 settings. The code at
`849dc-84a0c`, `84a88-84aec` and `6f318-6f368` issues one-byte writes.

| XBL file offsets (hex) | SID7 boot settings (hex) |
| --- | --- |
| `dcd98` | `4772=01` |
| `dcda8-dcdc0` | `4781=80`, `4782=0d`, `4783=00`, `4784=08` |
| `dce60` | `4746=80` |

Qualcomm's February 2026 `qcom-bcl-hwmon` proposal (patch 2/4) checks
`470e[1]` for PM8550B (`pm8550b_data`). That bit is set in SID7 `47` and
clear in SID1 `30`. Its older BCL v1/v2 maps check `4782[0]` (`IADC_CONV_REQ`).
The stock module checks neither bit for IBAT. A dedicated enable at
`4781[7]` or `4782[0]` and continued conversion under XNU remain unverified.
Saved SPMI dumps cover only `00-1f` and `a0-bf` on this peripheral.

## Read-only next steps

1. Log the timestamp and `4786` outcome separately for skipped, timeout,
   error, successful zero and nonzero reads. Space reads apart. Qualcomm's
   `bcl_curr_input_read` warns of zeros on consecutive reads. If successful
   zeros persist, compare `4781-4784` with XBL only after confirming read
   safety. Avoid writes, conversion requests and cached substitutions.
2. Correlate [QBG](official-qbg-validity.md#vendor-adsp-trace) by timestamp.
   SID7 `4fc4-4fc5` and `4fc6-4fc7` are signed little-endian words. Only
   the second has the `8000` exclusion. RAM39's 29 samples show `c078-c07e`
   and `8000` respectively, with `4f44=00` and [selector 1](official-qbg-current.md#selector-evidence)
   at SID0 `86bf`. Keep both raw until an independent reference establishes
   scale, polarity and freshness.
   Keep current out of CPU votes and stop decisions.
3. Exclude [ADC5](official-battery-sources.md#local-adc) selectors `717`
   (input) and `7a1` (charge) from passive sampling. The driver writes
   `+4f` and `+e5` before reading `+5c`. [Battery current](official-vendor-drivers.md#battery-properties-and-units)
   IDs 9 (now) and 27 (average) and USB current ID 3 use GLINK or cached data.
   USB ID 5 is a limit. `bcl_soc.ko` reads capacity (`2c0-2ec`).

## Evidence boundary

Offline only. `D:/FastBOOT/NX769J/Official/9008/vendor_boot.img` contains
`lib/modules/bcl_pmic5.ko` at decoded newc offset `8d3b0`. All 34,888 bytes
match `out/ios27/ram39/rea/Obcl_pmic5.ko` and the [recorded SHA-256](official-bcl.md#firmware-evidence).
REA's ELF provider requires Linux x64. The Windows check used the saved
AArch64 disassembly, ELF relocations (10 read sites, 2 write sites) and BTF.
