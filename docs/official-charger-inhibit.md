# NX769J charger input suspend and battery temperature flags

**RAM33 had a charging request and no USB input suspend indication in all
eight samples. The cause of phase 7 remains open.** The factory QBG code
checks battery temperature flags when it evaluates this phase. RAM34 adds
that observation to the read-only sampler. Phase 7 is `DISABLED`. The
firmware calls phase 0 `INHIBIT`.

## Reading a RAM34 sample

The [kernel log](../package/keys/Nx769jKeys.cpp) adds `batif` to the route
line and appends `us` and `bt` to each successful `SCPQ n=` line. Keep the
[existing command and watchdog fields](official-charger-status.md). Match
samples by number within a single boot.

| Field | Meaning when `state=DISABLED cmd_en=1` |
| --- | --- |
| `us=1` | The DC-DC power path reports USB input suspend. Check this separately from USB validity and source selection. |
| `us=0` | The suspend bit was clear on both reads. Input current and available power remain unknown. |
| `bt=1` or `2` | The BATIF code meets the battery temperature flag test in the factory QBG thermal branch described below. Check whether it precedes the phase change. |
| `bt=3` or `4` | These flags do not satisfy the test for codes 1 and 2. |
| `bt=0` | None of the four tested flags was set. Other thermal checks and the freshness of BATIF data remain unresolved. |
| `bt=-1` | BATIF route, identity or data unavailable, or the full status byte changed between reads. |

`bt` is a priority code. It supplies no temperature in degrees. Even a stable
`us=0 bt=0` cannot establish watchdog expiry. A transition with a matching
fault indication or an independently timed expiry is still needed. The
[power firmware comparison](official-power-firmware.md) gives no charger
stop reason from a CPU frequency request or a rail configuration.

## Saved device observations

Count timestamped lines only. [RAM33](EARLY-CDC.md#d94ap-ram-run-33)
`D:/UniXNU-NX769J/24A446/hw-ram33/console.log` lines 589, 1001, 1070,
1125, 1181, 1233, 1289 and 1342 span 36.320501 to 72.321688 device seconds.
All eight report `raw=29,04,e2,0087`, `cmd_en=1`, `sts4=5` and `wcfg=8065`.
`s0f_b0` fell to 0 at sample 7 and returned to 1 at sample 8 without an
observed phase change. The third raw byte gives `e2 & 08 = 0`. It also
stayed `e2` across the [RAM31](EARLY-CDC.md#d94ap-ram-run-31) transition.
Neither boot recorded `0728:0d` in its SCPQ rows.

The 43 distinct `boot.cdc` files indexed by `out/ios27/ram33-charger/rows.txt`
contain two ordered surveys each. Match `0701`, `0725`, `0726`, `0727` and
`0728` at offset `00` by survey within each file. The model byte is `47`
and `0728:04-05` is `02 ab` throughout. Values below are hex.

| Surveys | `0726:06-07` word | `0727:0b` | `0728:0d` | `0726:0c` and `0e` |
| ---: | --- | --- | --- | --- |
| 7 | `1983` FULLON | `e2` | `00` | `1e` each |
| 79 | `0087` DISABLED | `e2` | `00` | `00` each |

Only `out/deepseek-device-20261212-183830/boot.cdc` spans both phases
(lines 2456, 2460, 2464 and 6172, 6176, 6180). The surveys read peripherals
sequentially. Neither suspend nor the BATIF flags separated the phases in
these captures. The two changing bytes track phase here. No traced decision
identifies them as a cause, so the sampler leaves them out.

## Factory readers and consumers

O and H are [Official 9008 and HyperOS4](official-battery-sources.md#inputs-and-offsets).
Fresh extraction from both `uefi.img` files matched the saved PmicDxe
payloads and REA `inspect_pe_resources` records in `out/ios27/ram31/`.
These IDs establish PE identity only.

| Record | Evidence ID |
| --- | --- |
| `OPmicDxe.json` | `ev_a1b8aaf8b35229fccd2ffebe8eb914b3ba0f2349e846b1effcbe76fab9a74c09` |
| `HPmicDxe.json` | `ev_f15f42cf0c15701f146ded16a3f014c2d30eb5d733686a605a910aef4bc30341` |

Use the [segment identities and layout](official-charger-status.md#reproduce-the-firmware-trace)
from both `modem.img` files and the saved LLVM listings in
`out/ios27/ram31-current/`. Offsets are hexadecimal file offsets. For b17
instructions below, add `e10` to O for H in the low-level routines from
`8ac10` through `d5018`. The b18 offsets are identical. The platform code
below uses explicit O/H pairs. Static calls establish firmware behavior
under the stated conditions. The active platform path on RAM33 is unknown.

### USB suspend

PmicDxe table `315e4` and XBL table `ca028` select `2500 + 200 + 0b`.
PmicDxe `22a40-22ab0` and XBL `730c0-73128` pack input bit 3 into output
bit 4. The following firmware path names the input bit.

1. `get_chg_cable_suspend_state` at b17 `8ac10` passes selectors 6 and 8
   to `PmSchgDcdc_GetPowerPathStatus` (`8ac30-8ac90`, `a938c`, `a940c-a9418`).
   The log at `8ad1c-8ad44` identifies the first output as `usbin_suspend`
   and the second as `wlsin_suspend`.
2. Model `47` selects `c32fc` through b17 entry `23fc3c/241fa4`.
   The table at b18 `761c` has slot `+20` at `763c` pointing to `c1520`.
   The little-endian mask bytes at `c1540-c1558` are
   `80 03 00 00 20 00 08 40 04`. Selector 6 uses `08` on `270b`
   (`c15dc-c15f8`). The masked reader at `90c20` checks the one-byte read
   and shifts the selected bit down. `us` uses the existing `0727:0b`
   path byte without another SPMI transaction.

### Battery temperature

1. `PmSchgBatif_GetBattTempStatus` (`b2544`, `b25b8-b25c0`) calls slot
   `+20`. Model `47` selects `d4f30` through b17 entry `240eb0/243218`.
   The SID comes from descriptor byte 6 (`d500c-d5018`). Slot `816c` in
   b18 table `814c` points to `d4210`. It reads `280d` with mask `3f`
   through `90c20` and checks success (`d4264-d42a4`).
2. `d42a4-d4314` expands bits `0,5,1,4,2,3` into six bytes. The wrapper
   at `8b9b0-8ba84` tests result bytes `3,2,5,4` in order. The first set
   mask in `10,02,08,04` returns code `1,2,3,4` respectively. Otherwise
   the code stays zero. This order matters for simultaneous flags.
3. The QBG status getter at `33a4c/3403c` passes the phase to
   `calculate_charging_status` at `33c00/341f0`. The phase 7 branch
   (`46164-46228/467e4-468a8`) reads the code, checks success and can
   distinguish 1 and 2 when updating the reported status. Other conditions
   also affect this result. This branch alone cannot explain a hardware stop.
4. The thermal check (`419b8-41aa8/42038-42128`) uses the code for battery
   index zero with `JeitaAlg` 1 or 2. Codes 1 and 2 reach the out-of-limit
   branch at `41b00/42180` with log reference `41bf8/42278`. The config
   log at `44b04-44b50/45184-451d0` names field `+49c`. Both
   `adsp_dtb.b01` files contain `jeita-alg = 01 01` at `5970` under
   `/sw/core/pmic/battman/charger_cfg/jeita_cfg`. That property alone
   cannot confirm the effective setting or the running firmware.

## Sampling and host checks

With the existing supervised `nx769j-scpq-ro=1` and `nx769j-qbg-ro=1`
arguments, the [reader](../package/keys/Scpq.h) checks `0728:04-05` for
`02 ab` before reading `0728:0d` on each side of the gauge transaction.
The route log reports the APID resolved for `0728`, or `-1` if missing.
This adds at most four bounded observer commands per sample. A bad BATIF
identity skips the status read on that pass. Only `bt` becomes unknown.
A changed path still invalidates the whole SCPQ pair. The two passes can
miss a change and reversal. No PMIC write, timer service, interrupt
acknowledgement, ADC trigger or BCL policy change follows from these reads.

Run `python -B -m unittest discover -s scripts -p test_nx769j_qbg.py -v`.
The [C++ fixture](../package/keys/tests/Scpq.cpp) checks all 256 byte values,
field failures on either pass, identity checks and changes outside the
decoded bits. The [text fixture](../scripts/test_nx769j_qbg.py) includes
the longest 160-byte suffix after `SCPQ n=4 `. See the device observations below.

## D94AP RAM34

[Run 34](EARLY-CDC.md#d94ap-ram-run-34) sampled FULLON six times from
30.503 to 56.264 seconds. Samples 7 and 8 reported DISABLED from 61.392
seconds. All eight had `cmd_en=1 us=0 bt=0`. Status 4 moved from 4 to 5.
No sampled USB suspension or tested BATIF flag explains this transition.
The time bracket alone cannot identify a timer.
