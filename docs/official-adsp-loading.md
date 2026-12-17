# NX769J ADSP load and proxy resources

## Stock evidence

The stock 9008 `vendor_boot.img` contains four pineapple trees at offsets
`0x8b5cac`, `0x944ad2`, `0x9d45ef` and `0xa624a5`. They and the saved
Android ABL handoff agree on the following routes. The [image check](../scripts/nx769j_adsp.py)
follows the phandles before accepting the ADSP survey.

| Consumer | Provider | Requested value |
| --- | --- | --- |
| ADSP CX | apps DRV2 `lcx.lvl`, `pm_v6d_s4_level` | `0x180`, current 0 |
| ADSP MX | apps DRV2 `lmx.lvl`, `pm_v6d_l2_level` | `0x180`, current 0 |
| XO | pineapple RPMh clock | clock 0 |
| AOP notification | `qcom,aoss-qmp` at `0xc300000`, 1024 bytes | IPCC `0x406000`, client 0, signal 0 |
| Active requests | apps RSC DRV2 `0x17a20000` | TCS offset `0xd00` |

`0x180` is a regulator level. It is neither a CMD-DB index nor a measured
battery voltage. Houji `99beb109` requests the highest proxy levels in
`HoujiAdspTransport.cpp`. The [NX769J planner](../package/battery/adsp/ProxyPower.h)
selects the first available index at or above each requested level. It
reports failure if either table is too short. Keep XO separate. The clock
specifier does not encode the on value.

REA `inspect-pe-resources` bound the PE files from `uefi.img` to the
following evidence. The board extractor in `scripts/extract-uefi-drivers.py`
returned the PE bytes. An independent PE section walk compared each raw
`.text` span with its HyperOS4 counterpart. Each pair matches. The first
ID in a row is stock. See `out/ios27/ram34/rea.py` and `rea.log` locally.

| Module | Common code SHA-256 | Stock and HyperOS4 evidence |
| --- | --- | --- |
| PILProxyDxe | `6ce6928e2ab95f22cd9dd66f77b131d55b0c3875885d999e733488e5ac77bb93` | `ev_8aa541173873f5093f9fb5962b43faddd93bf8f90a10e68d4199c766f2e8c066` `ev_f41bba3b56c3e0164a9ce58a52762049b7f4faeded8509df9d48b073e8215430` |
| RpmhDxe | `f92b55608ab7fe756bd28a27b74f338b4108c2b53c9ff254bf073b7dc330d573` | `ev_f164be0a390311a4a51aada42628d28e3e8a8aaaee1d4d2ab9c822c2fa590770` `ev_18a4b19f67d2538a229d3d79ec626544424f55608d57b4861ec36d5bd85722d2` |
| RscDxe | `47150b12bc06840569074692d3d726c0b60b92421569cdd93c654ac83eef6c1e` | `ev_1f366da8aa25d35dcb7d6dc02772c1640586e6868a4526c60e794bbf737ffe3d` `ev_947d2ab73f31c9f0ee4eea911f90c9eff355323c0f3ec7e0475940853c017f89` |
| IPCCDxe | `9e3b1212064dac08da24c7e8189acce18f7e79a84e844ed79cdf7fea185eed1c` | `ev_6e11e277b667ac935c3f586a987ed9cf8175aa807c7b9a9447399d6fb6836ae5` `ev_ba5b7f413491adfc154158232261617bd410730365eaab75756e51412c2aaf92` |

The PE files differ outside those sections. The comparison does not identify
which driver ran or which votes survived handoff. The [preimage order](official-adsp-plan.md#factory-load-order)
comes from both `uefipil.cfg` files. `PILDxe` and its proxy are distinct.

## Private loading

`nx769j-adsp-stage=1` runs the streaming audit and the private load together
on the supervised RAM profile; `nx769j-split-ro=1` alone keeps the streaming
audit without the load window. Remove the stage flag to keep the streaming audit
alone. The [ShengUfs adapter](../package/storage/Nx769jRootMedia.h) allocates a temporary
65 MiB XNU window using `KMA_NOPAGEWAIT`. Allocation failure leaves the
streaming verification available and reports `alloc=0`.

The [stage](../package/storage/Nx769jAdspStage.h) places the configuration
first, then the 55 DSP PT_LOAD segments. The offsets are relative to
`0x9de80000`. Each range must fit its own reservation. The reader hashes
the destination bytes, zeroes only the declared BSS and leaves holes alone.
Only a fully verified pair with the `CFGL` prefix can be sealed read-only.
Status 8 denotes a placement failure. No second UFS pass is needed.

The two contiguous buffers hold the complete pinned MDTs in subsystem
order 36 then 1. Each buffer has page alignment, zero padding, a checked
physical span and a cache clean followed by a byte comparison. The adapter
releases both and frees the private load window before returning. There is
no PAS submission, DSP mapping, shared memory publication or power vote.

## Reading CDC

- `ADSP stage` reports allocation, load count, copied bytes, zero bytes,
  read-only sealing, DTB/DSP metadata preparation and submission. Expect
  56 loads and `meta=1,1 submitted=0`. Compare the byte counts with the
  [family table](official-adsp-plan.md#board-reservations), including 56464
  configuration bytes in `copied`.
- `ADSP proxy` reports address, index and selected level for each rail. DRV2
  status and pending bits describe a single sample. Goodix also uses DRV2.
  No idle bit gives exclusive ownership.
- `ADSP aoss` status 0 means open and empty, 1 invalid or unmapped, 2 changed
  during sampling, 3 closed, 4 busy. The mailbox length is read only after
  bounding both spans. No payload or interrupt is consumed.

Repeat `test_nx769j_modem.py` with `NX769J_FIRMWARE` and `NX769J_GPT4` set
as in the [split audit](official-adsp-plan.md#split-audit). The replay checks
all gaps and BSS, end guards, failed reads, digest faults and stale reuse.
`test_nx769j_adsp.py` also checks invalid descriptors and both RSC layouts.

## D94AP RAM34

[Run 34](EARLY-CDC.md#d94ap-ram-run-34) resolved CX `0x30030` index 7
and MX `0x30040` index 4 at level 384. XO was `0x300d0`. DRV2 ID `0x30200`
returned `idle=0x7 pending=0x0`. The AOSS descriptor was version 1 with
magic `0x4d41494c`, box `0x128`, size 728, pending 0 and mask `0x3f`.
The two AP channel words did not indicate UP. RAM34 did not log their raw
values. The private load passed with 24287528 bytes copied, 43396913
zeroed and `sealed=1 meta=1,1 submitted=0`.
