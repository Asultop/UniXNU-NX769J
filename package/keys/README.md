# Keys

On 24A446, `NativeHidInput.cpp` sends the three physical buttons to the
original IOHIDFamily as Consumer report 2. The masks are `0x02` (power),
`0x04` (volume up) and `0x08` (volume down). A successful callback means
`handleReport` accepted the current mask, not that a UI action occurred.
Check the key provider and [digitizer](../touch/README.md) separately.

R83 observes the RedMagic game switch without changing the pin configuration.
The stock overlays specify GPIO65, GPIO182 and a 30 ms debounce interval.
The driver reports a stable complementary pair and counts transitions through
the read-only `hw.nx769j_slider_event` value. A stable initial position sets
bit 1. Bit 0 holds GPIO65 and bits 31 through 2 count later transitions.
The ringer mapping is deferred. Neither position changes the sound mode.

On 20F66, the side button and both volume keys are forwarded to the HID button service in
`package/hid/SweetHID.cpp` through `sweet_hid_key_at()`. `scripts/build-nx769j-keys.py`
builds the archive with the target IOKit compile record, `board.toml` adds it to
the archive order and `configs/nx769j_defconfig` links it with `-force_load`, so
every entry point resolves before `nx769j_keys_start()` runs from the bring-up
block in `patches/xnu/nx769j-probes.patch`.

## Hardware

All three keys are behind the SPMI PMIC arbiter. The authority in this repository
is the board's own UEFI key driver,
`firmware/Platforms/ZTE/nx769jPkg/Drivers/Nx769jKeysDxe/ShengSpmiKeys.h`, which
is what the owner uses to navigate the UniXNU menu on the handset.

| Key | Peripheral | Register | Bit |
| --- | --- | --- | --- |
| Power | PON, PPID 0x0013 (slave 0) | `INT_RT_STS` 0x10 | GEN3 `KPDPWR_N` bit 7, set = pressed |
| Volume down | PON, PPID 0x0013 | `INT_RT_STS` 0x10 | GEN3 `RESIN_N` bit 6, set = pressed |
| Volume up | PM8550 slave 1 GPIO6, PPID 0x018d | `RT_STS` 0x10 | bit 0, active low |

The GEN3 bit positions come from mainline `pm8941-pwrkey.c` (`pmk8350_pwrkey_data`
uses 7 and 6); the GPIO peripheral number is PM8550's GPIO base 0x88 plus 6.
Arbiter windows come from `sm8650.dtsi`: core 0x0c400000, obsrvr 0x0c440000,
cnfg 0x0c42d000, version 7. An APID is found by scanning the table at
`core + 0x2000` for `(map >> 8) & 0xfff == ppid`; a register byte is read from the
0x20-byte observer channel of that APID with `(1 << 27) | (reg << 4)`, polling
`0x8` for bit 0 and checking the error bits in 0x0e on completion. The sampler,
CDC and power probes hold one shared lock from command write through result read.
No log, sleep or HID callback runs under that lock.

## Boot arguments

| Argument | Effect |
| --- | --- |
| `nx769j-keys=0` | Default: the driver returns before it maps anything |
| `nx769j-spmi=1` | Print the arbiter APID to PPID map once at boot; defaults to the value of `nx769j-keys` |
| `nx769j-spmi=2` | Also dump 64 register bytes of each power candidate (PON, 0x0050, 0x0051, 0x0060-0x0063) once at boot |
| `nx769j-spmi=3` | Also sweep every mapped peripheral of PM8550 (slave 1) and PM8550B (slave 7), 32 bytes each |
| `nx769j-keyinject=1` | Accept `NX769J KEY <key> <0|1>` lines on the console; defaults to the value of `nx769j-keys` |
| `nx769j-keyinject=2` | Send a single volume-up press and release once a HID client has opened and no physical key is held |
| `nx769j-keys=1` | Poll every 25 ms, confirm transitions sooner and report every five seconds |

On D94AP, `nx769j-fan-ro=1` uses the existing QBG observer before key polling.
A stable but undecodable PM8550 LPG tuple reports `FAN unavailable` with
`status=4`, the subtype and the hex bytes at offsets 41, 42, 45, 44 and 46.
A failed read, unsupported subtype or changing tuple returns no register data.
Neither result measures fan speed. The probe never routes a pin or changes PWM.

## Resident cooling

Build the keys, CDC and driver archives with `NX769J_FAN_AUTO=1` and select
`--fan-auto --local-power --hfs-mode shadow` in the resident packer.
The loader must contain the matching CPU1 emergency stop. Omit the
one-shot pulse. Normal operation requires a live supervised session,
valid USB input and a fresh SID7 observation above 3600 mV.

Two samples at or above 45 C start level 3. A sample at or below 42 C
stops the fan. The controller records raw Hall periods in 500 ms windows.
A gap of 500 us or more starts a new run. Each run contributes only the
time between its first and last observed falling edges. Require 400 ms
of complete periods, at most 50 ms skipped and no single gap over 10 ms.
Divide the period count by three for revolutions. Verify the logged
coverage, speed, cold register restoration and independent supply cutoff.
The read-only `hw.nx769j_fan_rpm` value is zero after shutdown.

The automatic controller and late ownership retry use the start of
the SID7 observation, the same timestamp as the local power source.
The periodic reading must be newer than the previous one and less
than one second old. A stale or repeated reading withdraws the prior
offer. A successful retry waits for the next measured sample. The
controller rechecks age after mapping. The GPU supply limit still uses
6.5 seconds from measurement. Logging cannot extend either deadline.

With `NX769J_FAN_TOUCH=1` the existing key thread can take two extra
power samples per 5.5 seconds. A pair of consecutive hot heartbeats
creates a request valid for 150 ms. The sampler can wait for the 250 ms
minimum sample spacing within that validity period. It consumes each
request at most once. Extra readings use the start of their own
100 ms PMIC window. They cannot trigger the periodic ownership retry.
The normal report schedule stays unchanged.

Only a valid extra sample taken during the 180 ms touch window can
permit a second sample during animation. The exact reading and observer
generation must still match. The [GPU worker](../gpu/README.md) must
still report demand. The sampler rechecks the heartbeat after the PMIC
read. The controller checks the sample identity, demand and the 650 ms
deadline from the last movement before starting the fan. Delayed work
cannot use the admission of a later periodic sample. Automatic cooling
keeps its normal temperature, cooldown, supply and Hall requirements.

## Behaviour

Each sample reads two bytes. An edge is forwarded as
`sweet_hid_key_at(key, down, timestamp)`, so iOS sees the same
consumer-control usages `AppleM68Buttons` publishes. `nx769j_keys_report()` prints
`NX769J KEYS polls N events M faults K worst W ms down X pon XX gpio XX` from the
heartbeat, which keeps a silent screen from hiding a stalled sampler.

Two diagnostics live in the same archive because they need the same arbiter
reader. `nx769j_spmi_dump()` prints one `NX769J SPMI api A ppid PPPP owner O`
line per mapped APID, which is the device's own answer to which PMIC peripheral
sits at which slave and peripheral address - the starting point for the charger,
fuel gauge and ADC work, since nothing in this repository records those PPIDs.
`nx769j_keys_inject()` is reached from the console line
`NX769J KEY <key> <0|1>` (`out/cdc-shot-host/inject-key.py`), so a synthetic
edge can be pushed through `sweet_hid_key()` without touching the phone. That
separates "the key was never pressed" from "the press never reached
SpringBoard", which the PMIC reads alone cannot distinguish.

Two read-only requests cover identification without a reflash per guess:
`NX769J SPMI id <ppid>` returns the peripheral's four type bytes and revision,
and `NX769J SPMI r <ppid> <first> <count>` dumps up to 256 bytes of its register
window, sixteen a line as `NX769J SPMI p PPPP r RR: BB BB ...`; `NX769J SPMI s <slave>
<count>` walks every mapped peripheral of one slave in address order. All share one
dumper with the boot probe, so a host script parses either source the same way.
`nx769j-spmi=2` runs that dump for the power candidates at boot, which is what
turns "somewhere on slave 0" into a named charger and fuel gauge.

## Proving a button

Three different things look like a working button, so keep them apart:

| Evidence | Proves |
| --- | --- |
| `NX769J KEYS power down` / `up` | the sampler read the PMIC and forwarded an edge |
| `NX769J KEYS inject 2 down` | the HID delivery path works, nothing about the bus |
| `NX769J KEYS polls N events M …` | the bus answered at all, and `events` includes forced releases after faults |

`scripts/nx769j-capture-report.py CAPTURE` prints all three from one console
capture and says what the capture can and cannot show. On the recorded
`keysproof-1` capture it answers `presses: none in this capture`, `synthetic: 2
edge(s) accepted`, and therefore that the capture cannot show a button working:
the bus answered, the injection path was exercised, and nobody pressed anything
while the console was recording.

`sweet_hid_key_ex()` counts an edge as delivered when at least one callback ran
on the retained client snapshot. `NX769J KEYS HID queue accepted` or `dropped`
reports the next step. Neither count proves an application handled the key.
With `nx769j-keyinject=2` expect the button client open, two queue accepts and
`selftest volume up down delivered up delivered`. A physical press is a separate
check against the sampler's event counter and a visible UI change.

The sampler runs on a kernel thread, not a thread call. `sweet_hid_key()` takes
`SweetHIDButtons`'s client lock and runs a command gate, and the console worker
drains its queue from another thread; both can sleep, so the sampler must be
schedulable like any other kernel thread. A sample that fails backs off for a
second the way `Nx769jKeysDxe.c` does, releases any key it is still reporting
down after three failures, and after sixteen consecutive faults parks itself and
touches the arbiter no more. Parking is reported in the five-second line and in
the heartbeat, so a wedged bus shows up as `parked` instead of as a stuck key or
a silently dead timer.

The sampler uses NX789J's 25 ms polling and 8 ms confirmation for PON.
GPIO6 uses the NX769J factory 15 ms debounce interval. Each key has independent
state. Two matching reads confirm a press or release. A held boot key must
first read released twice. Failed reads break the sequence. After the third
failure, each held key emits one recovery release and must rearm.
A short tap or a long scheduling delay can still miss a press.
The optional self-test waits for three stable idle keys and releases on the
next poll. Its edges do not count as physical presses.

Use `python scripts/nx769j-milestone.py boot.cdc --sidecar screen.cdcshot`.
For each real edge, match the sampler timestamp, Consumer usage and direction
to the accepted queue event. The queue line normally precedes the sampler
line because dispatch is synchronous. Verify all three press/release pairs,
then check the visible UI response separately. Run the state machine fixture
with a C++17 compiler on `package/keys/tests/SideKeyDebounce.cpp`.

## What an injected key has to look like

Delivery is necessary and not sufficient. iOS routes a key by the usage page and
usage carried in the event, so a volume key sent on the Generic Desktop page is
delivered successfully and does nothing. The injector in package/hid builds every
event on kHIDPage_Consumer and passes its edge argument straight through, and its
usages[] table is indexed by the key code the sampler passes:

| key | usage | value |
| --- | --- | --- |
| 0 power | kHIDUsage_Csmr_Power | 0x30 |
| 1 volume up | kHIDUsage_Csmr_VolumeIncrement | 0xE9 |
| 2 volume down | kHIDUsage_Csmr_VolumeDecrement | 0xEA |
| 3 home | kHIDUsage_Csmr_Menu | 0x40 |

scripts/nx769j-hid-events.py reads that table from the injector and the kKey*
constants from the sampler and prints the agreement, so a swapped code or a wrong
page is a failing check instead of a key that silently does the wrong thing.

## Boot history

On 24A446, `nx769j-pon-log=1` requests a single [PMK8550 reset history](../../docs/PMIC-ARBITER.md#d94ap-reset-history)
before the polling thread starts. This requires the normal key observer.
A failed or inconsistent snapshot leaves the physical keys enabled.
