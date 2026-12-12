# Keys

The side button and both volume keys, forwarded to the HID button service in
`package/hid/SweetHID.cpp` through `sweet_hid_key()`. `scripts/build-nx769j-keys.py`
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
| `nx769j-keys=1` | Sample every 100 ms on its own kernel thread, forward edges, and log the state every five seconds |

## Behaviour

Each sample reads two bytes. An edge is forwarded as
`sweet_hid_key(0 power, 1 volume up, 2 volume down, down)`, so iOS sees the same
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
| `NX769J KEYS polls N events M …` | the bus answered at all, and `events` counts only real edges |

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

A press shorter than the sampling period can be missed: the sampler reads the
status register every 100 ms, and both keys are level status, not a latch, so
there is nothing to catch a tap that is over before a sample starts. A normal
side-button tap is 100-300 ms, which the period covers; a deliberate flick is
not. The period is in the startup line as "tick 100 ms", so a capture shows which
cadence was running.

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
