# NX769J battery transport

The [transport](../package/battery/transport/Transport.h) processes native
GLINK commands in caller-owned RAM. It carries the existing
[Battmgr GETs](../package/battery/adsp/Battmgr.h) directly on
`PMIC_RTR_ADSP_APPS`. The [kernel survey](official-adsp.md) observes link
metadata only. This code has no live FIFO adapter, SMEM writes, doorbells,
firmware loader, DSP startup or power source publication.

## Route and evidence

The reference is `3rds/UniXNU-houji-lonzzi` at
`99beb109d66d24d3a1780901cb8958ec3fb24b06`, under
`kernel/overlay/iokit/Kernel/houji-ufs-root/battery`. `QcomSmp2p.c` and
`QcomGlink.c` define the layouts. `HoujiAdspTransport.cpp` and
`HoujiBattery.cpp` show the passive PMIC channel and the separate `IPCRTR`
client. See the [retained license](../package/battery/adsp/LICENSE).

The stock replay checks `Official/9008/modem.img` and `vendor_boot.img`
against pinned SHA-256 values. The 516-byte `image/battmgr.jsn` registers
`tms/servreg` for `msm/adsp/charger_pd`, instance 74. The four pineapple
trees at offsets `0x8b5cac`, `0x944ad2`, `0x9d45ef` and `0xa624a5` name
separate PMIC and `IPCRTR` GLINK channels. Service registration alone does
not establish QRTR framing for GETs. The [stock modules](official-vendor-drivers.md)
provide the board property IDs. See also [battery sources](official-battery-sources.md).
This path adds no QRTR lookup, subscription or charger SET.

## Survey interface

Both headers below stand alone in `nx769j_power`. They read ordinary values
and need no FIFO payload. The survey takes two matching reads per item.

- [Smp2p.h](../package/battery/transport/Smp2p.h) accepts a stable 340-byte
  copy of inbound item 443 through `Smp2p::observe(const uint8_t *, size_t)`.
  Keep one observer across captures. Pass `nullptr, 0` on a gap. It checks
  version 1, ADSP 2 to AP 0 and at most 16 entries. It rejects duplicate
  `slave-kernel` entries. Bits 0 through 3 mean fatal, ready, handover and
  stop-ack. A first high level is only a baseline. `ready()` requires a clean
  rising edge in the same slot. A missing, moved or invalid entry, a restart
  handshake change, fatal or stop-ack revokes readiness. `Event::changed` is
  the XOR across comparable snapshots. `features` and `ackFlags` describe
  desired AP bits only. The observer never accesses outbound item 429.
- [Glink.h](../package/battery/transport/Glink.h) takes the first four
  little-endian words of item 478 as `GlinkCursors{txTail, txHead, rxTail, rxHead}`.
  Use `txValid(txSize)` for item 479 and `rxValid(rxSize)` for item 480,
  or `valid(txSize, rxSize)` for both. Each size must fit 32 bits and be at
  least 32 bytes. Sizes and cursors must be eight-byte aligned, with each
  cursor below its own size. `rxBytes(rxSize)` handles wrap. `txRoom(txSize)`
  reserves 8 bytes to distinguish empty from full and 16 for `READ_NOTIF`.
  Invalid directions return zero bytes. Check validity separately to tell
  an invalid snapshot from an empty FIFO. Missing RX leaves TX independent.

## In-memory client contract

1. Serialize calls to one `BatteryTransport`. Feed stable copies to `smp2p()`
   throughout its lifetime. Loss of readiness disconnects the current
   generation. Once ready, `start(generation, localId = 1)` requires a new,
   strictly increasing nonzero generation. Discard prior queued traffic.
2. Call `poll(Stamp{generation, ms}, room, out)` at startup, after draining
   input, on timers and when space returns. Process events in monotonic
   millisecond order. Use ingress time for packets. GLINK v1 negotiates
   intent reuse, waits for the peer's exact PMIC `OPEN`, then returns
   `OPEN_ACK` and a local `OPEN` together. The matching `OPEN_ACK` starts
   the first GET cycle. `up()` reports the open channel.
3. `receive(stamp, GlinkRx{data, size, tail, head}, room, out)` borrows a
   stable full ring for one call. The [decoder](../package/battery/transport/NativeGlink.h)
   handles wrap and consumes at most one command. RX size is independent of
   the AP's 16 KiB TX allocation and bounded by the 2 MiB SMEM window. Eight
   1 KiB local intents match the largest default PMIC request on this board.
   Reassembly retains only packets up to 24 bytes. Longer packets return
   the intent after the last fragment and cannot supply a gauge reading.
   An impossible fragment length
   fails as soon as the header is available. Continuations must account for
   the prior remaining length. The client tracks up to 48 peer intents.
4. Reserve `room` before either call. Use `Output::consumed` for the RX
   advance and deliver exactly `bytes` from `tx[72]` as one batch. Honor
   both counts even on `Reconnect`. On delivery failure, call
   `disconnect(generation)` and discard the generation. `readNotif` reports
   a peer `READ_NOTIF`. `event` carries the `Battmgr::Result`.

| Step | Caller action |
| --- | --- |
| `Progress` | Apply the output once. Continue within the caller's work budget. |
| `Idle` | Wait for input, space or a timer. |
| `Partial` | Keep the tail and wait for more bytes. |
| `Blocked` | Retry with space, keeping the input unconsumed. A blocked `CLOSE` immediately revokes the sample and waits for room for both replies. |
| `Stale` | Discard an offline, old-generation or backwards-time event. |
| `Reconnect` | Finish any returned batch. Start a new generation when ready. |
| `Corrupt` | Discard the retired generation. Do not guess the next frame position. |

Only one 24-byte GET is outstanding. Its two-second deadline starts when
both a usable peer intent and 40 bytes of output space are available.
Battmgr checks owner `0x800a`, battery opcode `0x30` or USB opcode `0x32`,
property ID, status and range. A change notification never answers a GET.
Required timeouts retire the generation. Optional timeouts suppress the
field until reconnect because replies have no transaction ID.

After `Done`, use `fresh(stamp)` and copy the borrowed sample before the
next call. It requires capacity, presence, status and USB online, and expires
after 15 seconds from the capacity reply. Read only fields marked valid.
The optional charger group carries USB voltage/current limits, USB and
adapter types, real type, Type-C compliance/orientation and suspend/present
state. `Sample::charger()` combines those raw values with battery status and
current into one fresh view. `Nx769jBatteryTransport.h` then copies that view
into the existing `nx769j_battery_state` ABI without inventing a second unit
conversion. It performs no charger SET. `refresh(generation)` starts another
cycle. Values retain their wire units.

## Host verification

Run from the device repository in PowerShell with Python 3.11 or newer,
a C++17 compiler and, for the peer, a C11 compiler.

```powershell
$env:NX769J_FIRMWARE = 'D:\FastBOOT\NX769J'
python -B -m unittest scripts.test_nx769j_transport scripts.test_nx769j_battmgr -v
python -B -m unittest discover -s scripts -p test_nx769j_adsp.py -v
```

The [runner](../scripts/test_nx769j_transport.py) checks cursor boundaries,
SMP2P continuity, wrapped and partial frames, malformed input, backpressure,
credit reuse, timeouts and reconnects. The optional [Houji peer](../package/battery/transport/tests/Houji.cpp)
compiles the hash-checked C codecs from the local reference checkout and
checks 232 exact GETs over eight complete cycles in RAM. The optional stock
check uses `pyfatfs` for the modem volume and the ADSP helpers for the
board data. Omit the environment variable to skip the stock check. These
tests cannot establish live DSP readiness, handset readings, voltage scale
or current polarity.
