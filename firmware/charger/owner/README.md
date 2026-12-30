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

## Provider loading

Use --provider-fv with the pinned HyperOS4 uefi.img and --wifi-kernel.
The builder compresses the PE sections of BdsDxe, HiiDatabase and PmicDxe
and checks each round trip. The 18 additional files use FREEFORM records
so the DXE dispatcher leaves them alone. The base APRIORI list stays
unchanged. Keep the RAM archive and PIL config.

DarwinBoot checks the FV2 section against the authenticated RAM index,
then calls LoadImage with the complete device path for that file and no
source buffer. Security and Security2 remain installed. The first pass
uses --provider-load-only. R93b reported result 7, count 18 on the
handset after unloading all images. Result 6 denotes access denial and
8 denotes an FV read or load error. None of these records grants a vote.

Without the qualification flag, the FV loader checks protocol ownership
before each StartImage. A failed committed launch requests EDL before
the first exit attempt. The watchdog remains the fallback if reset returns.
Do not retry a partially started set. Validate PIL, the final mailbox,
bidirectional PMIC traffic and battery current independently.

Use --provider-start-limit N only as a diagnostic with N from 1 through 16.
It starts N modules, validates the Nth publication and then requests EDL
before ADSP/PIL. The builder and the C static assertion reject 17 and 18
before a firmware image can be built, because entry 17 is PILDxe.
The checkpoints cover the prefix before each StartImage and the
completed count after it. A nonzero started count forbids unloading
and returning to the menu. The EDL helper runs at TPL_HIGH_LEVEL so
queued provider callbacks do not run during the reset attempt.

R95 through R101 on 24A446 reached 9008 after the helper with N=1, 9,
14, 15 and 16. These values cover SmemDxe through PILProxyDxe. N=17
did not reach the helper and the handset entered ZTE MemoryDump Mode.
N=18 also entered MemoryDump Mode before CDC. The first failing entry
is therefore PILDxe, not a failed publication in the first 16 modules.
The R101 entry disassembly at 0x1000 branches to the initialization
sequence at 0x1148, which calls a large set of hardware-facing
routines. That sequence must not be started by the late loader.

The builder rejects an unqualified full FV start and limits the diagnostic
prefix to 16 modules. Keep R93b as the bootable fallback. A future production
path must replace the PILDxe
entry, establish the required protocol and hardware owners, and prove
a safe transition without another MemoryDump. A QEMU menu pass does
not exercise the handset-only provider start path.
