# RAM37 ADSP battery query

[PeerService](../package/battery/transport/PeerService.h) runs one GET cycle
on the SM8650 AP/ADSP edge. It returns a copy of a fresh
[Battmgr sample](../package/battery/adsp/Battmgr.h). The battery requests
are read-only. An authorized exchange writes the AP TX FIFO and AP cursors
and rings LPASS GLINK. The service never allocates SMEM, resets a cursor,
writes SMP2P, requests stop, subscribes, sends a charger SET or publishes an
OS power source.

## Ownership and worker calls

The owner must have prepared the [AP endpoint](official-smp2p.md) and
successfully authenticated and started this ADSP in the current boot. It
must retain exclusive use of the entire AP edge. Firmware verification,
AOP acknowledgement, an existing item 429 and a high ready bit cannot grant
access. Leave an inherited peer alone. Keep the read-only survey separate.

Use one `nx769j_power::PeerService` off the kernel stack. Its storage includes
the [GLINK adapter](official-glink-adapter.md) and all reassembly buffers.
The header needs no heap, IRQ handler or XNU headers. Serialize calls on the
worker. `Owner` and `Stamp` are the adapter's types.

- `Owner{smem, SmemSize, context, owns, doorbell}` borrows a word-aligned,
  uncached, writable mapping of `0x81d00000 + 0x200000`. Pin the mapping and
  callback context until termination. Keep the grant stable throughout each
  call. Callbacks must be bounded and must never reenter the service.
- `bool owns(void *, uint64_t generation)` checks this launch and exclusive
  ownership. It runs before the first SMEM read and each survey. The adapter
  checks again on bind, service, publication and sample retrieval. Revoke the
  grant on an external restart, watchdog or loss of control. Polling alone
  can miss a pulse between observations.
- `bool doorbell(void *, uint32_t client, uint32_t signal)` handles only
  GLINK `(3, 0)`. A failed signal can follow a visible publication. Never
  replay or undo it. SMP2P `(3, 2)` belongs to the separate endpoint owner.

Call `begin` immediately after startup so it can capture a low baseline.
Pass monotonic milliseconds from the same clock on every call. This example
uses worker-provided time, sleep and sample handling functions.

```cpp
using namespace nx769j_power;
static PeerService peer{};  // Inside the serialized worker.
Battmgr::Sample sample{};
if (peer.begin({generation, nowMs()}, owner)) {
    while (peer.active()) {
        const auto rc = peer.poll({generation, nowMs()}, sample);
        if (rc == PeerService::Result::Sample) consume(sample);
        if (rc != PeerService::Result::Waiting) break;
        sleepMs(PeerService::PollMs);
    }
}
```

In the standalone arm64e check, Clang 18 emitted no `__mod_init_func` or
C++ guard calls with this function-local static and C++17
`-fno-threadsafe-statics`. With C++20, a file-scope `constinit static
PeerService peer{};` also passed. Check the worker's actual build flags.

Use a strictly increasing nonzero generation for each authenticated launch.
A rejected new attempt consumes its generation. A second `begin` or an
old generation cannot replace an active query. `disconnect(generation)`
cancels a matching query locally. No completion path shuts down the DSP or
releases resources held by the startup owner.

## State and deadlines

| Observation | Worker behavior |
| --- | --- |
| Waiting for `slave-kernel` | Survey stable metadata and item 443. Require uncached 429. Bind with a unique SMP2P layout, valid 478/479 and four zero cursors. A first high ready or handover fails closed. |
| Low baseline | Require a ready rise in the same slot within 5000 ms of `begin`. Handover alone cannot start GLINK. Fatal takes priority over ready. |
| Ready | Allow 2000 ms total for late RX 480, GLINK negotiation, the peer's `PMIC_RTR_ADSP_APPS` open and all 29 GETs. Check the deadline before processing input. |
| Service | Poll at 1 ms intervals. Each call runs at most eight adapter steps. Idle, blocked and partial input return control immediately. The 7000th poll times out even with a frozen clock. |
| Done | Recheck the grant and link through `fresh`, copy the sample once, then disconnect. Every other `poll` result clears its output. |

Only `Waiting` keeps the query active. Inspect `result()` after `begin`
fails or the worker exits. `Denied` covers missing callbacks, an unsuitable
mapping or refusal before a survey. `Unsafe` covers an unsafe baseline or
layout. `Fatal` and `Restart` cover observed fatal, stop-ack, restart or
loss of continuity. `LinkLost` includes changes during adapter work, invalid
frames and delivery failures. `Timeout` also covers a backwards clock.
`Cancelled` records local cancellation. An inactive or wrong-generation
`poll` returns `Stale` without changing the recorded result.

`report()` retains poll and adapter step counts, the last successful survey's
valid item mask, `peer` event and `fifo` geometry, and whether the channel
ever came up (`up`). The item bits in order are 443, 429, 478, 479 and 480.
`Sample` requires valid capacity, presence, status and USB online. A completed
cycle missing any required field returns `InvalidSample`. Check `sample.has`
for optional readings. `Sample::charger()` derives external power, charge
state, adapter type, Type-C state and measured input limits from one fresh
sample without issuing a charger write. The header-only
`Nx769jBatteryTransport.h` copies that sample into the existing
`nx769j_battery_state` layout for the IOPMPowerSource publisher. Preserve the
capacity reply time and raw units. The
[stock driver analysis](official-vendor-drivers.md#battery-properties-and-units)
leaves voltage scaling and current polarity open.

## Evidence and host replay

[RAM36](EARLY-CDC.md#d94ap-ram-run-36) reached mask `0xe` after AP
publication. It recorded no 443, RX or ready edge. The
[stock route](official-adsp-transport.md#route-and-evidence) separates the
PMIC channel from `IPCRTR`. Houji `99beb109` (`HoujiAdspTransport.cpp`) and
Sheng `639d6a00` (`AdspProbe.cpp`) provide the ready/fatal wait and late RX
references. The [NX769J client](official-adsp-transport.md) supplies the
board property IDs and serial GET protocol.

Run the [host test](../package/battery/transport/tests/PeerService.cpp) from
the board root with a C++17 compiler. No firmware or device is needed.

```powershell
python -B -m unittest scripts.test_nx769j_transport.TransportTests.test_peer_service -v
```

The synthetic edge exercises late items, four cycles of 29 exact GETs,
required and optional failures, loss of ownership through the final sample
check, malformed cursors, fatal, restart and both time and work limits.
These tests establish no handset reading or live IPCC delivery.
