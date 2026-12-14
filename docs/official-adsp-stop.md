# NX769J ADSP interrupts and stop completion

**A zero return from `qcom_q6v5_request_stop` cannot prove a fresh DSP ACK.**
Sysmon can bypass the request. A watchdog can complete the same wait as
`stop-ack`. Capture the source and the transition for each launch.

## Interrupt routes

All four Official Pineapple trees (`vendor_boot.img` offsets `0x8b5cac`,
`0x944ad2`, `0x9d45ef`, `0xa624a5`) and the saved `android-abl.dtb` agree.
At `/soc/remoteproc-adsp@03000000`, pair `interrupt-names` with
`interrupts-extended` by position. `qcom_q6v5.ko` (Q6) looks up each IRQ by
name. Module offsets refer to AArch64 `.text` unless stated otherwise.

| DT name | Provider and cells | Q6 lookup / request | Q6 handler |
| --- | --- | --- | --- |
| `wdog` | PDC `<6 1>` | `0x260 / 0x294` | `0x498` checks the software running flag. |
| `fatal` | `slave-kernel <0 0>` | `0x2a8 / 0x2dc` | `0x668` handles a running fault or logs an offline fault. |
| `handover` | `slave-kernel <2 0>` | `0x338 / 0x36c` | `0x858` calls proxy release at `0x890`, then sets latch `+0x70` at `0x89c`. |
| `ready` | `slave-kernel <1 0>` | `0x2f0 / 0x324` | `0x830` completes start `+0x78` at `0x840`. |
| `stop-ack` | `slave-kernel <3 0>` | `0x388 / 0x3bc` | `0x8b4` completes stop `+0x98` at `0x8c4`. |

- **IPCC** at `0x406000` uses GIC `<0 229 4>`, level-high SPI 229 (INTID
  261). `/soc/qcom,smp2p-adsp` selects IRQ `<3 2 1>` and mailbox `<3 2>`.
  `qcom-ipcc.ko` packs client and signal at `0x47c..0x490`. SMP2P is
  `0x30002`, GLINK `0x30000` and AOP QMP `0`. The handler reads `+0x10`,
  clears the ID at `+0x1c` before dispatch and repeats until `0xffffffff`
  (`0x370..0x3d0`). Sending uses `+0x0c` (`0x6b0..0x6b8`).
- **SMP2P** resolves item 443 by entry name in `smp2p.ko` (`0x834`,
  `0x924..0x95c`). The value lies at `0x24 + 20 * slot`. The thread filters
  `(old XOR new) OR retrigger` by edge before `handle_nested_irq`
  (`0x9ec..0xa1c`, `0xa8c..0xad4`, `0xd80..0xdd8`). Q6 supplies `0x2001`
  (oneshot, rising) for all four zero-flag children. Multiple bits can arrive
  together. Dispatch order cannot establish DSP timing.
- **Watchdog** uses PDC `@b220000`. Range `<0 480 94>` maps pin 6 to rising
  SPI 486 (INTID 518). See `qcom-pdc.ko` `0x674..0x6a4`, `0x70c..0x734`
  and the stock kernel Image SPI translation at `0x74ded0..0x74ded8`.

## Start and stop decisions

Q6 masks handover at probe (`0x378`). Prepare resets both completions,
sets running, clears the latch and enables handover (`0x14..0x2c`).
`qcom_q6v5_pas.ko` (PAS) installs `qcom_pas_handover` at `0x710..0x724`.
Proxy release runs independently of ready. With timeouts enabled, PAS waits
for ready at `0x174c..0x1754`. Q6 masks handover on timeout and returns
`-110` (`0xa0..0xc0`). Ready and stop each allow `0x4e2` ticks, five seconds
at `CONFIG_HZ=250` (Image `IKCFG_ST` at `0x108c530`).

1. Normal shutdown calls `rproc_stop` (Image `0xc0045c`), then subdevice
   hooks (`0xc005e8`) before `ops+0x18` (`0xc00624`). PAS `.rodata+0x44f8`
   selects `adsp_stop` at `0x1aa0`.
2. `qcom_sysmon.ko` registers `sysmon_stop` at `0x3b0..0x3c4`. Its optional
   `shutdown-ack` IRQ is absent (`0x2e4..0x2fc`, `0x354`). An SSCTL QMI
   `0x21` success (`0x904..0x940`) or RPMsg `ssr:shutdown` / `ssr:ack`
   (`0x998..0x9cc`, `0x132c..0x135c`) can set `+0x1b9` at `0x9d8`.
   `qcom_sysmon_shutdown_acked` reads that byte at `0xd0c`.
3. PAS `0x1af0` calls Q6. Q6 clears running `+0xbc` before checking remoteproc
   state 2 and sysmon (`0xf0..0x118`). Other states or a sysmon ACK return
   zero immediately. Otherwise Q6 sets item 429 `master-kernel` bit 0, waits
   on `+0x98` and clears bit 0 even on timeout (`0x130..0x160`). Neither
   update result is checked. `smp2p.ko` rings only on change (`0xf08..0xf30`).
4. Q6 leaves any earlier stop completion pending. With `+0xbc` clear, watchdog
   also completes `+0x98` (`0x4c0..0x4e0`). PAS logs timeout and rejoins
   [shutdown](official-adsp-startup.md#handover-and-shutdown) at `0x1afc`.
   PAS 1, PAS 36 and AOP `off` are separate calls (`0x1b18`, `0x1b5c`,
   `0x1bfc`). Unprepare disables handover and tests the latch (Q6 `0x58..0x68`).
   PAS calls release at `0x1c10` only if handover was missing.

## XNU endpoint lifecycle

Keep one [Smp2pEndpoint](../package/battery/transport/Smp2pEndpoint.h) on
the serialized AP worker from `prepare(generation, owner)` through
`disconnect(generation)`. The [owner contract](official-smp2p.md#owner-integration)
applies to each operation. Check the return code before using `lifecycle()`.
It borrows state for this generation. Copy the evidence before disconnect.

1. After authentication, call `service(generation, event)` on notifications
   and a bounded timer. `event.slot` identifies `slave-kernel` in item 443.
   `Smp2p::MaxEntries` means absent. `baseline` requires all four bits low
   in a real slot. A first high ready or handover supplies no edge. A clean
   ready rise sets `ready`. A handover rise latches `handover` independently,
   including a pulse before ready or a simultaneous rise. Map ready alone to
   `AdspBoot::Started` and both to `HandedOver`. Release proxies once.
2. `Result::PeerFault` invalidates the launch. `fatal` takes priority over
   simultaneous rises. `lost` covers restart, changed features or capacity,
   fewer entries, a missing or moved slot, unsolicited ACK and loss of ready
   before stop. Both flags persist. Retire GLINK. A live binding can still
   service SSR and clear an owned request under separate grants.
3. Retire GLINK before an authorized shutdown. Call `setStop(generation, true)`.
   It checks the peer again under mutex 3 and saves `stopBaseline`
   with bit 3 low before setting only `master-kernel` bit 0. `Waiting` leaves
   the request low. The owner decides whether the DSP is running. Neither
   ready nor handover grants shutdown permission.
4. With `stopping()` true, check the owner's deadline before each `service`.
   `ready` stays false. Only a later bit 3 rise in the same slot latches
   `stopAck` and its first `stopValue`. The first poll can capture it. A
   repeated request leaves the baseline intact. A fault revokes the ACK.
   Record watchdog events separately. Sampling can miss an intervening pulse
   or reset. Revoke the grant on external loss of ownership.
5. Call `setStop(generation, false)` while authorized, including on timeout
   or peer fault. Clear cannot credit a late ACK. A torn or invalid peer
   during stop invalidates the proof while allowing cleanup if the AP item,
   layout and grant remain intact. Set and clear check bit 0 after unlock
   before ringing `(3, 2)`. Require `Ok`, `cleared`, `stopAck` and no fault
   for a completed exchange. After clear, service and a new request return
   `Stale`. Use a new generation for another launch.

`Busy` permits a bounded retry. A damaged AP binding, failed release, lost
grant or failed notification retires the endpoint. The store may be visible.
Preserve reservations and reconcile the AP request before reuse.

[Survey.cpp](../package/battery/adsp/Survey.cpp) currently calls the one-shot
`Smp2pBoot::publish()` and samples a separate read-only observer. Publication
disconnects immediately. Live use needs a persistent endpoint and owner with
authenticated service and shutdown grants. The existing pre-start layout
check requires 443 to be absent. Keep it out of the live polling path.

Run `python -B -m unittest scripts.test_nx769j_transport -v` from the board
root. The [endpoint replay](../package/battery/transport/tests/Smp2pEndpoint.cpp)
exercises startup ordering, stale and fresh ACKs, continuity, clear and
publication failures. The optional [Houji peer](../package/battery/transport/tests/Houji.cpp)
exercises normal stop and refusal after fatal using the reference codec.

## Next hardware checkpoints

- Verify one owner for the shared IPCC receiver before clearing IDs. The
  [board DTS](../dts/nx769j.dts) declares only its mailbox interface.
  Houji `99beb109` `HoujiAdspTransport.cpp` lines 44, 118-126 and 490-497
  match the route. Sheng `639d6a00` `AdspProbe.cpp` line 52 uses `0x408000`.
- Record generation, slot, time, ID and old/new words from a low baseline
  across authentication. Require a clean ready rise. Return `HandedOver` to
  [AdspBoot](../package/battery/adsp/AdspBoot.h) only after **both** events.
  Track one proxy release. Reject fatal, restart or lost continuity.
- Retire GLINK. Correlate the [owned request](official-smp2p.md#owner-integration)
  with a subsequent bit 3 rise, watchdog count and request clear. Preserve
  reservations on uncertain delivery or timeout. Verify both PAS results
  and AOP completion separately before reuse.

## Static evidence

| `D:/FastBOOT/NX769J/Official/9008` | SHA-256 |
| --- | --- |
| `vendor_boot.img` | `c479245c1623d8ed1f41697c44c71a42251b6b1350d5d9a59d2fe0f45f60b1b4` |
| `boot.img` | `a73db91b4b4bf10a84e54abc79ac8e46dc130d2605e526430c8287a41dda0978` |

Fresh Q6 and PAS modules and regenerated disassembly matched the Official
copies in `out/ios27/ram37-startup/`. Under `out/ios27/ram37-stop/`,
`verify.log` records the image checks. `identities.log` maps six ELF hashes
to REA 6.4.0 `inspect-artifact` evidence IDs. Its Windows firmware and ELF
layout providers were unavailable. LLVM and Capstone supplied the instruction
traces. IRQ delivery, sysmon availability and safe release remain unverified
on hardware.
