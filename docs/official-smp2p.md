# NX769J outbound SMP2P and GLINK startup

## RAM34 baseline

The saved `24A446/hw-ram34/console.log` has 172625 bytes and SHA-256
`286e06993b8ce43ab05d37230cb25af1add30d9c11319ca8596909196ca85312`.
All 12 numbered observations appear twice. The first scan took 89 reads.
Item 478 was at SMEM offset `0x19f030` (32 bytes) and 479 at `0x19f060`
(16384 bytes). Every sample had mask `0xc`, empty TX and no RX, slave or
ready transition. The private firmware stage reported `submitted=0`.
These observations give no free-space measurement or permission to write.

The four pineapple trees in the [stock replay](../scripts/test_nx769j_transport.py)
and the saved ABL tree agree on the following routes.

| Resource | NX769J binding |
| --- | --- |
| SMEM | `0x81d00000`, length `0x200000`, AP 0 and ADSP 2 |
| SMEM hardware lock | `hwlocks` selects TCSR mutex 3. The syscon base is `0x1f40000`, offset 0, stride `0x1000`, giving `0x1f43000`. |
| SMP2P | IPCC `0x406000`, client 3, signal 2. ADSP owns 443. AP owns 429. |
| Shutdown | `master-kernel` bit 0 requests stop. `slave-kernel` bit 3 acknowledges it. |
| GLINK | Client 3, signal 0. The AP endpoint leaves 478, 479 and 480 alone. |

The reference files are `QcomSmem.c` and `QcomSmp2p.c` from houji-lonzzi
`99beb109` and Sheng `639d6a00`. Both pairs match after line ending
normalization. See `HoujiAdspTransport.cpp`, Sheng `AdspProbe.cpp` and the
[retained license](../package/battery/adsp/LICENSE). The board trees supply
the mailbox address.

## Read-only preflight

Use [Smp2pLayout.h](../package/battery/transport/Smp2pLayout.h) with a fresh
`auto reader = window.reader()` and `Smp2pLayout slots{}`. `slots.scan(reader)`
reads only metadata. It checks the final 4 KiB `$TOC`, a unique non-overlapping
AP/ADSP `$PRT`, the complete ascending uncached and descending cached lists,
and the partition again. It rejects duplicate or cached 429/443 and requires
344 stored bytes with four bytes of data padding for each. Failure clears
`slots`. Keep this budget separate from the [survey](official-adsp.md).

On success `slots.in` and `slots.out` are SMEM-relative payload offsets.
Zero means absent. Compare `slots.part.cached - slots.part.uncached` with
`Smp2pLayout::Extent` (360) for a missing 429. An observed gap can change.
Never pass a read-only mapping to the writer.

## Owner integration

[Smp2pEndpoint.h](../package/battery/transport/Smp2pEndpoint.h) has no mapping,
MMIO, interrupt or startup code. The caller serializes one endpoint per AP
edge and pins an aligned, writable, uncached mapping of exactly the board
window. Keep the mapping, callbacks and context alive through disconnect.
Callbacks must be bounded and non-reentrant.

1. Call `prepare(generation, owner)` with a strictly increasing nonzero
   generation. `allows(context, generation, action)` must attest exclusive
   AP ownership and authorization for that operation. `Prepare` requires a
   controlled, quiescent pre-start epoch. `Service` requires authenticated
   startup. Grant `RequestStop` and `ClearStop` separately during shutdown.
   A successful audit, empty queue or low ready bit grants no access.
2. `tryLock(context, 3)` must serialize local AP users, take hardware mutex
   3 with a bounded wait and verify ownership. The references use AP token 1.
   Return false with no lock held on failure. Every successful acquisition
   gets exactly one `unlock(context, 3)`, including on validation failure.
   The owner verifies release. This endpoint takes the lock for each operation,
   rechecks the grant, layout and snapshots under it, then signals only after
   release. `Busy` allows a bounded retry. `Stale` leaves the active epoch alone.
3. A new 429 consumes a 16-byte header and 344 bytes. The AP writes the
   `0xa5a5` canary, ID, extent, padding and reserved word. It initializes the
   340-byte `$SMP` v1 payload with AP/ADSP PIDs, SSR ACK support and one
   `master-kernel` entry. It orders the name before the count, the version
   after the payload and the free pointer last. ARM64 uses `dmb osh` and
   `dsb oshst` before release. Existing all-zero payloads can be initialized.
   A valid item keeps every other entry. Append only into a zero slot. Reject
   malformed headers, duplicate masters, inherited stop and occupied slots.
4. Feed `service(generation, event)` on notifications and bounded timers.
   `Waiting` covers absent 443, an initially zero payload or a missing
   `slave-kernel`. The AP intersects SSR support and mirrors restart-done
   in its ACK flag. Changes use `doorbell(context, 3, 2)` once per batch.
   A first high ready level cannot establish a transition. At a clean low
   baseline bind the [GLINK adapter](official-glink-adapter.md) for the same
   generation. Service SMP2P before GLINK. Wait for the ready rise and RX.
   Retire GLINK on restart, fatal, stop, lost ownership or loss of continuity.
5. After retiring GLINK, `setStop(generation, true)` sets only bit 0. Observe
   a new stop-ack against a low baseline with a caller-supplied deadline.
   Clear the request with `setStop(generation, false)` while authorized,
   including on timeout. `disconnect(generation)` drops borrowed state and
   never writes, frees 429 or revokes another generation.

A failed release, lost grant or failed notification can leave a visible
publication, including a stop request. The endpoint retires the session.
Do not retry the store or roll back the free pointer. Reconcile ownership,
lock state and any pending stop before establishing another generation.

## Host replay

Run from the board root with the local Houji checkout and stock images.

```powershell
$env:NX769J_FIRMWARE = 'D:\FastBOOT\NX769J'
python -B -m unittest scripts.test_nx769j_transport scripts.test_nx769j_battmgr -v
python -B -m unittest discover -s scripts -p test_nx769j_adsp.py -v
```

The [host fixture](../package/battery/transport/tests/Smp2pEdge.h) reconstructs
478 and 479 in RAM. Its synthetic gap places 429 at `0x1a3070`. The
[endpoint tests](../package/battery/transport/tests/Smp2pEndpoint.cpp) compare
whole windows, check exact fit, corruption, lock failure, lease changes,
late 443, restart and stop cleanup. The [Houji peer](../package/battery/transport/tests/Houji.cpp)
finds 429 with its own parser, adds 443 and late 480, completes 232 GETs in
eight cycles and reads both stop edges. Hardware lock acquisition, IPCC
delivery and DSP startup remain unverified on NX769J.

## RAM35 device result

At 38.549425 s in [run 35](EARLY-CDC.md#d94ap-ram-run-35), the fresh walk
returned `unique=1 base=0x19f000 gap=376736 need=360 line=32 reads=80 err=0 ro=1`.
Both SMP2P items remained absent through sample 12. The gap is a snapshot.

## D94AP pre-start publication

Set `nx769j-smp2p=1` with `nx769j-aop-link=1` on the supervised RAM
profile. Omitting the SMP2P option keeps the original read-only mapping.
The one SMP worker owns the AP pre-start epoch after UEFI exit. This
profile has no other SMEM allocator or DSP startup driver. A UFS completion,
a fresh DOWN to UP AOP transition and the empty RAM35 edge must all agree.
An inherited open channel does not authorize publication.

[Smp2pBoot](../package/battery/transport/Smp2pBoot.h) checks the full
partition, the two GLINK headers and the four FIFO cursors. It maps
[mutex 3](official-smem-mutex.md) before disabling preemption. It tries
one claim from zero and verifies token 1. After checking the same layout
under the lock, the endpoint appends 360 bytes at relative offset `0x4060`
inside the AP/ADSP partition. The new payload starts at SMEM offset
`0x1a3070`. The driver keeps the initial stop bit clear. It checks ownership,
releases once and verifies the result. It rereads the complete item before
sending client 3 signal 2. No SMEM rollback runs on uncertain delivery.

Check `ADSP master rc=0 lock=0,1,0 bell=1 expected=0x1a3070`. A field
of `ffffffff` denotes an unavailable reading. The next link sample should
show mask `0xe` for 429, 478 and 479. A remote ready transition still
requires the ADSP boot path. The owner never starts the DSP or sends a
stop request. Run `python -m unittest scripts.test_nx769j_transport` to
replay the TCSR contention, release and readback cases on the host.

## RAM36 device result

[Run 36](EARLY-CDC.md#d94ap-ram-run-36) returned `master rc=0 lock=0,1,0
bell=1 expected=0x1a3070` at 38.589341 s. The item mask went from `0xc`
in the first two samples to `0xe` in the next ten. TX remained empty.
There was no peer response or DSP launch in this run.

## RAM40 persistent Q6 owner

The [RAM39 probe](official-adsp-startup.md#ram39-pas-coverage) reported
`checked=66 available=66` and `submitted=0`. It supplies no authentication
grant. The [RAM40 survey](../package/battery/adsp/Survey.cpp) keeps the
same [owner](../package/battery/transport/Smp2pBoot.h) through the handoff
to the UFS publication thread. The SMP worker publishes once with
`prepare(1, hooks)`. `BootGrant` transfers the instance after the verified
pair arrives. Only `Prepare` is permitted. `recheck()` reacquires mutex 3
and checks the published AP entry and idle cursors. It never rings another
doorbell. The lock is released before each proxy call. A changed layout or
failed release retires the generation. A busy check stops the probe.

Look for `ADSP binding step=1 rc=0` on receipt and `step=8 rc=0` after
`load_state off`. A failed check at any point reports its step and result.
The UFS worker disconnects the owner on return. No production path grants
`Service` or `RequestStop`. The remaining calls below describe the
firmware launch interface exercised by the host replay.

Pin the bus and its SMEM, mutex and IPCC mappings for the owner's lifetime.
Serialize the worker handoff. `Hooks{context, allows, nowMs, sleepMs, watchdog}`
borrows the context through `disconnect(gen)`. `allows(context, gen, action)`
must check the current generation and its operation grant without sleeping.
The endpoint can call it under mutex 3 and again before a doorbell. Use
monotonic milliseconds and a bounded worker sleep independent of the AOP
mailbox deadline. Only the watchdog counter is optional.

1. `prepare` needs exclusive `Prepare` permission in the quiescent epoch.
   Use increasing nonzero 64-bit generations. Only `Busy` allows a bounded
   retry of the same claim. Require `Ok` and keep the existing `published()`
   pre-start checks. The owner maps the mutex once and acquires it anew for
   each operation. Live checks allow a late 443, 480 and moving FIFO cursors.
2. In the [platform](../package/battery/adsp/AdspBoot.h), retain the actual
   `pas(Auth, Dsp, ...)` reply for this generation. Initialize it to `Unknown`
   because zero means `Accepted`. Call `begin(gen, dspAuth)` once immediately
   after PAS 1 authentication. It requires `Accepted` and a separate `Service`
   grant. It takes the first sample and starts the Ready deadline. Map a
   failed begin to `Fault`. Never substitute PAS 36, a capability check,
   an open channel or a previous launch's reply.
3. Return `ready(gen)` from `service()`. The first call waits for a clean
   Ready rise. It returns `Started` or, if Handover also occurred,
   `HandedOver`. Later calls poll once and can return `Waiting` on contention.
   Keep polling for late Handover and faults. Let `AdspBoot` release proxies
   once. On `Fault` retire GLINK and preserve reservations.
4. After `retirePeer()` quiesces GLINK, grant `RequestStop`, keep `Service`
   valid for ACK polling and authorize `ClearStop` independently. Return
   `stop(gen)` from `stopPeer()`. Only `true` proves a fresh ACK and confirmed
   clear without a fault. An owned request gets a clear attempt even on
   timeout or peer fault. If `report().clear == Result::Busy`, `clear(gen)`
   permits one cleanup attempt per call. Bound retries externally. Cleanup
   cannot turn a failed stop into success. Never replay an uncertain store.

Ready and Stop each have a [five-second deadline](official-adsp-stop.md#start-and-stop-decisions)
and a cap of 5000 one-millisecond sleeps outside the lock. Stop includes
claim, ACK and clear in one budget. A backward clock, a late result or a
change in `watchdog(context)` fails the operation. Supply a cumulative Q6
IRQ count when available. With a null callback `report().monitored` is false
and watchdog correlation is unavailable. Polling can miss a short pulse.
The existing `void ring()` only confirms that the sender issued the write.

Copy `report()` and `lifecycle()` before `disconnect(gen)`. They contain raw
observations, including samples that may have crossed the deadline. Use the
method results for decisions. Disconnect never writes or frees SMEM.
The [host replay](../package/battery/transport/tests/Smp2pBoot.cpp) simulates
authentication, contention, peer transitions, clock and watchdog faults and
cleanup. Hardware authentication, IRQ delivery and shutdown remain unverified.
