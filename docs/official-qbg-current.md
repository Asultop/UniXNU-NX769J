# NX769J QBG current and charger input state

**SID 7 QBG supplies a signed battery current code.** The captured external
sense selector gives a firmware scale of **0.610370 mA/count**. Charge versus
discharge polarity and sample freshness under XNU remain unverified. Separate
charger registers distinguish valid input, selected source and charger state.

RAM29 reports `reason=item81-missing` in
`D:/UniXNU-NX769J/24A446/hw-ram29/console.log:465-466`. That result covers
only the SMEM boot snapshot. The paths below use PMIC registers.

## Sources and method

The offline comparison used the [stock and HyperOS4 inputs](official-battery-sources.md#inputs-and-offsets).
The saved PE payloads in `out/ios27/battery-sources/` match their respective
`uefi.img` files. The analysis followed AArch64 calls, protocol GUIDs,
register tables and FDT properties. P, Q and C denote PmicDxe, QcomChargerDxeLA and
ChargerExDxe (inner FFS `2090f8`, `145e80` and `ffce0`). Their respective
`.text` sections, `xbl.img` code at `30574-b4573` and the cited tables match
across releases. Prior REA records `out/ios27/ram28/{O,H}-rea.json` verify
Q's payload hashes only. Offsets are hexadecimal from each PE payload or
named image. Registers use `PPID:offset` and hexadecimal masks.

## IBAT conversion

The saved `074f` type/subtype is `0d 05`. P `15fb0-15fc0` and XBL
`411a4-411b4` request slot 2. A single two-byte read of `074f:c4-c5` starts at
`4f00 + c0 + 2*2 = 4fc4` (P `2590c-25934`, table `31918+2c`, XBL
`7b094-7b0a4`, `7b118-7b148`, table `ca5d0+2c`). The next function at
P `160b8` handles power-on OCV separately.

```text
raw = sign_extend_16(byte_c4 | (byte_c5 << 8))
IBAT_mA = trunc_toward_zero((int64(raw) * M * 305185) / 10000000)
```

P `16034-1606c` uses `ldrsh`, 64-bit products and a signed reciprocal
multiply (`d6bf94d5e57a42bd`), shift and sign correction. XBL `41234-41254`
uses `sdiv` by `989680` hex. Offline integer emulation matched for all
65,536 bit patterns at each multiplier (196,608 cases). Both log signed mA
without negation (P `17c7c-17ca0`, XBL `42860-42884`). Small codes can
truncate to zero.

| Firmware condition | M (decimal) | mA/count before truncation |
| --- | ---: | ---: |
| External sense off, or successful selector read other than 1 or 2 | 10 | 0.305185 |
| External sense on, selector 1 | 20 | 0.610370 |
| External sense on, selector 2 | 25 | 0.7629625 |

P `15fcc-16030`, `160ac-160b4` and XBL `411c0-41230`, `4125c-41264`
check the raw and required selector reads before storing a result. A read
error leaves current unavailable. A missing descriptor enters an assertion
path (P `16074-160a8`). Neither case selects a usable fallback.

### Selector evidence

Both `xbl_config.img` trees (`cb18`, `1353c`) in both releases set
`/sw/pmic/pm/charger` to PMIC 7, bus 0 and two cells. They set
`ibat-via-ext-sense=1` at `109e8/20d3c` and `ext-rsns-adc-scale=1` at
`109f8/20d4c`. P `12c20-12c50` and XBL `3f22c-3f25c` load fields `+b0` and
`+b4`. With external sense enabled, XBL initialization copies the scale to
SID 0 `86bf` and the charger's `305e` (`3fc2c-3fc74`).

IBAT reads one byte through SDAM descriptor `0f`. Entry P `2d1a8` points to
`2cdd8` and XBL `cad6c` points to `ca99c`. Both encode PMIC 0, instance
`0x16` and offset `0x7f`. The address in hex is `7000 + 16*100 + 40 + 7f = 86bf`
(P `28608`, `2cac4`, `f480-f4a8`, XBL `bc58c`, `ca5bc`, `790c4-790ec`).
The saved `0086:bf=01` corroborates M=20 for those captures. A different
boot needs its own selector evidence. Without it, retain only the raw code.

## Polarity evidence

P `1ec18-1ec54` returns IBAT at `+4`, VBAT at `+8` and OCV at `+10`.
Q calls that protocol (`b3b0-b3c8`). On a subsequent sample it can compute
`OCV_mV = VBAT_mV + trunc_toward_zero(IBAT_mA / 10)` (`b500-b564`, field
labels `31a8-31cc`). Positive current raises this estimate, consistent with
compensating voltage drop under load. This is indirect evidence only.

Saved logs under `out/power-on/` show both signs for each later USB state.

| Log | Early IBAT (mA) | Later UsbinValid / DcInValid | Lines |
| --- | ---: | --- | --- |
| `trial3/ulg00072.txt.log` | +55 | 0 / 0 | 112, 244-245 |
| `trial3/ulg00073.txt.log` | -7441 | 0 / 0 | 120, 290-291 |
| `trial3/latest-uefi.log` | +74 | 1 / 0 | 122, 292-293 |
| `trial4/pre-reset-abl.log` and `trial5/before-abl.log` | -9925 | 1 / 0 | 123, 291-292 |

The observations are asynchronous. All three multipliers can produce these
logged integers. The repeated -9925 has no verified physical interpretation.

## Passive input and charger status

SID 7 `0725` reports `02 a8`. This selects the SCPQ driver with enumerated
base `2500` (P `24ed4-24ef8`, `22400-22468`, XBL `79748-7977c`,
`72cc4-72d0c`). Its register tables start at P `315c0` and XBL `c9fe4`.
The following status reads require no PMIC write or ADSP request in the
traced getters. An SPMI observer read still issues an arbiter command.

| Field | Firmware interpretation | Evidence |
| --- | --- | --- |
| `072b:0b & 20` | USB input valid when set | C `1684-16bc`, P `26b0-26f4`, `15a84-15ab8`, `230c4-230f4`, XBL `40d54-40d88`, `73638-73668` |
| `072a:10 & 01` | DC input valid when set | C `1708-173c`, Q `1710`, `9db4`, `d594-d5ac`, P `1f300-1f314`, `1f26c-1f284`, `222f4-22370` |
| `0727:0b & 03` | 2 selects the USB log path, 3 wireless. Leave 0 and 1 unclassified. | P `22a40-22ab0`, `16418-16484`, `17f04-17fcc`, XBL `730c0-73128`, `4130c-41360`, `42acc-42b60` |
| `0726:06 & 07` | `CHG_STS` indices 0-7 map to INHIBIT, TRICKLE, PRECHG, FULLON, TAPER, TERMINATION, PAUSE, DISABLED | P `21b34-21b80`, `180f0-1811c`, table `29830`, XBL `72574-725bc`, `42c84-42cb0`, table `b6c14` |
| `0726:07 & 10` | Clear takes the low-voltage loop's “charger is not charging” branch on recheck | P `21bac-21bb8`, `15bdc`, `17d44-17da4`, XBL `725e8-725f4`, `40e74`, `428b4-428c0` |

C ORs the valid flags with an earlier protocol result (`1674-167c`, slot `+58`).
That result tests whether the enum from a three-byte read at `072b:06` equals
2 (first byte masked by `0e` is nonzero, P `2890-28c4`, `1626c-162ac`,
`23114-23190`). USB validity alone cannot reproduce the combined result.

All 43 saved `out/**/boot.cdc` files with these rows show `0086:bf=01`,
`072b:0b=29`, `072a:10=04` and `0727:0b=e2` (USB valid, DC invalid, USB
path). In `out/deepseek-device-20261212-183830/boot.cdc`
(lines 2453-2477, 2529, 3567, 6173-6193), `0726:06-07` shows `83 19`
(FULLON) and `87 00` (DISABLED) with the same USB flags. These sequential
reads establish no input wattage, net battery direction or unplug transition.
None of those older dumps covers `074f:c4-c5`. A failed status read leaves
that field unknown.

## D94AP reader

`nx769j-qbg-ro=1` requires the BCL observer, early CDC, its watchdog and
read-only UFS. The [reader](../package/keys/Qbg.h) checks the QBG identity
before and after a sample. Each word uses one two-byte arbiter command.
The repeated OCV words must agree. A transport failure or a changed word
parks this reader without altering key sampling or BCL. The boot sample and
seven periodic samples report raw IBAT. The two OCV values describe power-on
conditions. Neither input changes CPU votes or the CX admission threshold.

## Pair SCPQ and QBG

Select `nx769j-scpq-ro=1` alongside `nx769j-qbg-ro=1` on the supervised
RAM image. The [status reader](../package/keys/Scpq.h) resolves all six
APIDs at boot and checks `0725:04-05` for `02 a8` before each pass. It
reads `0726:06-07` in one command. It reads `0726:94-95` in one further command and samples the other
fields with single-byte reads. See [watchdog handoff](official-charger-watchdog.md)
for the timer fields and [QBG validity](official-qbg-validity.md) for the
second current sample and range check. Each pass brackets one side of the QBG transaction.

Pair `SCPQ n=` with `QBG n=` within one boot. `raw=` lists USB, DC, path
and the little-endian status word. `check` is bit 4 of offset 07. A
missing or changing selector is `sel=-1`. Status 1 means a bus or route
failure, 2 a wrong ID and 3 a change during the sample. Only the last
condition permits another attempt at the next scheduled tick. QBG and
SCPQ stop independently. Neither supplies iOS with an inferred capacity
or current. An active USB input can coexist with a disabled charger.

## PE identity checks

The following REA `inspect-pe-resources` records identify the exact extracted
images. A separate comparison of PE sections found identical `.text` bytes
between releases for each module. REA resource inspection establishes file
identity only. The offsets above come from the instruction and table analysis.

| Module | Source | REA evidence ID |
| --- | --- | --- |
| PmicDxe | Official 9008 | `ev_a1b8aaf8b35229fccd2ffebe8eb914b3ba0f2349e846b1effcbe76fab9a74c09` |
| PmicDxe | HyperOS4 | `ev_f15f42cf0c15701f146ded16a3f014c2d30eb5d733686a605a910aef4bc30341` |
| ChargerExDxe | Official 9008 | `ev_4a3ab62aa2606fafd422a748f863f1e9a46274153d0f3bc6f17bd4b3bd57e133` |
| ChargerExDxe | HyperOS4 | `ev_3ff4dbadb2e4a2d9d296f25b7a536981da53e060b1704d6224adb450416d00a8` |

## SM8650 comparison

Under `3rds/`, `UniXNU-houji-ios27-hannana26/dts/houji.dts:13541-13549,13586-13590`
matches the saved NX769J Android tree's PM8550B selectors for charge feedback
(`7a1`), input feedback (`717`) and voltage (`78f`). These supply no QBG
current calibration. In `UniXNU-houji-lonzzi/kernel/overlay/iokit/Kernel/houji-ufs-root/battery/`,
`HoujiBattmgr.c:4-7,70-72` keeps remote battery property 9 signed.
`HoujiBattery.cpp:39-49` uses USB online and battery status separately and
withholds amperage. That GLINK interface cannot establish NX769J QBG polarity.
