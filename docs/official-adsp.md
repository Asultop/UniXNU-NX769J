# NX769J ADSP and charger transport

## Inputs

The stock 9008 package and the installed HyperOS4 package each contain a
FAT `modem.img`. The two file sets differ. Both use `image/battmgr.jsn` to
register `tms/servreg` at `msm/adsp/charger_pd`, QMI instance 74. On this
board the ADSP boot files are split between `image/adsp.bNN` and
`image/adsp_dtb.bNN` with `.mdt` metadata. No split files are committed.

Run from the board root with Python 3.11 or newer and pyfatfs.

```powershell
python -X utf8 scripts/nx769j_adsp.py `
  --abl-fdt out/menu-hardware-20261211-175320/android-abl.dtb `
  D:/FastBOOT/NX769J/Official/9008/modem.img `
  D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/modem.img
```

The checker reads FAT in read-only mode. REA reported that its firmware
scanner requires a Linux Binwalk provider. The following results come from
Python parsing the local images and the saved Android handoff.

| Package | modem.img SHA-256 | ADSP file bytes | Zero-fill bytes |
| --- | --- | ---: | ---: |
| Official 9008 | `e5df2e61032a14629a30b3a318187deaaeb1d5f93a7373efcad802655469e16d` | 24215265 | 43412688 |
| HyperOS4 | `a3f18b690502a04df075116c495524714e40ea2dd3dbf74b725020d5783c149a` | 24231064 | 43396913 |

Both ELF32 tables contain 55 load segments between `0x9df00000` and
`0xa1f80000` exclusive. The final BSS starts at `0xa0e19000` in the stock
image and `0xa0e1b000` in HyperOS4. Use **0x4080000** bytes here. The houji
reservation extends 6 MiB beyond this board's end. Each configuration has one
56464-byte segment at `0x9de80000` with a `CFGL` prefix. The reserved size
is `0x80000`. The two configuration hashes differ too.

`split_sha256` covers the nonempty pieces in program header order including
b00 and the final hash piece. It excludes file padding and BSS. This checks
structure and identifies a set. It does not authenticate firmware or identify
which split files the phone would read at runtime.

## D94AP survey

`nx769j-adsp-ro=1` runs once when the supervised SMP worker sees seven CPUs.
Remove the argument to disable the survey. The image builder checks the ABL
reservations, ADSP region order, SMEM PIDs, IPCC mailboxes, PMIC channel and
charger domain. IPCC is at `0x406000`. GLINK uses client 3 signal 0 and
SMP2P uses client 3 signal 2. No doorbell or interrupt is needed here.

The [SMEM walker](../package/battery/adsp/HoujiSmemSurvey.h) is from
UniXNU-houji-lonzzi `99beb109d66d24d3a1780901cb8958ec3fb24b06`, under the
[retained license](../package/battery/adsp/LICENSE). The board reads aligned
words in the AP/ADSP partition at SMEM `0x81d00000 + 0x200000`. The `items`
mask covers 443, 429, 478, 479 and 480 in bit order. `valid` requires a
minimum size and, for inbound SMP2P, a matching header. Neither mask proves
live traffic. The walker rechecks the partition and skips GLINK payloads.

The AOP reader at `0x81c60000 + 0x20000` adapts houji's sparse cmd-db lookup
and retains the NX769J Goodix duplicate and VRM checks. The reader limits
itself to 8192 words per session. It reads `lcx.lvl`, `lmx.lvl` and `xo.lvl`
without submitting any votes. Goodix separately uses its existing L14B vote.

Run `python -m unittest discover -s scripts -p test_nx769j_adsp.py` for
malformed metadata, boundaries, changing SMEM, partial items, the Goodix rail
and fragmented CDC lines. See [RAM run 24](EARLY-CDC.md#d94ap-ram-run-24).

Before publishing battery state, require authenticated board firmware, a live
SMP2P transition, a GLINK exchange on `PMIC_RTR_ADSP_APPS` and complete,
fresh properties from the current connection. Check voltage units and current
polarity on this handset. Keep the older estimated battery source out of D94AP.
