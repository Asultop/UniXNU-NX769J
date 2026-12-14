# NX769J USBIN faults and the disabled charger

**USBIN fault bits were clear in both phases.** Across 43 distinct `boot.cdc`
captures, all 7 FULLON and 79 DISABLED surveys had `0729:10=11` (hex).
Plug-in was set. Collapse, undervoltage and overvoltage were clear.
Both [input limits](official-input-current.md) were 500 mA in both phases.
These limits give no measurement of input or battery current.

Only `out/deepseek-device-20261212-183830/boot.cdc` spans the change.
Compare lines 2456, 2460, 2468 and 2470 with 6172, 6176, 6184 and 6186.
The peripherals were read in sequence. A transient can fall between reads.

In `D:/UniXNU-NX769J/24A446/hw-ram38/console.log` lines 597 to 1434,
all eight pairs have `DISABLED cmd_en=1`, `us=0 bt=0 ft=9 icl=1 ra=0 ts=1`,
500 mA limits and `missing=0`. RAM38 did not sample `0729:10`. The second
[QBG slot](official-qbg-validity.md) reported `8000` throughout. The 12 ADSP
link rows show `rx=0,0,0 slave=0` and give no evidence of charger service.

## USBIN real-time status

Match `NX769J SCPQ usbin` to the status and input rows by `n` within one
boot. `rt` is decimal. The saved `0x11` would print as `17`. The upper
nibble is uninterpreted. The table uses hex masks and ADSP b17 offsets.

| Field | Snapshot method | Mask | Test and identifying use |
| --- | --- | --- | --- |
| `plug` | `usbinPlugged()` | `01` | `17dc54-17dc60` returns bit 0. `1730ec-1730f0` passes the output at frame offset `-b` through slot `44`. `1733f8-173414` logs it as `bPlugIn`. |
| `collapse` | `usbinCollapse()` | `02` | `17efc0-17efc8` gates the AICL threshold query and USBIN collapse log at `17f068`. |
| `uv` | `usbinUndervoltage()` | `04` | `17ed8c-17ed94` gates the QC status read and UV log at `17ee38`. |
| `ov` | `usbinOvervoltage()` | `08` | `17ef1c-17ef24` gates the USBIN OV log at `17efa0`. |

The [reader](../package/keys/Scpq.h) checks `0729:04-05=02 ac` before
reading one byte at `10` on each side of QBG. This adds at most four reads.
A missing route, wrong ID, failed read or any byte change makes `usbinRt`
and all four flags `-1`.
This preserves the separate Type-C `plug` and `usb` readings. The added
reads never touch interrupt latches, clear registers or charger controls.

## Stock trace

Use `D:/FastBOOT/NX769J/Official/9008/`. Offsets are hex from each extracted
file. Read `/image/adsp.*` from the `modem.img` FAT and use `adsp.mdt` for
segment VAs. P and Q are PE payloads from the decompressed `uefi.img` FFS.
The [P](official-charger-inhibit.md) and [Q](official-charger-status.md) REA
records confirm PE identity. LLVM and Capstone supply the instruction traces.

| File | VA or inner FFS | SHA-256 |
| --- | --- | --- |
| `modem.img` | FAT | `e5df2e61032a14629a30b3a318187deaaeb1d5f93a7373efcad802655469e16d` |
| `adsp.b17` | `60000000` | `a678140b981ceded79d5f0206dc41942346d2530b949ff4537f857d1968cb31b` |
| `adsp.b18` | `60292000` | `3e340d15fef89be4e13add489a706e0317257f0c241a0c6006ca9ed0230494a7` |
| `uefi.img` | Firmware volume | `a22f44633ce6e861e650fdc745fead1b2e50120c12e889d506d022f6ce84bd53` |
| P `PmicDxe` | `2090f8` | `72f779625554bdf4ad3903cd94ca3da77bc37fd5cffc8986e0e4136bd97111e0` |
| Q `QcomChargerDxeLA` | `145e80` | `842a4ef5b1146e42dca2a97ed3e34449789f83ef40260351236b3824bd140192` |

- b17 `30844-30850` and `55030-5503c` pass SID 7 to `1769a0`. The USB
  initializer installs `17dbf0` and `17ed20` in slots `44` and `48` at
  `17f1a4,17f1b4`. Both read `2910` through `189e10`. The SPMI path at
  `189e94-189ea8,18a01c-18a030` passes the SID at context `+5` and length
  one to `90aa0`. `usb_handle_usbin_fault` tests the same byte three times.
- Independently, `PmSchgUsb_GetIrqStatus` dispatches slot zero at `ae7d4`.
  Model `47` selects `ca46c` via `24054c + 4*(47-20)`. b18 `7ad4` points
  to `c9480`. Status type zero selects `2910` at `c9540`. Table `240520`
  maps selectors `0,2,3,4` to masks `02,04,08,01` at `c959c-c95c0`.
  P `22438-22440,1ee50-1ee68,22b24-22b78` also reads bit 0 using table
  `31644` and address `2500 + 400 + 10`.

## What the other flags establish

- **Watchdog.** The DSP plug getter has a side effect. When bit 0 is set,
  `17dc70-17dc98` attempts to clear SID 7 `2694` through `91140,91200`.
  The getter returns the read status at `17dca0`. `SetWdogConfig` can
  change the byte again (`8af28,b0de0,cdd44`). RAM34 retained `wcfg=8065`
  (`1f81`) across the [transition](official-charger-transition.md). There
  is no evidence this getter ran. DSP `8b04c-8b088` tests phase 7 with the
  command set for recovery. Q `cf1c-cf5c` uses a broader test for a
  [possible bite](official-charger-watchdog.md). Neither proves expiry or
  explains `sts4` bit 0.
- **Timer and inhibit.** `ft=9` is enable plus period code 1. On the enabled
  path `8ae04-8aeac`, the firmware divides the unsigned argument by 60000
  then 192 (decimal). A quotient of 2 selects code 1. Both direct callers
  `31ae0,554c0` pass enable clear. The setter `cc6e8-cc758` provides no
  expiry flag or measured duration.
  The four `SW_INHIBIT` messages (`3ec3c,5c348,5c6f0,6505c`) follow the
  wireless call `PmWls_SetWlsEnCfg` at `b78c0`. They cannot identify a USB
  disable cause. Phase 0 is INHIBIT and 7 is DISABLED.
- **Temperature.** `d18d4-d19c8` yields `ts=1 ra=0` for `072c:08=02`.
  Both charging checks (`41860-42248`, `5e1b0-5e4a4`) test read success and
  use the returned values only for logging. The range gives no degrees or
  battery temperature. [BATIF](official-charger-inhibit.md) is separate.
  Q `9430-947c` tests output bytes 2 and 0. For the protocol at GUID
  Q `1d0d8` = P `2c158`, Q `c7a8-c83c` starts with zeroes and calls slot
  `148` when selected. P `312b8+148` points to `1f4bc-1f4c0`, which returns
  success without filling the flags. Q still compares battery temperature
  with operational limits at `9484-94a0` and has a separate TSENS path at
  `92c8,c680-c6a8`.

## Offline checks

Run `python -B -m unittest discover -s scripts -p test_nx769j_qbg.py -v`.
The [fixture](../package/keys/tests/Scpq.cpp) covers all 256 bytes, wrong
IDs, failures on either pass and changes outside the decoded bits. Local
`out/ios27/ram39-scpq/` contains the identities, disassembly checks and
86-survey replay. Replay supplies each saved survey twice to the reader.
It cannot test live timing or establish why charging stopped.
