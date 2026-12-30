# NX769J ADSP startup contract

## Resident update

R313 observed 73 EFI descriptors and full reserved, uncached coverage of
all 16 target regions including both DSP ranges. XNU verified the main
and outside allocations independently. The result covers allocation
exclusion only. No PAS operation was submitted.

The board SCM transport returns the raw x0 and x1 registers. In the
vendor 6.1 tree, `drivers/firmware/qcom_scm.c` returns the first result
word as an integer status for init, memory setup, authentication and
shutdown. Only the support path treats it as a Boolean. R314 fixes the
host adapter and both fixtures. A successful transport with first result
zero accepts an operation. The support query still requires one.
Transport errors remain uncertain and keep the pinned buffers.

**RAM36 leaves both ADSP ranges outside XNU and loader allocations.** The
board reserves them for firmware. The boot evidence cannot establish current
DSP ownership, secure-world permissions or safe AP writes. Keep both ranges
reserved across the handoff.

**The stock AOP target is `adsp`.** The cold path loads the DSP configuration
before Q6 preparation. It sends `on` after `qcom_q6v5_prepare` and the
`rproc_ddr` request, before XO, CX, MX and authentication of the configuration.
This distinction matters when separating the QMP operation from a full launch.

## AOP message and ordering

The two NX769J Android drivers send these strings, each in a zero-filled
**64-byte** buffer. The text lengths are 52 and 53 bytes. The mailbox length
is `0x40` for both.

```text
{class: image, res: load_state, name: adsp, val: on}
{class: image, res: load_state, name: adsp, val: off}
```

The evidence below uses `.text` offsets in the named AArch64 modules from
`vendor_boot.img` unless another section is named. The match table and
relocations select the target independently of the spelling in other ports.

- In `qcom_q6v5_pas.ko` the `qcom,pineapple-adsp-pas` match at
  `.rodata+0x1f40` points through `+0x2000` to the descriptor at `+0x3c18`.
  Its `+0x40` string `lpass` goes to GLINK. `+0x48` names sysmon and PIL
  info. The separate `+0x50` relocation at `+0x3c68` resolves to `adsp`.
  Probe copies it to private offset `0x130` at `0x3b0..0x3b4`. The DT flag
  `qcom,signal-aop` gates `qmp_get` at `0x6f4`. The handle goes to `0x138`.
- `adsp_start` loads that handle and name and passes true at `0x14bc..0x14cc`.
  `rproc_qcom_common.ko` formats the message in `qcom_rproc_toggle_load_state`
  at `0x1c..0x64` and calls `qmp_send` with `w2 = 0x40` at `0x70..0x74`.
- `qcom_aoss.ko` checks capacity including the 4-byte length, requires word
  alignment and serializes sends. At `0x74..0xbc` it copies 16 words after
  the length, publishes the length, reads it back and rings the mailbox.
  The [RAM36 route](official-aop-link.md) has AP length at `+0x128` and data
  at `+0x12c` in the `0x0c300000` descriptor. The peer clearing the AP length
  is the normal send completion. Channel UP, message consumption, DSP ready
  and charger service registration are four separate observations.
- The receiving RISC-V code in `aop.img` compares `load_state`, extracts
  `name`, compares `adsp` with length 5 including NUL, then tests `val` for
  `on`. The corresponding file offsets are `0xcdcc`, `0xcde8`, `0xcf00`,
  `0xce26` in Official and `0xcde2`, `0xcdfe`, `0xcf16`, `0xce3c` in HyperOS4.
  The successful name branch jumps back to the value parser. The parser's
  `0x64` temporary field capacity does not specify the AP transmit length.

## Android cold start

The stock `boot.img` kernel supplies the callback order. In the raw ARM64
Image, `rproc_start` calls `ops+0x60` at `0xc0174c`, prepares subdevices,
then calls `ops+0x10` at `0xc01870`. HyperOS4 uses `0xc34ea8` and `0xc34fcc`.
The selected ops table at `.rodata+0x44e0` maps those slots to `adsp_load`
and `adsp_start`. Its generic prepare slot is empty. Q6 preparation happens
inside `adsp_start`. The separate `adsp_attach` path cannot establish cold
load order.

| Step | Stock call sites in `qcom_q6v5_pas.ko` | Effect |
| --- | --- | --- |
| 1. Load DTB | `0x22a4`, `0x22c0`, `0x22f8` | Request SCM bandwidth on `crypto_ddr`, get `adsp_dtb.mdt`, initialize PAS 36, set up its span and place the configuration. Release this bandwidth reference on return. |
| 2. Prepare Q6 | `0x13fc` | Reset start and stop completions, clear prior handover state and enable the handover IRQ. |
| 3. Request bandwidth | `0x148c`, `0x14a0`, `0x14b4` | Vote `rproc_ddr` when available, then call the two power-domain helpers. Both descriptor lists at `+0x30` and `+0x38` are null here, so both counts are zero. |
| 4. Signal AOP | `0x14cc`, `0x14d4` | Send `adsp on` and check the return before enabling clocks. |
| 5. Enable proxy resources | `0x14e0`, `0x14f0`, `0x1524`, `0x1530` | Prepare and enable `xo`, enable regulators in DT `reg-names` order `cx`, `mx`, then reacquire SCM bandwidth. The optional `aggre2` clock is absent here. |
| 6. Authenticate DTB | `0x1568` | `AUTH_AND_RESET` for PAS 36. |
| 7. Load and start ADSP | `0x15a0`, `0x15dc`, `0x15f4`, `0x162c` | Get `adsp.mdt`, initialize PAS 1, set up memory, place segments, publish PIL info and authenticate/reset PAS 1. |
| 8. Observe startup | `0x1754`, `0x17a8`, `0x17d8`, `0x17e4` | With timeouts enabled, wait for Q6 ready, perform metadata cleanup and drop the SCM bandwidth reference. |

`rproc_ddr` and `crypto_ddr` are distinct interconnect paths. The
[board supplies](official-adsp-loading.md#stock-evidence) request level
`0x180` with current 0 on each rail. `enable_regulators` sets voltage and
load before each enable at `0x26e4..0x2704`. No clock or rail vote follows a
failed `on` in this path. The branch at `0x14d4` goes to `0x1830`, bypassing
`off`. Later clock or regulator failures can reach `off` at `0x182c` before
Q6 unprepare at `0x18c0`. A timeout leaves consumption uncertain. Android
can clear its own length on timeout at `qcom_aoss.ko+0x22c`. With uncertain
ownership, preserve the pending box and stop the attempt.

## Reservations and PAS inputs

The saved Android ABL handoff and all eight vendor trees agree on the enabled
`/soc/remoteproc-adsp@03000000` node. Both `memory-region` targets have
`no-map`. Probe maps index 0 then index 1 with `devm_ioremap_wc` at `0x5d0`
and `0x654`. The [board DTS](../dts/nx769j.dts) preserves both ranges.
All ends below are exclusive.

| Launch order | DT index and region | Physical reservation | PAS | Android `MEM_SETUP` bytes |
| --- | --- | --- | ---: | ---: |
| 1 | 1, `q6_adsp_dtb_region` | `[0x9de80000, 0x9df00000)` | 36 | `0xe000` |
| 2 | 0, `adspslpi_region` | `[0x9df00000, 0xa1f80000)` | 1 | `0x4080000` |

Both modem FAT images have the same geometry for these calls. In
`mdt_loader.ko`, `qcom_mdt_load_no_free` enables PAS initialization. The
worker reads metadata at `0x4e0`, calls `INIT_IMAGE` at `0x740`, then branches
back to the program-header scan. Bit 27 is set on every eligible `PT_LOAD`
including the single configuration segment. The scan at `0x548..0x5bc`
selects `MEM_SETUP` with the reservation base and the highest load end rounded
up to 4 KiB minus the lowest load address. The split reads and BSS zeroing
follow at `0x6b4` and `0x710`. The Android calculation uses the ELF flags
independently of the UEFI override setting.

- The 4,044-byte DTB metadata equals `b00` (148) plus `b02` (3,896). Load the
  entire 56,464-byte `CFGL` in `adsp_dtb.b01`. It contains default, charger,
  audio and QSH trees at offsets `0x11c`, `0xbd7c`, `0xc628` and `0xd358`.
  The load ends at `0x9de8dc90`. The remaining reservation has no declared BSS.
- Main metadata is 8,364 bytes, `b00` (1,876) plus `b56` (6,488). The 55
  loads include BSS-only `b25` and `b55` and end at the reservation limit.
  Keep gaps untouched. The [split audit](official-adsp-plan.md#split-audit)
  binds the full metadata and pieces to one release. The split Android
  reader can fetch the terminal hash piece separately at `0x288`.

### Metadata lifetime

The `no_free` name alone is misleading. The output context controls retention.
`mdt_loader.ko` records a non-null context at `0x4f0..0x508` and skips the
local DMA free at `0x77c`. The pineapple descriptor also leaves its special
32-bit DMA flag at `+0x2c` clear. The normal path allocates through the SCM
device at `0x2ac..0x2cc`. The DMA address is passed to `INIT_IMAGE`.

| Image | Android successful path |
| --- | --- |
| DTB | `adsp_load` supplies an embedded context at private `+0x160` (`0x22d8..0x22f8`). Its DMA metadata survives Q6 preparation and both authentications through the normal ready wait. `0x17d8` frees it and `0x17e0` releases the firmware. |
| Main | Descriptor byte `+0x20` is zero. Probe skips the optional context allocation at `0x3cc..0x3e8`. `0x15d0..0x15dc` passes the null `+0x158` pointer. The worker frees its DMA copy at `0x7ac` after placement, before PAS 1 authentication. The later `0x17a8` helper sees a null context. The firmware object lives until `0x17b4`. |

On a load failure the worker has a PAS shutdown path at `0x770`. A nonzero
status passed to `qcom_mdt_free_metadata` can request shutdown with retry
before freeing (`0x97c..0x9b8`). Authentication failures can panic in the
stock driver. These branches provide no general recovery guarantee for XNU.

## UEFI PIL comparison

Both [PIL configurations](official-adsp-plan.md#factory-load-order) name
`FULL_ADSP_DTB` as the preimage of `FULL_ADSP`. The retail list permits
both. It gives no evidence that either ran before handoff. The `CORE_` pair
selects `core_nhlos_a` separately. The full pair uses the split images under
`\image`. Only the main entry names the proxy GUID, also present at file
offset `0x8088` in both [PILProxyDxe](official-adsp-loading.md#stock-evidence) files.

The following `PILDxe` PE offsets agree across both releases despite different
whole `.text` hashes. Preimage recursion at `0x1d04` precedes the current
image at `0x1d44`. The `elf_split` table at `0x13288` dispatches metadata
load, validation, memory setup, segment load, auth/reset and post-load at
`0x1afc`, `0x1b78`, `0x1bb0`, `0x1be8`, `0x1c10` and `0x1c48`. Proxy events
bracket auth/reset at `0x3a64`, `0x3aec`, `0x3b00`. These are PIL events.
The Android and AOP code above establishes the QMP message.

Two differences matter for a port.

- The configured DTB size is `0x80000`. The no-override branch selects that
  nonzero size after checking the ELF bounds (`0x2a10..0x2a4c`, `0x2af8`).
  The main override branch uses `0x4080000` (`0x2aac..0x2adc`). Both feed
  the size at `0x2b58..0x2b68`. This predicts a larger DTB setup span in
  UEFI than in Android. Neither path fills the reservation just because it
  was reserved.
- The split loader keeps a pool copy and a page-aligned metadata copy
  (`0x34dc..0x34fc`, `0x36a8..0x36c0`). After successful post-load it
  releases both per image and clears their pointers (`0x1ca0`, `0x3e70..0x3e90`).
  Shutdown dispatches the running image at `0x20ac` before recursing to its
  preimage at `0x21a0`.

## Handover and shutdown

`master-kernel` bit 0 requests stop. `slave-kernel` bits 0, 1, 2 and 3 mean
fatal, ready, handover and stop-ack. The `interrupt-names` order is `wdog`,
`fatal`, `handover`, `ready`, `stop-ack`. Following `interrupts-extended`
gives a separate watchdog interrupt and slave indices 0, 2, 1, 3. Both
vendor trees and the captured ABL tree give one ADSP MMIO resource. The
optional second resource queried at `qcom_q6v5.ko+0x22c` is absent, so the
extra RMB poll in the generic driver cannot be assumed here.

- Ready completes the start wait. Handover independently invokes
  `qcom_pas_handover` (`0x113c..0x121c`) to drop regulators in reverse order,
  clocks, proxy domains and the remoteproc bandwidth vote. A handover alone
  leaves `load_state` on.
- `adsp_stop` first requests Q6 stop (`0x1af0`). For a running DSP without
  an existing sysmon shutdown ACK, `qcom_q6v5_request_stop` sets the stop
  bit, waits for completion and clears it (`0x130..0x154`). The stock caller
  logs a timeout and continues at `0x1afc`. A timeout gives no ACK evidence.
- With SCM bandwidth held, the normal pineapple branch shuts down PAS 1
  then PAS 36 (`0x1b18`, `0x1b5c`). It releases the bandwidth reference,
  sends `adsp off` at `0x1bfc`, then calls Q6 unprepare at `0x1c04`. If
  handover never ran it invokes the release callback at `0x1c10`. The
  stock caller ignores the `off` result. Track shutdown and message results
  separately in any future diagnostic.

## Houji and Sheng

Both references set up the AP SMP2P entry and interrupts, wait for the AOP
send to complete, vote the highest CX and MX levels, then run both full PAS
sequences in order 36, 1. They defer even the DTB initialization until after
power. Both `QcomQmp.h` files define `QCOM_QMP_MESSAGE` as `0x64` (100 bytes).
The NX769J sender uses `0x40`. Both `QcomMdt.c` implementations derive the
relocation span from the load extents. Both wait up to five seconds for
ready or fatal and treat handover separately.

| Reference source | Board-specific differences |
| --- | --- |
| Houji `99beb109`, `HoujiAdspTransport.cpp` lines 46, 314-377, 505-570, 604 | Same bases. The `0x4680000` main reservation overruns NX769J by 6 MiB. Publishes AP GLINK items before launch, leaves a timed-out mailbox intact and retains submitted metadata until reset even on error. The failed-start path has no PAS shutdown. |
| Sheng `639d6a00`, `package/AdspProbe.cpp` lines 54, 295-331, 523-598 | DTB at `0x9e980000`, ADSP at `0x9ea00000` with size `0x4680000`. Abandons a timed-out send. Releases metadata after the ready wait, including before shutdown on timeout. Main load or auth failure shuts down the DTB. A failed ready wait requests shutdown of both in reverse order without checking the results. |

## RAM36 memory proof

The baseline is the existing `24A446/ram36/boot-fileset128.img` and
`hw-ram36/boot.img`. Both match `hw-ram36/verified.json` candidate and
readback SHA-256 `4d749677384e493048d80f077c325a5f0de8a53de566ca2d42a657d6a0b5f314`.
The local RAM37 `entry.bin`, `dual.fd`, `DarwinBoot.efi` and `observer.bin`
matched their RAM36 counterparts byte for byte at inspection. The runtime
addresses below come from **RAM36** `hw-ram36/console.log` lines 3-8.

| Consumer | Physical extent or evidence |
| --- | --- |
| Board firmware | [MemoryMapLib](../firmware/Platforms/ZTE/nx769jPkg/Library/MemoryMapLib/MemoryMapLib.c) marks both ranges `MEM_RES`, `Reserv`, uncached and execute-never. The packed FD has the two descriptors at offsets `0xd850` and `0xd898`. Among 66 descriptors only those two intersect the 65 MiB pair. The same table appears in `DarwinBoot.efi` at `0x14c20`. |
| Normal entry and FD | [Entry linker](../firmware/power-on/entry.ld) fixes `0xaa801000` and bounds the entry below `0xaa810000`. [Entry code](../firmware/power-on/entry.S) accepts the normal base or `+0x80000` and uses the FD destination `[0xa7100000, 0xa7400000)` for relocation scratch. |
| Payload and low allocations | The [layout](../firmware/Platforms/ZTE/nx769jPkg/Include/Nx769jBootLayout.h) and decompressed bundle give `[0xa8000000, 0xb2b21000)` including the 128 MiB FAT. The shifted end is `0xb2ba1000`. FDT and initrd must follow the bundle below `0xb8000000`. DXE heap starts there. The 48-page observer occupies `[0xd4ac3000, 0xd4af3000)`. Video starts at `0xe3940000`. |
| XNU | `High_RAM` is `[0x8c0000000, 0x9c0000000)`. [Observer handoff](../firmware/early-cdc/Launch.h) records `PhysicalBase=0x8c0004000`, `MemorySize=0x80000000`. The full managed window ends at `0x940004000`. The mailbox at `0x8c46d8080` is inside it. |

The ten top-level Mach-O segments span VA `0xfffffff007004000` through
`0xfffffff00c988000` exclusive. Translating by the observed physical base
puts their end at `0x8c5988000`, exactly the reported boot-args PA.
`LC_UNIXTHREAD` PC `0xfffffff00ad85488` maps to the logged `0x8c3d85488`.
The saved `qemu-xnu-args.bin` has another physical base, `0xe4204000`.

The packed Apple tree's `/chosen` has **both** `dram-base` and `dram-size`
set to `0x80000000`. That nominal low range includes both carveouts.
`arm_init` records those properties separately as `gDramBase` and `gDramSize`.
The packed XNU `_arm_vm_init` reads boot-args `+0x10` and `+0x18` for
`gPhysBase` and the managed size (`0xfffffff00ad7b74c..0xfffffff00ad7b7a0`).
It sets `avail_end` from that base and size at `0xfffffff00ad7b954..0xfffffff00ad7b964`.
`_pmap_bootstrap` uses `gPhysBase` and page-truncated `avail_end` for
`vm_first_phys` and `vm_last_phys` (`0xfffffff00ad5b45c..0xfffffff00ad5b4a0`).
This resolves the apparent overlap in the Apple tree.

The packed tree requests `darwinboot-memory-size=0x80000000`. Its memory
map has `PackedRAMDisk` and `TrustCache`. It has neither a
`darwinboot-memory-outside` nor a `darwinboot-memory-excluded` table.
The [observer guard](../patches/drivers/DarwinBoot/nx769j-early-cdc.patch)
requires this single 2 GiB window. The actual command line matches the FAT
menu and `payload.json` plus `nx769j-fw=0xFF`. It omits `outside-unused-pil=1`.
Recheck the allocation proof if the window, outside-memory policy or loader
changes.

## What RAM36 established

The active flags were `nx769j-adsp-ro=1`, `nx769j-modem-ro=1`,
`nx769j-split-ro=1`, `nx769j-adsp-stage=1`, `nx769j-aop-link=1` and
`nx769j-smp2p=1`. Lines 926-935 show family 2, 56 loads, 24,287,528 bytes
copied, 43,396,913 zeroed and `sealed=1 meta=1,1 submitted=0`. The
[private stage](../package/storage/Nx769jAdspStage.h) subtracts the DTB base
from each address to index ordinary kernel memory. The RAM36
[adapter](../package/storage/Nx769jRootMedia.h) releases both prepared buffers
and the temporary window before publishing verification. Lines 1006-1009
show the channel ACK and master publication. All 12 numbered link samples
have `slave=0` and `ready=0`. No `load_state` send or PAS call was observed.

For a future XNU attempt, first establish exclusive ownership, acceptable
mapping attributes and a metadata PA range visible to SCM. The high XNU
window makes address truncation especially dangerous. Keep separate prepared,
contiguous, cleaned metadata buffers through the ready wait. If a submission
or shutdown result is uncertain, retain the affected buffers and reservations
until ownership is resolved or reset. This is a conservative XNU lifetime
choice. A previous verification flag supplies no live buffer and a silent
peer cannot establish that an inherited DSP is safe to overwrite.

## Evidence and replay

Inputs are `Official/9008` and `HyperOS4/Firmware/Firmware` under the local
NX769J firmware directory. The stock vendor trees start at `0x8b5cac`,
`0x944ad2`, `0x9d45ef`, `0xa624a5`. HyperOS4 starts at `0x8d1cac`,
`0x960abc`, `0x9f05c3`, `0xa7e46d`. The two `vendor_boot.img` SHA-256 values
are `c479245c1623d8ed1f41697c44c71a42251b6b1350d5d9a59d2fe0f45f60b1b4`
and `8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906`.

- [Board inspection](../scripts/nx769j_adsp.py) passed for the saved ABL
  handoff and both modem FATs. [Map checks](../scripts/check-memory-map.py)
  passed on all eight vendor trees, each with 66 descriptors and 37 fixed
  reservations. Running the same generic map check on the handoff reports
  two uncovered display placeholders, `demura_region_0` and `demura_region_1`.
  Both have zero base and zero length. Neither intersects ADSP.
- Local scratch `out/ios27/ram37-startup/` contains `vendor.py` and
  `modules.py` for LZ4, CPIO and ELF relocations, `core.py` for kernel
  symbols, `aop.py` for the receive path and `stock.py` for PIL and split
  images. The PAS, common remoteproc, AOSS, MDT and SCM modules match in
  `.text` and `.rela.text` across releases. `qcom_q6v5.ko` differs, so
  Q6 offsets refer to Official. Fresh PE extracts matched both SHA-256
  fields of the linked RAM33 and RAM34 REA records. The call traces come
  from disassembly. REA established file identity.
- `memory.py` and `xnu.py` checked the packed FAT, FD, Mach-O, ADT and saved
  handoff offline. The packed `kernel.macho` SHA-256 is
  `c01abd355c6acfaa31fbbbb6ad55c8a7a26874f6ca859be4f3d4504731de473c`.
  The startup ADT SHA-256 is
  `4af3d5932aef34fd07917177504a6186df5f8832b0289dadd8c7987b6f07bd8b`.

## RAM39 PAS coverage

After querying support for both peripherals, [ProxyBus](../package/battery/adsp/ProxyBus.h)
uses `INFO_IS_CALL_AVAIL` for each command below. It leaves the function
number at `0x42000601` and passes `0x02000200 | command` as the query.
The masks use bit `command`. `checked=66 available=66` in hex covers all
four operations. A transport error or non-boolean answer terminates the
survey. Missing commands prevent the following proxy exercise. These results
cannot establish cold ownership or the visibility of the metadata pages.

| Operation | Command | Android descriptor in `qcom-scm.ko` | Argument info |
| --- | --- | --- | --- |
| INIT_IMAGE | 1 | `0x120c..0x1240` | `0x82` |
| MEM_SETUP | 2 | `0x152c..0x1564` | `3` |
| AUTH_AND_RESET | 5 | `0x1780..0x17a8` | `1` |
| SHUTDOWN | 6 | `0x19c8..0x19f0` | `1` |

The [host replay](../package/battery/adsp/tests/PasReplay.h) uses the real
firmware layout with a simulated platform. The first crypto reference ends
after DTB placement. LPASS precedes `on`. The second crypto reference spans
both authentications through Ready. A late Handover may release proxies once.
A stop must first retire GLINK and obtain the [Q6 exchange](official-adsp-stop.md).
Only then can the owner acquire shutdown bandwidth, stop 1 and 36 in order,
withdraw bandwidth, send `off` and release any remaining proxies. Failures
terminate that attempt. The live survey still stops before firmware submission.
