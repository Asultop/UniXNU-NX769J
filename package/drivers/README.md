# NX769J native driver organization

This directory owns the board driver inventory and staged lifecycle contract
for the standalone 24A446 kernel. It follows the reference architecture of
source-linked hardware drivers with explicit platform and IOKit boundaries.
Hardware addresses, files, classes, exports and protocol IDs retain their
NX769J names and provenance. The existing R93b fileset path is unchanged.

`modules.json` covers platform, memory, USB, power, storage, display, touch,
GPU, ADSP, battery, WiFi, Bluetooth, baseband, audio, sensors and camera.
The current migration order is CDC/USB, touch, display, memory, UFS/storage,
GPU and power. This is implementation order; runtime dependencies still require
the actual prerequisites of a selected profile. USB uses the already reserved
observer mailbox and depends on the platform identity service. It can be tested
before a new native memory adapter exists.

Each selected module lists dependency modules, canonical catalog components,
source owners and legacy build/archive inputs. Its source evidence must be
audited when adaptation starts. ADSP, battery, WiFi, Bluetooth, baseband, audio,
sensors and camera are deferred for fresh implementation. Their old sources
and builders are reference-only fields; the resolver rejects importing them
into the active migration. The resident profile omits the battery archive, and
the old battery builder exits without building on that profile. R93b retains
its original path.

The resolved table has eight adapters. Seven external modules run in the
current pack. A supervised build can attach a local cooling owner after
pack startup. The remaining eight full bindings are pending. A module appears
in the table independently of its handset qualification.

## Power handoff

The power adapter requires a snapshot reader and separate claim and
release callbacks. Only a return value of one acknowledges an operation.
The probe fixes the ordered rail IDs and requested millivolts. The
claim, protocol, service and ready stages each need a fresh matching
readback. A failed claim may have partial effects. Quiescence submits
one release and waits for an empty released snapshot. The manager keeps
dependencies until this is confirmed. Local voltage samples alone cannot
bind this adapter.

Set `NX769J_FAN_AUTO=1` for the keys, CDC and resident driver framework
builds. Use the local power shadow and pass `--fan-auto` during image
preparation. The pack mask stays at 0x7f. The local driver can raise the
combined ready mask to 0xff. It owns fan admission, verifies the completed
touch request against L14B and brackets fresh SID7 samples with SCPQ state.
The shared rail, charger and DSP remain outside its control. A failed
optional attach unwinds that adapter and preserves the required pack.
An uncertain stop retains the dependent modules and sets the dirty bit.

The Q6 preparation worker reads PMIC control words after checking the
Goodix transaction and the AP endpoint. The fixed routes come from the
two AOP peripheral bitmaps. The observer never writes a regulator, claims
a client vote or sends firmware to the DSP. Keep the PMIC setting, the
DRV2 command history and the physical output voltage separate.

## Resident clock and local power

R297 uses the key observer to register a PMK8550 clock with ArmDTPlatform
before calendar initialization. The board exposes the raw counter as
`hw.nx769j_rtc_sec`. The firmware fills a 40-byte `/chosen/nx769j-clock`
slot, preserving the optional UTC and PMIC counter reference. It rejects
the 2019 Silicium null time. Without a current reference or valid EFI
time, ArmDTPlatform can still use its build-date floor. A counter reset
invalidates a newer reference. Keep calibrations local to each handset.

Record timestamped `NX769J RTC` rows at receipt using
`nx769j_clock.sample(row, time.time_ns(), time.monotonic_ns())` and
write each nonempty return value to a private JSON lines file. Discard
prebuffered and disconnected spans. Use one session and keep its CDC file.

```sh
python3 -B scripts/nx769j_clock.py "$SAMPLES" --out "$REFERENCE"
```

Pass `--rtc-reference "$REFERENCE" --pmic-ro` to the image preparation
step. The loader and kernel must both contain the clock code. The key
builder accepts `NX769J_KEYS_TREE` and `NX769J_KEYS_OUT` for isolated
incremental builds. Its instruction check rejects the R296 missing MRS.

Use `scripts/nx769j_clock.py "$NEW" --previous "$OLD"` only for captures
on the same host uptime. This separates a host UTC adjustment from the
monotonic interval between the last and first PMIC readings. It does
not change the two-second absolute check. R337 failed the old check.
The Windows clock moved back by about 1.397 s between the R336 and
R337 samples. The PMIC count and host uptime differed by 296 ms.
A fresh reference from the first three readings passed a separate
check on the last four. R338 uses that reference. A counter reset or
loss of host uptime invalidates this comparison.

For the R298 local power experiment set `NX769J_LOCAL_POWER=1` for
both keys and the driver framework. Prepare an ordinary volatile HFSX
overlay with `--local-power --pmic-ro`. The single publisher consumes the
median of three fresh SID7 readings inside stable SCPQ transactions. It
labels capacity as estimated and never uses the old QBG power-on samples
as a live gauge. The deferred Battmgr driver still requires an ADSP owner.
The worker can inspect SMEM, command DB, GCC and GPIO state without
starting a remote processor, transmitting a packet or changing rail votes.
Use the actual service publication, cable transitions, charge counter
and panel evidence to assess the remaining work.

`scripts/nx769j_driver_plan.py` consumes this inventory, validates the target,
canonical component names and source paths, resolves the dependency DAG and
emits `Nx769jDriverTable.c` plus a source-hashed plan. Cycles, unknown or
repeated dependencies, missing hardware areas, escaping paths and fabricated
component names are rejected before compilation.

`Nx769jDriverManager.c` links that generated table with the lifecycle core in
`Nx769jDriverManager.h`. The caller supplies real per-module adapters and a
monotonic clock. Initialization is single-owner and requires a zero-initialized
manager. Dependencies start in topological order. Every selected adapter must
have advance and quiesce callbacks before the first callback can run.

The stages are probe, power, controller, firmware, protocol, service and ready.
Each callback must report its own verified outcome. Worker creation or module
loading cannot stand for protocol publication or a functional-ready result.
A module reaches ready only after all stages pass. Failure attempts quiescence
of the partially started module and its dependencies in reverse order. A failed
quiesce retains the active dependency chain and records dirty state. Timeouts
are checked before and after callbacks; a blocking callback still requires the
XNU-owned watchdog and hardware recovery contract. The manager does not feed
that watchdog or reset hardware automatically.

Build with `scripts/build-nx769j-driver-framework.py` in an isolated output
folder. It compiles actual arm64e iOS 27 kernel objects, archives the coordinator
and generated table and records native exports and source hashes. The runtime
archive exports nx769j_drivers_initialize, nx769j_drivers_start and
nx769j_drivers_quiesce. Link callers must supply adapter storage for every table
entry for the entire manager lifetime. No weak function or success stub fills
missing hardware bindings.

## Migration work still required

The opt-in nx769j_ios27_resident_defconfig and ordered kernel patch now select
the source-linked coordinator at BSD initialization and quiesce it during normal
shutdown. That branch excludes old fileset load probes, root probes and late
display/GPU startup. Legacy branches keep their existing startup calls. The
hook checker compiles both startup and shutdown in both configurations and
audits symbols. A complete native kernel has not linked or booted with those
hooks. Adapters must implement each module's actual initialization,
status/protocol checks and shutdown behavior.
In particular, existing void worker-start functions cannot be assumed to pass
all lifecycle stages. Source IOStorageFamily and verified-root providers plus
native display, power and resident UFS ownership remain required to resolve the
27-symbol standalone link failure from R112. Do not claim that the native
kernel builds or hardware works because this framework archive builds.

The framework test is included in check-host-suite.py. It exercises all 21
stage-failure positions of a three-module dependency chain, reverse shutdown,
dirty reservation retention, timeouts, duplicate initialization, missing bindings,
graph rejection and linking the generated table with the real coordinator.
GCC ASan/UBSan and arm64e compilation are separate recorded checks.

No handset flash is part of this driver-organization change. All verified usable
DRAM remains a final acceptance requirement. R112 9008 was manually entered by
the user and is not watchdog-failure evidence.

## Native binding integration

Implemented native adapters are source/export records in modules.json. The
resolver emits a second C table containing strong references to exact exported
operations tables. Pending adapters generate null entries. The build compiles
real adapters using the chosen XNU compile records, checks their defined
exports and compiles Nx769jDriverBoot.c against that same XNU tree. The latter
selects a requested profile, creates structured stage events and coordinates
startup and normal thread-context quiescence.

Applicable stages are explicit. Stages outside a module's contract generate
SKIPPED, not PASS. The platform adapter applies probe, service and ready only.
It observes D94/iPhone17,2/D94AP identity, nubia,nx769j compatibility and the
eight CPU Aff1 nodes through SecureDT. It owns no clocks, CPU_ON, DMA or worker.
Its success establishes that DT service contract only; it does not certify
secondary CPU progress or physical hardware operation.

Startup and ordinary unwind require a callback result of 1. The final
reset path also accepts `NX_DRIVER_PARKED` from the selected ready GPU
after closing admission and checking actual idle state. It records this
bit separately from the active and dirty masks. DMA resources stay owned
until reset. A parked manager cannot restart or report ordinary release.
See [the shutdown procedure](../../docs/NX769J-ORDERLY-EDL.md).
Normal shutdown enters the shared reverse quiesce
path after filesystem/network shutdown and before host_reboot. Dirty ownership
causes panic instead of claiming that resources were released. Panic-time
cleanup remains a separate non-sleeping hardware contract and is not routed
through potentially sleeping quiesce callbacks.

Acquire/release state transitions exclude concurrent or reentrant startup and
shutdown. Successful shutdown is idempotent; dirty shutdown can be retried with
a new deadline. The coordinator checks deadlines before and after callbacks.
The physical CDC observer retains controller, DMA and EDL ownership. The native
USB adapter publishes and retires its mediated CDC service without claiming
controller ownership. A controller takeover would need a separate drain and
handoff contract.

## R117 GT9916R touch service

Touch is the next migration stage after CDC. The manifest now gives touch a
platform+USB closure so the touch service can own its Goodix L14B/SPI backend
without waiting for the later display, memory or power adapters. The adapter
validates the NX769J pins (MISO 48, MOSI 49, CLK 50, CS 51, IO switch 28, reset
161, IRQ 162) and the 62-byte D94AP digitizer report contract.

The existing Goodix backend is split at the service boundary: the lifecycle
adapter admits the controller backend, checks its verified GT9916R event-buffer
state, publishes ready only after the polling worker exists, and requests worker
retirement on quiesce. The backend keeps its ordered command-DB/L14B vote,
Berlin handshake, version checksum and 18 by 40 / 0x10308 IC descriptor checks.
The ready log says `acceptance=UNVERIFIED`; a host object or old fileset capture
does not prove a physical contact or UI response.

Eight framework tests pass, including the real C++ touch adapter contract. The
Goodix contact and shared-rail tests pass, and the real arm64e GoodixBus,
GoodixTouch and adapter objects archive as
`D:/Unixnu-build/out/r117-touch/provider3/libNX769JTouch.a` with SHA-256
`7631b8297d8b4d6b4919be13e5d9c2319287ec2a5c6c9015bf21a7534a4d3f1b`. The
native framework archive is SHA-256
`d6583ced50ee1f798fc7d2ae32f88e033b7613d104a8e0ece33b1db109cc925d`.
No display, memory, UFS, GPU or power migration is claimed by R117, and no
candidate or handset write occurred.

At service admission the native CDC bridge starts an XNU-owned heartbeat
thread. It updates the existing observer heartbeat every 100 ms and stops it
on reverse quiescence. The host does not feed this lease. The thread is the
only new runtime worker in the CDC bridge and starts no display, GPU, ADSP,
battery or panel code. A separate read-only thermal provider remains open;
the legacy EPSS/TSENS worker is deliberately not used by the native CDC path.

The new resident defconfig selects XNU_NX769J_DRIVER_FRAMEWORK and adds the
framework archive. The default board archive builder exits without changes on
legacy configurations. Resident release assembly uses --require-bindings and
reports every pending adapter before creating output. Explicit isolated builds
can still compile the infrastructure for integration testing. Driver sources
and a complete native provider closure remain required; this is not a
substitute for resolving R112's actual native link dependencies.

Run `python -B scripts/test_nx769j_driver_framework.py -v` for graph, lifecycle,
real-platform binding, boot coordinator and release-admission checks. On Linux,
set `NX769J_DRIVER_SANITIZERS=1` to run the same production C fixtures with
ASan/UBSan. Nine boot cases cover profiles, default selection, failure,
timeouts, reentry and dirty shutdown. The artifact report hashes adapters,
coordinator, manifest and builder sources. Results for R115 are in
`D:/Unixnu-build/out/r115-cdc/record.json`.

## R115 CDC service

The native CDC archive now compiles the existing early console into an
observer-only bridge. It imports no DWC3, screenshot, panel, battery, SPMI or
worker-start symbols. Its real XNU object also passes the selected strict
warning set. The legacy CDC provider builds separately with its original
controller worker. The matching physical observer firmware compiles separately.

The kernel opts into USB telemetry through the reserved legacy prefix. Only an
opted-in kernel supplies the extended 0x10180-byte mailbox. The new 64-byte
observer status line starts at 0x10140, away from XNU's heartbeat cache line;
legacy kernels retain the 0x10140-byte ABI and receive no extension writes.
Bounded sequence snapshots reject torn, stale and malformed observations. An
initial status wait is limited to 100 ms and the manager's remaining deadline.

Telemetry distinguishes a live listener, USB configuration, DTR, completed IN
bytes, processed console RX, watchdog configuration and actual heartbeat value.
READY publishes the listener service and prints acceptance=UNVERIFIED. It does
not establish a host transfer test or daily-use USB. Quiescing the service keeps
the resident observer available for panic/EDL. No XNU watchdog is fed by a host.

R115 host tests link the real platform and USB adapters with generated strong
bindings, while memory and later modules remain unbound. Raw transport fixtures
exercise legacy and extended ABI, torn snapshots, sequence wrap and retirement.
Native runtime integration still needs the actual native loader observer
handoff, independent XNU heartbeat/thermal guard, HOT consumer migration and a
complete native carrier before handset acceptance. The old panel worker is not
started by native CDC. Evidence is in
`D:/Unixnu-build/out/r115-cdc/record.json`; no flash occurred.
