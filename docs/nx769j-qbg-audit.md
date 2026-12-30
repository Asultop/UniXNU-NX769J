# NX769J battery gauge evidence

The 24A446 Resident power source reports an estimated percentage. Its
[voltage filter](../package/drivers/Nx769jLocalPower.h) uses SID7 BCL.
The R322 log has no fresh pack SOC, calibrated net current or hardware
charge delta. An RTC interval cannot supply any of these missing values.

## Replay

Run from the device repository. Each input group is optional. Pass
`--cdc` once per saved boot. The report goes to standard output.

```sh
python3 -B scripts/nx769j_qbg_audit.py \
    --cdc out/r322-fresh/handset-cdc/cdc.raw \
    --android out/ios27/android-live-20261215 \
    --firmware out/ios27/battery-sources
python3 -B scripts/test_nx769j_qbg_audit.py
```

The tool reads timestamped rows and ignores the plain console echo. A
complete sample needs SID7, SCPQ and QBG with the same `n`. The one-second
join limit rejects split observations between the nominal five-second
polls. It checks the raw BCL and historical OCV conversions, the SCPQ
state bits, the second IBAT marker and forward device time. Paired RTC
and WALL rows are optional. Raw RTC elapsed seconds may differ from the
timer by one second because the RTC drops fractions. The tool never
integrates current across Android CSV files or CDC boots.

## R349 physical Data

The interrupted R349 cooling session retained three separate ranges
under `r349-cooling/handset-cdc`. Join only timestamped SID7, SCPQ and
QBG rows with the same sample number inside each file. Keep gaps 16–30
and 54–60 open. The contiguous-boot audit deliberately rejects such gaps.

| File | SHA-256 prefix | Sample IDs | Maximum log skew |
| --- | --- | --- | ---: |
| cdc.raw | 8fd0acc90ea30fa0 | 1–15 | 630 µs |
| resume.raw | 917cabfdd7a0265e | 31–53 | 609 µs |
| shutdown-resumed.raw | 225aff4c631e4fdb | 61–64 | 599 µs |

The 42 groups contained 3986 mV three times, 3936 mV 38 times and
3886 mV once. The first SCPQ phase was FULLON with recheck set.
The other 41 reported DISABLED. All retained QBG samples had power-on
values 4066 and 3968 mV, mode 00 and IBAT2 8000. The first IBAT code
ranged from c078 to c080. These records contain no live counter, known
current zero point or accumulator duration.

The voltage estimate was 75% at 3936 mV at 56.168311 s. It was 67% at
the same voltage at 205.927572 and 268.099819 s. The local filter can
hold an earlier percentage while the voltage changes. The missing
samples prevent reconstruction of every transition. None of these
percentages can establish a charge delta. All four visible local
publications reported `charging=0`.

## Saved 24A446 observations

These eight `handset-cdc/cdc.raw` captures contain 536 complete samples.
Each has SCPQ phase `DISABLED`, selector 1, QBG mode 00 and second IBAT
8000. The same two power-on OCV values recur throughout each boot.

| Run | Capture SHA-256 prefix | Samples | SID7 range in mV | Power-on OCV in mV | RTC pairs |
| --- | --- | ---: | ---: | --- | ---: |
| r298-power | 92c979292f7f | 73 | 3786–3836 | 3934, 3828 | 9 |
| r299-power | 40cca798a81f | 79 | 3786–3836 | 3929, 3820 | 9 |
| r308-power | d10ee3fc7583 | 45 | 3737–3786 | 3871, 3798 | 6 |
| r316-flow | 47b151a18bf9 | 65 | 3737–3786 | 3875, 3772 | 8 |
| r317-clock | b2ec0c7064f3 | 67 | 3737–3786 | 3859, 3781 | 8 |
| r318-poster | 705cf287dbe8 | 70 | 3687–3786 | 3853, 3775 | 8 |
| r320-clutch | 9cef1f601c16 | 72 | 3687–3786 | 3858, 3767 | 9 |
| r322-fresh | f25544d1fb0c | 65 | 3687–3786 | 3860, 3756 | 8 |

R322 SID7 returned 3687, 3737 and 3786 mV on 10, 50 and 5 polls.
The first and last RTC records span samples 1 through 60. The raw
counter advanced 308 seconds while the timer advanced 308.289648 seconds.
The maximum join span was 1007 µs. This bounds logging skew only.
The first IBAT code ranged from `c075` to `c07f`. Its polarity, zero
point and age remain unresolved. Only the second channel uses the
`8000` sentinel. See [QBG validity](official-qbg-validity.md).

## R326 capture

The R326 capture contains 65 numbered polls. A concurrent display
message interrupted the timestamped SID7 line for sample 32. The
default audit rejects this input. Use `--report-incomplete` to list
the missing fields and exclude the entire group from the power totals.
This mode still rejects a repeated or missing sample ID, a mixed clock
pair, a split time window or an invalid complete group. Never assign
the unprefixed fragment a synthetic time.

The remaining 64 groups all had charger state DISABLED, selector 1
and QBG mode 00. Fifteen SID7 observations were 3687 mV and 49 were
3737 mV. The two power-on values stayed at 3850 and 3747 mV.
The new on-demand cooling pairs are separate from this numbered
series. They provide no charge accumulator or live SOC.

## Android comparison

The three December 15, 2026 survey CSV files match their saved SHA-256
manifest. The [survey](NX769J-ANDROID-HARDWARE-REFERENCE.md) reports
98 rows, all charging with USB online. BCL voltage ranged from 4085 to
4434 mV. None of those levels occurs in the eight Resident logs. Both
BCL current zones stayed at 93 while the battery supply reported
1,405,000 to 2,867,000 µA. The median ratio of pack voltage to BCL was
2.00902. That ratio does not calibrate current or SOC.

At 4185 mV the 25 Android rows span 68% to 80%. At 4235 mV six rows
span the same range. Any rule returning one percentage for that voltage
and charging state must miss at least one observed endpoint by six
percentage points or more. The survey does not support extrapolation to
the lower, disabled-charger range.

In `sample-3.csv`, compare the change in Android's reported
`charge_counter` with the trapezoidal sum of `battery_current_now`.
For each adjacent pair multiply the mean µA by elapsed seconds and
divide by 3600. Recompute using poll end times to check timing sensitivity.

| Rows | Interval in s | Counter change in µAh | Start-time integral in µAh | End-time integral in µAh |
| --- | ---: | ---: | ---: | ---: |
| 1–32 | 187.11 | +190000 | +127796.932 | +127567.897 |
| 20–32 at 100% | 72.08 | +68000 | +46492.861 | +46300.018 |

The full-window counter change exceeds the start-time integral by 48.67%.
The survey sampled sysfs fields sequentially and cannot resolve fluctuations
between polls or identify a correction applied by the gauge. Do not use the
ratio as a gain. The saved `power.txt` reports 1,986,000 µAh remaining and
2,788,000 µAh full at 72%. At 100%, `after-full.txt` reports 3,700,000
and 3,626,000 µAh respectively. A fixed denominator or a direct ratio of
these two fields cannot reproduce both percentages.

## Accumulator and transport

The tool checks the two saved `adsp.b20` hashes and the common
`adsp_dtb.b01` hash before reading firmware diagnostics and the default
tree. These are byte offsets of diagnostic text within the stock (O)
and HyperOS4 (H) b20 files. They describe available firmware logic.
They do not confirm the active hardware gauge or a particular FIFO sample.

| Diagnostic | O | H |
| --- | --- | --- |
| Accumulator properties | `0x2bce8` | `0x2c04c` |
| SDAM FIFO retrieval | `0x2c3fd` | `0x2c761` |
| FIFO index and accumulator channels 0–3 | `0x2173f` | `0x21aa3` |
| SDAM access handshake | `0x21964` | `0x21cc8` |
| Saved data age check | `0x21191` | `0x214f5` |
| FIFO and RTC time correction | `0x21b74` | `0x21ed8` |
| Current sense scaling | `0x21cc8` | `0x2202c` |
| Per-entry corrected duration | `0x222e0` | `0x22644` |
| Two current and voltage channels | `0x2236c` | `0x226d0` |

The default FDT at `0x11c` has `/sw/core/pmic/battman/gauge_cfg`.
It specifies `hpm-fifo-len=29`, `pon-debug-fifo-count=6` and 50,000,000 µs
for both `fvss-vbatt-filt-tau-us` and `fcss-ibatt-filt-tau-us`. These
defaults do not establish sample frequency, FIFO occupancy or ownership.
A trustworthy accumulator delta needs a known generation, sample count,
time base, scaling and polarity. The existing QBG reader exposes none
of the FIFO records. Keep saved MSOC and power-on OCV historical.

NX789J reference `27f726f`, `patches/xnu-12377/added/bsd/dev/redwood_adsp.c`
lines 3982–4005 and 4805 onward, obtains live pack fields from ADSP
Battmgr. Reuse the source distinction. Preserve the NX769J property IDs
in [Battmgr.h](../package/battery/adsp/Battmgr.h).

| Battery GET 0x30 | Capacity | Voltage | Current | Temperature | Counter | Cycles | Design | Full |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| NX789J | 4 | 7 | 9 | 13 | 15 | 16 | 17 | 18 |
| NX769J | 4 | 7 | 9 | 12 | 14 | 15 | 16 | 17 |

Use fresh, successful replies from one verified connection generation
before promoting a pack percentage. Check capacity in hundredths of a
percent against signed pack current, µAh change and charge status over
multiple windows. Keep an explicit estimate or unknown state through
transport gaps, missing fields and unsupported operating ranges.
