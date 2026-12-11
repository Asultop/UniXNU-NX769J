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
`0x8` for bit 0 and rejecting the error bits in 0x0e.

## Boot arguments

| Argument | Effect |
| --- | --- |
| `nx769j-keys=0` | Default: the driver returns before it maps anything |
| `nx769j-keys=1` | Sample every 100 ms on its own kernel thread, forward edges, and log the state every five seconds |

## Behaviour

Each sample reads two bytes. An edge is forwarded as
`sweet_hid_key(0 power, 1 volume up, 2 volume down, down)`, so iOS sees the same
consumer-control usages `AppleM68Buttons` publishes. `nx769j_keys_report()` prints
`NX769J KEYS polls N events M faults K worst W ms down X pon XX gpio XX` from the
heartbeat, which keeps a silent screen from hiding a stalled sampler.

The sampler runs on a kernel thread, not a thread call. `sweet_hid_key()` takes
`SweetHIDButtons`'s client lock and runs a command gate, and the console worker
drains its queue from another thread; both can sleep, so the sampler must be
schedulable like any other kernel thread. A sample that fails backs off for a
second the way `Nx769jKeysDxe.c` does, releases any key it is still reporting
down after three failures, and after sixteen consecutive faults parks itself and
touches the arbiter no more. Parking is reported in the five-second line and in
the heartbeat, so a wedged bus shows up as `parked` instead of as a stuck key or
a silently dead timer.
