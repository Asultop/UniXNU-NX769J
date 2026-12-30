# NX769J GLINK FIFO adapter

RAM34 keeps `nx769j-adsp-ro=1` read-only. The [survey](../package/battery/adsp/Survey.cpp)
maps SMEM with `VM_PROT_READ`. It reads metadata and the inbound SMP2P
snapshot. It never reads FIFO payloads, advances cursors or rings IPCC.
The [adapter](../package/battery/transport/GlinkAdapter.h) runs against an
owner-supplied SMEM mapping in host tests. The board has no authorized
writer, doorbell provider or live Battmgr sample.

## Board evidence

### Cold and running link lifetimes

The cold path checks unique uncached items 429 and 478 through 480,
the single AP/ADSP partition, 443 slot identity, negotiated features,
cache line geometry and restart state. A later 480 must be a new
allocation. Reusing another allocation cannot establish the RX FIFO.
The direct path checks the actual signal store. On an established PIL
channel a valid close sends CLOSE_ACK and CLOSE together before retirement.
An untouched full TX ring can retry. A failed notification after a
published batch cannot be replayed.

Thirteen malformed host cases previously rang VERSION. Each now leaves
TX head and doorbell count at zero. The valid control advances eight
bytes and signals once. The [cold battery sequence](../package/battery/adsp/BatteryReadiness.md#pas-and-the-first-peer-sample)
documents the separate low-state enrollment and readout.

The RAM33 `hw-ram33/verified.json` readback was
`7dabf24b1197eab33f5eafecdcc53d30c1db1a50f3acccf9a1c1c776cf349d69`.
The 167350-byte `boot.cdc` has SHA-256
`332b8715b4a8ec0923bc27e15713e096c1794838faf32e46b478753cd5704c28`.
Each of the 12 `ADSP link` sample numbers occurs twice. All report
`items=0xc tx=1,0,0 rx=0,0,0 pending=0 slave=0 state=0x0 ready=0 restart=0`.
Only descriptor 478 (32 bytes) and AP TX 479 (16384 bytes) were present.
The first scan took 89 reads. The family 2 split audit checked 56 hashes
across 58 files. It establishes neither ADSP authentication nor startup.

The [UEFI evidence](official-adsp-plan.md#uefi-evidence) identifies the
official and HyperOS4 PE subjects. Both `PmicGlinkDxe` images have the same
`.text` SHA-256 and contain `PMIC_RTR_ADSP_APPS` at `0x8148` and `lpass` at
`0x815b`. The two `GlinkDxe` code hashes differ. These saved REA subjects
and the [ABL checks](../scripts/nx769j_adsp.py) support the route. They do
not establish which UEFI path ran, who owns the AP edge or whether a peer
is listening. The [Houji reference](official-adsp-transport.md#route-and-evidence)
supplies the descriptor order and signaling behavior. Its startup code
initializes both AP cursors. This adapter preserves existing positions.

## Read-only diagnostics

The first report and each change of `layout` add one line with SMEM-relative
byte offsets. A missing item has offset zero.

```text
NX769J ADSP fifo n=1 desc=0x... tx=0x... rx=0x... layout=0 ro=1
```

`layout=1` checks the uncached GLINK extents and cursor geometry only.
`ro=1` applies even when `layout=1` and `ADSP link` reports `ready=1`.
The [walker](../package/battery/adsp/Survey.h) takes offsets and sizes from
the AP 0 / ADSP 2 partition inside `0x81d00000 + 0x200000`. The observer
checks item 443 and the first four words of 478 twice. A failed scan clears
the result. Item 429 remains opaque to the observer and adapter.

| Item | Adapter contract |
| --- | --- |
| 443 / 429 | Both uncached, at least 340 bytes each. Require a valid inbound `slave-kernel` entry. The SMP2P owner handles outbound state. |
| 478 | Exactly 32 bytes. The peer advances TX tail at +0 and RX head at +12. The AP advances TX head at +4 and RX tail at +8. |
| 479 | Exactly 16 KiB. Preserve 8 bytes for the empty slot and 16 for `READ_NOTIF`. |
| 480 | Peer-sized, eight-byte aligned. Geometry accepts 32 bytes. This client requires room for a 40-byte unfragmented reply and the empty slot. RAM33 gives no RX size. |

## Owner integration

1. Keep one `nx769j_power::GlinkAdapter` off the kernel stack. Serialize all
   calls on the GLINK worker. `Owner` borrows a word-aligned, writable,
   uncached mapping of the full board SMEM window, a context and two
   callbacks. Keep them pinned until disconnect. Never upgrade the survey
   mapping. `owns(context, generation)` must attest authenticated ADSP
   startup and exclusive control of the entire AP edge for that generation.
   Do not attach alongside another consumer, including an IPCRTR dispatcher.
   Keep ownership stable during each call. The owner handles restart events,
   IRQ routing and cancellation. No callback may reenter the adapter.
2. Call `bind(generation, owner)` with a strictly increasing nonzero
   generation. Binding requires a clean low baseline and empty queues.
   A first high ready bit or pending traffic prevents attachment. RX may
   arrive later with zero cursors. No item is allocated or cleared.
3. Call `service({generation, ms}, event)` on mailbox events, space changes
   and timers in monotonic ingress order. Wait for a clean ready rise and
   a complete FIFO layout. Each call handles at most one command or poll.
   Repeat `Progress` within a work budget. Wait on `Idle`, `Blocked` or
   `Partial`. Discard `Stale`. Keep timers running during partial input.
   The owner bounds startup and negotiation waits and calls `disconnect`
   on cancellation or timeout. A pending GET has its own two-second timer.
4. The adapter copies at most 392 RX bytes per step, enough for 48 intents.
   It rechecks the lease, locations, SMP2P state and cursor progression
   before writing. ARM64 uses `dmb oshld` after metadata loads, `dmb osh`
   before publishing the AP cursors and `dsb oshst` before signaling.
   `doorbell(context, 3, 0)` returns success for the LPASS GLINK signal.
   TX batches and a consumed peer `READ_NOTIF` each need one signal. Other
   RX-only advances need none. The adapter has no IPCC register access.
5. The [existing client](official-adsp-transport.md#in-memory-client-contract)
   waits for the exact PMIC channel and issues serial GETs. After `Done`,
   copy `fresh({generation, ms})` before the next call. `refresh(generation)`
   starts a new cycle. Keep raw units and the 15-second freshness limit.
   Voltage scale and current direction still need handset measurements.
6. `Corrupt` and `Reconnect` release the borrowed pointers and invalidate
   the sample. A valid closing batch is delivered before retirement. A
   failed doorbell may follow a visible cursor update. Never roll it back
   or replay the batch. Reestablish ownership and a clean baseline before
   binding a newer generation. The caller releases its mapping and mailbox.

## Host replay

Run from the board root with the local Houji checkout and stock inputs.

```powershell
$env:NX769J_FIRMWARE = 'D:\FastBOOT\NX769J'
python -B -m unittest scripts.test_nx769j_transport scripts.test_nx769j_battmgr -v
python -B -m unittest discover -s scripts -p test_nx769j_adsp.py -v
```

The [mapped peer](../package/battery/transport/tests/Houji.cpp) shares a
synthetic 2 MiB SMEM window with the production adapter. It verifies 88
GETs over eight complete cycles in addition to the direct codec test.
The [failure tests](../package/battery/transport/tests/Transport.cpp) cover
late RX, wrap, backpressure, ownership loss, cursor drift, partial input at
the deadline, close and failed notification. These runs provide no device
evidence for writable SMEM, IPCC delivery or battery readings.

## D94AP RAM34

[Run 34](EARLY-CDC.md#d94ap-ram-run-34) observed descriptor `0x19f030`,
TX `0x19f060`, missing RX and `layout=0 ro=1`. The link stayed at `0xc`
for all 12 reports. No FIFO data was consumed.
