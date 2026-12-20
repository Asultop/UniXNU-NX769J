# NX769J display qualification

Read-only qualification of the inherited display power and MDSS/DPU/DSI
handoff state for the 1116x2480 single-link command-mode OLED. It reports whether the
state a boot leaves behind is one a command-mode DSI0 scanout can take over,
and it writes nothing: the only channel to hardware is a
`uint32_t read(uint64_t)` callback.

This is not a DPU driver and it is not the presentation path. It is the check
that a port runs before it decides the inherited scanout is usable.

| File | Role |
| --- | --- |
| `DpuQualify.h` | Verdicts, injected register map, injected panel description, gate |
| `../tests/DpuQualify.cpp` | Host fixture: one acceptance and one refusal per verdict |

## Host check

```sh
c++ -std=c++17 -Wall -Wextra -Werror -I drivers/Unixnu-sm8650-common/kits/Sm8650Platform \
    package/tests/DpuQualify.cpp -o out/DpuQualify
out/DpuQualify
```

`python3 scripts/test_nx769j_dpu_qualify.py -v` runs the same fixture and checks
the boot handoff checks.

No device or XNU is needed. The fixture uses the shared `Sm8650Mdss.h` register
catalogue and prints one line per case:

```
PASS derived words reproduce the reference gate constants
  matching                 ok               reads=24 frames=3 rate=60000 mHz
  display AHB off          display-ahb      reads= 1 frames=0 rate=0 mHz
  display core off         display-core     reads= 2 frames=0 rate=0 mHz
  wrong mdss id            mdss-id          reads= 3 frames=0 rate=0 mHz
  ...
PASS NX769J DPU qualification accepts the matching state and refuses 21 deviations, one per verdict, with nothing written
```

`reads` is the number of register reads the gate performed, which is how the
fixture pins the read set: it fails on any address its register list does not
declare, and it asserts the exact count for the accepted case (24: 21 before the
latch window and 3 after it).

## Where the gate comes from

The gate is the one
`3rds/UniXNU-caihong-breezeczz/package/PadDpuScanout.inc` applies in
`padQualify()`, lines 910-987, before that port programs anything. Its companion
`PadDpuTables.inc` keeps the SMMU stage-1 tables for the window the DPU fetches
from (`kDpuWindow` 0x10000000, lines 42-44); that is part of programming a
scanout, not of qualifying an inherited one, so no SMMU state is read here.

That port drives a dual-DSI 3000x2120 tablet with four 750-pixel VIG slices, a
738-pixel line, a 2120-line frame and a KTZ8866 backlight over I2C. None of it is
copied:

| Reference | Here |
| --- | --- |
| INTF1 and INTF2 both enabled, its split at `0x160f4 == 6` | one interface wired to DSI0 |
| four VIG pipes of 750 pixels, `0x084802ee` | one pipe of `hActive` |
| 3000x2120, pitch 12000, base `0xd5100000` | 1116x2480, row 4464, base `0xe3940000` |
| 738-pixel line, 2356 and 4712 lines (120/60 Hz) | `hTotal` and `vTotal` from the caller |
| source format `0x237ff` and its pattern | reported, not judged: that is the board's GOP format |
| KTZ8866 I2C backlight | not part of transport qualification |

## Registers the gate reads

Offsets are inside the MDSS window unless marked DSI. The last column is the
evidence for the offset, not for the value.

| Offset | Meaning | Expectation here | Evidence |
| --- | --- | --- | --- |
| GCC `+0x027004` | display AHB CBCR | bit 0 set, and bit 2 set whenever bit 31 reports the branch gated | `PadDpuScanout.inc:896-903`; Linux `gcc-sm8650.c` critical CBCR `0x27004` |
| DISP_CC `+0x009004` | MDSS core CFG_GDSCR | bits 15:16 equal `POWER_UP_COMPLETE` (`1 << 16`) | `PadDpuScanout.inc:904-907`; vendor `disp_cc_mdss_core_gdsc` plus `qcom,support-cfg-gdscr`; Linux `gdsc.c` |
| `0x000000` | MDP_HW_VERSION | `0xa0000000` | PadDpuScanout.inc:920; `.cache/caihong-archive/.../PadProbeResetDxe.c:596,666` |
| `0x016018` | CTL0 flush | 0, before and after the window | PadDpuScanout.inc:922, 1042, 1721 |
| `0x0160f4` | CTL0 interface bitmap | the published interface bits | PadDpuScanout.inc:920; labelled `intf` at PadDpuVblank.inc:286,292; `6` named at PadDpuScanout.inc:1003 |
| `0x0160fc` | CTL0 fetch-pipe bitmap | `1 << 16` for one pipe | PadDpuScanout.inc:921, per-pipe bit at 1512; labelled `fp` |
| `0x0160e8` | CTL0 DSC bitmap | reported only | PadDpuScanout.inc:921; labelled `dsc` |
| `0x005000` | VIG0 size | `(vActive << 16) \| hActive` | PadDpuScanout.inc:930; `0x084802ee` is `(2120 << 16) \| 750` |
| `0x005008` | VIG0 source x/y | `pipe * hActive` | PadDpuScanout.inc:930 |
| `0x005014` | VIG0 source address | the inherited buffer | PadDpuScanout.inc:931 |
| `0x005024` | VIG0 source stride | the panel row bytes | PadDpuScanout.inc:931 |
| `0x005030`, `0x005034` | VIG0 format, pattern | reported only | PadDpuScanout.inc:932 |
| `0x045000` | LM0 op mode | reported only | PadDpuScanout.inc:962 |
| DSI `+0x004` | DSI_CTRL | controller and command enable | [panel transport](../../../docs/official-panel-transport.md):57 |
| `0x036000` | interface timing-engine enable | 1 for the wired interface, 0 otherwise | PadDpuScanout.inc:922 |
| `0x03600c` | interface frame total | `hTotal * vTotal` | PadDpuScanout.inc:1000, 1048 |
| `0x0360a8` | interface counter enable | reported only | `3rds/UniXNU-houji-Kizashi3/patches/xnu/sweet-display.patch:436-441` |
| `0x036004`, `0x0362b4` | INTF_CONFIG, INTF_TEAR_AUTOREFRESH_CONFIG | bit 31 of either selects the MDP counter | NX769J vendor `sde_hw_intf_get_frame_count` |
| `0x0360a4`, `0x0360ac` | INTF_MDP_FRAME_COUNT, INTF_FRAME_COUNT | the selected source must advance across the window | NX769J vendor `sde_hw_intf.c` lines 609–625 |
| `0x0360b0` | INTF_LINE_COUNT, low 16 | below `vTotal`, both samples | PadDpuScanout.inc:2068-2074; [panel transport](../../../docs/official-panel-transport.md):80 |

`CTL_FETCH` and `CTL_FLUSH` do not use the same encoding. The fetch bitmap uses
bits `16+i`; the firmware flush mask uses VIG bits 0, 1, 2 and 18. The gate now
keeps `Expect::fetchPipes` and `Expect::flushPipes` separate and the host fixture
proves that a fetch bit in `CTL_FLUSH` is refused.

The latch evidence is the pair: the flush word has to read zero and the frame
counter has to advance across the same window. PadDpuScanout.inc:1719-1722
accepts a latch only when both hold, and 2061 treats a stationary counter as a
reason to retry.

## Display power gate

The inherited DPU is not read until the GCC display AHB and MDSS core domain
are live. This follows `padDisplayBusLive()` at
`PadDpuScanout.inc:896-907`, which checks the absolute words at `0x127004` and
`0xaf09004` before mapping MDSS. The shared header carries GCC
`0x100000/0x1f4200`, DISP_CC `0xaf00000/0x10000`, and both offsets. The vendor
DTB identifies `disp_cc_mdss_core_gdsc` at `0xaf09000` and marks it with
`qcom,support-cfg-gdscr`, so the gate reads the `CFG_GDSCR` word at `+0x4`.

The AHB condition preserves the reference exactly. Bit 0 must be set. If bit 31
reports the branch gated, bit 2 must also be set. The core check requires the
`POWER_UP_COMPLETE` bit and rejects `POWER_DOWN_COMPLETE`.

## Boot probe

`DpuQualifyProbe.cpp` maps GCC, DISP_CC, MDSS and DSI0 and runs the gate after
GOP validation. A diagnostic build can disable it with `nx769j-dpu=0`. The gate checks the two power words before MDSS, so a
powered-down display does not produce a blind MDSS read. The probe waits 50 ms
between the two frame-count samples and writes no hardware register.

The result is one CDC line. Acceptance requires `qualify=ok` and a nonzero
frame delta. A live power pair alone is not a visible-frame result.

## What the caller supplies

`Layout` carries the register map; `Panel` carries the mode. Neither has a
default, and `sm8650()` is a named catalog rather than an implicit one.

Panel fields: `hActive`, `vActive`, `hTotal`, `vTotal`, `stride`,
`scanoutBase`, `pipes`, `links`, `firstIntf`. For NX769J the fixture uses
1116, 2480, 1708, 2552, 4464, 0xe3940000, 1, 1, 0, from
[docs/official-panel-transport.md](../../../docs/official-panel-transport.md)
lines 33, 37, 64 and 68.

## Shared catalogue

SM8650 block offsets, `MDP_HW_VERSION`, the CTL bitmaps, the DSI_CTRL mask and
the two display-power words live in
`drivers/Unixnu-sm8650-common/kits/Sm8650Platform/Sm8650Mdss.h`. `sm8650()`
maps that catalogue into `Layout` and invents no offset. Panel geometry remains
in `Panel` and has no shared default.

## What a device run has to confirm

None of these can be settled on the host.

1. `0x0160f4` is 2 for interface 0 on this board. The reference constant proves
   only that its two interface windows own bits 1 and 2; which window owns which
   bit, and therefore whether the single-interface value is 2 or 4, needs one
   read of a running command-mode scanout.
2. `0x0160e8` is not gated. The reference reads 15 with four DSC slices; this
   panel uses two 558x20 slices, so the value is expected to differ. Record it
   before deciding whether to gate it.
3. `DSI_CTRL` bits 0 and 2 must both be set in command mode. The mask comes from
   the msm_drm write path, not from a readback of this controller. If only bit 0
   reads on a working command-mode panel, `Layout::dsiCtrlMask` becomes 0x1.
4. `0x03600c` holds `hTotal * vTotal`. The reference writes and reads back that
   product, so the value is its own programming; a stock splash programs the
   same field from its own mode. If the stock value differs, drop the check
   instead of changing the arithmetic.
5. The frame counter can be gated off. `sweet-display.patch` sets `0x0360a8`
   bit 0 before trusting `0x0360ac`. This unit only reports that word, so a
   refused `frame-stuck` on a live panel has to be read together with it.
6. Sampling the line counter at one instant cannot prove cadence, and neither can
   the frame delta from a single window: report `milliHz`, do not gate on it.
7. The power gate needs one inherited scanout where AHB bit 0 and CFG_GDSCR
   bit 16 are set, plus a refusal control with the scanout still dark. Do not
   derive the expected words from the NX769J device's nominal regulator names.

## Refresh switching

The NX769J Android display driver enables the MDP counter on DPU 10
(`sde_hw_catalog.c` lines 2504–2505). The Official and HyperOS4
`msm_drm.ko` implementations of `sde_hw_intf_v1_get_status` select the
same two registers at text offsets `0xebc1c..0xebc58` and
`0xebe40..0xebe7c`. The live probe reads both selector words at each
endpoint, adding four reads to the 24 in the generic qualification fixture.
Run `python -B scripts/test_nx769j_panel_refresh.py` to check that a
stationary selected counter or a change of source blocks qualification.

`Nx769jPanelRefresh.h` contains the Magic9 60/90/120 Hz switch arrays.
For paired command mode, first confirm the R45 splash state and normalize
the inherited divisor to one. The test image requests 120 Hz explicitly.
The switch checks the 60 Hz baseline, pauses automatic transfers, waits
for DSI0 idle, then sends all 38 LP packets. It changes the tear counter
from 125 to 62 while preserving its high bits and resumes automatic fetch.
It keeps the inherited PHY, DSC, SMMU and both VIG source offsets.

The driver publishes 120 Hz only after two consecutive 250 ms MDP counter
windows qualify. A failed send or measurement selects the complete 36-packet
60 Hz set and restores the trigger, tear counter and automatic fetch. If
recovery cannot be confirmed, mapping fails. A busy controller before the
switch leaves the panel at the qualified base rate. The host register
model covers these failure cases. R82 exercised the successful path on
the phone. Its two windows recorded 30 and 31 advances. The 75 longer
windows ranged from 120.64 to 120.76 Hz. The counter measures the display
controller. The test includes no independent optical measurement.

## Not covered

The qualifier does not bring up the DSI PHY or control the backlight.
The refresh unit owns the DSI command-DMA packet path for these switch arrays.
`Nx769jDpuSmmu.{h,cpp}` plans and can install a display-owned stage-1 table for
the inherited `0x1c00` stream, but its live SMMU ownership, translation and
fault behavior remain device evidence. The physical panel response and every
MDSS branch clock also remain device evidence. The power gate proves only that the display bus
and core domain were live at sample time.
