# Power

Board power units whose register contract can be validated on the host.

## Gunyah watchdog

The SM8650 hypervisor watchdog contract is shared SoC knowledge, so it lives in
`drivers/Unixnu-sm8650-common` at `kits/Sm8650Platform/Sm8650Watchdog.h` and is
committed there. It carries the four SMCs and their ordering:
`0x86000008` programs the vendor window, `0x86000005` with 3 arms and 2
disarms, `0x86000006` reports state through `x1`, and `0x86000007` refreshes.
The same four identifiers appear as `BR_WDT_*` in `../BootResetCore.h`, where
they were never called.

`WatchdogCore.h` here is the board name for that contract: it includes the
shared header and aliases `nx769j_wdt` to `sm8650_wdt`. Board policy stays in
this repository: which boot argument arms the watchdog, what the console reports,
and when the sequence disarms.

The shared unit is header-only because the SMC entry point arrives as a function
pointer, so its fixture drives the whole sequence against a model:

```sh
c++ -std=c++17 -Wall -Wextra -Werror -I drivers/Unixnu-sm8650-common/kits/Sm8650Platform \
    kits/Sm8650Platform/tests/Sm8650Watchdog.cpp -o out/Sm8650Watchdog && out/Sm8650Watchdog
```

`scripts/check-sm8650-platform.py` runs it for this board, together with a small
adapter fixture that proves `nx769j_wdt` resolves to the shared type:

```sh
python scripts/check-sm8650-platform.py
```

The fixture covers the missing entry point, both window bounds before any SMC,
the arm ordering, a repeated arm, refresh before and after disarm, and the
refused window, enable and refresh paths.

Nothing arms the watchdog by default. `../display/SweetWatchdog.cpp` still
answers every `IOWatchdog` selector without touching the hypervisor, so the
current boot does not change. Arming is a separate change that needs its own
boot argument, a console line per state transition and an on-device reset trial:
an armed watchdog that stops being refreshed resets the phone.

## Kernel-owned early boot liveness

The nx769j-kick=1 image uses a second watchdog contract during bring-up. The
XNU thermal worker writes nx769j_cdc_mailbox.heartbeat after complete TSENS
samples. DarwinBoot's observer accepts only a new, nonzero kernel value as a
feed. A hot or invalid sample sets the trip value and requests the recovery
path. The host collector sends no watchdog feed for this image.

This early boot liveness path is separate from the shared Gunyah SMC sequence
in WatchdogCore.h. The Gunyah watchdog remains disarmed, and the SWEET
IOWatchdog keeps accepting launchd check-ins without arming hardware. Do not
describe the kernel heartbeat as proof that either hardware watchdog fired.
