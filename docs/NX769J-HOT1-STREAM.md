# NX769J HOT1 streaming

R87 adds bounded transfers on the second CDC ACM function. R86 remains the
last installation with a saved complete readback at the start of this round.
Source changes and host tests do not establish R87 handset operation.

The first CDC function retains console, gesture and recovery traffic. The
second function accepts control profiles and, after capability discovery,
stream requests. Only the volatile four-byte `nx769j/ui.profile` value is
addressable. There is no general filesystem or executable loader.

## Wire contract

Headers contain five little-endian 32-bit words. Requests use `HOT1`, opcode,
sequence, payload length and IEEE CRC32 of the payload. Replies use `HOTR`,
status, matching sequence, payload length and payload CRC32. Payloads are
limited to 524288 bytes. A request whose header plus payload is an exact
64-byte multiple has one trailing zero byte outside its length and CRC.
This covers both full-speed 64-byte and high-speed 512-byte packet boundaries.

| Operation | Request | Successful response |
| --- | --- | --- |
| PING `1`, STATUS `0x7690` | Empty | Four u32: board `0x76900001`, ready, last applied sequence, profile |
| SET `0x7691` | u32 profile | Same control response; poll STATUS for the applied sequence |
| CAPS `0x7692` | Empty | Four u32: stream version `0x76900002`, ready, limit `524288`, block `4096` |
| PUT_BEGIN `2` | u32 flags `0`, u64 size `4`, NUL-terminated profile name | Empty |
| PUT_CHUNK `3` | One to four profile bytes | u32 accumulated byte count |
| PUT_FINISH `4` | u32 CRC32 of all four profile bytes | Empty; poll STATUS for this FINISH sequence and value |
| GET `5` | u64 offset, u32 count, NUL-terminated profile name | u64 size `4`, requested bytes of the applied profile |
| BENCH_RX `11` | Pattern bytes `i & 255` | u32 byte count |
| BENCH_TX `12` | u32 byte count | Pattern bytes `i & 255` |

New stream commands require explicit `--stream` and a successful CAPS query.
R86 safely rejects the empty CAPS request; the host then stops before sending
a stream payload. Transport success does not establish XNU profile application.
The host verifies the applied sequence and value after FINISH. GET checks its
value against STATUS. Profiles are `base`, `touch`, `desktop`, `both`, `hold`.
They reset at boot; thermal protection retains priority.

## Host commands

Run only one device operator at a time. These commands target the paired HOT
function on the selected physical USB path. The default path is `1-2.2`.

```powershell
python -B scripts/nx769j_hot.py status
python -B scripts/nx769j_hot.py --stream put-profile base
python -B scripts/nx769j_hot.py --stream get-profile
python -B scripts/nx769j_hot.py --stream bench-rx --size 262144
python -B scripts/nx769j_hot.py --stream bench-tx --size 262144
```

RX and TX are relative to the board. Report the actual byte count, CRC,
transaction duration and MiB/s independently in each direction. A failed
transfer closes the link; do not automatically replay an interrupted update.

## Verification

```sh
export PYTHONPATH="$PWD/scripts:$PWD/tools"
python3 -B -m unittest scripts.test_nx769j_hot scripts.test_nx769j_hot_stream -v
```

The new C fixture calls the actual stream parser and DWC3 implementation with
simulated registers and DMA. The Python runner also builds the fixture with
AddressSanitizer and UndefinedBehaviorSanitizer. Host simulation cannot qualify
USB electrical behavior, actual DMA/cache visibility, throughput or enumeration
on Windows. Those remain complete-image and handset gates in the
[release plan](../plan/plan-3-r87-r97.md).

## R87 round 1 result

On 2026-12-21, the coordinator ran 170 WSL unittest cases with zero failures,
including 17 new stream cases. The actual C parser/DWC3 fixture passed 193
simulated requests and 24 expected mailbox writes in both its ordinary build
and GCC AddressSanitizer/UndefinedBehaviorSanitizer build. Parser state is
4200 bytes. The 15 host-client cases also passed on Windows.

The observer cross-build produced 36722 bytes, SHA-256
`12ec1542a057b217c6f9dbcd391710095cc319ae36a2ba95c31382fec9e26550`.
It is not a complete boot image. No R87 loader/kernel integration, candidate
QEMU run, installation or device bulk-transfer measurement is claimed.

Artifacts are under `D:/Unixnu-build/out/r87-stream-round1`: `final-host.log`,
`stream-tests.log`, `observer-build.log`, `observer.bin` and `manifest.json`.
The round-entry control query reported `ready=true`, applied sequence `0`,
profile `base`. A passive capture then retained advancing kernel/observer
heartbeats. These observations do not reverify the installed image hash or
screen content. The active capture is `passive-20261221-0331.raw`, with text
output in `passive-stdout.log`; it does not feed the watchdog from the PC.

The inherited EDL PREPARE timeout is checked on the next console input.
An abandoned challenge can keep HOT unready while that console remains open
and idle. This round preserves that recovery state machine. A failed HOT
ENDTRANSFER still requires controller recovery. Both paths need explicit
handset qualification before accepting an R87 release.

## R87 handset result and R89 capture boundary

R87 was installed over R86 with a full boot_a backup and readback. The strict
prelink initially failed because private build-root paths grew __cstring by
0x628 bytes. A stable -ffile-prefix-map reduced that section to 0x117085 and
the link completed with zero unresolved closure references.

The R87 handset reached launchd and backboardd. The CAPS-gated profile
transfer applied hold, GET returned the same value, and two 256 KiB benchmarks
matched CRC32 3348152310. RX measured 0.909 MiB/s and TX 1.061 MiB/s on the
full-speed link. Six automated desktop contacts completed 13 presses and 13
lifts with zero pending, refused, retrying or active contacts. The slower first
page measured about 104-107 FPS in later swipes; R87 did not add a GPU stall.

R88 retained the same kernel and changed only the menu diagnostics. It proved
that nx769j-shot=1 reached XNU, but the request produced no board response.
R89 ports lazy RGB capture to the active direct-scanout pages and enables the
late CDC parser while the early observer remains the USB owner. R89 boots and
renders with zero GOP errors. A handset request still does not enter the XNU
input worker, so no PNG is claimed. The next screenshot step must carry the
SHOT state through the CPU1 observer mailbox; adding the token alone is not
sufficient.

The same R89 session measured 117.714 FPS in the hold profile with p95
8.333 ms and no recovery. The base profile measured 67.902 FPS on the heavier
page. These values describe those pages and do not establish a global default.
