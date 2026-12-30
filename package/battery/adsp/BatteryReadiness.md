# Resident battery measurement on 24A446

The two R346 physical boots used the local voltage publisher.
`r346-data16/logs/linked.list` contains `_nx769j_local_power_sample`
and `AppleSmartBattery::apply(nx_local_power::Reading const&)`. The PIL
service entry points are absent. The current publisher marks capacity
as estimated. Its percentage cannot measure energy use between boots.

| Main CDC capture | Timestamped LOCALPS rows | Cell voltage | Estimated capacity | Q6 prepared and released |
| --- | ---: | --- | --- | ---: |
| r346-data16 | 5 | 4035 mV | 83% | 76.490156 s |
| r346-restart | 7 | 3936 or 3986 mV | 75% | 76.288323 s |

All twelve rows reported `charging=0`. Both traces show a cold edge,
`slave=0`, `fifo=0`, `ownership=0`, `votes_owned=0` and `submitted=0`.
At 50.722704 s R346 verified 402 blocks and 56 loads, with
`sealed=1 pair=1`. The restart's timestamped staging row ends early.
Its unprefixed copy contains the complete result. The
[resident inspector](../../drivers/Nx769jResidentAdsp.cpp) frees the
decoded image after checking it. Neither trace records the PMIC channel
opening or a Battmgr GET.

### R351 service capture

The R351 main CDC stream has eight timestamped `LOCALPS` readings from
50.648011 to 247.200805 s. Six show 3936 mV and two show 3886 mV.
All show 67% estimated, external power present, phase 7, `capable=0`
and `charging=0`. At 50.306183 s the AP observed a cold edge without
a slave or RX FIFO. At 50.647655 s the PAS survey reported support
with `votes_owned=0 submitted=0`. Q6 preparation finished at 76.219371 s
with `verified=1 release=1 submitted=0`. The link map contains the local
publisher and no PIL battery service. These readings cannot establish
the pack percentage or charge direction.

The SHA-256 prefixes for `r351-service` are `0a2b487eaaeb1cb0` for
`logs/source.sha`, `cc0e51762c26742e` for boot, `86487749162832b3` for
vendor boot and `737546fe3ccad401` for `handset-cdc/cdc.raw`.

## Cold owner

The [platform adapter](Nx769jAdspPlatform.h) binds the grant object and
generation on a successful `coldOwner()`. Check this first, before
calling `supply()`. Loss or replacement during an operation disables the
adapter for the rest of that session. A PAS result becomes unknown and
peer service returns a fault. [Placement](Nx769jAdspMemory.h) requires
a live predicate before writing, before remapping for readback and after
verification. Each backend still needs exclusive ownership for the
duration of its own transaction.

The missing inputs are a current-boot handoff from a running DSP or the
prior HLOS writer's exclusive generation, completed ARC and BCM requests,
quiescent memory grant and fresh power observations for cold launch.
The [resident handoff requirements](../../../docs/NX769J-ADSP-RESIDENT.md)
describe both paths. The NX789J reference starts Battmgr after DSP
startup and waits for `PMIC_RTR_ADSP_APPS`. The SM8750 vote history
cannot qualify this SM8650 board.

### R356 channel preparation and load request

The closed R356 capture (`r356-private/handset-cdc/cdc.raw`, SHA-256
prefix `e491995a137c131c`) shows a cold AP edge with items 478 and 479
at 49.968261 s. It lacks a slave and RX FIFO. The memory reservation
check passed with `ownership=0`. At 50.145293 s the private firmware
inspection verified 402 blocks and 56 loads. The PAS support query at
50.179816 s reported `votes_owned=0 submitted=0`. At 75.902666 s Q6
verified item 429 and released its reservation. The QMP ACK covered
opening the AP channel. No ADSP load request was sent.

The driver pack (`016fdad2fd07f18c`) enabled seven of 16 modules.
The [plan](../../drivers/modules.json) excludes power from that pack
and defers ADSP, battery and audio. The [local cooling owner](../../keys/Nx769jCoolingOwner.h)
attached separately at 44.772196 s with `ready=ff charger_owner=0`.
Its single rail check covers the touch request. The local publisher
reported an estimated 58 percent on four occasions. All four reported
`charging=0`.

For a separate cold launch, the [platform](Nx769jAdspPlatform.h) pins
the Q6 bus and AOSS and IPCC mappings after preparation. The backend
must provide `aop()` and `ownsAop(generation)`. The latter must attest
the fresh channel ACK and exclusive AP mailbox grant through release.
The current Resident path supplies no such grant.

After the LPASS bandwidth request, the platform rechecks item 429 under
mutex 3 and releases the mutex before using the mailbox. It sends the
[board's 64-byte load request](../../../docs/official-adsp-startup.md)
and requires length readback, a doorbell and a fresh empty mailbox
within 100 ms. Supply must remain fresh. Loss of the grant, uncertain
delivery or a late ACK blocks further operations and retains the launch
resources. The sender never clears a pending length. Raising the proxy
rails requires the ON acknowledgement. OFF follows accepted PAS 36
shutdown during unwind or normal stop.

The [TB710FU](https://github.com/JerkGPF/UniXNU-tb710fu-ipados/blob/bf1f2570/package/Tb710fuAdsp/Tb710fuAdsp.cpp#L643-L719),
[Houji](https://github.com/yoni13/UniXNU-houji/blob/6bcd2d77/package/HoujiAdspProbe.cpp#L572-L645)
and [Xiaomi 14](https://github.com/ZepHyR-0x0/xiaomi14/blob/b359ecaca5ce2d8656f3a4007f4b9893888188e6/system/ios27/native/battery/HoujiBatteryAdsp.cpp#L976-L1110)
implementations also separate the AOP request from DSP startup.
The AP queue allocation order varies. Preserve the NX769J inherited
queues and require a fresh Ready transition on 443, verified RX item
480 and PMIC channel open before a Battmgr query.

### Exact DSP loads

Replaying the R351 `adsp-pair` (SHA-256 prefix `507f30c098fcb861`)
through the original placement code returned `DspLoad` after 21 successful
placements. Two signed DSP loads have a partial last word.

| DSP program | Start | Bytes | First byte outside the load |
| --- | --- | ---: | --- |
| 21 | `0x9f1f7000` | 82 | `0x9f1f7052` |
| 51 | `0xa0c00000` | 80,855 | `0xa0c13bd7` |

The [mapped sink](Nx769jAdspPhysical.h) requires a word-aligned base
and a bounded range in one carveout. It checks ownership before each
word and each final byte, then remaps for readback. Bind an
[AdspTailMapping](Nx769jAdspTail.h) to the launch owner's cold grant before
starting PAS. Keep it and the grant alive for this serialized launch.
Set `AdspPhysicalMapper::tails` to that object. The platform forwards the
original grant address and generation on every placement and verification.
An unbound mapper or a different grant with the same generation fails.
An existing `normalRam(context, physical, virtualAddress, count)` callback
may reject the mapping independently. Its approval alone is insufficient.

The mapper requests a unique mapping for each partial load and readback.
It checks the mapping flags and every affected 4 KiB page for the expected
physical address and Normal NC attribute 0x44. Each write requires matching
EL1 read and write translations. Readback requires two matching read
translations. Neither the translation result nor the host replay grants
memory or DMA ownership. No DSP launch path is enabled by these checks.

On the prepared 24A446 tree, `iokit/Kernel/IOMemoryDescriptor.cpp`
maps `kIOMapInhibitCache` to `VM_WIMG_IO` and `kIOMapWriteCombineCache`
to `VM_WIMG_WCOMB`. The latter can still select Device memory outside
recognized DRAM in `osfmk/arm/pmap/pmap.c` (`wimg_to_pte`). The EFI
reservation and requested map flags cannot attest Normal RAM. The
Resident loader supplies no such grant. Keep hardware launch disabled.

### PAS and the first peer sample

The standalone platform pins the backend's `Smp2pBoot<Bus>` before
`prepareQ6(generation)`. A Prepare grant can publish AP item 429.
After `publish()`, the platform rechecks that item and the inherited
idle FIFOs under mutex 3. It releases the mutex and checks the grant
and supply freshness again before submitting PAS 1 AUTH_AND_RESET.

The platform passes the PAS 1 result once to
[`Smp2pBoot::begin`](../transport/Smp2pBoot.h) in the same generation.
Only an accepted reply and a separate Service grant permit the first
peer sample. PAS 36 authenticates the DTB alone. A rejected or uncertain
PAS 1 reply retires the prepared endpoint without sampling. If the DSP
reset succeeds but the first sample fails, the platform preserves the
accepted reply and reports a peer fault. [AdspBoot](AdspBoot.h) then
returns `NoReady` with the DSP marked running and its buffers pinned.
Loss of ownership during the exchange returns `Unknown`.

For a single cold GET cycle, the standalone caller uses
`armBattery(peer, grant)` after `coldOwner()` and before `prepareQ6()`.
Keep the peer off the kernel stack and use the same serialized worker.
The original SMEM mapping and a separate GLINK owner must stay valid
through the last callback. The first `service()` after an accepted PAS 1
reply binds the low slave-kernel baseline in 443 within the original
five-second deadline. This must happen before the backend waits for
Ready. A first high value, a restart or a revoked grant ends the attempt.

After startup, call `pollBattery(sample)` at `PeerService::PollMs`.
Ready and a valid RX item 480 precede VERSION. The GLINK doorbell uses
3/0. The 3/2 SMP2P signal cannot substitute for it. Only
`PeerService::Result::Sample` returns a completed one-cycle reading.
The client disconnects on completion or retirement. The new platform
tests exercise 16 scenarios including delayed 443 and two successful
cycles of 29 GETs on a simulated peer. No charger setting changes.

The [Resident session](../../drivers/Nx769jQ6Session.h) grants Prepare
only. The R367 framework was rebuilt against the new headers. Its
selected object code still contains no live Battmgr or PIL startup.
Real PMIC measurements require the same-boot power and memory grants,
authenticated execution and an active remote endpoint.

## Measured charge intervals

The [Battmgr](Battmgr.h) consumer records the arrival time of each
battery GET for property 14. After a completed cycle,
`chargeInterval(generation, nowMs, out)` returns the signed counter
difference in µAh and both pack currents in µA. Both cycles must be
complete, fresh within the existing 15 s limit, in one channel and
strictly ordered by counter reply time. Positive deltas require two
charging readings with positive pack current. Negative deltas require
two discharging readings with negative pack current. A rejected required
field, link change or supply notification breaks continuity.

A zero delta or inconsistent direction gives no interval. Reading the
same interval twice yields the same timestamps. Do not accumulate it
twice. A single interval cannot establish sustained charging or exclude
gauge recalibration. The method leaves the battery ABI, voltage fallback
and charger control unchanged. Only host fixtures exercise this path.

## Host checks

Run from the device checkout. Set `tree` to the prepared 24A446 tree.

```sh
work=$(mktemp -d)
for unit in AdspOwnership AdspMemory AdspPlatform Battmgr
do
    g++ -std=c++17 -Wall -Wextra -Werror -fno-exceptions -fno-rtti \
        -fsanitize=address,undefined -fno-sanitize-recover=all \
        "package/battery/adsp/tests/$unit.cpp" -o "$work/$unit"
    "$work/$unit"
done
NX769J_ADSP_TREE="$tree" PYTHONPATH="scripts:$tree/scripts" \
    python3 -B -m unittest test_nx769j_adsp.AdspTests.test_bcm_xnu_object
```

For a private R351 checkout in WSL, run the optional firmware replay
with the Linux host compiler, OpenSSL headers and liblz4.

```sh
NX769J_ADSP_MEMBER=/mnt/d/Unixnu-build/out/r351-service/inputs/adsp-pair \
    PYTHONPATH=scripts python3 -B -m unittest \
    test_nx769j_adsp_payload.AdspPayload.test_kernel_format
```

The [BCM replay](tests/AdspBusReplay.h) passed all 18 scenarios.
Its successful boot used the mapped sink on private host RAM for all
56 placements and readbacks (67,684,441 bytes). Every gap retained its
sentinel. [Memory tests](tests/AdspMemory.cpp) also reject a Device
mapping for a partial word, detect a corrupted last byte and stop on
revocation between stores.

The [platform fixture](tests/AdspPlatform.cpp) covers 16 AOP cases and
15 PAS-to-SMP2P cases. It uses the real mailbox protocol and SMP2P
endpoint with simulated SCM replies, memory, grants and clocks.
The [arm64e fixture](tests/AdspBcmKernel.cpp) compiled against the
24A446 IOKit recipe. Neither test starts a physical DSP.
