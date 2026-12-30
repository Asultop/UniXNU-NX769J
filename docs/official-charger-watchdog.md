# NX769J charger watchdog handoff

[Run 31](EARLY-CDC.md#d94ap-ram-run-31) changed from FULLON to DISABLED
between 49.055 and 54.179 device seconds while USB input remained valid.
The factory boot path leaves the charger watchdog enabled. An expired
charger watchdog could explain this transition. A phase change alone
cannot prove that it expired. The CDC host watchdog runs independently.

## Evidence from both releases

`out/ios27/battery-sources/{O,H}QcomChargerCfg.cfg` is identical between
Official 9008 and HyperOS4. Lines 144 to 148 set `EnableChargerWdog = 2`.
The comments distinguish leaving it enabled (2) from disabling at exit (1).
Both `out/power-on/trial3/latest-uefi.log` and `trial4/pre-reset-abl.log`
contain `QcomChargerDxe:: ChargerPlatform_Init Enabled WDOG.`

See the [PE identities](official-qbg-current.md#pe-identity-checks) and
[firmware inputs](official-battery-sources.md#inputs-and-offsets). Q denotes
QcomChargerDxeLA, P denotes PmicDxe. Offsets are hexadecimal PE file offsets.
The two Q payloads match in `1000..14fff` and the two P code sections match.

- Q `4364-4374,4acc-4ad8` reads the option and stores it at `1d5f0`.
  Q `1e70-1e90` enables the watchdog for values 1 and 2. `9b4c,cde0-ce74`
  selects the charger protocol at GUID bytes `6ee96aae3f48ae429cc19fac1b584728`
  and uses slot `a8`. P `1125c-11298` publishes this GUID at `2c158`
  with function table `312b8`.
- P slot `a8` at `1f0ec` reads the configuration and updates fields 0 and 4.
  `220c0-22138` maps those fields to bits 0 and 7 of the configuration byte.
  `22400-22468` assigns table `315ca` to the charger at base `2500`.
  `315ca + 12` holds `94` and the sub-block starts at `100`. The resulting
  address is SID 7 `2694`. `18988-189c4` also requests 32000 in the earlier
  PMIC path. `22154-22240` encodes that maximum as 31 in the low five bits
  of the next byte. The earlier path alone cannot establish the final setting.
- Q `353c,35a4,39bc` can call `9b50` and then `ce78`. Q `cf00-cf44`
  calls protocol slots `b0` and `b8`. The latter checks charger phase through
  P `1f200-1f268,21b00`. Q `cf54-cfc4` logs a *possible* watchdog bite and
  can request a charging restart. No direct watchdog expiry test appears
  in that branch. The local observer performs neither action.
- P `21b34-21b60` reads ten bytes starting at `0726:06`. P `21bf4-21c50`
  unpacks bits of `0726:0a`. In the saved
  `out/deepseek-device-20261212-183830/boot.cdc` this byte changes from
  `04` at 30.815994 s to `05` at 40.669890 s. Its specific cause is unknown.

## Kernel-owned watchdog policy

The firmware input stays outside Git. `scripts/patch-nx769j-charger-watchdog.py`
checks the pinned 8751-byte stock identity and changes only byte 5188 from `2`
to `1`. The output remains 8751 bytes. The host test creates a synthetic image,
checks that this is the sole byte difference, and refuses an unknown size or
policy value. A firmware build must run the tool against the staged vendor copy
before EDK II consumes `RAW.inc`.


Pair each [SCPQ](../package/keys/Scpq.h) sample with the matching
[dual QBG](official-qbg-validity.md) sample number. `plug` reports the
separate Type-C plug flag. `sts4` reports the raw status byte at `0a` and
`wcfg` holds the little-endian `94-95` word. Both are decimal. A missing
or changing optional observation is `-1`. A stable configuration describes
policy. It supplies no expiry timestamp. No timer refresh, charger control,
interrupt acknowledgement or battery estimate follows from these observations.

## Run 32

[All eight samples](EARLY-CDC.md#d94ap-ram-run-32) reported `plug=1`,
`usb=1`, `dc=0`, `path=usb`, `state=DISABLED`, `check=0`, `sts4=5` and
`wcfg=8065`. The word `0x1f81` has bits 0 and 7 set in the first byte
and timer code 31 in the second. This agrees with the startup configuration.
The capture gives no direct evidence of expiry or of a later refresh.
