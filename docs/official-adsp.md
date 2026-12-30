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

`nx769j-adsp-ro=1` starts when the supervised SMP worker sees seven CPUs.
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

The first scan maps SMEM once and reads the global battery record and cmd-db.
The worker samples the AP/ADSP partition on up to 12 complete reports. A loss
of topology ends observation. `NX769J ADSP link` records the valid item mask,
TX and RX triples (valid, tail, head), pending RX bytes and slave state.
The first four cursor words of item 478 and the 340-byte inbound SMP2P item
443 each require two matching reads. The first high ready state does not
qualify as a transition. A missing or changed sample invalidates history.
See the [transport tests](official-adsp-transport.md) for the in-memory peer.
The kernel leaves both FIFO payloads, doorbells and ACK bits untouched.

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

The 2026-12-15 Android live captures established the NX769J polarity on the
vendor power-supply interface. battery/current_now was positive while status
was Charging, including 790000 uA, 2280000 uA and 2854000 uA samples. The XNU
adapter therefore preserves the signed value. A fresh PMIC GLINK response and
the resulting IOPMPowerSource are still required as device evidence.

## Read-only firmware identification

`nx769j-modem-ro=1` runs only in the supervised RAM kernel with both
persistence switches off, after the two authenticated LUN 0 volumes are
published. The slot 0
lock protects one LUN 4 command at a time. The final submission gate checks
the exact command, direction, byte count and LBA before ringing the doorbell.

1. Check readiness, the primary header and the three entry sectors. Require
   both CRCs, the measured geometry, exactly one non-overlapping `modem_a`
   at 4614 through 94213 inclusive, and 4096-byte FAT16 sectors.
2. Use a 4 KiB cache with at most 256 data reads and 2048 callbacks. Match
   the size and SHA-256 of `image/battmgr.jsn`, `image/adsp.mdt` and
   `image/adsp_dtb.mdt`. Reject mixed versions. There is no fallback slot.
3. Inspect `NX769J ADSP modem` on CDC. Steps 1 to 3 cover readiness, GPT
   and FAT. Steps 4 to 6 cover the three files in order. Family 1 identifies
   stock metadata and 2 identifies HyperOS4. Zero is unconfirmed. The read
   does not copy segments into DSP memory, authenticate or start the DSP.
4. Check the [split firmware geometry](official-adsp-plan.md) in the ADSP
   plan line. This uses the same three files and adds no UFS reads.
5. The RAM profile selects `nx769j-adsp-stage=1`, which also enables the
   [streaming pass](official-adsp-plan.md#split-audit) against the selected
   family (the legacy `nx769j-split-ro=1` selects the streaming pass alone).
   Omit the modem and stage/split flags for a LUN 0 only build.

The FAT, GPT and read-command helpers use houji-lonzzi `99beb10` under
`kernel/overlay/iokit/Kernel/houji-ufs-root/battery`. The FAT reader also
rejects invalid long-name sequence numbers. To replay the kernel reader
without a handset, set `NX769J_GPT4` to a six-sector LUN 4 primary capture
and `NX769J_FIRMWARE` to the directory containing both `Official/9008` and
`HyperOS4/Firmware/Firmware`. Run `python -m unittest discover -s scripts
-p test_nx769j_modem.py`. The host supplies SHA-256 on each file the reader
returns. The test also checks changed commands and overlapping partitions.

## Battery property protocol

`Battmgr.h` serializes 24-byte battery and USB GET requests. It uses the
[stock property numbers](official-vendor-drivers.md), not houji's temperature
or charge IDs. The first cycle reads four required battery state fields and
25 optional battery, charger and Type-C fields. `Sample::charger()` produces
the iOS-facing external, charging, adapter and input-limit view only after a
fresh required sample. `Nx769jBatteryTransport.h` copies that view into the
existing board power-source ABI. Neither layer writes a charger register. A required
timeout after two seconds retires the connection. An optional timeout
suppresses that field until a new generation opens. No sample is usable after
15 seconds. Readings remain in the wire units. The protocol is host tested.
There is no live GLINK client or published power source in this build.

## Provider load after the XNU handoff

The provider archive stays outside the firmware volume. EDK2's
`Defer3rdPartyImageLoad()` rejects a source-backed `LoadImage()` when it is
passed a non-FV file path before EndOfDxe, returning `EFI_ACCESS_DENIED`.
This matches the latched `PREPARING` mailbox and the absent FULL_ADSP
endpoint. R90 proved that `FilePath = NULL` avoids the deferral but is still
rejected by image-required Security2 handlers, leaving the same rail result.
The loader therefore passes its own FV-backed `LoadedImage.FilePath` after
auditing the packed archive, every PE hash and each provider dependency. The
parent remains the UnixNU image handle and the source bytes remain pinned in
memory.

A successful launch requires the kernel to report `BATT PIL launch valid=1`,
`started=1`, a bound generation, the channel and first-GET milestones, and a
fresh charger state. Until then the refused loader path proves neither a
running ADSP nor a charging battery.
