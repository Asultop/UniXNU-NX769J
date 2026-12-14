# NX769J timer and XNU microtime

## Factory timer

`scripts/extract-uefi-drivers.py` extracted `ArmTimerDxe` from the two
`uefi.img` files in `Official/9008` and `HyperOS4/Firmware/Firmware`.
REA `inspect-pe-resources` identified each PE. The table lists SHA-256.

| Input | ArmTimerDxe | REA evidence |
| --- | --- | --- |
| Official | `dadb38147c38ad6867d2e6673e60d3007341cdd6cea74ad17e51ff42ca3bd0a9` | `ev_e3ea3ba9583fee4bbe17e0a54fb094071d27a583c1d2322f8545f3393a9ab042` |
| HyperOS4 | `3a51f171759dc8181fcde87d6afb4e18af8e0ac1905a89f77cdf690eb8d76918` | `ev_5eb59c5f9235eb1bea8d37df69e318fff7dc6cee29ec87802df4a30db7c0f518` |

Both `.text` sections, limited to VirtualSize, hash to
`78a38093800a547bf4a71b345839095cf9717875f62b3574fa35f019a94e6aaf`.
AArch64 disassembly at RVAs `0x1440..0x1458` reads `CNTFRQ_EL0` through
`0x21e8` and `0x3bdc`. It multiplies the interval by the frequency at
`0x1ba4` before dividing by 10,000,000 at `0x1bb0`. The units are 100 ns.
The code at `0x149c..0x14a8` adds the interval to `CNTVCT_EL0` and writes
`CNTV_CVAL_EL0` through `0x3bf4` and `0x3c04`. This shows how the driver
converts units. It does not measure the live counter rate.

The RAM39 payload ADT has SHA-256
`392d67b94c1d345b671cbaeb40c12e3c1e10a5e0c93ce21010987c4a0cdd897d`.
All eight CPU nodes carry `timebase-frequency = 19200000`, matching the
pinned SoC DTSI. Check the packed ADT again if the firmware changes.

## Diagnostic time

XNU 12377.121.6 at `osfmk/arm/rtclock.c` used a truncated 19 ticks per
microsecond. After subtracting whole seconds, a remainder of 19,199,999
ticks produced 1,010,526. The log width of six is a minimum. The
[device patch](../patches/xnu-12377/nx769j-timebase.patch) now scales the
remainder before dividing. The result stays in 0 through 999,999. The
nanosecond converter and the independent CPU1 CDC deadline are unchanged.

RAM40 adds `clock=us` to BCL bank rows. Require a six-digit field with that
marker. Older D94AP rows have six or seven digits. Recover the lower bound
of the old bucket as `floor(field * 19 * 1000000 / 19200000)`. The original
sample lies within the next 19 ticks. A late attachment can decode a single
row without a startup banner. Count only increasing, timestamped SID7
samples with a consistent voltage conversion and clear level bits.

The [host test](../scripts/test_armcpu_observer.py) compiles the patched
arithmetic and checks every tick across a rollover at 19.2 and 24 MHz.
[CDC replay](../scripts/test_probe_usb_console.py) covers malformed fields,
fragmentation, duplicate echoes and sustained low voltage. On RAM39, the
old `[  158.1002880]` SID7 row decodes to 158,992,433 us and 3438 mV.
Replay accepted 29 bank rows. The independent BCL window minimum was
3388 mV. An instantaneous bank sample need not equal a window minimum.

## 24A446 pairing

Changing the conversion removes one structural match required by
`com.apple.driver.AppleARMPlatform`. In the pinned decompressed kernelcache,
`LC_FUNCTION_STARTS` bounds the original leaf at `0xfffffff00ad4d8dc` to
44 bytes. All 11 instructions match the RAM39 named RELEASE function after
relocating `adrp`. The original uses `udiv` for whole seconds, `msub` for the
remainder and another `udiv` for microseconds. It stores 64 bits through
`x1` and 32 bits through `x2`. The [reviewed symbol](../patches/xnuprelink/fileset-d94ap-24A446-symbols.json)
checks the original digest and selects `_absolutetime_to_microtime` by
name in the new build. Recheck the mapping on every kernelcache change.
