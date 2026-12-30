# Resident shutdown and recovery

This procedure applies to 24A446 on NX769J. CPU1 retains USB, the thermal
watchdog and the hardware reset. XNU owns filesystems and device callbacks.
Run a shutdown request only when the session is ready to end.

## Physical shutdown after R349

R350b retired a closed compositor offer while shutting down. The
observer confirmed `0x91e5b` after restoration. Individual final GPU
and UFS rows are missing in that shutdown file. The next preboot sample
was clean, with 3,594,889 free blocks, matching R351 at mount.

R351 restored the GPU request and parked with 5,441 completions for
5,441 issued jobs. The final UFS fence passed. STOP reported `0x1e5b`
at 320.748580 s and the observer returned `0x91e5b`. COM10 reappeared
at 1-2.2. Windows restarted afterwards. The R352 update bound the
new PnP arrival, checked a clean 24 KiB checkpoint and required the
complete prior A pair before writing either boot partition.

R352 restored level 1 after 35 changes at 322.025183 s. It parked
with 5,751 completed jobs at 322.025543 s and finished the UFS
synchronization at 322.025596 s. The stop state was `0x1e5b`. CPU1
acknowledged `0x91e5b` and the original USB path returned as COM10.

R353 panicked during use. Its journal and destination pages were
preserved before [native replay](NX769J-HFS-POSTMOUNT.md) on R354.
Each following shutdown completed the GPU work, drained UFS, synchronized
the device and returned CPU1 status `0x91e5b`. UFS STOP was `0x1e5b`
with zero transfer, synchronization and hardware errors.

| Session | GPU completed / issued | UFS stop (s) | Next clean sample, free blocks |
| --- | ---: | ---: | ---: |
| R354 | 5,618 / 5,618 | 320.664048 | 3,490,867 |
| R355 mainline | 154 / 154 | 321.906469 | 3,460,350 |
| R355 restart | 3,053 / 3,053 | 223.574414 | 3,433,674 |
| R356 | 3,271 / 3,271 | 223.653360 | 3,401,846 |
| R357 | 3,449 / 3,449 | 223.781529 | 3,372,399 |
| R358 | Parked, counts absent | No complete row | 3,340,218 |
| R359 | 3,493 / 3,493 | 223.763310, partial row | 3,304,920 |
| R360 | 488 / 488 | 223.708158 | 3,245,443 |
| R361 | 3,460 / 3,460 | 224.105724 | 3,213,654 |
| R362 | 3,470 / 3,470 | 223.671742 | 3,182,488 |
| R363 | Panic in scheduler maintenance | No orderly receipt | Dirty, preserved before R364 |
| R364 | 3,731 / 3,731 | 223.540948 | 3,149,427 |
| R365 | 3,450 / 3,450 | 224.243553 | Pending next preboot |

R357 restored level 1 after 36 changes. R358 returned the matching
`0x91e5b` observer receipt. Its last attachment carried 585 FB and
455 MINI rows after the shutdown request. The recording ended without
the individual GPU drain and UFS STOP details. Preserve that distinction
in the next update. A clean stop still requires a fresh volume checkpoint
before the next write.

The [preview gate](../package/usb/Nx769jCdc.c) checks the accepted
shutdown worker before using credits and after taking the existing
writer lock. A row already admitted may finish. New previews stop
while the worker owns shutdown. If the reboot call returns, preview
admission resumes. Normal console text, shutdown commands, heartbeat
and watchdog handling retain their original paths. The observer can
still reach QUIESCED before the last kernel text is transmitted.

R359 retained the GPU counts, `UFS FINAL fence=1 sync_ok=1 sync_error=0`
and the first part of the STOP line through `state=0x1e5b drain=1 idle=1`.
The rest of the line was unavailable. CPU1 reported the matching
`0x91e5b` before REQUESTED. The next 24 KiB sample was clean. The two
preview records in this shutdown stream were FB rows.

R360 [CPU1](../firmware/early-cdc/Observer.c) snapshots the text head once
after a matching quiesce acknowledgement. It can queue up to eight more
512-byte blocks when the entire snapshot fits alongside a 512-byte reply
reserve. It does not poll for space. The watchdog, refusal path and status
word are unchanged. The [ring fixture](../scripts/test_nx769j_preview_gap.py)
covers a split STOP row, both cursor wraps, insufficient queue space and
16,392 size and capacity combinations.

R360 returned both copies of the complete GPU drain, UFS FINAL and
UFS STOP lines. No FB or MINI rows arrived on the shutdown attachment.
The matching acknowledgement was `0x91e5b`. The transport completed
despite the earlier SpringBoard abort.

## R347 to R346 physical transition

R347 was the final RAM shadow boot. It parked the GPU at 1,615 completed
submissions, stopped with `0xe57` and returned `0x90e57`. The installed
R346 pair then used the grown 16 GiB physical HFSX. Both runs retained
the read-only SystemOS union until the second unmount pass.

| R346 first shutdown | Device time, s |
| --- | ---: |
| Non-system unmount start | 318.050635 |
| NX769JData unmount initiated | 320.099713 |
| Non-system unmount end | 320.113839 |
| System unmount start | 320.113970 |
| System unmount end | 321.014078 |
| Original GPU request restored | 321.015024 |
| GPU parked, issued and hardware both 550 | 321.015444 |
| UFS final fence, sync_ok=1 and sync_error=0 | 321.015496 |
| UFS stop, state=0x1e5b, drain=1 and idle=1 | 321.015530 |

The stop line ends early in the console. The independent observer receipt
and host parser both reported `0x91e5b`, physical transport and a parked
GPU. Windows then enumerated COM10 at 1-2.2. The [second mount](NX769J-DATA-PROVISION.md)
independently confirmed a clean volume and an empty journal. Keep the
separate pre-reset migration receipt unchanged.

The second R346 run stopped the original GPU request at 320.743228 s
and parked at 2,654 issued and retired jobs. The final fence completed
at 320.744016 s. The observer confirmed `0x91e5b` at the same USB path.
The next read-only volume check found a clean log and 3,726,385 free
blocks. Neither of these shutdown checks involved removing the battery.

## R349 interrupted console

The first host read ended with Win32 error 995 before the shutdown
handshake. The same MI_00 console reappeared with its MI_02 sibling.
The initial read, resumed read and final shutdown contain identical
measured EFI timing rows. Each DTR session can start with a new observer
banner. It is unsafe to infer a reboot from that banner alone.

After a failed overlapped read, close the original handle and stop all
input automation. With the original lease held, the optional
`resume_after_abort` context in [the capture helper](../scripts/nx769j_cdc_capture.py)
can open one read-only segment on the same paired interface. Pass the
original preamble through its first stamped XNU rows, the failed reader's
statistics and the original enumerated console. Save all returned bytes
in a new file. A changed boot signature, unexpected device, EDL device
or additional observer lease ends the attempt. Keep the original
temperature and time limits. The helper sends no protocol commands.

R349 used separate manual recovery and the original orderly request.
The new helper was then replayed offline with both recorded reattachments.
It preserved 15,268 queued bytes before the first resumed banner and two
bytes before the shutdown banner. Both saved hashes matched and continuity
remained false. The host captured a complete final synchronization at
366.493663 s, stop flags `0x1e5b`, quiescence `0x91e5b` and a fresh 9008
port at 1-2.2. The 80.999749 s timestamp gap remains unresolved.

## Request

Use `NX769J_ORDERLY_EDL=1` for the CDC, resident object, GPU, pack and
driver framework builds. Keep the matching observer in the boot carrier.
The direct emergency command remains available. On the exact console
already associated with the handset, use the following for a planned stop.

```sh
python -B scripts/request-nx769j-edl.py --port COM31 --orderly
```

COM31 was the R332 console. Check the live interface and path first.
Close the collector before reopening that console. Save the shutdown
transcript separately. A complete main capture can precede a shutdown
fault. A new 9008 port on the same path alone is insufficient.

1. CPU1 issues the existing short-lived challenge. The host sends
   `ORDERLY` instead of `GO`. The observer requires the kernel capability,
   the active watchdog and a healthy handoff. Its request occupies an
   unused word on the CPU1 command line. The capability, result and
   acknowledgement occupy separate words on the XNU heartbeat line.
2. A valid thermal sample allows the heartbeat thread to queue a separate
   kernel worker after HFSX admission. The worker checks the transport
   again and calls `reboot_kernel(0, NULL)`. A refused request cannot claim
   an orderly reset. The heartbeat thread never waits for the worker.
3. BSD stops processes, synchronizes, runs the two unmount passes and
   checks busy buffers. Only the requesting worker can redirect final
   reboot to CPU1. Panic, quick reboot, timeout and direct emergency
   recovery never count as an orderly result.
4. Final shutdown requests the previous GPU level and releases the cooling
   service before parking the GPU. Parking requires closed admission,
   no outstanding work, matching hardware completion and an idle command
   ring. The manager retains the GPU mappings. It stops dependent services
   in reverse order and reports UFS admission, completed commands, sync
   and drain separately. A dirty driver still prevents a success receipt.
5. CPU1 sends the matching `QUIESCED` result and `REQUESTED` before reset.
   The host checks that result, the original challenge and a new 9008
   arrival on the same USB location. A disconnect during the exchange
   leaves the result unconfirmed. The ordinary command without
   `--orderly` requests emergency EDL and provides no sync guarantee.

## Result flags

The low bits come from [Nx769jUfsShutdown.h](../package/storage/Nx769jUfsShutdown.h).
The upper bits come from [Nx769jEarlyConsole.h](../package/usb/Nx769jEarlyConsole.h).

| Bit | Meaning |
| --- | --- |
| 0x10000 | The shutdown worker reached the final observer handoff |
| 0x20000 | BSD still reported busy buffers |
| 0x40000 | Shutdown request failed |
| 0x80000 | GPU is idle and retains mappings until reset |

Admission requires HFSX and exactly one of the physical or shadow flags.
The host requires a completed successful drain and idle controller without
errors or busy buffers. Physical writes require a subsequent sync and the
transport eligibility bit. Verify journal and user-visible persistence
after a fresh boot separately. An orderly stop does not qualify power loss.

## R332 failure and R333 reference repair

The R332 boot capture ended normally. The separate shutdown trace showed
the HFSX unmount starting at 191.379548 s, followed by a panic during
the lower APFS root flush at 193.092 s. The release stack led through
`vnode_update_identity`, `vclean`, `vflush` and `dounmount`. The vnode
was a root directory with a use count of zero before the final release.
CPU1 returned to EDL on watchdog expiry. There was no orderly receipt.

The pinned NX789J reference carries `native-union-root-checkdirs.patch`.
The kernel process shares the root directory reference. Its directory
pointer must follow a mount over the root without taking a second use
count or releasing the original root twice. R333 is a link-only test
of that repair. The 15 linked callback comparisons include normal user
processes and a failed second reference. R334 also adds GPU parking.
Neither change relaxes the vnode underflow assertion.

## R344 shared cache lifetime

R337, R338, R339, R341, R342 and R343 returned to the same USB path
with UFS `0xe57` and observer `0x90e57`. The respective final GPU fence
pairs matched at 2792, 2855, 2924, 3293, 3199 and 3183. All six tests
used a volatile shadow and received a final synchronization receipt.

R344 returned by watchdog after `initproc exited`. The two closed
files in `r344-air/handset-cdc` cover different phases. The main
capture ended normally. No final synchronization, GPU park or orderly
receipt was observed in `shutdown.raw`. The root verifier finished at
49.932330 s and retained zero errors through shutdown.

| Seconds | R344 event |
| --- | --- |
| 315.593026 | The supervised worker entered normal BSD shutdown. |
| 318.628632 | PID 1 called reboot during shutdown. |
| 318.651367 | The non-system sweep started. |
| 322.271922 | HFSX started unmount. The shadow reported 75,977 budget blocks. |
| 322.298238 | The sweep reached the SystemOS upper at `/`. |
| 323.631692 | PID 1 exited with signal 10. The first sweep had not finished. |

The initial user PC resolves to `_start_wqthread` in the 24A446 shared
cache. The return into `_sleh_synchronous` follows the instruction abort
call with read and execute protection. The trace did not record the
faulting pager's state. In XNU the first pass used to force-close the
upper, including shared-cache vnodes, while init could still start work.
Only the second call to `proc_shutdown` suspends init.

The [system mount patch](../patches/xnu-12377/nx769j-resident-system-mount.patch)
uses `vfs_setmntsystem` after the device, filesystem, read-only mount,
native union and original root checks. This preserves user-visible mount
flags and protects the system volume from ordinary unprivileged unmount.
It leaves the Data mount in the first sweep. In the second sweep XNU
uses its normal reverse-order force unmount for the upper, devfs and
lower root. No process signal, shutdown timer or panic behavior changes.

Run the real VFS source with simulated mounts and locks on the host.
The test exercises both calls to `vfs_unmountall`, the checkdirs root
handoff, failed authorizations, Data busy retry and all four combinations
of the native union and Resident options.

```sh
NX769J_XNU_WORK="$RUN/release-src" python3 -B scripts/test_nx769j_system_mount.py -v
```

## R334 shadow result

The new image completed both unmount passes. BSD logged the non-system
pass from 147.964170 to 149.469947 s, the HFSX unmount beginning at
148.778800 s and the system pass ending at 149.729767 s. The prior GPU
vote was restored. The GPU parked with issued and hardware fence values
of 82 at 149.735669 s. The observer and host matched `0x90e17` and
Windows enumerated COM10 at USB 1-2.2. No panic or watchdog reset
appeared in the shutdown capture.

The UFS snapshot was `0xe17`. It confirms a drained, idle shadow with no
reported transfer, synchronization or hardware error. The final shadow
write did not have a later explicit sync. The controller was idle, but
the transport had no persistence eligibility. The corresponding physical
result would fail the host check. No user volume was written by this run.
Two separate raw streams are kept privately under `r334-park/handset-cdc`.

| File | SHA-256 |
| --- | --- |
| cdc.raw | `5deceb3a83135af831b163715499ce1eb09dd364b329118208fde4ddc0e07e0c` |
| shutdown.raw | `f379f9b7b30e991f32f02e08d4b679de0d539b7693d865e9912922e8ebb6f04f` |

```sh
python3 -B scripts/verify-nx769j-checkdirs-linked.py "$R332" "$R334"
python3 -B -m unittest scripts.test_nx769j_orderly_edl scripts.test_nx769j_driver_framework
python -B -m unittest scripts.test_request_nx769j_edl
```
