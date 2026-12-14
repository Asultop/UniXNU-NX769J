# PM8550B input current limits and charger phase

**An asserted input current limit flag alone cannot explain DISABLED.** In
one saved boot, the charger changed from FULLON to DISABLED while the DCDC
block reported the same 500 mA maximum and final limits on both sides of
the transition. RAM36 samples those two limits alongside the existing
charger status. Actual input current and net battery current remain unknown.

## Reading a RAM36 capture

Match each timestamped `NX769J SCPQ n=` row in `console.log` to the
`NX769J SCPQ input n=` row with the same sample number in the same boot.
Ignore untimestamped echoes. The following example uses the saved survey
values in the new format.

```text
NX769J SCPQ input n=6 icl_max_ma=500 icl_final_ma=500
```

| Field | SID 7 source (hex) | Meaning |
| --- | --- | --- |
| `icl_max_ma` | `0727:06` | Firmware `ICLMax`, unsigned byte times 50 mA |
| `icl_final_ma` | `0727:09` | Firmware `ICLFinal`, unsigned byte times 50 mA |
| `icl` | `0727:10` bit 6 | [Real-time input limiting flag](official-charger-transition.md#model-47-dispatch-and-register-evidence) |
| `state`, `cmd_en` | `0726:06` bits 2:0, `0726:46` bit 0 | [Charger phase and enable request](official-charger-status.md#status-and-enable-request) |

Compare samples with the same valid USB source, path and suspend state.
A lower final limit with a steady maximum shows a change in the final
limit below that ceiling. If both limits fall, the reported ceiling also
changed. If phase becomes DISABLED while both limits and `cmd_en=1` hold,
the samples show no accompanying drop in either limit or the enable request.
They cannot exclude a brief change between reads or identify a shutdown
cause. A nonzero limit gives no evidence of charge recovery. Zero is a
valid code. `-1` marks an unavailable or inconsistent observation.

## Handset evidence

[RAM35](official-charger-transition.md#ram35-device-result) in
`D:/UniXNU-NX769J/24A446/hw-ram35/console.log` has eight timestamped samples
at lines 597, 1050, 1110, 1165, 1222, 1274, 1330 and 1383. All show
`state=DISABLED cmd_en=1 us=0 bt=0 ft=9 icl=1 ra=0 ts=1` from 36.312189 to
72.324324 device seconds. RAM35 sampled neither limit byte. Its maximum
and final limits cannot be inferred from `icl=1`.

The 43 distinct `boot.cdc` files indexed by `out/ios27/ram33-charger/rows.txt`
contain two ordered surveys each. Match `0701:05=47`, `0725:04-05=02 a8`
and `0727:04-05=02 aa` within each survey. All have `0727:0b=e2` and
`072b:0b=29`. The table gives the raw DCDC status and its decoded limits.

| Phase | Surveys | `0727:06-09` | `0727:10` | Maximum | Final |
| --- | ---: | --- | --- | ---: | ---: |
| FULLON | 7 | `0a 0a 0a 0a` | `c0` | 500 mA | 500 mA |
| DISABLED | 79 | `0a 0a 0a 0a` | `c0` | 500 mA | 500 mA |

Only `out/deepseek-device-20261212-183830/boot.cdc` spans both phases.
Lines 2456, 2460 and 2462 show FULLON and the DCDC values. Lines 6172,
6176 and 6178 show DISABLED and the same values. The surveys read the
peripherals sequentially. They do not provide an atomic snapshot.

## Firmware trace

O and H denote [Official 9008 and HyperOS4](official-battery-sources.md#inputs-and-offsets).
Fresh extraction matched the saved REA `inspect_pe_resources` records for
[PmicDxe](official-qbg-current.md#pe-identity-checks) (P) and
[QcomChargerDxeLA](official-charger-status.md#reproduce-the-firmware-trace)
(Q). The records establish the identities of the four PE files. The
following hex offsets come from disassembly. P and Q offsets apply to both
releases. The b17 pairs use O/H order.

1. P `22418-22434` installs DCDC table `315e4` at descriptor `+20`.
   P `229a8-229d0` reads four bytes from base `2500` plus table values
   `0200` and `06` through `7fc0`. At `229d4-22a00`, `ushll` zero-extends
   the bytes and `umull` multiplies each by `32` hex. The result words at
   `+0` and `+0c` therefore come from `2706` and `2709` respectively.
2. P `1125c-11298` publishes table `312b8` under the GUID at `2c158`,
   identical to Q `1d0d8`. Slot `+128` points to P `1f350`. It calls
   `22984` at `1f37c` and preserves the four words at `1f3b4-1f3dc` on
   success. Q `a100` branches to `dfec`. Q `e070-e098` calls this slot
   and copies words `+0` and `+0c` to `+4` and `+8` of its output.
3. Q `39c0-39ec` passes that output at `sp+10`, then loads `w4,w3` from
   `sp+14,sp+18`. Format `15869` prints `ICLFinal` from `w3` and `ICLMax`
   from `w4`, both in mA. P `17060-1709c,170d0-170e0` independently logs
   word `+0c` as `ICL final` using string `29612`.
4. In the ADSP images, model `47` selects b17 entry `23fc3c/241fa4` and
   initializer `c32fc/c410c`. The DCDC table at b18 `761c` has slot `+30`
   at `764c` pointing to b17 `c18f0/c2700`. At `c1960-c19a0/c2770-c27b0`
   the routine reads three bytes starting at `2707` and scales each by
   50. This corroborates the scale of `2709`. The UEFI path establishes
   both names. The reader leaves the two intermediate bytes out.

## Sampling and host checks

The [reader](../package/keys/Scpq.h) reuses the DCDC route and identity
check. Each pass adds two single-byte reads after a valid identity, up to
four extra observer transactions around one QBG sample. A missing or foreign
identity skips all three DCDC status reads on that pass. Failure or change
of a single limit byte invalidates only that limit. The existing phase,
path, DC and USB consistency checks still reject a mixed pair. No PMIC
write, interrupt acknowledgement, ADC request or watchdog service occurs.

The [logger](../package/keys/Nx769jKeys.cpp) emits the companion only for
an accepted SCPQ pair. Existing boot gates, parking, sample cap and BCL
policy are unchanged. The existing numbered row can use its entire 160-byte
CDC suffix. The companion stays in the raw capture without adding a progress
marker or displacing the matching SCPQ or QBG row.

Run `python -B -m unittest discover -s scripts -p test_nx769j_qbg.py -v`.
The [C++ fixture](../package/keys/tests/Scpq.cpp) checks the two addresses,
widths, all 256 codes, identity failures, independent read errors and
mismatches. The [CDC fixture](../scripts/test_nx769j_qbg.py) feeds split
rows and echoes through `ObserverText` and checks the retained text,
progress markers and BCL state. A host replay of the reporting path with
mock reads also checked 2128 pairs across 266 streams. These checks leave
RAM36 hardware behavior unverified.

## RAM36 device result

[Run 36](EARLY-CDC.md#d94ap-ram-run-36) returned eight matched rows from
36.350567 to 72.363305 seconds. All eight had `icl_max_ma=500` and
`icl_final_ma=500`, `icl=1`, `cmd_en=1` and `state=DISABLED`. The
measurement does not resolve the cause of the charge stop.
