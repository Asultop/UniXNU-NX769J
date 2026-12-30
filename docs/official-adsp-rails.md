# NX769J ADSP proxy rails and DRV2 readback

## Resident PMIC controls

R309 on 24A446 verified a complete Goodix transaction on TCS0 and then
read these control pairs twice through the shared primary SPMI observer.
The PPID includes the slave. The identity word covers offsets 4 and 5.
VSET uses 0x40 and 0x41. Control uses mode at 0x45 and enable at 0x46.
An enable bit of zero leaves the setpoint stored. It cannot prove the
output voltage or determine which DRV last requested it.

| Resource | PPID | Type word | VSET in mV | Control |
| --- | --- | --- | --- | --- |
| ldob14 | 0x1ce | 0x9104 | 3200 | 0x8007 |
| ldob15 | 0x1cf | 0xae04 | 1800 | 0x8007 |
| ldoc3 | 0x2c3 | 0xad04 | 1200 | 0x8003 |
| ldok6 | 0xac6 | 0xad04 | 1776 | 0x0007 |
| smpc1 | 0x29b | 0x111c | 1256 | 0x8007 |
| smpc3 | 0x2a1 | 0x111c | 976 | 0x8003 |
| smpc6 | 0x2aa | 0x111c | 1856 | 0x8003 |
| smpc2 | 0x29e | 0x111c | 852 | 0x0007 |
| smpi4 | 0x8a4 | 0x111c | 852 | 0x0007 |
| smpd4 | 0x3a4 | 0x111c | 552 | 0x8007 |
| ldod2 | 0x3c2 | 0xad04 | 824 | 0x8003 |

Both pinned AOP configuration images have their peripheral bitmap at
0x2d2c. Each row has 32 bytes. LDO positions start at 0xc1. The SMPS
bank includes multiple peripheral types. R308 rejected the 0x99 origin
and found 0x161c blocks with zero settings. R309 found one valid
controller per supply at 0x9b plus three times its zero-based index.
The map in `package/keys/Nx769jRailSense.h` checks both the identity and
the limits from the two firmware records. It follows WCN supply order
and includes the two VRM aliases for the ADSP.

R310 adds an opt-in comparison on the Goodix slot. Set
`NX769J_TCS_CONTROL=1` when compiling the Q6 driver with managed cooling
and pass `--tcs-control` to the supervised shadow packer. The control
checks the eleven observations and live AP endpoint before each session.
Only reads of 0x41600, 0x41604 and 0x41608 can trigger. CMD_DATA remains
untouched. The driver records the first pending response and the final
pre-retirement response. It retains the AP reservation after uncertain
cleanup. A match grants no access to an inherited ARC or BCM vote.

On the R310 handset, TCS0 returned 0x80000c80, 0x80000001 and 0x80000007
at both sample points. The old comparison against 3200, 1 and 7 returned
code 5. The complete words differ by bit 31. All three commands retired
and the Q6 check released the AP reservation. The earlier TCS1 zero
readings remain unqualified. R311 requires this exact tagged tuple for
the TCS0 control and preserves the existing TCS1 comparison. It never
masks the upper bit of an arbitrary response.

## Board result and production limit

RAM51 completed three sets of ARC reads. Before, active and restored
responses all read `0,0,0` instead of reaching `7,4,3`. `rc=5` with
`release=0 held=0` is a failed comparison, not a confirmed zero baseline.

RAM52 compared the already completed Goodix L14B request against three
DRV2 reads. Addresses `0x41600`, `0x41604` and `0x41608` should report the
3200 mV, enabled and HPM requests (`c80,1,7`). All three commands completed
but returned zero. RAM53 cleared only the command wait mask for this control.
RAM53 and RAM54 still reported `rc=5 complete=3 raw=0,0,0 match=0 held=0
wait=0`. The response bit, interrupt, idle and restoration checks remained.

Do not infer rail voltage, a safe rollback value or DSP ownership from
these responses. The [survey](../package/battery/adsp/Survey.cpp) inhibits
ARC raises, AOP load-state and PAS submission. Staging and CPU-side checks
are not a DSP launch. Require an independent known-good readback and a
verified restoration before exercising the activation contract below.

## What the AP can read

Use three synchronous RPMh reads under one AP owner. Qualcomm's
[Maulik Shah](https://lore-kernel.gnuweeb.org/lkml/pldvmkjm7muflwti25rc24so3jbkxgyg3uhk2btuzpimjv5emc%4062wz5dyksjr4/T/)
explains in the two October 23, 2025 replies that reads of ARC, BCM and VRM
return the HLOS/DRV2 request. Other DRVs can independently hold the rail up.
The result says nothing about measured voltage or DSP ownership.

[Patch v6 1/4](https://lore.landau.one/lkml/d8415f6d-3324-4e3a-905b-7ea8c39bd2c4%40packett.cool/T/)
uses one active command per read, bypasses the software vote cache and takes
command 0's response before retiring the slot. Linux
[rpmh-rsc.c](https://github.com/torvalds/linux/blob/master/drivers/soc/qcom/rpmh-rsc.c)
confirms this in `__tcs_buffer_write`, `tcs_tx_done` and
`rpmh_rsc_reg_offset_ver_3_0`. V3 uses length 8 and response bit 8. The
four-byte read length starts at v4.5. The read message is **`0x108`**.
It leaves write bit 16 clear and skips `CMD_DATA`, including during cleanup.
**The vote stays unchanged, but this operation writes TCS control registers.**
A passive survey or a caller without DRV2 ownership cannot issue it.

### Limits of the stock alternatives

- Both `qcom_stats.ko` files use the `qcom,rpmh-stats-v4` SRAM at
  `0x0c3f0000/0x400`. `cx_stats_get_ss_vote_info` (`0x828`) requires 28
  bytes and sends `{class: misc_debug, res: cx_vote}` through QMP at `0x898`.
  It reads seven words at `0x8e4..0x92c` after calculating the record offset.
  AOP (`0x10554..0x105b8` Official, `0x1056a..0x105ce` HyperOS4) samples
  the low nibble of CX in successive DRV rows, skipping masked rows. This
  sample covers CX alone. The SRAM may be stale without the QMP request.
- In both `DALSys` images, `0x40cc0` describes AOSS at `0x0b000000`.
  `0x36ea8` identifies `RPMH_ARC_ARC_VT` at `+0x600000`, length `0x1f0000`.
  AOP at `0x19d8..0x1a1c` uses row stride `0x10000` and resource stride
  `0x10`. `sys_pm_vx.ko` names Pineapple row 2 HLOS (`.rodata+0x658`).
  Together these suggest `0x0b620030`, `0x0b620040` and `0x0b6200d0`.
  Neither AP read permission nor the interpretation of all three direct
  entries is established. The adapter never maps this table.
- `rpmh-regulator.ko` at `0x254c..0x2550` returns a cached selector from
  driver data. DT initial levels, cmd-db, saved TCS payloads and idle bits
  also fail to establish a current AP vote. Leave missing values unknown.

## Stock resources and ordering

The inputs are `Official/9008` and `HyperOS4/Firmware/Firmware` under the
NX769J firmware directory. Android offsets below are relative to the named
ELF section (`.text` by default). UEFI offsets are RVAs and AOP offsets are
file offsets. The four Pineapple trees per `vendor_boot.img` and the saved
ABL handoff agree on [ADSP resources](official-adsp-loading.md#stock-evidence).
The [AOP templates](official-power-firmware.md#clock-and-rpmh-evidence) at
`0x1e000` and `0x1e5d0` in both builds agree on these entries.

| ARC resource | RPMh address | Accepted raw vote | Proxy request | Data |
| --- | --- | --- | --- | --- |
| `lcx.lvl` | `0x30030` | 0 through 7 | level `0x180` | 7 |
| `lmx.lvl` | `0x30040` | 0 through 4 | level `0x180` | 4 |
| `xo.lvl` | `0x300d0` | 0 through 3 | `xo_pad` on | 3 |

`qcom_q6v5_pas.ko` resolves `xo` at `0xd04..0xd14` and reads `reg-names`
and the voltage/load pairs at `0xdfc..0xee8`. Both rails request `(384, 0)`.
`rpmh-regulator.ko` stores the ARC selector before aggregation at
`0x24cc..0x24d8`. The [planner](../package/battery/adsp/ProxyPower.h)
resolves the level against each live table. The adapter checks the complete
three tables against the board entries before activation.

The XO value comes from `clk-rpmh.ko`. Both copies have the same code and
relevant relocations. The Pineapple match at `.rodata+0xbb0` leads through
`.rodata+0xef0` to `.data+0x2ea0`. Clock 0 at `.data+0x2f88` is the
fixed-factor `bi_tcxo`. Its parent at `.rodata+0x1918` is `xo_pad`. The
parent object at `.data+0x34c8` names `xo.lvl` at `+0x18`, has address
offset 0 at `+0x24`, **on value 3 at `+0x28`** and state mask 7 at `+0x38`.
The driver combines the peer requests at `0xf0..0x110` and sends the active
value at `0x178..0x198`. Both AOP images also contain `(0x006200d0, 3)`
(Official `0x1f588/0x1f918`, HyperOS4 `0x1f5d8/0x1f968`). These initializers
cannot tell which AP clients still need XO.

`adsp_start` sends load-state on (`0x14cc`), prepares and enables XO
(`0x14e0/0x14f0`), then enables CX and MX in DT order (`0x1524`,
`0x26e4..0x2704`). Failure unwinds the regulators in reverse at
`0x17f0 -> 0x2bfc`, then clocks, then load-state off at `0x182c`.
`qcom_pas_handover` (`0x113c..0x11c8`) also releases regulators before
clocks. The adapter implements the active votes only. The caller coordinates
QMP, bandwidth, PAS, handover and any shutdown. It must exclude sleep/wake
transitions for the duration of the reservation.

## DRV2 layout

`/soc/rsc@17a00000/drv@2` maps `0x17a20000/0x10000`. Channel 0 describes
`(2,3) (0,2) (1,2) (3,0) (4,1)`, with active TCS 0 through 2. Both
`qcom_rpmh.ko` copies select `.data+0xa28` at `0x3834..0x3854` for major
version 3. This agrees with Linux's v3 table. All offsets are bytes.

| Origin | Registers in order | Offsets |
| --- | --- | --- |
| DRV2 + `0xd00` | IRQ enable, status, W1C | `0`, `4`, `8` |
| Previous origin + `slot * 0x2a0` | wait, control, idle, command enable | `0x20`, `0x24`, `0x28`, `0x2c` |
| Slot base + `cmd * 0x18` | message, address, data, status, response | `0x34`, `0x38`, `0x3c`, `0x40`, `0x44` |

In both [RpmhDxe images](official-adsp-loading.md#stock-evidence), the DRV2
branch at `0x76b4..0x76d4` adds `0x20000`, the two strides and `0xd44`,
then loads a 32-bit response. **TCS1 CMD0 response is DRV2 + `0xfe4`**
(`0x17a20fe4`). Status is at `+0xfe0`. The generic UEFI buffer writer at
`0x783c..0x7914` also stores a data word. Follow Linux's read-specific path
for that distinction. Stock Android's `__tcs_buffer_write` (`0x1834..0x1a58`)
uses `0x10108` for response-required writes. `__tcs_set_trigger`
(`0x1a80..0x1c68`) clears trigger and mode before setting mode bit 16 and
trigger bit 24. `tcs_tx_done` clears enable and wait before W1C at
`0x4250..0x4284`.

RAM36 `hw-ram36/console.log` lines 471-474 report counts 8/5/4, selectors
7/4, XO address `0x300d0`, DRV ID `0x30200`, idle mask 7 and pending 0.
Lines 773-774 show Goodix L14B on TCS0 in 170 us with statuses `0x10101`.
There is no NX769J live ARC response or ADSP proxy result in those samples.

## Owner and recovery contract

The [adapter](../package/battery/adsp/AdspRails.h) takes a long-lived bus.
Serialize calls on one worker. Its reentry guard does not synchronize CPUs.

```cpp
bool acquire(nx769j_power::AdspVotes &prior);
bool owned();
void release();
uint32_t read(unsigned byteOffset);
void write(unsigned byteOffset, uint32_t value);
void delay(unsigned microseconds);
```

- `acquire` must exclude all other AP DRV2 writers and IRQ consumers and
  keep the three AP requests stable until `release`. Return false if the
  worker lacks that authority. `owned()` must check continuity of the same
  grant. Use ordered 32-bit accesses relative to `AppsRsc::Base` and bounded
  callbacks. Leave `prior` at its default `~0u` in production.
- `snapshot(out)` always reads LCX, LMX and XO in sequence under one grant.
  It publishes all three only after clean release. Failure leaves all fields
  unknown. The owner must validate the board resources before authorizing
  this fixed-address operation. A successful snapshot expires at release.
- `activate(cx, mx, xo)` takes a fresh grant and rereads all three before
  the first raise. Tests can inject a complete prior triple in `acquire`.
  A partial injection or an out-of-range response gives `Unknown` without
  any vote write. Preserve the full response word for range checks. Raise
  only missing requests in XO, CX, MX order. Success keeps the reservation
  even when every request was already sufficient.
- `rollback()` at a confirmed handover or safe abort restores exactly the
  changed votes in reverse order. Check `held()` after **every** call. If
  true, keep the bus, mapping, adapter and reservation alive. A failed
  attempt can still have an outstanding transaction. There is no destructor
  cleanup. `Lost` blocks all further MMIO, including attempts to use a later
  grant to repair the old transaction. Escalate to the owner in that case.

Each command requires idle, disabled active slots, clear active IRQs and an
untriggered TCS1. The adapter saves disabled slot fields, programs CMD0,
sets enable bit 0 and preserves unrelated IRQ enables. The L14B read
control clears the wait mask. It polls at
most 10,000 times with 10 us between polls. A fresh bit 1 IRQ, idle status 1,
matching command and `0x10100` or `0x10101` are required. Other status bits
remain unverified on this board. Timeout or incomplete status leaves the
transaction untouched. A later `rollback()` under continuous ownership can
retire the original command without replay, acknowledge only bit 1, restore
the slot and unwind up to three votes. A delayed read is discarded.

## Other DRV2 clients and host checks

Houji `99beb109` batches CX, MX and XO on TCS1, waits for IRQ plus idle,
keeps an uncertain transfer intact and drops votes to zero at handover.
Sheng `AdspProbe.cpp` sends CX and MX and can report success after missing
the IRQ. Neither policy establishes the previous AP requests on NX769J.

The D94AP [Goodix bus](../package/touch/GoodixBus.cpp) now uses the
[shared DRV2 voter](../package/touch/GoodixVote.h). It retains L14B at
3.2 V in HPM. The voter selects an idle active slot with no retained trigger,
saves its commands and waits for a fresh interrupt, idle state and all three
completions. It restores the command words, wait, control and original IRQ
bit before releasing ownership. A failed transfer keeps the reservation.
Other profiles retain the previous bus implementation.

Run the [host test](../package/battery/adsp/tests/AdspRails.cpp) from the
checkout with the scratch directory present.

```sh
g++ -std=c++17 -Wall -Wextra -Werror package/battery/adsp/tests/AdspRails.cpp -o out/ios27/ram37-rails/AdspRails.exe
out/ios27/ram37-rails/AdspRails.exe
```

The mock checks all 160 prior triples with both readback and injection,
forbids DATA access on reads, changes the baseline between calls and injects
late completions, dropped writes, slot conflicts and loss of ownership.
