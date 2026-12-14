# NX769J SCPQ disable status and watchdog timing

**RAM32 shows a disabled charger with valid USB input. The cause is open.**
`sts4=5` sets bits 0 and 2. Within that byte, only bit 0 distinguished
FULLON from DISABLED in the older captures. `wcfg=8065` (`0x1f81`) contains
watchdog settings.
Neither value establishes a bark, a bite or a safety timeout.

## What the handset recorded

Times are device seconds. Count only timestamped rows, excluding console echoes.

- [RAM32](EARLY-CDC.md#d94ap-ram-run-32), `D:/UniXNU-NX769J/24A446/hw-ram32/console.log`
  lines 584, 1018, 1066, 1107, 1152, 1192, 1236 and 1277 cover 36.227921 to
  72.239848. All eight show `raw=29,04,e2,0087 plug=1 sts4=5 wcfg=8065`.
  Phase 7 was present from the first sample. RAM32 did not log `46` or `0f`.
- [RAM31](EARLY-CDC.md#d94ap-ram-run-31), `hw-ram31/console.log:1190,1234`
  bounds a FULLON to DISABLED transition at 49.054597 to 54.179255. Those
  rows lack `sts4` and `wcfg`. Do not merge boots into one timeline.
- In 43 distinct `out/**/boot.cdc` files with `NX769J SPMI p 0726 r 00:`,
  the 86 timestamped rows give the following complete distribution. Read
  bytes `06-07` as a little-endian word. The dumps omit `46` and `94`.

| Rows | `06-07` | Phase | `0a` | `0f` |
| ---: | --- | --- | --- | --- |
| 7 | `1983` | FULLON | `04` | `01` |
| 79 | `0087` | DISABLED | `05` | `01` |

Only `out/deepseek-device-20261212-183830/boot.cdc:2456,6172` spans both
phases (30.815994 to 40.669890). `0a` changed by `01`, while `0f` stayed
`01`. A constant bit cannot separate these two phases. It might describe a
level, a retained event or something else. No clear-on-read behavior, reset
lifetime or event polarity was established.

## Passive diagnostic fields

All addresses and masks below are hex. `0726:46` means SID 7, address `2646`.
The [reader](../package/keys/Scpq.h) keeps the existing `sts4` and `wcfg`
fields in decimal. [The log](../package/keys/Nx769jKeys.cpp) appends four
fields to a successful `SCPQ n=` row.

| Field | Source | Interpretation |
| --- | --- | --- |
| `cmd_en` | `0726:46 & 01` | Charging enable command readback. With phase 7, `1` means enable is still requested. `0` means the request is clear. Neither identifies who changed it. |
| `s0f_b0` | `0726:0f & 01` | Separate status bit returned by two firmware readers. Its watchdog association is tentative. |
| `bark_code` | `0726:95 & 1f` | RAM32 code 31 matches the 32000 ms request. |
| `bite_code` | `(0726:95 >> 5) & 07` | RAM32 code 0. The ADSP 4000 ms request would encode as 7. |

The two new one-byte reads reuse the state APID on each side of the
[QBG sample](official-qbg-validity.md). Each optional value becomes `-1` on
failure or a byte mismatch. Either watchdog byte changing invalidates both
codes. Compare equal sample numbers within one boot. The two passes cannot
exclude a change and reversal between them. An observer read writes an MMIO
command to the arbiter. It issues no PMIC write, timer refresh, charging
command or interrupt acknowledgement.

## Reproduce the firmware trace

O and H denote [Official 9008 and HyperOS4](official-battery-sources.md#inputs-and-offsets).
Re-extract `uefi.img` with `flatten(collect(image))` from
[the UEFI parser](../scripts/extract-uefi-drivers.py). P and Q are the
PmicDxe and QcomChargerDxeLA PE payloads at inner FFS `2090f8` and `145e80`.
Their hashes match the [saved P records](official-qbg-current.md#pe-identity-checks)
under `out/ios27/ram31/` and the following Q records under `out/ios27/ram28/`.
REA `inspect_pe_resources` identifies the files. The instruction traces
below come from separate local disassembly.

| Q record | REA evidence ID |
| --- | --- |
| `O-rea.json` | `ev_6b9fbd884d4cbfcffd8ad914b0f27aada3ae8c68a2644b55ed27faf938def962` |
| `H-rea.json` | `ev_a080afd0d4562d4bfcd58f93eb4257fa2f759158ab3f1713f5078b3527ae39f4` |

P, Q and XBL offsets are file offsets in the PE or `xbl.img`. For ADSP,
read `/image/adsp.*` from each `modem.img` FAT volume. `adsp.mdt` program
headers 17 and 18 give b17 VA `60000000` and b18 VA `60292000/60294000`.
SHA-256 prefixes for b17/b18 are `a678140b981ceded/3e340d15fef89be4` O and
`fd9a9d1ae71e379f/5abdec7012b2ff37` H. LLVM 18 Hexagon v68 disassembly
matches `out/ios27/ram31-current/{O,H}.hex.asm`. **For b17 instructions
from `8ab90` through `cedf0` cited below, add `e10` to O for H.** Other
pairs use O/H order. The cited b18 file offsets are shared.

### Status and enable request

1. The older capture at lines 2376 and 2452 has `0701:05=47` and
   `0725:04-05=02 a8`. ADSP `InitializePeripheralSchgChgr` at `ce8f0`
   indexes b17 table `240774/242adc` by model minus `20` (`cea98-ceabc`).
   Entry `240810/242b78` selects `cec18/cfa28`. It installs the b18 table
   at `7cf8`. The SID comes from descriptor byte 6 (`ceddc-cede8`).
   The masked reader `90c54-90cb4,91118-91128` requests one byte via
   `90aa0`, checks the result and shifts the masked field down.
2. P `22400-22468` selects table `315ca` (XBL `ca00e`). Base `2500` plus
   `100` plus `06` starts a ten-byte read at P `21b34-21b60` and XBL
   `72574-7259c`. P `21bf4-21c54` and XBL `72630-72690` unpack `0a` bits
   0, 1, 2 and 7 into result bytes `+19,+1a,+1b,+1c`. P `21c2c-21c5c`
   and XBL `72668-72698` separately return `0f & 1` at `+20`.
3. `PmSchgChgr_GetChgrStatusR2` (`b04c4,b0544-b054c`) uses slot `+38`,
   b18 `7d30` to `ccad0`. It reads nine bytes from `2606` (`ccb40-ccb4c`),
   excluding `260f`. `ccb70-ccb9c,ccc90-ccca0,cccf4-ccd0c` return phase at
   `+0`, `0a` bits 0, 7 and 1 at `+1,+2,+10`, and bit 2 inside the packed
   byte `+13`. The four direct P calls to `21b00` at `15b9c,17f5c,1eeb8,1f228`
   consume `+0c`, phase, `+07` and phase respectively. No traced consumer
   identifies a disable cause from `0a` bit 0.
4. `PmSchgChgr_GetEnableCharging` (`afe74,afef4-afefc`) uses slot `+34`,
   b18 `7d2c` to `cca20`. `cca80-ccab0` reads `2646` with mask `01`.
   The ADSP `ping_hw` path (`8afe0-8b088,8b10c`) attempts watchdog service,
   then checks successful phase and enable reads via `8ab90` and `afdd0`.
   Its recovery branch requires **phase 7 and enable set**. The observer
   only samples the two inputs to that condition. The
   [UEFI check](official-charger-watchdog.md) is broader. P `1f244-1f258`
   returns true for phases 0, 5, 6 and 7 to Q `cf10-cf44`.
5. Slot `+44`, b18 `7d3c` to `cd6d0`, reads `260f` and returns bit 0 only
   on success (`cd730-cd76c`). It precedes the identified watchdog service
   slot `+48` (`b08fc,b097c-b0980`). The `PmScpqChgr_GetWdogStatus` string
   at `23840e/23a776` has no direct b17 immediate reference in either
   listing. No corresponding `+44` dispatch appeared in the adjacent
   charger wrappers. Table order suggests a watchdog getter. It does not
   establish that a set bit means expiry.

### Which timer is configured?

`wcfg=0x1f81` gives `94=81,95=1f`. P `220c0-22138` masks `94` with `b3`.
P `1f0ec-1f128,22038-220ac` ties bits 0 and 7 to the same watchdog enable
request. Both are set. P `18988-18990,22154-22240` encodes 32000 into the
low five bits of `95` and leaves the upper three outside its mask.

Both `/image/adsp_dtb.b01` files have SHA-256 prefix `8f38e88386a6c601`.
The FDT at `11c`, `/sw/core/pmic/battman/platform_cfg`, supplies
`wd-bark-timer-ms=32000` and `wd-bite-timer-ms=4000` at file offsets
`616c,617c`. ADSP `9b648-9b688` loads fields `+1c,+20`. The QBG path copies
these at `43eac/4452c`, logs their names at `44040/446c0` and passes them
at `31ac8/320b8` through `8aec0-8aef0` to `PmScpqChgr_SetBarkBiteWdCfg`
(`b0b14,b0b98-b0bb8`, slot `+50`, b18 `7d48`).

- `cda1c-cda94` encodes the maximum bark as `24 + (32000 - 18000) / 2000 = 31`
  in decimal. `cda9c-cdadc` leaves bite bits clear below 500 ms. From 500
  through 4000 ms it packs `floor((ms - 500) / 500) << 5`. The instructions
  take the upper word of `(ms - 500) * 0x10624dd3` and mask it with `e0`.
  Both calculations agreed for all 4001 integer inputs from 0 to 4000 ms
  offline. Code 0 alone does not identify a unique delay. `cdc30-cdc7c`
  independently splits `95` with masks `1f` and `e0`. The DT pair would
  produce `ff` in `95`. RAM32 read `1f`. The files and samples cannot
  establish whether ADSP ran this path or when the last refresh occurred.
- The fast-charge safety timer uses `2690` (`b0088,b0108-b0110`, slot `+28`,
  b18 `7d20`, `cc690-cc77c`). This is a configuration path. The separate
  `CHGTIMEOUT` software timer uses context `+374/+378` (`70320/713d0`,
  `70340/713f0`). Its default is 28080000 ms with a possible override
  (`29b2c-29bd4` in both, `ChargeTimeoutTimer` log at `29d08`). The FDT
  also contains `chg-done-timer-ms=28080000` at `610c`. This matches the
  default but does not prove the active setting. The software event is `10` hex
  (`712b4/72364`, `6f374/70424`). Neither path supplies a passive expiry
  indication for the observed transition. A named status consumer or an
  independently timed expiry with matched status samples is still missing.

## D94AP RAM33

[Run 33](EARLY-CDC.md#d94ap-ram-run-33) returned `cmd_en=1`, `sts4=5`,
`bark_code=31` and `bite_code=0` in all eight DISABLED samples with USB
and plug asserted. Sample 7 had `s0f_b0=0` while the other seven had 1.
The command remained asserted throughout the sampled interval. Neither
the timer encoding nor the change at `0f` proves a timeout.
