# NX769J reset evidence: RAM run 26

**A supply dip is the strongest explanation for the uncommanded reboot.**
PM8550 (SID1) reported undervoltage lockout (UVLO). A power-on with an SMPL
trigger succeeded before the **PS_HOLD hard reset** that immediately preceded
`reboot.cdc`. The FIFO identifies neither the source of the voltage drop nor
the requester of that later reset.

## What changed on December 14, 2026

| `D:\UniXNU-NX769J\24A446\hw-ram26` | Bytes | SHA-256 |
| --- | ---: | --- |
| `boot.cdc` | 465344 | `54b2d2edc9eb28d3d8c301d593fe110bdaf7e3113474447c77998feef4a789d7` |
| `reboot.cdc` | 71976 | `762f8aa646167981ad7eac72355470948c3f070ecf12ce221e09b78ca2938c79` |

`boot.cdc` rows 25-57 match `reboot.cdc` rows 0-32 exactly. The push position
advanced from byte 72 to 172: 25 new four-byte records. Read lines 687-737
of `reboot.cdc` once per index. `event:data` is hexadecimal.

| Index | New evidence |
| --- | --- |
| 33-35 | State 6 (fault): `09:0400` SID0 PMIC_RB, `0a:0000` no reason 3 bits, `10:0440` SID1 UVLO and PMIC_RB. Only SID1 has UVLO. |
| 36-45 | After trim and PMIC detection, the power-on triggers are `01:71c2`, `01:0640` (SMPL) and `01:0621` (RTC alarm). `0e:0000` marks success. |
| 46-57 | `06:0084` PS_HOLD leads to `07:0007` HARD_RESET. `01:0085` is a power-on trigger, not `06:0085` SW_RESET. This sequence through the next success repeats rows 21-32. |

`out/ios27/ram26/hw.log:410-420,619-624` places link loss **1.604 s** after
ACK 81, inside the 15 s feed lease. The 49 TSENS samples peaked at 59.0 C.
No new PMIC watchdog, key reset or overtemperature flag appears. No CDC-EDL
GO, XNU reboot/halt trace or panic was recorded. CDC loss can hide messages
and the FIFO has no timestamps. USB 1-2.2 showed a fresh 24A446 CDC after
52.127 s. The return to 9008 came 45.058 s after that unfed attachment,
not directly from the first boot.

## Check against stock, offline

In `D:\FastBOOT\NX769J\Official\9008`, [DTBO entry 16](official-board-hardware.md#reproduce-the-comparison)
connects `pmic-pon-log` in fragment 14 through phandles `0x16/0x17` to
PMK8550 SID0 SDAMs `0x7400/0x7500` in fragment 10. Fragment 2 identifies
the separate fault reporter as `pm8550@1`.

* In `vendor_boot.img` decode the legacy LZ4 ramdisk at `0x1000` (8,701,235
  compressed bytes) as `newc`. `lib/modules/pmic-pon-log.ko` starts at
  decompressed offset `0x12125d4`, length 31,400, SHA-256
  `ff8da7604e54cd8f075d10a8e4779248fbeb57893d2b652cc0f2a183a66bd7df`.
  The `.BTF+0x60` enum assigns event `0x10` to SID1. For `06 10 04 40`,
  AArch64 `.text+0x468` uses `0x40` as reason 1 and `+0x4e4` uses `0x04` as
  reason 2. In `.rela.rodata`, their bit 6 and bit 2 pointers resolve to
  UVLO (`.rodata+0x408`) and PMIC_RB (`+0x428`), respectively.
  The trigger table (`+0x1e8`) calls `71c2` USB_CHARGER. `xbl.img` calls
  it SYSOK (`0x440b4-0x440c4`). Neither proves charging.
* In `xbl.img` the AArch64 ELF starts at `0x2f574`. File offsets
  `0x76630-0x76794` read `0x7445-0x7447`, take 117 bytes per bank from
  `0x744b` and `0x754b`, and unpack 58 entries newest first. The fault tables
  at `0xb70fc/0xb713c` agree on both bits. Both `xbl_config.img` trees
  (`0xcb18`, `0x1353c`) enable `smpl` under `/sw/pmic/pm/pon`. Their zero
  `uvlo-config/config-value` skips an override (`xbl.img:0x3ec48`). It
  does not specify the live threshold.

## Replay and decision

From the repository root in PowerShell:

```powershell
$r = 'D:\UniXNU-NX769J\24A446'
$prev = "$r\hw-ram23\boot.cdc"
foreach ($id in '23\reboot','24\boot','25\boot','26\boot','26\reboot') {
    $next = "$r\hw-ram$id.cdc"
    python -B scripts/nx769j_pon.py $prev $next
    $prev = $next
}
```

Run 23 added the same fault triplet and SMPL (6 to 102, 34 retained), but
its later PS_HOLD selected shutdown (`07:0004`). Each intervening pair
(102 to 170 to 4 to 72 modulo 234) retained 41 rows and added 17, with
warm then hard reset and no new UVLO. Runs 24 and 25 ended by CDC-EDL GO
(`out/ios27/ram24/hw.log:334`, `out/ios27/ram25/hw.log:420`). These comparisons span
recovery and relaunch and assume less than one FIFO of new data per pair.

**No XNU parser or reset-policy fix is indicated.** [The reader](../package/keys/PonHistory.h)
walks the records oldest first. In `reboot.cdc`, row 44 begins at byte
`(172 - 58*4 + 44*4) mod 234 = 116`, spanning `0x74bf` and `0x754b-0x754d`.
[Host labels](../scripts/nx769j_cdc_boot.py) match the stock fault bits.
Adding names for `03` (trim), `05` (SID mask) and `0a` (reason 3) would
only improve presentation here.

Run 23 reproduced the fault with `nx769j-opp-ro=1` and no GPU CX request
(compare both `boot.cdc` command lines). Run 26's XNU EPSS and CX votes
are not required for this pattern. Keep protections intact. Compare matched
loads one change at a time with independent voltage, current and battery
readings before attributing the dip to a rail, battery or driver.
