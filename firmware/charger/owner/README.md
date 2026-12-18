# R25 v2 UFS exit callback

Keep `ExclusiveUfsHandoff` false with the unmodified R25 v2 UFSDxe.
Its ExitBootServices handler can issue fresh UFS requests after the
[pre-exit observation](../UFS-TRANSFER.md). Waiting for the doorbells
to clear before exit cannot retire this handler. Discovering the problem
in the post-PIL observer would be too late to prevent a DSP launch.

## Reproduce

Run from the board checkout with WSL Python 3 and Unicorn 2.1.4.

~~~powershell
wsl -e python3 -B firmware/charger/owner/test_exit_producer.py -v
~~~

The test pins the full HyperOS4 `uefi.img` under
`D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware` and the local
[`out/r25-pil-v2/offline-only.fd` candidate](../../../package/battery/adsp/tests/PIL.md).
Their UFSDxe FFS wrappers have different GUIDs. The executable payloads
match byte for byte (SHA-256
`41b46bbea1bb6a3531306d9125b3849e311ff87c0c37e4561f97e826a921b2b7`).
Both have TRUE dependency expressions.

## What the five tests establish

The emulator runs two AArch64 fragments in RAM. It supplies synthetic
handles, queue setup, event registration, configuration and logging.
It captures each command at RVA `0xe4a8` and returns a simulated result
before running transport code. No MMIO is mapped. The tests exercise
neither DXE dispatch nor DMA. All addresses below are PE RVAs.

| Site | Observation |
| --- | --- |
| `0x454c..0x4654` | Successful setup registers timer callbacks `0x590c` and `0x4678`, ExitBootServices callback `0x3a78` at TPL 8 and a separate sleep callback `0x4758`. |
| `0x3ab0..0x3af0` | Exit walks eight slots. Each non-null synthetic handle leads to `ufs_sync_cache` through `0xa864` and `0xb858`. |
| `0xb8f8` | The command is SYNCHRONIZE CACHE (10), opcode `0x35`. Injecting an error on LUN 1 still permits the LUN 4 command. |
| `0x3b18..0x3b2c` | The `OsTypeString` comparison happens after the loop. The synthetic `WP` case skips the mode command while retaining both syncs. |
| `0xbb24` | With an empty string and valid device handle, even with all eight ordinary slots empty, the callback requests `1b 00 00 00 30 00` on device LUN `0xd0`. |

NX769J Android 6.1 `kernel_platform/common/drivers/ufs/core/ufshcd.c:9365`
encodes START STOP UNIT with the power mode in byte 4 bits 7 through 4.
`include/ufs/ufs.h:61,500` identifies device LUN `0xd0` and mode 3 as
powerdown. The actual OS string, handle population, event delivery,
command completion and post-exit device state remain unknown.

## Owner requirement

The caihong `PadProbeResetDxe.c` handoff at lines 1746–1842 demonstrates
when to start FULL_ADSP and refresh the watchdog. It does not retire
this board's UFSDxe producers. A suitable controller owner must finish
required cache maintenance while it still owns the device, report errors,
retire the exit, timer and sleep producers, and prevent further submissions
across every interface and LUN. It must also account for open files and
drain queued requests and DMA before the final memory map. The tests
establish one blocker and do not enumerate every producer.

Require same-boot evidence that the link and register window remain usable
through exit. Keep ShengUfs responsible for stopping the request list
before taking over stream `0x60`. Verify its first authenticated read.
This audit supplies no owner callback, firmware changes or permission to
boot the isolated FD.
