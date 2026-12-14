# BATIF missing indication on NX769J

RAM37 pairs battery presence with the [DCDC limits](official-input-current.md)
on the numbered `NX769J SCPQ input` line. The original SCPQ status can fill
its 160-byte suffix. Match the two lines by `n` in the same boot. A sample
such as `batif_rt=0 missing=0` means the sampled bit was clear. This cannot
establish current flow, charger health or the cause of a disabled phase.

## Stock trace

O and H use the [Official 9008 and HyperOS4 inputs](official-battery-sources.md).
Offsets below are hexadecimal and relative to the indicated ADSP segment.

- Both `adsp_dtb.b01` files have SHA-256
  `8f38e88386a6c6015bc75eb5da7e69ffcf0779ff88532730d784c9c33cce643b`.
  `battman/platform_cfg/beh_cfg` sets `beh-batt-miss-state` to `0x10`.
  That value describes a policy state. The register mask comes from b17.
- In O and H, the b18 entries at `810c`, `8158` and `81a4` point to
  b17 `d3f80` and `d4d90`, respectively. For supported inputs the call
  at O `d4024` or H `d4e34` passes register `2810` and mask `02`.
- The external gauge function at O `162fa0` or H `163dc0` reads `2810`.
  O `162fd4..162fe0` and H `163df4..163e00` test bit 1 and store a true
  presence flag when the bit is clear. Inspect `PmSchgBatif_GetBattMissingStatus`
  and the dispatch tables as well as this independent caller.
- The [SPMI reader](../package/keys/Scpq.h) requires BATIF identity
  `02 ab` at PPID `728`, then reads the single real-time byte at `10` on
  both sides of QBG. A bad identity, a read error or a difference in any
  bit produces `batif_rt=-1 missing=-1`. A stable byte yields `missing`
  from bit 1. No latched status, clear or enable operation is needed.

The two sets of 43 historical surveys show a zero real-time byte in all
7 FULLON and 79 DISABLED observations. The 500 mA limits also held across
these observations. They do not exclude an intervening event. The new row
allows the same comparison during a monitored XNU boot. BCL and TSENS
retain independent authority over power clearance.

## Reproduction

Extract b17 and b18 from each modem FAT using the corresponding MDT.
Disassemble b17 as Hexagon at `0x60000000`. Resolve the b18 dispatch
entries as little-endian words. Match the PMIC peripheral identity before
applying the bit interpretation. Run `python -m unittest test_nx769j_qbg`
from `scripts` to exercise the mock route, paired reads and CDC parser.

The local RAM37 artifacts include `ram37-inhibit/identities.txt`,
`O.hex.asm`, `H.hex.asm`, `survey-summary.txt` and `logger-summary.txt`
under `out/ios27`. A host replay of 266 scenarios included all 256 byte
values and changed pairs. It produced 2120 companion lines and no BCL
observations. This replay uses simulated registers.

## UEFI identity cross-check

The local REA `inspect-pe-resources` records in `out/ios27/ram37/rea`
identify the PE extracts from each `uefi.img`. The pairs differ as whole
files. Comparing `.text` through `VirtualSize` gives the same SHA-256 for
each pair. REA identifies the binaries. The register trace above uses DSP
disassembly.

| Driver | O and H `.text` SHA-256 | O / H REA ID prefixes |
| --- | --- | --- |
| SPMI | `5aff3030cd472b7abb70ead9795919a5bdfbc10c06b6ac23e34ed200f2e1aa34` | `ev_240fab8aa5b0` / `ev_9d4f41ec8c91` |
| ChargerExDxe | `45e2330a8b75e35629f6f0fcba10e8c4c83ab7a1a4c5f3db3141a55b2ce95d95` | `ev_c178be131229` / `ev_1da027a6f8b4` |
| QcomChargerApp | `0e96d0319dd99a1b308a909bcc4155423b323d18fc5abb80ed8355d10bcf7168` | `ev_3df2db98e0b1` / `ev_8c2bca1ab07c` |
