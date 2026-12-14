# NX769J display timing on RAM27

**Keep the inherited scanout and `vsync=60`.** On 24A446, 115.211391 s elapsed from GOP registration to first successful swap validation. The first retirement followed 30.518 ms later. The largest delay precedes the first validated frame. The evidence supports improving the host summary and reducing synchronous preview work. It does not identify a missing frame trigger, a panel mode change, or a wait that can safely be removed.

## Where the time went

Times below come from bracketed kernel timestamps in `D:/UniXNU-NX769J/24A446/hw-ram27/boot.cdc` (493,507 bytes, SHA-256 `bbec27dc00fe9d908dc58640d5aaa990581be4401009f3b0e1fa1fb3e1f03c62`). Offsets are hex byte positions of the message text. Ignore duplicate unprefixed echoes. `out/ios27/ram27/hw.log` reports selected host arrival times.

| Device seconds | Offset | Observation |
| ---: | --- | --- |
| 27.862692 | `bbd3` | GOP registered. The driver creates the timer at 27.863332. PM stage 4 returns success for state 1 at 27.863454. |
| 102.963095 | `27ff9` | First logged open, PID 59, `thermalmonitord` (`20553`). |
| 108.238059 | `2d486` | PID 61, `backboardd` (`20799`), opens successfully. `s_map_display_type` reports type 0 at 108.238471. |
| 110.201021 | `2dd21` | PID 115, `MobileGestaltHelper` (`2af0c`), opens. Counters still read zero at 118.606389. |
| 143.074083 | `3ff9f` | First accepted swap, BGRA, stride 4608. The default surface stride is 4480 and GOP stride is 4464. |
| 143.104601 | `40455` | First retirement after a full 11,070,720-byte copy. |
| 279.642479 | `74d61` | Five accepted, five copied, five retired. Zero refusals, blanks or transfer errors. The last unprefixed totals at `774a9` agree. |

The interval from the `backboardd` open to validation is **34.836024 s**. The client hook logs after the family call inside `newUserClient` returns. No submitter ID or selector 6 wait duration accompanies validation. A `request_power_change` message at `3fdc2` lacks its own timestamp. These records cannot assign the delay to a client, power transition, scheduler or queue. CPU wakeup warnings for `backboardd` and SpringBoard (`4f58c`, `5ab37`) give no display wait stack.

The first three validation-to-retirement intervals were 30.518, 25.974 and 26.553 ms. **3.014592 s** elapsed between retirement 2 and validation 3 (143.162891 to 146.177483). The reported 3,040,901 us maximum gap measures time between copy callbacks and includes that interval. It cannot measure panel FPS.

For copy 1, `402ff` reports 1,771 us of copy work and `403a9` reports 8,597 us of synchronous probing. The 8,526 us capture at `401d1` falls inside the probe. Subtracting copy and probe leaves about **20,150 us unassigned** across both sides of the callback. Mapping, cache maintenance, row drain, logging, scheduling and family completion lack individual durations. No trace establishes a one-refresh sleep.

[Preview replay](../scripts/nx769j_gop_preview.py) yielded one CRC-checked 1116 x 2480 logo at device time 143093324 us. Its decoded pixels match `previews/gop-1-copy-1.png`. Repeated logos are suppressed after the first sample. There is no recorded `phase=other` or handoff. A source preview cannot establish physical scanout, TE cadence or first visible UI.

## Stock frame delivery and RAM27

- **Stock mode data.** Using `out/ios27/stock-panel/dt.py`, all 64 properties in each of the three Magic9 timing nodes match between `D:/FastBOOT/NX769J/Official/9008/dtbo.img` entry 16, fragment 31, and the saved ABL tree. Frame rates at image offsets `353012`, `354006`, `3551a6` are 60, 90 and 120 Hz. All specify 6235 us MDP transfer time. The [firmware analysis](official-panel-transport.md#firmware-handoff) records a 60 Hz XML mode and auto-refresh count 2. The inherited count and actual cadence remain unknown.
- **Stock kickoff.** In `super.img` member `vendor_dlkm/lib/modules/msm_drm.ko` (SHA-256 prefix `955ab7775d1f2ec2`, offsets relative to `.text`), `sde_encoder_phys_cmd_trigger_start` branches on frame count. Nonzero calls `_sde_encoder_phys_cmd_config_autorefresh` at `824e4`. The zero path calls `sde_encoder_helper_trigger_start` at `82500`. The configuration helper compares the cached enable flag at `84650-84658` and can return before storing the count at `84670`. `wait_for_commit_done` can wait for the write pointer (`816a8`) and `wait_for_tx_complete` can wait for idle (`82300`). The DSI command DMA setting `trigger_sw` alone says nothing about a missing GOP kickoff.
- **RAM27 scheduling.** [Board arguments](../board.toml) and `out/ios27/ram27/status.json` select CPU presentation. In the pinned `GopFramebuffer/NativeLegacyDisplay.cpp` (local copy `out/ios27/ram20/`, pin `cf3b4297`), `startVsync` reports event 4 on timer creation. `armVsync` requires a notification client. `vsyncTick` reports event 1 after calling the sender. `kickSwapQueue` can proceed without an armed timer, `presentNotDue` returns false on iOS, and `finishTransfer` rechecks the queue after retirement. The 60 Hz path leaves the family refresh attributes intact. `registerService` and `getRefreshAttributes` override the interval only for 61 to 240 Hz. Changing `vsync` cannot select a Magic9 mode.
- **Cross-check.** Both RAM27 and RAM19 (`hw-ram19/boot.cdc`, SHA-256 prefix `423cf6db83eafe61`) record event 4 without event 1. RAM19 reached 920 copies and 921 retirements including one blank. Missing notification logs alone cannot diagnose starvation. The SM8650 reference `3rds/UniXNU-houji-ios27-hannana26/board.toml` also selects CPU presentation at 60 Hz. Its `package/LegacyDisplayProbe.cpp` counts all six event types. Its panel timing does not establish NX769J timing.

The [builder](../scripts/build-gop-legacy-display-27.py) stages the BGRA callback. Checked against `ram27/development.macho` (SHA-256 prefix `676c0e35d6ebd311`, matches `kernel.json`), native VAs below use base `0xfffffff007000000`. The client-list check at `+bb52f8` can skip arming and continue at `+bb5360`. On the CPU path, cache flush `+bb6148` precedes the timed region `+bb6204` to `+bb6314`. `dsb sy` at `+bb630c` precedes the callback `+bb6378`, preview `+bc2560`, panel completion `+bc2568` and `finishTransfer` call `+bb6538`. This sequence establishes store ordering only.

## Changes after RAM27

The host now keeps the first and latest complete GOP counts and timings,
up to 16 distinct client PIDs and four PM stages. It ignores echoes and
regressions. See the [display switches](../package/display/README.md) for the
optional timing-only capture. Compare matched logo frames before attributing
a speed change to preview conversion. That work starts after validation.

The status worker samples all six vsync counters and the first client,
validation, prepare, copy and retirement timestamps. These are independent
milestones. `kickOnce` can call prepare twice. To investigate a long wait
before validation, correlate client submission with the worker timestamps.

## Offline replay

Run this Python from the board root with `python -B`. It reads the saved capture and keeps the preview in memory. The first three pairs use the early samples in this capture. Later samples need explicit request IDs.

```python
from pathlib import Path
import re, sys
sys.path.insert(0, 'scripts')
from nx769j_cdc_boot import ObserverText
from nx769j_gop_preview import captures
raw = Path('D:/UniXNU-NX769J/24A446/hw-ram27/boot.cdc').read_bytes()
def stamps(marker):
    pattern = rb'\[ *([0-9]+\.[0-9]{6})\]: NX769J GOP ' + marker
    return [int(t.replace(b'.', b'')) for t in re.findall(pattern, raw)]
v, r = stamps(b'swap valid=1'), stamps(b'retired=')
assert [b - a for a, b in zip(v, r)] == [30518, 25974, 26553]
frame, = captures(raw)
assert (frame.copy, frame.us) == (1, 143093324)
for size in (1024, 4096):
    observer = ObserverText()
    for i in range(0, len(raw), size):
        observer.console(raw[i:i + size])
    print([s for s in observer.progress.events.values() if 'GOP ' in s])
```

The static checks used Python FDT, ELF and Mach-O readers with Capstone. The Windows REA ELF provider was unavailable. No new device observations or performance tests were made.
