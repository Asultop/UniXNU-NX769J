# NX769J Resident ADSP and Battmgr

## R374 local power and standalone DSP placement

On R372 the first eligible local sample arrived at 49.506805 s.
Peer inspection ran on the same worker before the first estimate
appeared at 52.749101 s. The [worker](../package/drivers/Nx769jResidentBattery.cpp)
now handles one pending item before the inspection and drains subsequent
work afterward. On R374 the corresponding timestamps were 46.450264 and
46.555321 s, a delay of 105.057 ms. The estimate was 67 percent at
3,936 mV. USB was present and charging was disabled. The R375 recovery
uses the earlier R370 implementation.

When a previously charge-capable or charging sample becomes invalid, the
worker now requests withdrawal immediately. Failure clears the charging
flags, marks the estimate stale and requests another attempt at the next
normal poll. A failed attachment or start can also retry. Re-establishing
the median takes three valid samples. A voltage-only source retains its
two-miss tolerance. The [host fixture](../scripts/test_nx769j_battery_worker.py)
exercises failures. The R374 phone observation covers initial publication
only. No new power request, charger setting or sampling interval is used.

The standalone [tail mapper](../package/battery/adsp/Nx769jAdspTail.h)
checks the live launch owner and generation for placement. For the two
partial-word DSP loads it checks each 4 KiB page, required access and
Normal noncached attributes again on the readback mapping. The existing
map policy can still veto access. The 56-load private host replay covered
21 partial-word pages, 480 translation failures and ten caller checks.
These are offline cases. This work provides no initial HLOS grant,
DRV2 command history, AOSS authority or proof of a live ADSP.

```sh
NX769J_BATTERY_CAPTURE="$OUT/r372-front/handset-cdc" python3 -B scripts/test_nx769j_battery_worker.py -v
```

The iOS 27.0.1 24A446 Resident builds reviewed here prepare the AP
endpoint and publish a voltage estimate. The saved boots show no ADSP
launch or live Battmgr sample. Two link fixes let the PIL transport
share the board's locks with Resident. Neither lock gives XNU the prior
firmware's power requests or the right to start the DSP.

## R360 physical CPU0 observation

At 75.571762 s the observer reported physical slot 0, target 0,
seen 0x81000000, boot 0x81000200, step 7, PSCI 0, fail 0, ready 0x7f
and a valid Resident page. The timer count rose from 18,037 to 20,123.
CPU2 launched XNU and physical CPU0 subsequently ran in XNU.
The legacy CPU1 CDC greeting is a session marker. The second-stage
Resident loader does not call ExitBootServices.

The Q6 close record had channel and acknowledgement 0xffff and no
pending message. The CPU observation does not prove prior HLOS vote
ownership, available DSP memory, a GLINK channel or a Battmgr sample.
The optional load-state clients now reject a target change, re-entry
or a missing doorbell receipt. A failed return keeps the mapping.
Those clients did not issue a load-state command on R360.

## R345 readiness and power checks

The 24A446 run `r345-seed` used kernel SHA-256
`719b704d4e22fd87597b72d5f8f9d713e77239269908e4caca508c8c51a2d212`.
The source list has SHA-256 prefix `62b560bc5775`. The 923,284-byte
main capture has prefix `698d8c28c267`. The run ended in a kernel
panic. The following observations precede it.

| Device time (s) | Observation | Scope |
| ---: | --- | --- |
| 50.506775 | `cold=1 fifo=0 slave=0 unique=1` | The SMEM layout was cold. No working remote FIFO was established. |
| 50.508077 | `verified=1 ownership=0` | The memory exclusions passed. Initial HLOS ownership remained unproven. |
| 50.683502 | `blocks=402 loads=56 sealed=1 pair=1 submitted=0` | The private firmware pair passed inspection. The worker freed the staging memory after inspection. |
| 50.718059 | `pas_checked=1 supported=1 votes_owned=0 submitted=0` | The support query succeeded. Earlier power requests still lacked an owner handoff. |
| 76.420699 | `stage=6 verified=1 release=1 submitted=0` | Q6 reached Prepared and released the AP reservation. |

The R345 link contains the local voltage publisher and the AP preparation
worker. It lacks `nx769j_pil_service_start` and `nx769j_pil_service_sample`.
The running-DSP handoff and the cold-launch provider are both missing.
The NX789J reference at `27f726f` starts Battmgr only after DSP startup
and link setup in `redwood_adsp.c` lines 5476–5481. Its worker waits for
the PMIC channel to open. These records establish neither a running
NX769J DSP nor a Battmgr reading.

### Independent supply provider

The [platform adapter](../package/battery/adsp/Nx769jAdspPlatform.h)
now requires an explicit `AdspSupplyProvider`. The provider must return
a coherent cached observation stamped with its original generation and
monotonic sample time. The clock callback uses the same millisecond
timebase. Each `supply()` call checks ownership before reading, validates
the sample and rechecks ownership and generation after reading the clock.
Missing callbacks, failed reads, zero or future timestamps, mismatched
generations and incoherent samples fail the check.

The voltage must exceed 3,600 mV and be at most 4,650 mV. The age must
be below 1,000 ms. These are the existing [Resident Q6](../package/drivers/Nx769jResidentQ6.cpp)
limits for the local cell reading. The eight-sample qualification in
[the Q6 session](../package/drivers/Nx769jQ6Session.h) remains separate.
The new check grants no ownership and performs no hardware operations.

The [host fixture](../package/battery/adsp/tests/AdspPlatform.cpp)
uses synthetic observations and checks both grant revocation and a
change to a different live generation during a read. Run it from the
board checkout with a C++17 compiler.

```sh
work=$(mktemp -d)
c++ -std=c++17 -Wall -Wextra -Werror package/battery/adsp/tests/AdspPlatform.cpp -o "$work/platform"
"$work/platform"
```

The test passed with GCC and Clang and with GCC address and undefined
behavior sanitizers. The [arm64e compile test](../package/battery/adsp/tests/AdspBcmKernel.cpp)
also instantiates `supply()` with the freestanding 24A446 headers.
`Nx769jAdspOwnership.h` uses `<stdint.h>` because this XNU build has
no C++ standard library headers. With `tree` pointing to the prepared
24A446 build tree, run the compile check from the board checkout.

```sh
NX769J_ADSP_TREE="$tree" PYTHONPATH="scripts:$tree/scripts" \
  python3 -B -m unittest test_nx769j_adsp.AdspTests.test_bcm_xnu_object
```

Only test fixtures instantiate the adapter. R345 has no production
supply provider and its kernel remains unchanged. The preceding
owner's evidence, DSP startup, live GLINK and measured charging
remain unverified on the handset.

### Resident supply observations after R349

Recompile the keys, resident battery and resident Q6 objects together.
The key monitor timestamps the start of the existing SID7 poll before
any QBG work or console output. `nx769j_local_power_sample` receives that
time in nanoseconds. The local window rejects missing, future or
one-second-old observations. `nx769j_q6_observe` receives the original
sample time in milliseconds. It updates the
[supply cache](../package/battery/adsp/AdspSupply.h) on every ordinary
bracketed observation and clears it on invalid input. This adds no
PMIC transaction or hardware polling loop.

Only the eighth qualifying observation can authorize the existing
one-shot AP preparation. A later observation cannot replace it on that
path. A cold launch owner may call `nx_q6::bindSupply` with its live
grant and a private reader. Its first usable sample must be newer than
the binding. The clock, age, owner and original generation are checked
on use. A revoked reader cannot rebind. The ordinary sample cadence is
about five seconds, so a one-second limit leaves gaps. No stale sample
can bridge them. The observer grants neither power ownership nor a
running Battmgr channel.

The [R349 gauge evidence](nx769j-qbg-audit.md#r349-physical-data) predates
these changes. Run the targeted host checks from `scripts`.

```sh
python3 -B -m unittest test_nx769j_transport.TransportTests.test_resident_q6_session \
    test_nx769j_local_power.LocalPower.test_adc_and_charger_state \
    test_nx769j_battery.BatteryTests.test_observation_provenance
```

## Link one owner and one battery publisher

* **SMEM mutex 3.** [PilService.cpp](../package/battery/transport/PilService.cpp)
  now provides a weak `nx769j_smem::localOwner` for the standalone service.
  [Resident Q6](../package/drivers/Nx769jResidentQ6.cpp) supplies the strong
  definition in a combined link. All AP clients use the same hardware token,
  so they must share the local gate from acquisition through release.
* **Apps DRV2.** [ProxyBus.h](../package/battery/adsp/ProxyBus.h) now uses
  the declaration in [Drv2.h](../package/battery/adsp/Drv2.h).
  [Nx769jPowerOwner.cpp](../package/drivers/Nx769jPowerOwner.cpp) holds the
  only strong definition of `nx769j_power::appsDrv2`. The standalone
  [battery builder](../scripts/build-nx769j-battery.py) includes that object.
  [Resident display](../scripts/build-nx769j-native-display.py) already
  includes it. Keep the standalone archive out of the Resident force-load list.

On the tested WSL host, `xcrun ar` selected GNU ar 2.42. Its long-name
table for `Nx769jPowerOwner.o` made ld64 ignore the entire archive and
return success with no symbols. The cross-build now writes a fresh
Darwin archive with `llvm-ar --format=darwin rcsD`. macOS keeps `xcrun ar`.
Check the symbols after linking.

Run from the device checkout in WSL with the prepared 24A446 tree.
The [test](../scripts/test_nx769j_battmgr_owner.py) reads the IOKit
compile record and writes objects and partial links in a temporary directory.

```sh
tree="$HOME/unixnu-out/r130-resident-4k/nx769j/ios-27.0.1-24A446/nx769j_ios27_resident/tree"
ld64=/opt/unixnu-linux/CommandLineTools/usr/bin/ld
python3 -B scripts/test_nx769j_battmgr_owner.py -v
python3 -B scripts/test_nx769j_battmgr_owner.py --tree "$tree" --ld "$ld64" --nm llvm-nm
```

Both host tests and eight arm64e partial links passed. Standalone PIL
uses one weak SMEM gate. Each Q6 combination uses one strong gate.
The standalone battery archive and the combinations with the board owner
each resolve one strong DRV2 object. The five-object tests use one
publisher. They do not include the Resident voltage publisher.

### Check the actual Resident archives

The R337 link used `ufs/drivers/libNX769JDrivers.a` and
`ufs/io/libNX769JDisplay.a`. Its driver member `Adapter-4348d9728e4bedb8.o`
comes from [Nx769jResidentBattery.cpp](../package/drivers/Nx769jResidentBattery.cpp).
The following results held in both link orders.

| Additional objects from the standalone battery build | Result of `ld64 -r` |
| --- | --- |
| `PilService.o` | One strong SMEM gate, one strong DRV2 object and both PIL entry points |
| Above plus `Survey.o` | Partial link succeeds with `_Nx769jBatteryBoot` still undefined |
| Above plus `Nx769jBattery.o` | 18 duplicate `AppleSmartBattery` symbols |

To reproduce, set `battery` to the absolute path of a freshly built
standalone `libNX769JBattery.a`. Use the same `ld64` as above. The final
command intentionally checks the incompatible pair of publishers.

```sh
ufs="$HOME/unixnu-out/r337-wfi/ufs"
work=$(mktemp -d)
for obj in PilService Survey Nx769jBattery; do
    llvm-ar p "$battery" "$obj.o" > "$work/$obj.o"
done
resident_link() {
    output="$work/$1.o"
    shift
    "$ld64" -Z -r -arch arm64e -platform_version ios 27.0 27.0 \
        -o "$output" -force_load "$ufs/io/libNX769JDisplay.a" \
        -force_load "$ufs/drivers/libNX769JDrivers.a" "$work/PilService.o" "$@"
}
resident_link pil
llvm-nm -m "$work/pil.o" | grep -E 'appsDrv2|localOwner|nx769j_pil_service_(start|sample)'
resident_link survey "$work/Survey.o"
llvm-nm -m "$work/survey.o" | grep _Nx769jBatteryBoot
resident_link both "$work/Survey.o" "$work/Nx769jBattery.o"
```

Keep a single `AppleSmartBattery` implementation. A future Resident PIL
consumer can link the transport alone. It would still need a valid mailbox,
a verified firmware pair and a worker that publishes fresh samples. These
partial links do not test a complete kernel or transmit any PMIC messages.

## What the handset established

The private run directories contain `logs/source.sha`, `candidate/manifest.json`
and `handset-cdc/record.json`. These SHA-256 prefixes identify the source
list, both images and the closed `handset-cdc/cdc.raw` for each run.

| Run | Source list | boot.img | vendor_boot.img | CDC |
| --- | --- | --- | --- | --- |
| `r311-votes` | `3a934a27175922ef` | `2140c29c24b0f5df` | `9e5dbbe089a1f0d2` | `a775326fbd7d33f6` |
| `r312-owner` | `0a073881939d5379` | `136271df07177cc1` | `691d71825cbe9ab9` | `437ba7aa4069adef` |
| `r337-wfi` | `209e3ca5d0af4f47` | `80a18e500b98e760` | `e5db01c36fc18db5` | `307945d7467f59d3` |

* R311 and R312 each recorded `issued=57 observed=57 held=0 writes_data=0`.
  Three Goodix L14B checks preceded two reads of 27 addresses. All 27
  rows agreed across runs, including their early IRQ and final responses.
  The [paired readings](official-adsp-bandwidth.md#r311-resident-drv2-observations)
  include LCX, LMX and XO at 0, 0 and 3. Earlier [RAM51](official-adsp-rails.md#board-result-and-production-limit)
  read zero even during an ARC raise. Those observations cannot establish
  safe withdrawal values.
* At 75.424657 s R312 logged `LPASS control=4 issued=2 active=20004001 after=0 transport=0 held=0 shared=0`.
  Only LP0 at 0x50050 changed. TCS0 read back the TCS1 payload without
  its commit bit. At 75.424928 s Q6 reported `verified=1 release=1 submitted=0`.
  This covers the dedicated LP0 transaction and its withdrawal.
* At 50.404887 s R337 logged `REMOTE high=1 outside=1 verified=1 ownership=0`.
  The [EFI record](../firmware/xnup/Nx769jRemoteMap.h) proves allocation
  exclusion for 16 ranges. At 76.326425 s Q6 again reported
  `verified=1 release=1 submitted=0`.

## Q6 session lifetime after R357

The [session](../package/drivers/Nx769jQ6Session.h) now owns a single-use
[DRV2 preparation](../package/battery/adsp/Drv2.h). A separate ADSP launch
client cannot borrow or release it. Closing checks the generation, live
reservation, AP endpoint, current channel and acknowledgement, both mailbox
lengths and any outstanding transaction. A reused or closed session cannot
validate or release a later reservation. The `Q6 close` row records whether
a real final observation was possible. A missing observation cannot prove
an idle mailbox. Keep the following `verified`, `release` and `submitted`
fields separate.

The isolated platform can now check a 64-byte AOP load-state exchange.
It requires a real supply and live exclusive provider. The Resident image
still performs preparation only. Its local cooling owner has no authority
to request DSP power or operate the charger. The R357 FV stores the RPMh,
ICB and PIL suppliers as FREEFORM records. Presence in that volume does
not establish prior execution or completed power requests.

## Where the handoff stops

The [Resident loader](../firmware/xnup/ResidentLoader.c) copies `adsp-pair`
into private memory. [Resident startup](../firmware/xnup/Nx769jResidentService.h)
starts XNU on CPU2 via PSCI and retains EFI allocations. It does not run
the final `ExitBootServices` sequence of the older charger loaders.
All three candidate kernels contain the ADSP staging diagnostic. Their
Mach-O files contain neither `NX9CHRG1` nor `NX9RAIL1`, and their unstripped
kernels lack `_nx769j_pil_service_start`.

| Earlier path | Required evidence and current limit |
| --- | --- |
| [Physical UFS loader](../firmware/charger/Nx769jChargerFlow.c) | A trusted provider must seal every LUN, retire all producers and DMA, prove idle UFS before and after successful exit, and release the exclusive AP endpoint. The [stock exit callback](../firmware/charger/owner/README.md) can submit more work. |
| [RAM loader](../firmware/charger/NxAdspRuntime.c) | The provider set must start, `FULL_ADSP` must succeed and the AP edge must survive final exit. The [qualification record](../firmware/charger/owner/README.md) reports MemoryDump when the late loader reached PILDxe at entry 17. Full late startup remains blocked. |
| [RPMh cache diagnostic](../firmware/charger/owner/NxAdspProviders.c) | `NxRailCapture` requires the committed provider set and follows `FULL_ADSP`. [NX9RAIL1](../firmware/charger/owner/NxRailReport.h) carries 11 VRM voltage and enable pairs. It has no ARC or BCM history and grants no ownership. |

The [392-byte mailbox](../firmware/charger/Nx769jChargerMailbox.h) carries
a 368-byte current-boot proof for a running DSP. A partial transfer blocks
a second launch. Even a valid mailbox grants no authority to rewrite
shared power requests.

## Requirements for a cold launch

1. Identify the preceding HLOS writer. It must supply its completed active
   commands for LP0, CE0, SN3, SN0, SH1, SH0, MC0 and ACV, including valid
   bits, X/Y, existing keepalives and the ACV memory bit. The
   [BCM handoff](../package/battery/adsp/Nx769jBcmPort.h) requires a
   continuous exclusive generation covering all DRV2 writers and IRQ
   handlers, batch approval and release. Retain the generation through
   withdrawal and shutdown. Validate the three ARC baselines and exact
   restoration independently. A readback can check a writer's history.
   It cannot create that history.
2. Prove [initial HLOS ownership and quiescence](../package/battery/adsp/Nx769jAdspOwnership.h)
   for the DTB at 0x9de80000 and DSP at 0x9df00000. The
   [Resident inspection](../package/drivers/Nx769jResidentAdsp.cpp) frees
   its private decoded image after validation. A launch owner must retain
   the image and metadata for the [PAS 36/1 sequence](../package/battery/adsp/AdspBoot.h)
   and preserve uncertain state.
3. Maintain fresh supply evidence. R349 stopped updating `lastGood`
   after startup. The current cache continues observing the existing
   samples and requires one younger than a second. The Q6 worker normally
   releases DRV2 after preparation. Its [session](../package/drivers/Nx769jQ6Session.h)
   permits only `Prepare`. A launch needs the AOP load-state transaction,
   the actual PAS 1 authentication reply passed to `Smp2pBoot::begin`,
   and same-generation permission for service and stop. Bind on a low
   slave baseline, observe a fresh Ready edge and validate RX item 480
   before PMIC GLINK traffic. Handover is a separate event.
4. Require one complete [Battmgr GET cycle](../package/battery/README.md)
   on `PMIC_RTR_ADSP_APPS`. Keep capacity, presence, status, USB online,
   voltage, temperature, signed current and charge counter in one generation.
   Physical charging needs sustained positive current and a rising counter.

The audited `UniXNU-sm8650-common` revision `c99896dd` describes DRV2 and
builds GMU tables. Its GCC operations and PMGR hook do not export this
history. NX789J `27f726f`, `redwood_adsp.c` lines 1141–1199 and 2561–2568,
requests LCX and LMX and returns them to zero at handover. Its separate
client table starts empty. Neither implementation can attest the requests
already active on NX769J. The next useful evidence must come from the
writer that submitted those commands or an authenticated running-DSP
handoff from the same boot.
