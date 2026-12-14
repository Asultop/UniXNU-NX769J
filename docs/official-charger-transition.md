# NX769J FULLON to DISABLED transition

**RAM34 brackets the phase change between 56.263944 and 61.392318 device
seconds. Its cause remains open.** The charger command stayed set. Neither
USB suspend nor the tested BATIF flags appeared. Both firmware releases
have a 60-second USB power-limit timer. Its handler stops the timer and
updates current policy. It supplies no direct evidence of a charger shutdown.
A 32-second watchdog interval also fits the observations. The last service
time and an unambiguous expiry indication are missing.

## Timing on the handset

Use timestamped rows in `D:/UniXNU-NX769J/24A446/hw-ram*/console.log` and
ignore the untimestamped echoes. The first `vm_cache_geometry_colors` row
at line 12 provides a common reference in seconds. `ExitBootServices` at
line 2 has no timestamp. Neither line identifies a charger watchdog service.

| Run | Line 12 | Last FULLON, n=6 | First DISABLED, n=7 | Elapsed since line 12 | Line 12 plus 32 s |
| --- | ---: | --- | --- | --- | ---: |
| RAM31 | 21.221504 | 49.054597 (1190) | 54.179255 (1234) | 27.833093 to 32.957751 | 53.221504 |
| RAM34 | 28.425082 | 56.263944 (1267) | 61.392318 (1323) | 27.838862 to 32.967236 | 60.425082 |

The sample cadence is similar in both runs. RAM34 leaves a 5.128374-second
window, 25.760915 to 30.889289 seconds after sample 1. The logs cannot
resolve the exact instant. RAM32 and RAM33 already showed DISABLED at their
first samples (36.227921 and 36.320501). The [earlier survey](official-charger-watchdog.md#evidence-from-both-releases)
brackets the change at 30.815994 to 40.669890 seconds. A fixed cutoff at
device second 60 does not explain these observations.

[RAM34](official-charger-inhibit.md#d94ap-ram34) lines 595, 1043, 1104,
1156, 1215 and 1267 show `check=1 raw=29,04,e2,1983` and `sts4=4`. Lines
1323 and 1376 show `check=0 raw=29,04,e2,0087` and `sts4=5`. All eight have
`usb=1 dc=0 path=usb sel=1 plug=1 wcfg=8065 cmd_en=1 s0f_b0=1 us=0 bt=0`.
`sts4` bit 0 tracks phase here. In RAM33 `s0f_b0` changed twice with no
sampled phase change. Neither bit has a verified expiry interpretation.
The paired QBG rows have `mode=00 ibat2=8000 present2=0`. These samples
cannot establish cell current or charging recovery. All 12 ADSP link rows
(lines 461 to 1877) have `rx=0,0,0 slave=0`. They give no evidence that
the battery manager ran or serviced the watchdog.

## What the firmware timers do

O and H denote [Official 9008 and HyperOS4](official-battery-sources.md#inputs-and-offsets).
Fresh extraction from both `uefi.img` and `modem.img` files matched the
[saved images and segment layout](official-charger-status.md#reproduce-the-firmware-trace).
The four REA `inspect_pe_resources` records for PmicDxe and QcomChargerDxeLA
verify PE identity. The traces use local PE disassembly and the b17 LLVM
listings in `out/ios27/ram31-current/{O,H}.hex.asm`. File offsets are hex.
For b17 instructions from `8ad80` through `d33f8`, add `e10` to a single O
offset for H. Other pairs use O/H order. The b18 offsets are shared.

### USB power limit

The string `USB in 60s, LimitPowerTimer Stop!` belongs to the external gauge
path `battmngr_plat_scpqchg2s_extfg_r1_limit_charge_power`. RAM34 provides no
record of this path or a timestamp for its USB event.

1. b17 `54a94/553e4` stores 60000 ms at context `+518`. The code at
   `58024-58040/58974-58990` creates timer `+514` for event `01000000`.
   The USB path starts it at `58754-58760/590a4-590b0` and clears the count
   and flag at `58808-58818/59158-59168`.
2. `6fcb4-6fcf8/70d64-70da8` dispatches `BATTMNGR_LIMIT_CHARGE_POWER_EVENT`
   to `62b90/635f0`. The handler increments the count, sets the flag, calls
   timer stop at `62c70/636d0` and references the message at `62cec/6374c`.
   After a successful stop, `62e2c-62e54/6388c-638b4` restarts the timer
   only when the count is one. No direct charge-disable command appears here.
3. `calculate_fcc_mA` uses the count for charge current limits at O
   `60da8,60e10,6129c,61304` and H `61768,617d0,61cec,61d54`.
   `sc_mcp_sub_cp_charging_main` at `16b170-16b1b4/186d38-186d7c` uses the
   flag to change an adjustment multiplier from 100 to 40 (decimal).

### Charger watchdog

Both [boot configurations](official-charger-watchdog.md) leave the watchdog
enabled (`EnableChargerWdog = 2`). PmicDxe `18988` requests 32000 ms.
RAM34 `wcfg=8065` (`1f81`) matches enable bits and bark code 31. Bite code
0 has no unique delay. The ADSP DT's 32000/4000 ms request would produce
`ff` at `0726:95`. RAM34 read `1f`. The [timer encoding](official-charger-status.md#which-timer-is-configured)
also distinguishes the separate software `CHGTIMEOUT` default of 28080000 ms.

QcomChargerDxeLA `cf04-cf44` uses the PmicDxe phase test at `1f228-1f258`
before reporting a *possible* bite. ADSP `ping_hw` attempts service at
`8b008` before reading phase and enable. Its recovery condition at
`8b050-8b068` includes phase 7 with the command set. The [slot at b18
`7d3c`](official-charger-status.md#status-and-enable-request) reads
`260f & 1` at `cd730-cd764`. Neither listing has a direct immediate
reference to `PmScpqChgr_GetWdogStatus`. The meaning of a set bit remains
unverified. RAM35 keeps the raw `s0f_b0` label.

## RAM35 read-only fields

Compare consecutive [SCPQ rows](../package/keys/Nx769jKeys.cpp) in one boot.
All four fields are decimal. Addresses below use SID 7 and hex offsets.

| Field | Source | Interpretation |
| --- | --- | --- |
| `ft` | `0726:90 & 0b` | Fast-charge safety timer configuration. Values 0 through 3 have enable clear. Values 8 through 11 have enable set and bits 1:0 select the period. No expiry or elapsed time is encoded here. |
| `icl` | `0727:10` bit 6 | Real-time input current limiting. A set bit gives no current magnitude. |
| `ra` | `072c:08` bit 6 | Regulation active, valid only with a reported temperature range. |
| `ts` | `072c:08` bits 5:1 | Highest set bit number, 5 through 1. No set range makes both `ra` and `ts` unknown. The code gives no temperature in degrees. |

The 43 distinct `boot.cdc` files indexed in `out/ios27/ram33-charger/rows.txt`
contain 86 ordered surveys with model `47`. All 7 FULLON and 79 DISABLED
surveys had `0727:10=c0` and `072c:08=02`, hence `icl=1 ra=0 ts=1` in both
phases. None sampled `0726:90`. RAM34 did not record these four fields.
A change near the transition can identify a coincident limit or regulation
change. A steady value cannot exclude a brief event between reads.

### Model 47 dispatch and register evidence

| Field | b17 model entry O/H | b17 initializer O/H | b18 slot | b17 target O/H |
| --- | --- | --- | --- | --- |
| `ft` | `240810/242b78` | `cec18/cfa28` | `7cf8+28=7d20` | `cc690/cd4a0` |
| `icl` | `23fc3c/241fa4` | `c32fc/c410c` | `761c+24=7640` | `c2160/c2f70` |
| `ra ts` | `240c60/242fc8` | `d3310/d4120` | `7f5c+30=7f8c` | `d1860/d2670` |

- `31ad8-31ae0/320c8-320d0` and `554b4-554c0/55e04-55e10` pass a clear
  flag to `8ad80`. This selects code 4 at `8adec-8adfc,8aeb0-8aeb8` for
  `PmSchgChgr_SetFastChargeSafetyTimerCfg` (`b0088,b0108-b0110`). Code 4
  clears bit 3 at `cc6ec-cc71c`. Codes 0 through 3 select `08 | code` under
  mask `0b` at `cc728-cc758`. The firmware update first reads the full byte
  through `90c20` at `91180-91194`. RAM35 observes only that byte. Whether
  either firmware configuration path ran on the handset remains unknown.
- QBG `3bc00,3bca4/3c280,3c324` and external gauge `5b4b8,5b55c/5be08,5beac`
  identify input current limiting. `8b984-8b988` requests selector 5 from
  `PmSchgDcdc_GetIntRtSts` (`a95cc,a964c-a9658`). Table `23fb2c/241e94`
  selects `c2208/c3018` and mask `40` for `2710` at `c227c-c2280`.
- QBG `418e4,4198c/41f64,4200c` and external gauge `5e210,5e2b8/5eb60,5ec08`
  name `reg_active_status` and `temp_status`. `8b91c` calls
  `PmSchgMisc_GetTempRangeStatus` (`b1668,b16e8-b16f4`). `d18d4-d18e0`
  reads `2c08`. `d1908-d19c8` tests bit 6 and then bits 5 through 1 in
  order, returning error `201` if no range is set.

## Sampling and validation

The [reader](../package/keys/Scpq.h) adds up to five observer requests on
each side of one QBG transaction. Only `misc` needs a new route. Each pass
checks `0727:04-05=02 aa` and `072c:04-05=02 af` before the corresponding
status read. Missing or wrong IDs skip that read. An optional read failure
or a full-byte mismatch sets only the affected fields to `-1`. A change to
phase word, path, DC or USB still rejects the pair. The eight-sample cap
and BCL policy are unchanged. No PMIC write, ADC trigger, interrupt clear,
watchdog service or charger restart occurs.

To fit the 160-byte CDC suffix, the log keeps `wcfg` and omits two redundant
fields. For `wcfg >= 0`, recover `bark_code = (wcfg >> 8) & 31` and
`bite_code = (wcfg >> 13) & 7`. When `wcfg=-1` both codes are unknown.

Run `python -B -m unittest discover -s scripts -p test_nx769j_qbg.py -v`.
The [C++ tests](../package/keys/tests/Scpq.cpp) cover all 256 byte patterns,
identity checks, failures and changes on either side of the pair. The
[CDC tests](../scripts/test_nx769j_qbg.py) include the longest suffix and
both log formats. A separate host replay of the route loop and reporting
code with mock reads passed 266 streams of eight pairs. The parser accepted
4522 distinct rows with echoes in 19-byte chunks and raised no BCL events.
These are host checks. RAM35 hardware behavior is unverified.

## RAM35 device result

[Run 35](EARLY-CDC.md#d94ap-ram-run-35) resolved DCDC APID 507 and MISC
APID 512. All eight samples showed `state=DISABLED cmd_en=1 us=0 bt=0
ft=9 icl=1 ra=0 ts=1`. The input current limit flag was set even in the
first sample. There was no enabled sample in this run to compare against.
The observations do not establish why charging stopped.
