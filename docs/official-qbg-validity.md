# NX769J QBG current validity

**Keep IBAT raw.** Neither boot firmware nor the traced ADSP getter justifies
subtracting `c000`, masking the top bits or declaring `c07b` invalid. The
ADSP getter uses a second word missing from RAM30 and RAM31. Current magnitude,
direction, zero point and sample age remain unverified.

## Handset evidence

Saved `D:/UniXNU-NX769J/24A446/hw-*/console.log` rows below count each
sample number once. Times are device seconds. Codes and offsets are hex.

| Boot | Lines | IBAT in order | Paired status |
| --- | --- | --- | --- |
| ram30 | 574, 1006, 1052, 1091, 1134, 1172, 1214, 1253 | `c07b c07c c07b c07d c07d c079 c07a c07c` | No selector or SCPQ pair |
| ram31, 1-6 | 581-584, 1016-1019, 1064-1067, 1105-1108, 1150-1153, 1190-1193 | `c07f c079 c07b c07a c07b c07a` | `29,04,e2,1983` FULLON through 49.054597 |
| ram31, 7-8 | 1234-1237, 1275-1278 | `c07c c07a` | `29,04,e2,0087` DISABLED from 54.179255 |

All eight RAM31 pairs have USB valid, DC invalid, USB selected and `sel=1`.
`c07a` occurs in both phases. The samples bound the transition time. They
cannot establish net flow or a zero-current baseline. [Qbg.h](../package/keys/Qbg.h)
rechecks identity and OCV. It reads IBAT only once per pass.

## Boot arithmetic and offset hypothesis

O and H use the [stock and HyperOS4 inputs](official-battery-sources.md#inputs-and-offsets).
AArch64 offsets refer to `xbl.img` or the extracted PmicDxe PE. Saved REA
`out/ios27/ram31/{O,H}PmicDxe.json` identifies the payloads. The instruction
traces come from local disassembly. In both releases XBL `411a8-41264` and
PmicDxe `15fb4-160b4` sign-extend the little-endian `074f:c4-c5` word.
With external sense and selector 1, XBL computes
`trunc_zero(s16(raw) * 20 * 305185 / 10000000)` and logs it at `42860-42884`.

Inverting that expression over all 65,536 words gives these **conditional**
comparisons under `out/power-on/trial3/`. The four logs share XBL build
`BOOT.MXF.2.1-01643.1-LANAI-1.46586.6` (line 3, XBL `b5564`).

| Logs and lines | Printed mA | Possible raw words at M=20 |
| --- | --- | --- |
| `ulg00421.txt.log:123`, `ulg00422.txt.log:122` | -9925, +74 | `c07a` or `c07b`, then `007a` |
| `ulg00073.txt.log:120`, `ulg00074.txt.log:121` | -7441, +58 | `d060` or `d061`, then `0060` |

The first pair looks like a `4000`-count separation. The second looks like
`3000`. Neither pair records the raw words, same-boot selector or a reference
current. The same -9925 appears in `trial4/pre-reset-abl.log:123` and
`trial5/before-abl.log:123`. No constant correction follows.

Both `xbl_config.img` trees (`cb18`, `1353c`) set `apply-rsns-trim` and
`rsns-trim-value` to zero under `/sw/pmic/pm/sw-config` (`10ad4/10ae4`,
`20e28/20e38`). XBL `3e940-3e960`, `3f908-3f91c` load fields +4 and +8.
`40c5c-40c64` skips the trim helper when +4 is zero. The helper scales a
separate trim word (`40b5c-40be4`). This leaves hardware calibration unknown.

## Vendor ADSP trace

Read `image/adsp.mdt`, `adsp.b17` and `adsp.b18` from both `modem.img` FAT
images offline. LLVM 18 Hexagon disassembly uses b17 VA `60000000` and
little-endian b18 pointers at VA `60292000` O or `60294000` H. SHA-256
prefixes for b17/b18 are `a678140b981ceded/3e340d15fef89be4` O and
`fd9a9d1ae71e379f/5abdec7012b2ff37` H. **Add `e10` to the O b17 instruction
offsets below for H.** The listed b18 file offsets match. No ADSP execution
is inferred from these files.

- The saved `out/deepseek-device-20261212-183830/boot.cdc:2377` has
  `0701:04-05=51 47`. The QBG version routine checks `0105` against `47`
  (`d8b98-d8ba4`, `d8c84-d8c9c`). Model `47` selects b18 `83e4`
  (`dc4f4-dc564`). `pmqbg_main_get_ibatt_data` and `...ibatt2_data`
  dispatch through +`4c` and +`50` (`b6aa4-b6aac`, `b6c04-b6c0c`). Entries
  `8430/8434` point to `dbb50/dbc00`. They request two bytes each at
  `4fc4/4fc6` and assemble little-endian halfwords (`dbb70-dbbe8`, `dbc20-dbc98`).
- `7d800-7d97c` multiplies the signed first word by two factors, then adds
  the equally scaled signed second word unless **the second word is `8000`**
  (`7d8d4-7d8e8`, `7d958-7d968`). The first word has no equivalent test.
  The second call overwrites the first return status (`7d85c`, `7d8d8`,
  `7d96c`). This routine cannot certify both transactions. Neither capture
  supplies `c6-c7`. Its wiring and contribution remain unknown.
- One factor comes from `pmqbg_get_qbg_mode_ctl` (`7ff88-7ffa8`, `b5f2c-b5f3c`,
  b18 `83fc`). `db6ac-db6b8`, `db734-db754` select 1 or 2 from `4f44` bit 0.
  XBL `42160-42178`, `7b0dc-7b0f8` configures that bit from `apply-ichg-fs=1`,
  `ichg-fs=0` (`107a8/107b8`, `20afc/20b0c`), requesting clear. Neither log
  confirms the runtime bit. The other factor uses `86bf` (`802c8-802d4`,
  b18 `85e0`, `df218-df29c`, selector 1 gives 20) and `8f0e` in `8040c-8042c`.
  Importing the boot formula into this path would omit those differences.
- `pmqbg_get_qbg_status` (b18 `83ec`, `d8ec0-d8f40`) decodes `4f08-0a`.
  The power-on OCV wait tests bit 7 of `08` and `0a > 1` before logging QBG
  enabled (`7f520-7f540`, `7f5d0`). The older dump at line 2529 has `80 01 05`.
  This supplies no per-sample IBAT freshness test.

## Separate input signals

The model `47` Type-C branch (`c6148-c61dc`, jump table `23ffc4` O,
`24232c` H) selects `2b00` and b18 `7878`. `PmSchgTypec_GetVbusSinkStatus`
(`abbb4`, `abc34-abc3c`, b18 `7894`, `c3d00-c3d14`) reads `072b:0b & 20`,
confirming [the boot USB-valid interpretation](official-qbg-current.md#passive-input-and-charger-status).
`PmSchgTypec_GetPlugInSts` (`ae500`, `ae580-ae588`, b18 `78ec`, `c5058-c5094`)
uses `072b:09 & 20`. Both use the single-byte masked reader `90c54-90c98`.
All 43 saved `out/**/boot.cdc` files with those rows have `09=63, 0b=29`
(example lines 2477 and 6193). No unplug transition was captured. RAM31
sampled only `0b` of this pair. Neither flag measures input current.

In `vendor_boot.img`'s `qti_battery_charger.ko`, `usb_property_id` at
`.BTF+690/80c` O/H separates `USB_CURR_NOW=3` from `USB_INPUT_CURR_LIMIT=5`.
`usb_psy_get_prop` can use cached data or call `battery_chg_write` (`.text`
`27a8-2854/28b0-295c`, `pmic_glink_write` at `3f0` in both). The [local
ADC path](official-battery-sources.md#local-adc) needs a conversion request.
No calibrated passive input-current reading was established.

## Run 32

[Eight paired readings](EARLY-CDC.md#d94ap-ram-run-32) showed `mode=00`,
`sel=1`, `ibat2=8000` and `present2=0`. These select the unit range factor
and exclude the second contribution in the traced path. The first codes were
`c07d c07f c07b c07a c079 c07d c079 c079`. Power-on OCV was 3630/3511 mV.
These observations still leave polarity, freshness and calibration unresolved.
