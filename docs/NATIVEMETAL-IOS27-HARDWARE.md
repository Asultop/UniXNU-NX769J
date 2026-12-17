# NativeMetal hardware cycle on December 16, 2026

This report preserves the run 3 hardware baseline. The later
[user-space record](NATIVEMETAL-IOS27-USERLAND.md) supersedes its runtime
status and records runs 10 through 18.

## Later hardware deltas

Run 15 exposed a mismatch between an RGhA IOSurface render rectangle and the
A740 linear fast-store block grid. The 63x47 visible surface had enough
allocation slack for a 64x48 store, and the clear path changed 111 words in
padding. The GPU benchmark and compositor retired work with zero drops, but the
surface validation failed and the Settings launch timed out after returning 11.

Run 16 applied the exact-linear-store guard and moved surface validation before
the UI launch. The same pixel checks passed with `padding=0`. Preferences
activated as PID 529 and the launch request returned 0, but no panel frame
captured the Settings interface. Backboardd completed 185 jobs with zero drops;
SpringBoard still submitted zero jobs. GOP swaps, copies and retirements
advanced together to 167 and then stopped advancing, which remains a
compositor-progress defect rather than a proven fence deadlock. The RGhA CPU
copy remained expensive at 44175 us mean and 66918 us maximum for 120 samples.

Run 17 image `49dba883f6cdd8efe446782e54fe451695a7eee5ed54c9c5a9dcf71b539f2cee`
completed the same safe cycle and changed the RGhA path to paired integer
stores. The panel exposed a mature Settings frame through PID 584, but
Preferences and the widget owners still submitted no GPU jobs. A later wildcard
grant experiment (`83adbe64`) was rejected after a `vm_pageout_page_queue` data
abort and a CDC-EDL recovery; it is not a valid configuration for this board.

Both candidates passed full boot_a readback and returned through explicit
CDC-EDL to a fresh same-path `05c6:9008`. These results do not qualify ordinary
application rendering, Settings interaction, widget correctness or long-term
system stability. The current next checkpoint is bounded app-path GPU client
admission plus storage/VM headroom, not another unrestricted wildcard.

## Image identity

This run targets NX769J, SM8650 / Adreno 750, iOS 27.0.1 `24A446`,
D94AP and XNU `12377.121.6`. The base device revision is
`2303ce7be3dee7a17016fcf041bd2b8b8fa89fca` with uncommitted changes.
The selected SM8650 source is
`c385d9ce97b2ba3b72735e52c4622289f16c2572`. The NativeMetal source remains
`aaaa1f9b3eea57bfb38d30433fcd37c8b524a5e9` with the ordered iOS patches.

| Artifact | SHA-256 |
| --- | --- |
| Complete 96 MiB boot image and full handset readback | `9ffc3e9f8fd21901fb094c8a716f91622bd78c1d3453b222c66f8a905cb0e929` |
| Kernel | `1c6cbde2a358850553d0c21d23b5cd899a9b1e6c5e96326e7dc5a95b1604edca` |
| Payload | `1936676047050a904af8c048c834a4ee257b1a0bdec825de2ff709afeda4ee1b` |
| GPU addon | `717a710f0f4b91139c1d78c3a0f42bdb923f79c605966d21032c36df904ae218` |
| Owner trust bundle | `e29e4265a9126f0cdf48dee67ddba6b0336f21250ae026ac8e211fe9841c7bba` |
| Raw CDC capture | `f9a12e3d95c80a1ddbfe827ff3abe93dbddef6b3c4b212e1bd80f298a2732936` |

The signed plugin hash is
`0d0058eb7e46af44eab6e0066124b099e6b3733ac609325c05743e7cc8540db5`.
The addon selects the probe-only client list. Data remains a RAM volume and
the UFS runtime remains read-only. Persistent Data was not provisioned in this run.

## Kernel repair

The previous image `19a629175fc70cfb96a3d198a1ee5e35a838a18d61becb98d0c4501e3b9a96bb`
panicked while constructing GPU metaclasses. XNU makes `__KLDDATA` read-only
and later reclaims it. GPU writable state and vtables therefore use permanent
`__DATA`. The relocatable link renames only `__DATA,__const` to
`__DATA,__gpu_const`. It leaves BSS and common symbols in `__DATA`.
The GPU diagnostic rows, submission state and optional probe state are allocated
after startup to keep the permanent data footprint within the prelink layout.

The final kernel symbol audit places all four GPU metaclasses and all four
vtables in permanent `__DATA`. Strict prelink reports `mapping_complete=true`,
`allow_missing=false`, and empty missing and stubbed symbol sets. The handset
now reaches IRQ enablement, root mount, GPU initialization and the lock screen.
The earlier static-initialization panic did not recur during this capture.

## Procedure and recovery

The existing macOS build output retained the selected RAM defconfig.
The build used `./unixnu build kernel --device "$G/device" --out "$G/out" -j 8`.
The payload used the rebuilt kernel, matching owner trust bundle, GPU addon and
existing RAM Data input. The complete image was packed with the existing
Android v4 path.

Eleven packed-image QEMU cases passed before hardware. Separate menu checks
passed the Android fallback and restored kernel entry, the DarwinBoot input
checks, the 2 GiB ownership window, and all 895 bytes of the selected arguments.
The image header, exact 100663296-byte size and AVB checks passed.

The hardware command was

```powershell
python -X utf8 -u scripts/nx769j-9008-loop.py `
  --image out/nativemetal-hw-20261216/boot-24A446.img `
  --expected-sha256 9ffc3e9f8fd21901fb094c8a716f91622bd78c1d3453b222c66f8a905cb0e929 `
  --rounds 1 --capture-seconds 300 --thermal-stop-c 70 --edl-wait 30 `
  --out out/sm8650-loop/hw-nmv2-3
```

| Checkpoint | Observed result |
| --- | --- |
| Initial 9008 | COM10, `05c6:9008`, USB `1-2.2` |
| Active slot and backup | GPT selected slot A, `boot_a`, LUN 4, sector 112006, 24576 sectors. The full backup matches the previous failed image. |
| Flash and readback | The entire 96 MiB readback matches the candidate SHA-256. Only `boot_a` was programmed. |
| UEFI and UniXNU handoff | `NX769J DARWINBOOT 24A446 ExitBootServices OK cpu=1`, followed by the XNU IRQ marker |
| CDC | COM20, `1209:316d`, build `NX769J-24A446`, 78 watchdog ACKs |
| Storage and userland | Verified OS and SystemOS roots mounted, RAM OwnerData mounted, launchd ran, and the lock screen appeared. |
| Explicit CDC-EDL | GO sent at `2026-12-16T04:15:36.363Z` |
| Fresh same-path 9008 | COM10, `05c6:9008`, USB `1-2.2` at `2026-12-16T04:15:36.789Z`, 0.426 seconds after GO |

The host completion time was 12:15:37 Asia/Shanghai on December 16, 2026.
The collector exited successfully. The return followed explicit CDC-EDL.
This run does not isolate the independent watchdog timeout as the recovery cause.

## Measured hardware results

| Area | Observation |
| --- | --- |
| GMU | Cold-start status 0, phase 7, firmware hash accepted, `ready fw1 hfi1`, AO fault 0 |
| HFI and GX | HFI stage 8, ACK `c6`, firmware error 0, transport 0, four commands. GX votes returned `0/0`. |
| GPU context | Step 7, status 0, enabled 1, route 4, two verified mappings, eleven spans |
| Command processor | `CP_INIT done`, `HW_FAULT 0`, ring read/write pointers `11/11`, fence 1 |
| GPU memory write | Scratch `05e9a750` matches the expected value, ring pointers `1c/1c`, fence 2 observed |
| Final execution counters | Ring pointers `25/25`, shadow `25`, fence 3. User submission calls and IB counts remain zero. |
| SMMU | The diagnostic FSR remains `0x400`. Its interpretation remains open. |
| Publication | IOAcceleratorES/AGXAccelerator registered with `MetalPluginName NativeAdrenoMetal`. |
| CPU | Seven CPUs reported, six secondary CPUs running, ready/timer/IPI masks `0x7f`. The boot mask is `0xfd`. |
| Touch | GT9916R identified, HID driver registered and active, edge wrapper installed at device time 93.104054 seconds. |
| Touch activity | Last report has 52500 polls, two frames, zero contacts, zero downs, zero bad frames and zero resets. Press/lift counters are zero. |
| Display | Six complete CRC-checked 1116x2480 GOP captures show Apple startup and lock-screen states. The final timing row covers 3000 copies, mean 5944 us, maximum 10853 us, and zero copies over 16 ms. |
| Temperature | Peak reported TSENS temperature 64.8 degrees C, below the configured 70-degree stop. |

GOP copy time measures the firmware framebuffer copy path. It does not establish
frame rate or GPU composition. The screen's date and clock are guest values.
Use the host capture timestamps to identify this run.

## Remaining failures and untested behavior

The probe repeatedly fails before a recorded GPU client connection. Twenty
distinct `vktest` PIDs have the same fatal-exception tuple in the capture

```text
type=0x1 reason=0x1c code=0x1 subcode=0x2d6000018244b5c8
```

The first process is PID 87 at device time 79.174538 seconds. The adjacent
`pac_exception_triage` message reports a PAC violation in `vktest`, followed
by signal 9. This identifies a user-space pointer-authentication exception.
The captured text does not include its faulting PC or backtrace, so the failing
function and its position relative to IOKit initialization remain unknown.

There is no nm-gpubench correctness or timing table and no `overall: PASS`.
Client open, submission and retirement counters remain zero. The cause of the
user-space exception needs separate localization. Kernel scratch writes establish
CP execution. Real Metal rendering and accelerated system composition remain open.

No physical gesture was generated during this unattended run. Edge-wrapper
installation is verified. Edge classification, bottom-edge swipe behavior,
coordinate accuracy and Home Screen interaction remain unverified. Settings and
application launch latency were not tested. The installed addon names only
`vktest` in `NativeAdrenoMetal.clients`. The run-3 plugin factory did not check
that list during `MTLCreateSystemDefaultDevice`. The current ordered patches enforce
the list and its opt-in application selector. The SpringBoard-owned
composition path is still unverified.

## Final host checks

| Check | Result |
| --- | --- |
| GPU data layout | 2 tests passed |
| NativeMetal integration and iOS backend | 11 tests passed |
| Boot image capacity | 15 tests passed |
| GOP preview decoder | 19 tests passed |
| Touch contact checks | 2 tests passed |
| Hardware cycle script selftest | Passed |
| Repository structure | Consistent |
| Porting record, current tree and origin/main comparison | Both passed, 13 areas |
| Changed GPU sources, profile and porting record whitespace | Passed |

The five unit-test groups contain 49 passing tests. Their commands, complete
output and return codes are retained in `verification-final.log` and
`verification-final.json` under the candidate directory.

## Local evidence

Large artifacts remain ignored under `out/`. The run files are

* `out/sm8650-loop/hw-nmv2-3/summary.json`
* `out/sm8650-loop/hw-nmv2-3/round-01/{round.json,info.json,probe.log,cdc.raw}`
* `out/sm8650-loop/hw-nmv2-3/round-01/console.decoded.txt`
* `out/sm8650-loop/hw-nmv2-3/round-01/backup/boot-before.img`
* `out/sm8650-loop/hw-nmv2-3/round-01/readback/boot-after.img`
* `out/sm8650-loop/hw-nmv2-3/round-01/panel/gop-*.png`
* `out/nativemetal-hw-20261216/{candidate.json,hardware-result.json,source-state.json}`
* `out/nativemetal-hw-20261216/{layout-final.log,qemu-physical.log,qemu-menu.log}`

The source-state manifest records hashes of the dirty checkout files. The base
commit alone does not reproduce these inputs. The official documentation website
returned HTTP 403 during final verification. Its GitHub sources were read at
UniXNU revision `46e733132a52b16fb92f12802cfbe244814e6f2b` and retained under
`out/nativemetal-hw-20261216/official-guide/`.
