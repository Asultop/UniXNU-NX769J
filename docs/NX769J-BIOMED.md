# NX769J biomed and linkd memory events

On iOS 27.0.1 (24A446, D94AP), R320, R322 and R323 each logged one
nonfatal `ActiveSoft 12 MB` crossing for `biomed` PID 47. Each occurred
after SpringBoard activation and the first GOP copy. The sub-page excess
matches the low bits of the page-table charge in every run. The records
do not identify a duplicate mapping, a wasted allocation or the fault
that triggered the last ledger update.

## Merged mainline on physical Data

R355 used the same 12 MiB active soft limit as R352. On the first
boot the excess was 2,816 bytes. Delivery returned zero for biomed in
1.933805 s and linkd in 0.755680 s. On the restart biomed exceeded the
limit by 2,432 bytes and delivery returned zero in 3.407224 s. The
restart capture has no corresponding linkd admission. These durations
measure report delivery. The charge remains unresolved. Retain the
existing limit and separate Spotlight and speech extension events.

R356 and R357 reached 12,585,728 and 12,585,472 bytes respectively.
Delivery returned zero after 30,891,409 and 40,956,785 ticks at 19.2 MHz.
Both [updater](NX769J-SPOTLIGHT.md) exits followed the shutdown markers.
The soft charge still recurs with the current limit.

## Reproduce the observations

R324 also crossed the threshold by 1,984 bytes. R326 PID 47 logged
10,082,048 bytes with `crossed=0` at 97.484349 seconds. The 337 second
R326 recording contains no observed crossing or corpse admission.
The absence of a crossing in one run cannot establish a permanent fix.
The three R324 speech extension events had no matching evidence of
this memory limit.

The same active soft crossing recurred on R328 at 12,585,536 bytes
and on R329 at 12,585,152 bytes. Both used kernel `09838c89c3de`.
R328 has one failed corpse notification. R329 ended after 136 seconds
of sampling and contains no corresponding notification error. Its
shorter observation interval cannot prove that notification succeeded.

Run the existing decoders on each saved boot. SHA-256 prefixes below
identify the paired images, unstripped kernel and raw capture. The full
digests are available in `handset/install-record.json`, `kernel.json`
and from the raw files.

| Directory under out | boot_a | vendor_boot_a | Kernel | CDC |
| --- | --- | --- | --- | --- |
| r320-clutch | f25ec48d2ff8 | 9fa1cc598c1d | 8271bddd5e49 | 9cef1f601c16 |
| r322-fresh | 06091f417317 | dae24f5d10cb | 245bfb303aff | f25544d1fb0c |
| r323-runs | c742e733614a | 7caf39925e12 | f797f9893230 | 6384d447ebc3 |

```sh
for run in r320-clutch r322-fresh r323-runs
do
    raw="out/$run/handset-cdc/cdc.raw"
    sha256sum "$raw" "out/$run/kernel.unstripped"
    python3 -B scripts/nx769j_biomed_footprint.py "$raw"
    python3 -B scripts/nx769j_startup_timing.py "$raw"
done
```

The three `logs/patches.txt` manifests select patch 154
[nx769j-resident-biomed-footprint.patch](../patches/xnu-12377/nx769j-resident-biomed-footprint.patch)
with SHA-256 `e95701374bd1f63ba1d9b4818827f040cbf139d7fdfe2abdb1f474f804877d69`.
The patch samples only the first warning and first crossing per boot for
the exact name `biomed`. It preserves the original callback and limits.
Each capture contains five complete rows per snapshot, ten echoes and
zero conflicting or malformed rows. R322 has a one-byte trailing
fragment after the relevant events. No boot reported dropped CDC bytes.

## Startup and reporting

Times are seconds from the device console. Warning and crossing times
use the first `BIOME HWM` row. The final column records the return from
exception delivery for PID 47.

| Run | SpringBoard | First GOP | Warning | Crossing | Corpse enqueued | ActiveSoft log | Notify failed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| R320 | 111.529506 | 116.094995 | 122.077258 | 135.440134 | 136.195558 | 136.195598 | 264.873438 |
| R322 | 111.233229 | 115.809027 | 132.933936 | 137.640310 | 138.258008 | 138.258042 | 266.840953 |
| R323 | 111.620739 | 116.226054 | 122.691207 | 132.587304 | 133.371894 | 133.371931 | 262.040795 |

The 24A446 `com.apple.jetsamproperties.D94.plist` (SHA-256 prefix
`8f0e7be1caa4`) sets both `ActiveSoftMemoryLimit` and
`InactiveHardMemoryLimit` to 12 for `Version4.Daemon.Override.com.apple.biomed`.
The launch daemon runs as mobile with 11 Mach services. It is distinct
from `com.apple.biomesyncd`. XNU uses a warning level of 80% and sets
the limit in MiB. A callback can observe more than the threshold.
No corresponding hard limit, exit or repeated launch was observed.

## Ledger reconciliation

All values below are bytes. Net internal equals internal less alternate
accounting. Nonvolatile purgeable memory is charged separately. Compressed,
wired, IOKit, tagged, graphics, media and neural entries were zero.
Resident memory includes other pages and must stay outside the sum.

| Run and sample | Footprint | Resident | Net internal | Tables | Purgeable | Residual |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| R320 warning | 10110912 | 21643264 | 9449472 | 526208 | 139264 | −4032 |
| R320 crossing | 12585280 | 33574912 | 11939840 | 555328 | 36864 | +53248 |
| R322 warning | 10070208 | 22331392 | 9486336 | 547008 | 40960 | −4096 |
| R322 crossing | 12585472 | 33800192 | 11890688 | 567808 | 36864 | +90112 |
| R323 warning | 10135616 | 22245376 | 9437184 | 538688 | 167936 | −8192 |
| R323 crossing | 12585408 | 33275904 | 11898880 | 563648 | 36864 | +86016 |

Each residual is footprint less net internal, tables and purgeable
memory. The R323 increase of 2,449,792 bytes includes 601 more net
internal pages (267 more internal and 334 fewer alternate pages), 32
fewer purgeable pages, 24,960 bytes of additional page-table charges and
a 94,208-byte shift in the residual. A declining alternate balance alone
cannot distinguish unmapping from reclassification or delayed settlement.

XNU 12377.121.6 revision `ac9718fb1af618d5ce8678d0dc6e8a58f252216f`
defines scalable entries in `osfmk/kern/task.c` lines 325–363 and
enables them at lines 1294–1295. The diagnostic uses `LEO_NO_SETTLE`.
In `osfmk/kern/ledger.c` lines 2100–2111 this bypasses cross-CPU
settlement. Equal before, after and peak balances do not make component
reads atomic. The crossing residuals are 13, 22 and 21 pages. The
captures cannot assign those bytes to specific allocations.

Each boot reported 4096-byte kernel, map and hardware pages and a ratio
of one. The linked `_arm_pt_root_size` contains 2048 in all three
`kernel.unstripped` files. In each file, `_ptd_alloc_unlinked` loads
`w1 = 0x40` at `0xfffffff0075a0b38` and calls
`_pmap_tt_ledger_credit` at `0xfffffff0075a0b40`. The pinned sources
`osfmk/arm/pmap/pmap.c` lines 1671–1676 and 3677–3699 and
`pmap_data.c` line 2776 charge both the page and its descriptor.

| Run | Table charge as 2048 + N × (4096 + 64) | Table remainder mod 4096 | Footprint above 12582912 |
| --- | ---: | ---: | ---: |
| R320 | N = 133 | 2368 | 2368 |
| R322 | N = 136 | 2560 | 2560 |
| R323 | N = 135 | 2496 | 2496 |

This explains the numerical remainder. Identifying the triggering
allocation would require a timestamped region or object record.
The snapshots contain neither virtual ranges nor object identities.

## Separate exception delivery issue

All three logs report a corpse footprint buffer estimate of 100124 KiB.
In `osfmk/vm/vm_map.c` lines 21536–21558, XNU estimates space from the
virtual map, caps it at 512 KiB, then requests the capped size plus one
guard page. This happens after the threshold crossing. No buffer exhaustion
message was observed. The warning alone cannot establish lost data.

The interval from crossing to enqueue was 755.424, 617.698 and
784.590 ms respectively. These are elapsed intervals including
report generation. The subsequent `EXC_CORPSE_NOTIFY` failures came
128.678, 128.583 and 128.669 seconds after enqueue. XNU reported
`Corpse released, count at 0` within 10 ms of each failure.

`osfmk/kern/task.c` lines 2422–2433 report the return from
`exception_triage_thread` on the corpse. Code 5 is `KERN_FAILURE`.
`osfmk/kern/exception.c` lines 773–814 try thread, task and host
handlers. The stock launchd registry declares `com.apple.ReportCrash`
as an exception server. The logs do not identify the receiving port,
the failing handler, a timeout or a stall of the original process.
Keep the limit, exception path and services intact. A future trace needs
separate timestamps for enqueue, dispatch and each handler result before
attributing this delay to the compatibility layer.

## R328 to R331

R328 and R329 used kernel `09838c89c3de`. R331 used `16c6efc0d772`
and added [service accounting](../patches/xnu-12377/nx769j-resident-service-accounting.patch).
The probes preserve the existing 12 MiB threshold, warning and exception path.
Times below are device seconds. Byte counts are the first observed crossing.

| Run | CDC SHA-256 prefix | Warning | Crossing | Footprint | Excess | Table charge |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| r328-aperture | d325d6626cc0 | 99.336864 | 104.251804 | 12,585,536 | 2,624 | 571,968 |
| r329-efi | e92fbc91a2e9 | 96.594283 | 109.063700 | 12,585,152 | 2,240 | 547,008 |
| r331-sha2 | 8aa73df81c5d | 65.522676 | 73.623474 | 12,585,216 | 2,304 | 551,168 |

R331 reports cumulative credits, debits and task fault counters once at
each threshold. Over 8.100798 seconds the footprint gained 2,515,200
bytes from 38,221,120 credited and 35,705,920 debited. Net internal
memory grew by 607 pages. Internal increased by 314 pages and alternate
accounting declined by 293. The table charge rose by 16,640 bytes,
nonvolatile purgeable memory fell by 90,112 bytes and the unsettled
residual increased by 102,400 bytes. The task recorded 3,691 faults,
234 page-ins and 12 copy-on-write faults. These overlapping counts give
no allocation identity or proof of a leak.

R328 and R331 reported failed corpse notification 128.716 and 128.662
seconds after enqueue. R329's final console timestamp was only 62.363
seconds after enqueue. Its shorter observation cannot establish recovery.

## R337 overlapping resource reports

R337 (`r337-wfi`, iOS 27.0.1 24A446) used kernel SHA-256
`c6e90e7b073c3220f29b70a0a8eb7443e28b2b9843c235dc9e1e3f11b5f29068`.
The SHA-256 prefixes for `handset-cdc/cdc.raw` and
`handset-cdc/shutdown.raw` are `307945d7467f` and `44fbbfbbb680`.
The main capture reached SpringBoard at 54.343380 s and the first
GOP copy at 58.191091 s. Both crossings followed those checkpoints.

The unmounted `043-69909-664.dmg` reports 27.0.1 and 24A446 in
`SystemVersion.plist`. Under `System/Library/LaunchDaemons`, the
D94 jetsam file has SHA-256 prefix `8f0e7be1caa4`. The values below
come from its `Version4.Daemon.Override` dictionary. The service
plists both select the mobile user and enable pressured exit.

| Service | Launch plist SHA-256 prefix | Mach services | Active soft MiB | Inactive hard MiB |
| --- | --- | ---: | ---: | ---: |
| com.apple.biomed | 67898ceec49c | 11 | 12 | 12 |
| com.apple.linkd | 60b661a26c55 | 10 | 14 | 10 |

| Service and PID | Full corpse allowed (s) | Enqueue log (s) | Nonfatal limit log (s) | Notification result |
| --- | ---: | ---: | ---: | --- |
| biomed 47 | 66.249699 | 66.862608 | 66.862642 | Error 5 at 195.374493 s |
| linkd 284 | 177.022012 | 177.698258 | 177.698292 | No result in the capture |

The biomed warning at 62.474651 s reported 10,143,680 bytes. The
crossing at 66.249248 s reported 12,585,088 bytes. Growth of
2,441,408 bytes included 602 additional net internal pages, a 4,160-byte
increase in page-table charges, 32 fewer nonvolatile purgeable pages
and a 102,528-byte change in the unsettled residual. The crossing table
charge of 534,528 bytes equals 2,048 + 128 × 4,160. The 2,176-byte
excess differs from the table remainder by 128 bytes. The residual
was 94,336 bytes, or 23 pages plus 128 bytes. Earlier crossings with a
page-aligned residual cannot predict the exact excess in this capture.
R337 collected no linkd component balances.

Full reports share one `daemon.thread-exception` in XNU 12377.
`osfmk/corpses/corpse.c` queues the report before logging the enqueue.
`osfmk/kern/thread.c` lines 869–899, 937–953 and 1231–1233 show the
worker waiting for the copied threads and delivering the notification.
`osfmk/kern/mpsc_queue.c` lines 295–302 invoke each item in order.
R337 admitted linkd while the biomed report was outstanding. Only
119.142029 seconds separate the biomed failure and the last timed
main-console message. The queue can delay a second report. The old
records cannot separate that wait from time in exception delivery.

| Earlier capture | CDC SHA-256 prefix | linkd PID | Enqueue log to error 5 (s) |
| --- | --- | ---: | ---: |
| r271-flow | c8ba02f91f6a | 262 | 128.607610 |
| r272-cost | 9c023d77c231 | 264 | 128.656062 |
| r273-archive | 91c538500dcf | 265 | 128.636105 |
| r274-native | ee539697b468 | 232 | 128.476813 |

The separate R337 shutdown capture reports launchd receiving SIGTERM
at 314.840247 s and PID 47 exiting with signal 9 at 314.978424 s.
This is a shutdown observation. The main capture shows no corresponding
hard-limit kill. The unlabelled corpse release at 195.379387 s reports
a global count of one and cannot identify a process.

## Delivery probe and decoder

At NX789J reference revision `2399474`, `user_exception_trace.c`
filters for the current thread and four user trap types. That hook
does not cover `EXC_CORPSE_NOTIFY`. The separate
[Resident delivery patch](../patches/xnu-12377/nx769j-resident-service-delivery.patch)
applies after the service accounting patch in a prepared 24A446 tree.
It changes only `osfmk/kern/task.c`. Recompile the Resident development
task object and check for both `NX769J LINKD HWM` and
`NX769J DELIVERY begin` in the linked kernel.

The development probe records the first active soft warning and
crossing per service. The existing BIOME rows retain their format.
LINKD uses the same seven rows. A crossing arms a single observation
of the next forked `EXC_RESOURCE` delivery for the same PID and PID
version. XNU copies both fields at task creation. The version stays
inside the kernel. Another resource exception for that same process
can also match, so check the surrounding event order.

The begin marker precedes the original interrupt-level change. The
timer brackets only `exception_triage_thread`. The end marker reports
the original return code and elapsed Mach ticks after the send-right
release. At 19.2 MHz, divide ticks by 19.2 for microseconds. No marker
identifies a particular exception port or proves that a diagnostic
report reached disk. The existing exception delivery, release, service
configuration and memory limits remain in effect.

The decoder keeps its original biomed fields and adds a separate
`linkd` object and `deliveries` list. The old failure line provides
an enqueue-to-failure interval when the name and PID are unambiguous.
Only a new end marker can provide `triage_ticks`. The status
`result_not_observed` includes recordings that stop before the result.
Conflicting repeated records give `conflicting_records`. Enqueue and
begin times are console observations and can race on different cores.

Run the following against a saved capture. The optional test path
selects the R337 input before applying the delivery patch.

```sh
python3 -B scripts/nx769j_biomed_footprint.py "$RUN/handset-cdc/cdc.raw"
NX769J_DELIVERY_XNU="$R337/release-src" \
  python3 -B -m unittest scripts.test_nx769j_service_delivery
```

## R338 timed exception delivery

The R338 24A446 kernel has SHA-256
`ae7eff5fadf46d8090bdaaf5861aa3235f931bfd5eb8ea578089e2831d844cca`.
Its ordered manifest applies the service delivery probe at position 170.
`r338-grow/handset-cdc/record.json` reports a complete 45,610,819-byte
capture and an orderly receipt. SHA-256 prefixes are `3887c6b90701` for
`cdc.raw`, `47346a5c5ed7` for `shutdown.raw` and `3a8bf18d8358` for
the closed capture's `logs/footprint.json`.

Biomed PID 47 grew from 10,131,520 bytes at 64.245879 s to
12,585,280 bytes at 66.858554 s. The crossing was 2,368 bytes above
the unchanged active soft limit. The two samples show a 2,453,760-byte
increase, including 2,531,328 more net internal bytes and 16,640 more
page-table bytes, 131,072 fewer purgeable bytes and a 36,864-byte
increase in the residual. R338 contains no linkd limit or delivery
record. The shutdown stream first reports launchd receiving SIGTERM
at 314.855576 s. It then shows biomed exiting with signal 9 at 315.044700 s.

| Biomed resource event | Device seconds |
| --- | ---: |
| Full corpse admitted | 66.858993 |
| Enqueue log | 67.282368 |
| Delivery begin | 67.282457 |
| Failure 5 | 195.976710 |
| Corpse count back to zero | 195.981502 |
| Delivery end | 195.981577 |

The gap between enqueue logging and delivery logging was 89 us.
In the linked kernel the clock reads at `0xfffffff0073dc9f4` and
`0xfffffff0073dca14` bracket the call at `0xfffffff0073dca0c` to
`exception_triage_thread`. The probe counted 2,470,928,945 ticks,
or **128.694216 seconds inside triage**. This excludes corpse copying,
queue wait and the subsequent port release from the long interval.

### Receiver and timeout evidence

The R338 call sites at `0xfffffff007387434`, `0xfffffff00738755c` and
`0xfffffff007387658` correspond to the thread, task and host handlers
in `osfmk/kern/exception.c`. Each can fail before a send. A successful
send can also return an error from the handler. The identity-protected
path at `0xfffffff007386ba8` calls `mach_exception_raise_identity_protected`.
The generated `mach/mach_exc_user.c` checks the reply and propagates
its return code. In `osfmk/kern/ipc_mig.c`, lines 432 and 463,
`kernel_mach_msg_rpc_common` uses `MACH_MSG_TIMEOUT_NONE` for both
send and receive. Code 5 is `KERN_FAILURE`. Mach send and receive
timeouts have distinct values `0x10000004` and `0x10004003`.

The following checks used the unmounted 24A446 system volume. Addresses
in this table are unslid virtual addresses within each executable.

| System input | SHA-256 prefix | Observed behavior |
| --- | --- | --- |
| `System/Library/xpc/launchd.plist` | 81561bec7c7c | The mobile ReportCrash agent supplies the Mach exception server. ReportMemoryException has a separate Mach service. |
| `System/Library/FeatureFlags/Domain/OSAnalytics.plist` | 7d14a935a6aa | The stock value of `useReportCrashService` is true. |
| `ReportCrash` | cf13e88c30dd | The full-corpse handler calls the common handler at `0x10000499c`. Its feature check is at `0x1000023f8`. The XPC path waits synchronously at `0x10000325c`. A null reply selects 5 at `0x1000033a8`. |
| `ReportCrashService.xpc/Info.plist` under CoreServices | 8c7ff09e9957 | The application XPC service permits multiple instances. |
| `ReportCrashService` | 50023bfb5045 | At `0x1000029c8` the service builds a 120,000,000,000 ns delay for `dispatch_after`. The callback at `0x100003a30` tries a clean exit. Its forced path sleeps 500,000 us and calls `_exit(75)` at `0x100003b4c`. |

The service watchdog is a candidate explanation. Its nominal 120.5 s
leaves about 8.19 s of the measured interval unexplained. R338 records
neither the chosen handler nor the receiver's lifetime. A return of 5
alone cannot establish a watchdog exit, a null XPC reply or the source
of the remaining time. Preserve the exception behavior and service
settings while checking receiver activity.

## R339 receiver lifetime probe

Apply [the receiver patch](../patches/xnu-12377/nx769j-resident-report-lifecycle.patch)
after the delivery probe. Recompile both `kern_exec.o` and `kern_exit.o`
for a Resident development kernel with `nx769j-cdc-early=1`. Confirm two
exec call sites and one exit call site for `nx769j_report_process_event`.

| Route | Saved executable path |
| ---: | --- |
| 1 | `/System/Library/CoreServices/ReportCrash` |
| 2 | `/System/Library/CoreServices/XPCServices/ReportCrashService.xpc/ReportCrashService` |
| 3 | `/System/Library/Frameworks/OSAnalytics.framework/XPCServices/ReportCrashService.xpc/ReportCrashService` |
| 4 | `/System/Library/PrivateFrameworks/OSAnalyticsPrivate.framework/XPCServices/ReportCrashService.xpc/ReportCrashService` |

The kernel compares the entire saved executable spelling including the
terminator while the argument buffer is live. Route 1 also requires the
24A446 Mach-O UUID `cabdd6c4-21e4-359e-9d38-1c3541fa43bd`. Routes 2–4
share `276c15e9-78b9-3be9-91cf-34fcccb6c1f7`. Each accepted activation
uses one of 16 slots per boot. A failed activation can leave a slot
without either event. Each slot can produce one `NX769J REPORT exec`
at the successful exec notification and one `NX769J REPORT exit` at
`proc_prepareexit`. Both require the same process unique ID, PID,
exec generation and image. The observer ignores shadow processes
and records no arguments or process-provided names.

The decoder groups the new rows under `report_processes` when present.
Inspect the PID, generation, route, raw wait status and elapsed time.
An exit status of `0x4b00` decodes to 75. A signal 9 exit decodes
separately. A missing exec or exit stays unpaired. Compare service
execution with both delivery markers, including possible overlap
between service instances. A matching lifetime and exit code would
support the watchdog hypothesis. They cannot alone prove which
recipient returned a particular reply.

```sh
NX769J_DELIVERY_XNU="$R337/release-src" NX769J_REPORT_XNU="$R338/release-src" \
  python3 -B -m unittest scripts.test_nx769j_service_delivery
```

### R339 observed lifetimes

R339 (`r339-pair`, 24A446) ran kernel SHA-256
`de9de951c9a638a73e84b24845a61a90b66ff113e78e1442341ad1d7fbbecfb4`.
The main and shutdown capture SHA-256 prefixes are `2e19635b7330` and
`342820f80eab`. The ReportCrash agent, PID 223 generation 636, started
at 63.859338 s. All six observed ReportCrashService instances used
route 4 and returned a wait status of `0x4b00`, which decodes to 75.

| Slot | PID | Generation | Exec log (s) | Exit log (s) | Mach elapsed (s) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | 224 | 639 | 63.946855 | 192.441491 | 128.494636 |
| 3 | 306 | 879 | 108.632350 | 237.525160 | 128.892810 |
| 4 | 307 | 880 | 108.633741 | 237.540832 | 128.907091 |
| 5 | 308 | 881 | 108.635337 | 237.526268 | 128.890931 |
| 6 | 309 | 882 | 108.638473 | 237.524572 | 128.886099 |
| 7 | 502 | 1361 | 196.849848 | 317.484864 | 120.635014 |

Biomed delivery began at 63.830079 s. PID 47's error 5 appeared
434 us after PID 224's exit marker, with the delivery end at
192.445361 s. Four speech process admissions at 108.496–108.554 s
preceded slots 3–6. Four more notification errors appeared at
237.525–237.542 s. The logs do not pair each speech report with an
individual receiver.

Linkd delivery began at 196.817398 s. The main capture ended before
the outcome. The matching shutdown stream contains slot 7's exit,
PID 284's error 5 at 317.485681 s and its delivery end at 317.490496 s.
The agent received signal 9 during shutdown at 317.485845 s. Keep
this final period separate from ordinary operation.

Two distinct branches in the 24A446 service can produce exit 75.
The client cancellation path calls `_exit` at `0x100002c0c` and the
watchdog path calls it at `0x100003b4c`. Both first attempt a clean
XPC transaction exit. Both forced paths wait 500 ms before terminating.
The earlier temporary-directory setup failure at `0x10000294c`
exits with code 1. The repeated 75s fit a dirty XPC transaction.
Exit status and lifetime alone do not distinguish the two branches.

The original 3 GiB R295 rollback catalog (`f2cdbe039eac`) and
the offline R315 growth catalog (`601e3c74376a`) contain the mobile
CrashReporter and DiagnosticLogs directories, the OSAnalytics
DiagnosticReports system group directory and the ReportCrashService
temporary directory. These checks used catalog records only. They
do not establish availability or access in R339's live shadow.

### Exit source and sibling waits

Apply [the one-shot wait probe](../patches/xnu-12377/nx769j-resident-report-waits.patch)
after the lifecycle patch. Rebuild `kern_exec.o` and `task.o` while
keeping the existing exit hook. The previous REPORT rows retain their
format. Only a matching service exit 75 in its own task with the same
PID and generation requests an additional `NX769J RWAIT` row.

The source check compares the saved user link register to the main
image base plus the instruction immediately after either call.
The kernel prints only the result. Source 1 means client cancellation
at offset `0x2c10`, source 2 means watchdog at `0x3b50`, and zero
means unknown. Another wrapper or an unavailable register can yield
zero. The probe reads no user stack or report data.

One task lock attempt bounds the operation. With that lock held, the
probe examines at most 16 sibling threads and tries each scheduling
lock once. It releases all locks before printing. `ok=0` means the task
snapshot was unavailable. `miss` counts unsuccessful scheduling lock
attempts and `more` marks a truncated scan. The eight disjoint wait
counts cover ordinary Mach receive, receive with `MACH_RCV_SYNC_WAIT`,
Mach send, semaphore, user synchronization, parked workqueue, VM
and other waits. The oldest non-parked wait hint comes from
`osfmk/kern/block_hint.h`. Its age measures time since the thread last
ran. It does not measure the duration of a specific IPC request.

The decoder attaches `exit_snapshot` to a matching process lifetime
only. Reject conflicting observations, check the coverage fields and
compare multiple exits. A synchronous receive would justify tracing
the server response phase. A wait category cannot identify a port,
prove a deadlock or justify changing a timeout or permission.

```sh
NX769J_DELIVERY_XNU="$R337/release-src" NX769J_REPORT_XNU="$R338/release-src" \
  NX769J_WAITS_XNU="$R339/release-src" \
  python3 -B -m unittest scripts.test_nx769j_service_delivery
```

## R341 confirmed watchdog exits

R341 (`r341-alloc`, iOS 27.0.1 24A446) ran kernel SHA-256
`17d3875bd1d30315c0b05507c9b466b2fdefb2c5af0611d7da179ff458de27c5`.
Patches 170, 171 and 172 supplied delivery timing, receiver lifetime
and exit waits. The main capture closed at 47,516,799 bytes with
SHA-256 prefix `41ee0f8dc4c4`. Its single saved `logs/footprint.json`
has SHA-256 prefix `6ca44c2b16a0`. The separate shutdown stream has
1,877,691 bytes and SHA-256 prefix `c8066496de03`.

All five ReportCrashService instances used route 4, exited with
status 75 and matched the **watchdog** return point. The table uses
the 19.2 MHz Mach ticks for both lifetime and off-CPU age.

| PID | Generation | Exec (s) | Exit (s) | Lifetime (s) | Oldest non-parked off-CPU age (s) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 227 | 649 | 65.130691 | 193.660325 | 128.529634 | 128.488656 |
| 302 | 862 | 107.418962 | 235.937135 | 128.518173 | 128.469391 |
| 303 | 867 | 107.466177 | 236.006851 | 128.540673 | 128.505693 |
| 305 | 871 | 107.536502 | 236.007236 | 128.470734 | 128.420550 |
| 309 | 880 | 107.725638 | 236.006872 | 128.281234 | 128.227155 |

The 24A446 shared cache contains `libsystem_kernel.dylib`, UUID
`5a7dc6be-551b-3b29-a928-a4079a90d4d2`. Its `__exit` entry at
`0x237f0b1a4` sets the syscall number and enters the kernel before
changing the link register. R341's linked observer compares offsets
`0x3b50` and `0x2c10` at `0xfffffff0073e08a8` and
`0xfffffff0073e08b8`. Each exit matched the former. This places the
failure in the service's watchdog path after the clean exit attempt
failed. The cancellation path uses the other return point.

The 120 s dispatch timer can fire late. In the same cache,
`libdispatch.dylib` UUID `8cdf4610-f6a5-39cb-94bf-687fe349a4be`,
`dispatch_after` at `0x1aeb0a638` through `0x1aeb0a690` selects
one tenth, one fifteenth or one twentieth of the remaining delay
as leeway, clamped to 1 ms through 60 s. The timer stores the
deadline and deadline plus leeway at `0x1aeb0a7ac` through
`0x1aeb0a7b4`. An 8 s allowance on a 120 s request and the
service's 500 ms forced-exit delay fit these lifetimes. The
capture does not record the timer's selected leeway or firing time.

Every task lock succeeded. Each snapshot examined five siblings,
with zero lock misses and no truncation. The common wait counts
were `1/1/0/0/0/2/0/1`. One ordinary Mach receive, one synchronous
Mach receive, two parked workers and one other wait account for all
five. The oldest hint was zero, `kThreadWaitNone`, on a thread
observed in the waiting state. The table's age belongs to that
unclassified wait. The synchronous receive had a different hint.

### Admission, delivery and shutdown

Biomed PID 47 crossed at 12,585,024 bytes, 2,112 bytes over the
active soft limit. Its full corpse enqueue log was at 65.024009 s.
The retained begin marker has no console timestamp. The measured
triage interval was 2,469,829,502 ticks or 128.636953 s. Error 5
appeared at 193.661073 s, about 748 us after PID 227's exit tick.
The delivery end was at 193.664363 s. The startup report records
one failed notification each for biomed and the four speech processes.

Linkd PID 282 crossed at 14,683,200 bytes, 3,136 bytes above its
14 MiB soft limit. The capture contains the following admission refusal.

```text
[  181.827905]: linkd[282] Corpse failure, too many 6
```

The soft-limit log followed 28 us later. The R341 audit counts five
admissions and one refusal. In `osfmk/corpses/corpse.c` lines 239–242,
XNU increments a local proposed count, logs six and returns
`KERN_RESOURCE_SHORTAGE` before committing the change. Lines 629–640
enqueue only successfully generated corpses. The five available
slots were occupied and **linkd never entered the delivery queue**.
The original R341 JSON predates refusal decoding and retains
`result_not_observed`. Subsequent decodes classify this explicit
refusal as `not_enqueued` with `reason=corpse_limit` and
`attempted_count=6`. The number describes the attempted admission.
No notification return code is inferred.

The main capture ends with the ReportCrash agent still present.
In `shutdown.raw` the system paging-off message appeared at
314.807516 s and launchd received SIGTERM at 314.887787 s.
Agent PID 225 generation 643 exited with signal 9 at 314.908518 s.
Biomed PID 47 exited with signal 9 at 315.324460 s. The shutdown
stream supplied no further ReportCrashService exit or linkd delivery.
The capture record confirms an orderly receipt.

The R341 samples establish the watchdog exit path. They lack a
separate age for the synchronous receive, its timer state and the
identity of the responder.

## R343 synchronous receive timing

R343 (`r343-widget`, 24A446) ran kernel SHA-256
`913f52453d2a387d791088488297cdd59bd49d7b73dd767469bd9f872eff3521`.
After `handset-cdc/record.json` closed, the
[decoder](../scripts/nx769j_biomed_footprint.py) processed the main
capture once. The shutdown stream was inspected separately.

| Artifact | Bytes | SHA-256 prefix |
| --- | ---: | --- |
| `handset-cdc/cdc.raw` | 51,292,392 | `43ac4c1017d6` |
| `logs/footprint.json` | 10,061 | `eee3e75972d2` |
| `handset-cdc/shutdown.raw` | 2,688,933 | `68acc4a87f89` |

The main decoder found no malformed delivery, lifetime or wait rows
and no unmatched waits. Neither stream reported dropped bytes or an
incomplete final line. Both route 4 exits matched the watchdog and
returned 75. Each snapshot covered five siblings without lock misses
or truncation.

| Exit stream | Exec (s) | Exit (s) | Lifetime (s) | Sync receivers | Sync off CPU (s) | Lifetime share |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Main | 109.307078 | 237.840378 | 128.533299 | 1 | 127.515186 | 99.208% |
| Shutdown | 195.699737 | 316.522391 | 120.822654 | 0 | Unavailable | Unavailable |

The [exit probe](../patches/xnu-12377/nx769j-resident-report-waits.patch)
adds `s=<ticks>/<flags>` to RWAIT. Bit 0 records `MACH_RCV_TIMEOUT`
and bit 1 records `wait_timer_armed`. A valid sample requires one
synchronous receiver, a complete scan and a usable last switch-out
time. The first sample read `2448291565/0` at 19.2 MHz. The thread
was off CPU for all but about 1.018 s of the measured lifetime. It
requested no Mach receive timeout and had no armed wait timer.
`osfmk/ipc/ipc_mqueue.c` lines 991–1040 set a zero deadline when
the timeout option is absent. The service's separate dispatch watchdog
can still fire.

This age measures the last uninterrupted interval off CPU. The sample
follows the exit marker and cannot date the start of an IPC request,
identify its responder or establish a deadlock. The oldest wait in
each snapshot had hint zero and belonged to a different category.
The second sample's `0/0` gives no earlier wait history.

### Report triggers and shutdown

KonaSynthesizer exited with SIGKILL at 108.955674 s. The recorded
namespace 7 is `OS_REASON_LIBXPC` in `bsd/sys/reason.h` line 151.
The capture gives subcode 3 without its meaning. A matching corpse
admission followed at 108.956522 s and notification error 5 at
237.841189 s, 811 µs after the first service exit. Timing supports
this pairing. The records carry no per-request identifier linking
the target to a specific service instance.

The [existing speech exit hook](../patches/xnu-12377/nx769j-resident-speech-exit.patch)
captured 16 frames with successful image and unwind status. All 16
resolved in the local 24A446 shared cache. The exiting KonaSynthesizer
thread was in `__ulock_wait` through the dispatch once and apply
waits, `CFPREFERENCES_IS_WAITING_FOR_SYSTEM_AND_USER_CFPREFSDS`
and the synchronous `CFPrefsSearchListSource` preference lookup.
Check system and user preference service readiness during speech
extension startup. These frames describe the speech process.
They cannot identify the ReportCrashService peer or distinguish
which preference service or local dispatch worker delayed the lookup.

Biomed recorded only a warning. Linkd reached 14,683,392 bytes,
3,328 bytes above its 14 MiB soft limit. Its corpse was admitted at
194.984509 s and enqueued at 195.677199 s. Delivery began 43 µs
later. The main JSON retains `result_not_observed` for that delivery.

The separate shutdown stream records system paging off at 314.768037 s
and launchd receiving SIGTERM at 315.367039 s. The second service
exit matched the main stream's slot, route and process generation.
Linkd's notification failed with code 5 at 316.523888 s. The ReportCrash
agent received signal 9 at 316.524056 s and linkd delivery ended at
316.528816 s with code 5 after 120.846579 s. Shutdown overlaps the
outcome. The final UFS record showed `fence=1` and `ok=1` at
322.918171 s. The capture record confirms an orderly receipt.

## R344 service waits and speech exits

R344 (`r344-air`, 24A446) ran kernel SHA-256
`4a83f8929cfb07273fa7f4b67e9ea2308ddef85aad6ef774a39d533b5bd3ab85`.
The capture record reports completion and a peak of 52.5 °C. The
[decoder](../scripts/nx769j_biomed_footprint.py) processed the closed
main stream once. All delivery, lifetime and wait rows parsed, and
all five wait observations matched their lifetimes.

| Artifact | Bytes | SHA-256 prefix |
| --- | ---: | --- |
| `handset-cdc/cdc.raw` | 25,806,802 | `b13e51c6e4e6` |
| `logs/footprint.json` | 16,790 | `cc11c5bf2620` |
| `handset-cdc/shutdown.raw` | 2,464,401 | `b2804584b1b3` |

### Main capture

Five route 4 instances reached the watchdog and exited with code 75.
Each sample covered all five siblings with no lock misses. The counts
were `1/1/0/0/0/2/0/1`. Each had a single synchronous receiver with
both timeout flags clear. The oldest wait had hint zero in every case.

| Exec (s) | Exit (s) | Lifetime (s) | Sync off CPU (s) | Lifetime share |
| ---: | ---: | ---: | ---: | ---: |
| 64.844565 | 193.375640 | 128.531075 | 127.525562 | 99.218% |
| 107.932475 | 236.590017 | 128.657542 | 122.843691 | 95.481% |
| 108.088665 | 236.687548 | 128.598883 | 122.719030 | 95.428% |
| 108.138935 | 236.706795 | 128.567860 | 122.905554 | 95.596% |
| 108.251707 | 237.040690 | 128.788983 | 123.000159 | 95.505% |

The first receiver last ran about 1.006 s after exec. The other four
last ran about 5.66–5.88 s after their respective execs. These estimates
subtract the off-CPU sample from the lifetime. They include the small
skew between the exit marker and the sample. The observations support
prolonged waits with no requested receive timeout. They do not identify
the peer, an individual request or a deadline imposed elsewhere.

Biomed reached 12,585,152 bytes, 2,240 bytes over 12 MiB. Admission
occurred at 64.169028 s. The enqueue marker preceded delivery start
by 133 µs. Exception triage took 128.630837 s and returned 5.
The notification error at 193.376217 s followed the first service
exit by about 577 µs.

Linkd reached 14,683,008 bytes, 2,944 bytes over 14 MiB. It was
admitted at 196.834730 s, after the first service exit. Delivery
began at 197.498785 s, 60 µs after the enqueue marker. The sixth
route 4 instance started at 197.522196 s. The main capture ended
before its exit and correctly records `result_not_observed` for linkd.

### Speech initialization

The two LaunchServices stores moved aside at 36.613044 s. The Calendar
step followed at 36.619381 s. Using the [same timing rules](NX769J-BOOT-PIPELINE.md#capture-comparison)
as the earlier 17 runs, SpringBoard activated at 51.791287 s. The first
two successful `lsd` swaps occurred at 101.978348 and 101.979621 s.
The first SpringBoard poster class row followed at 102.115645 s,
136.024 ms after the second swap and 50.324358 s after activation.

Four speech processes exited within 29.058 ms of each other. All four
reported SIGKILL and `OS_REASON_LIBXPC` subcode 3. For each process the
same identifier appeared in its admission and notification error 5.
Each exit hook supplied 16 frames with successful image and unwind
status. All 64 fell within functions in the local 24A446 shared cache.

| Process | Exit (s) | Admission (s) | Notification failure (s) | Observed exit thread |
| --- | ---: | ---: | ---: | --- |
| KonaSynthesizer | 107.842084 | 107.849193 | 236.590768 | `_LSDefaults` initialization, UserManagement and notification registration through libsystem_notify |
| MauiAUSP | 107.861387 | 107.862174 | 236.688103 | `CFPrefsSearchListSource` making a synchronous XPC request |
| MacinTalkAUSP | 107.862242 | 107.866593 | 236.707466 | System and user preference lookup waiting in dispatch apply and once |
| SiriAUSP | 107.871142 | 107.901284 | 237.041488 | `CFPrefsDirectMode` obtaining the user session through an XPC pipe |

The speech exits followed the first SpringBoard class row by over
5.7 s. The stacks identify several startup dependencies. They do not
establish which service caused the exits or which ReportCrashService
instance handled each request. The 24A446 launchd registry
(`81561bec7c7c`) contains both `com.apple.cfprefsd.daemon.system` and
`com.apple.cfprefsd.daemon`. Both use `/usr/sbin/cfprefsd daemon`.
The system job specifies the System session. The registry establishes
configuration only. Neither peer's live readiness was observed.

### Separate shutdown result

The shutdown check accepted only fixed service event formats and
matched the sixth exit to the main stream by slot, route and process
generation. That instance exited through the watchdog at 318.289119 s
after 120.766924 s. Its five-sibling sample had no synchronous receiver.
It cannot establish the earlier wait state. Linkd's notification
failed at 318.289936 s. The ReportCrash agent received signal 9 at
318.290112 s. Linkd delivery ended at 318.296765 s with code 5 after
120.791103 s. These events occurred during shutdown. The capture
record shows an orderly request with **no confirmed receipt**.

## R347 service and updater results

R347 (`r347-ticket`, 24A446) ran kernel SHA-256
`025be630b9e392db1afc47378dd18dd0e9fb5759f11f381bb8a76fd6a8259832`.
The capture completed at a peak of 52.1 °C. After the record closed,
the [decoder](../scripts/nx769j_biomed_footprint.py) processed the main
stream once. It found one lease, no reported drops and a one-byte
trailing fragment. All five wait samples matched their service lifetimes.
The decoder rejected no delivery, lifetime or wait rows.

| Artifact | Bytes | SHA-256 prefix |
| --- | ---: | --- |
| `handset-cdc/cdc.raw` | 18,121,580 | `58b407cacf67` |
| `logs/footprint.json` | 16,791 | `13bb9ccc5492` |
| `handset-cdc/shutdown.raw` | 69,619 | `a59d485a7268` |

### Main stream

Biomed reached 12,585,216 bytes, 2,304 bytes over its 12 MiB soft
limit. Admission occurred at 62.915251 s. Delivery began at 63.346048 s,
65 µs after enqueue. The notification failed at 191.988243 s.
Triage returned 5 after 128.642156 s. The delay followed queue admission.

Five route 4 instances exited through the watchdog with code 75.
All five snapshots covered five siblings with zero misses and no
truncation. Each contained one synchronous receiver without a requested
Mach receive timeout or an armed wait timer. The oldest hint was zero
on a different sibling. The median synchronous off-CPU share was 96.053%.
The samples cannot identify the waiting peer or the age of a single RPC.

| Exec (s) | Exit (s) | Lifetime (s) | Sync off CPU (s) | Lifetime share |
| ---: | ---: | ---: | ---: | ---: |
| 63.450139 | 191.987637 | 128.537498 | 127.134467 | 98.908% |
| 107.467437 | 236.074822 | 128.607386 | 123.040926 | 95.672% |
| 107.509643 | 236.169187 | 128.659544 | 123.311554 | 95.843% |
| 107.893443 | 236.505516 | 128.612072 | 123.535329 | 96.053% |
| 107.896596 | 236.506273 | 128.609676 | 123.593350 | 96.100% |

The first two successful `lsd` swaps occurred at 101.532856 s and
101.533585 s. The first SpringBoard class observation at 101.671168 s
followed activation at 51.864459 s by 49.806709 s and the second swap
by 137.583 ms. This later run follows the
[earlier timing comparison](NX769J-BOOT-PIPELINE.md#capture-comparison).

The four speech processes exited within 67.588 ms of one another
with SIGKILL and `OS_REASON_LIBXPC` subcode 3. Each process matched
its own admission and subsequent notification failure 5. Each
[speech exit](../patches/xnu-12377/nx769j-resident-speech-exit.patch)
reported successful image and unwind status. All 64 sampled frames
fell inside functions in the local 24A446 shared cache.

| Process | Exit (s) | Admission (s) | Notification failure (s) | Observed exit thread |
| --- | ---: | ---: | ---: | --- |
| MauiAUSP | 107.370391 | 107.371173 | 236.075850 | System and user preferences, waiting in dispatch apply and once |
| KonaSynthesizer | 107.406998 | 107.407840 | 236.169813 | `eci.dylib` registering a sound format during dyld initialization |
| MacinTalkAUSP | 107.419775 | 107.422384 | 236.506780 | PlugInKit check-in through RunningBoard and notification registration |
| SiriAUSP | 107.437979 | 107.438725 | 236.507550 | System and user preferences, waiting in dispatch apply and once |

The different stacks show that these processes were at different
initialization steps. A shared exit code cannot establish a common
blocked service or pair a speech process with a specific watchdog.

### Spotlight updater

One `spotlightknowledged.updater` instance produced 23 timestamped
[file-class observations](../patches/xnu-12377/nx769j-resident-hfs-file-class.patch)
between 103.499828 s and 121.299570 s. There were nine regular-file
queries, twelve other queries and two set operations. Each reported
`error=0 supported=0`. This records an absent native class attribute.
The observer in `bsd/vfs/kpi_vfs.c` runs before the effective-class
fallback and is capped at 24 calls. The 25 untimed copies can include
echoes and were excluded. The main stream recorded no updater exit
or corpse admission. This observation covers the captured interval only.

### Shutdown stream

Linkd reached 14,683,200 bytes, 3,136 bytes over its 14 MiB limit.
It was admitted at 196.025655 s and delivery began at 196.462064 s,
49 µs after enqueue. The main stream ended before the result and
retains `result_not_observed`.

Shutdown recorded system paging off at 314.670727 s and SIGTERM
for launchd at 314.750546 s. The same updater and biomed processes
then received signal 9 at 314.942293 s and 315.090036 s respectively.
The updater's recorded reason was `OS_REASON_SIGNAL` with code 9.

The sixth route 4 instance started at 196.485798 s and exited through
the watchdog at 317.423487 s after 120.937690 s. Its shutdown sample
had no synchronous receiver. Linkd's notification failed at 317.424347 s.
The ReportCrash agent received signal 9 at 317.424514 s. Linkd delivery
ended at 317.431266 s with code 5 after 120.962216 s. These results
overlap shutdown. At 323.350023 s the final UFS record showed
`fence=1` and `ok=1`. The capture record confirms the orderly receipt.

## R346 physical Data and restart

The two 24A446 boots after R347 used the same physical 16 GiB Data
binding and kernel SHA-256
`0337dc8aa5941ac5318883f92368c4144fd07247f336abb4474c1560d8a64f32`.
The following SHA-256 prefixes identify the closed files under each
run. Both capture records confirm a mounted Data volume and orderly
shutdown receipt. Both main reports have zero invalid delivery, lifetime
or wait rows and zero unmatched waits.

| Run | handset-cdc/cdc.raw | logs/footprint.json | handset-cdc/shutdown.raw |
| --- | --- | --- | --- |
| r346-data16 | 33a1529234c0 | 44bc6d4d0a76 | 73ae3728c1fc |
| r346-restart | f8029765aa57 | 5d3a4c2944b8 | 92d69f266335 |

Biomed PID 47 crossed the unchanged 12 MiB active soft limit on both
boots. Each main stream contained one route 4 service, one watchdog
exit 75 and one notification failure 5. The failures followed the
corresponding service exits by about 684 and 563 µs. Neither stream
contains a per-request ID linking a particular exception to a receiver.

| Observation | First boot | Restart |
| --- | ---: | ---: |
| Footprint (bytes) | 12,585,152 | 12,585,344 |
| Excess (bytes) | 2,240 | 2,432 |
| Page tables (bytes) | 547,008 | 559,488 |
| Enqueue to delivery begin (ms) | 197.816 | 373.473 |
| Exception triage (s) | 128.683217 | 128.725849 |
| Service PID / generation | 250 / 711 | 239 / 681 |
| Service lifetime (s) | 128.569778 | 128.581378 |
| Synchronous receiver off CPU (s) | 126.348610 | 124.339418 |
| Service exit time (s) | 195.568488 | 193.185329 |

Both exit snapshots covered five siblings with no lock misses. Each
had one synchronous receiver without a requested Mach receive timeout
or an armed timer. The long interval remains inside exception triage.
It does not account for the earlier footprint growth.

### Service packaging and Spotlight

The verified launchd cache reached stage 6 at 36.642491 and 36.356574 s.
The [storage check](../patches/xnu-12377/nx769j-storage-service.patch)
pins that cache to SHA-256 prefix `ace2f9da4e30`. Its saved R295 copy
contains jobs for biomed, the Spotlight updater, ReportCrash,
ReportMemoryException, OSAnalytics helper, analyticsd, diagnosticd and
both cfprefsd services. The saved R295 disabled overrides list none of
them. Their executable paths exist in the 24A446 OS volume. This
establishes packaging only. The current override state, session
selection and availability of each live service remain unverified.

NX789J reference `27f726f` lists biomed and the updater in
`PRUNED_LAUNCH_DAEMONS` in `scripts/pack/pack_trial120.py`.
`scripts/pack/pack_t155_full_platform.py` lists the Spotlight and
OSAnalytics helper endpoints among those handled by a substitute.
Neither policy applies to this board.

Each boot reached the 24-row cap of the updater file-class observer.
PID 112 made nine regular queries, twelve other queries and three set
requests. PID 104 made ten regular queries, twelve other queries and two
set requests. All timestamped rows returned zero with no native class
support before the effective-class fallback. Neither main stream
recorded an updater exit. The separate shutdown streams show signal 9
for those PIDs at 315.111693 and 314.885866 s, after system paging off
at 314.969925 and 314.774813 s. On restart the updater exit preceded
launchd's SIGTERM at 315.005273 s. The captures establish no recurring
updater trap or successful completion of an indexing job.

### Reply link at a watchdog exit

R346 used patch 172 with SHA-256 prefix `29fef7c8b32d`. Its RWAIT rows
contain no peer field. The revised [wait probe](../patches/xnu-12377/nx769j-resident-report-waits.patch)
adds `p=link/pid/generation/image` to that same row. It requires the
existing matched service and watchdog return point. The decoder exposes
`exit_snapshot.sync_receive.reply_link` only for one usable synchronous
receiver after a complete scan. Older rows retain their previous result.

The sleeping thread holds a reference to its receive object in
`osfmk/ipc/mach_msg.c`. The probe checks that object against the thread's
special reply port. It tries the reply lock once while the scheduler
lock is held. It checks the active port type, owner and in-progress
receive before reading the tagged union in `osfmk/ipc/ipc_port.h`.

| Link | Observation | Candidate PID |
| ---: | --- | --- |
| 0 | No current link | Unavailable |
| 1 | Linked destination | Receiver in an active IPC space if a single destination lock attempt succeeds |
| 2 | Workloop knote | Process containing the knote's queue |
| 3 | Workloop stash | Unavailable. The probe does not traverse turnstiles. |
| 4 | No linkage | PID saved by XNU on a direct transition from destination linkage, if any |
| 6 | Unavailable or ineligible sample | Unavailable |

After releasing all locks the probe checks the candidate PID once in
the process SMR domain. It reports the current generation and one of
13 known executable UUID matches. Unknown images remain unnamed. No
port name, address, process string, user stack or message data is logged.
The PID saved by XNU may have been reused. An executable match identifies
the current image only. In particular both preference service jobs use
the same executable. Repeated matching samples can guide a check of the
specific job and its startup dependencies. A missing link or PID leaves
the responder unresolved.

Recompile `kern_exec.o` and `task.o` together. The host checks below
exercise application and reversal against the three saved XNU inputs,
lock contention and incomplete scans, the decoder and the 13 Mach-O
UUIDs from an unmounted 24A446 system image. They require a C compiler
and 7-Zip.

```sh
NX769J_DELIVERY_XNU="$R337/release-src" NX769J_REPORT_XNU="$R338/release-src" \
  NX769J_WAITS_XNU="$R339/release-src" NX769J_REPORT_ROOT="$ROOT_APFS" \
  python3 -B -m unittest scripts.test_nx769j_service_delivery scripts.test_nx769j_biomed_footprint
```

## R348 watchdog destination

R348 (`r348-repair`, physical 16 GiB Data, 24A446) used kernel
`453733ba9f763128076da5e160849fade3394b9959f4089410463d713454506f`.
The patch manifest lists the revised wait probe at position 172 with
SHA-256 prefix `a37ec5a78600`. The following observations concern only
slot 2, route 4, PID 250, generation 718 in `handset-cdc/cdc.raw`.
The closed capture contains 21,344,956 bytes, SHA-256 prefix `b1ed1c204779`.

| Event | Device seconds | Observation |
| --- | ---: | --- |
| ReportCrashService exec | 84.762311 | 1,627,436,383 ticks |
| Exit | 213.241995 | 4,094,246,314 ticks, status 75 |
| Sibling sample | 213.242084 | Watchdog, five siblings, no misses, complete scan |

The synchronous receiver had been off CPU for 2,450,816,136 ticks
(127.646674 s), 99.352% of the 128.479684 s service lifetime. Both
timeout flags were clear. The wait counts were `1/1/0/0/0/2/0/1`.
The separate oldest wait had hint zero.

The new field was **`p=1/0/0/0`**. The special reply port was active,
owned by this receiver and still linked to a destination port at the
sample. No owner PID, generation or image was recovered. The link
alone cannot establish which request was outstanding or how long
this specific linkage existed.

In R348 `osfmk/kern/task.c`, `nx769j_report_reply_pid` sets the link
value before attempting the destination lock. The same zero PID can
result from a failed lock attempt, an inactive destination, a receive
right in limbo or in transit, or a space without a positive task PID.
`ip_get_receiver` in `osfmk/ipc/ipc_port.h` returns a space only for an
in-space right. For a right in transit, XNU's
`ipc_port_send_update_inheritor` in `osfmk/ipc/ipc_port.c` follows
`ip_get_destination` instead. The R348 probe stops at the first port.
Separate the lock result and port state before selecting a startup
dependency to repair. This sample supplies no evidence to disable a
service, alter IPC routing or change the 12 MiB limit.

### Candidate service and owner

The 24A446 ReportCrashService executable links OSAnalytics. In the
local arm64e shared cache, OSAnalytics has UUID
`6b1c6224-0347-3f0d-b963-f977964ac85b`. The following addresses are
unslid. They establish a possible synchronous dependency.

* `+[OSALog createForSubmission:metadata:options:error:writing:]` loads
  `com.apple.osanalytics.osanalyticshelper` at `0x1b1879734` and creates
  a Mach service connection at `0x1b1879740`. It saves that connection,
  reloads it at `0x1b1879994` and calls
  `xpc_connection_send_message_with_reply_sync` at `0x1b187999c`.
* The shared helper connection initializer uses the same service name
  at `0x1b1888848`. The crash report with stackshot routine obtains
  this connection at `0x1b1889338` and contains both an asynchronous
  send and a synchronous reply branch at `0x1b1889514`.

In the pinned launchd cache the executable
`/System/Library/CoreServices/osanalyticshelper` has two jobs.
`server-init` owns the helper endpoint, `com.apple.osanalytics.diagnosticmonitor`
and `com.apple.corereporting.report-services`. The `agent-init` job
owns none of them. The server's `LimitLoadToSessionType` selects
`System` if `UserManagement/SystemSessionD1` is enabled. The stock
`UserManagement.plist` (SHA-256 prefix `7c1f545d7c21`) lists
`DevelopmentPhase=FeatureComplete` without an explicit enabled value.
The effective session and server activation in R348 remain unknown.
No observed call site or endpoint ties this service to slot 2.

NX789J's T155 immediate-rejection list includes the helper. Sheng's
`BootWatchdogPolicy.c` disables the separate ReportMemoryException
job. Neither establishes successful delivery to this owner. The
examined Caihong and Houji `BootUiTraceProbe.c` implementations call
`ipc_port_get_receiver_task_locked`. In XNU 12377 that helper also
requires a receive right in a space and cannot identify the next
destination of a right in transit.

The R348 restart main capture (`5e01f819ce8d`) again recorded
`p=1/0/0/0`. Slot 2, PID 305, generation 851 ended through the watchdog
after 128.651924 s. A second route 4 instance had no paired exit in
the main report. Neither R348 boot provides a destination state.

## R349 destination probe

The [wait patch](../patches/xnu-12377/nx769j-resident-report-waits.patch)
with SHA-256 prefix `770a86fd26b0` keeps RWAIT unchanged. Only a complete
watchdog sample with one synchronous receiver and link 1 can produce
one companion RDEST line. Match its slot, PID and generation to the
same lifetime and wait. The maximum RDEST payload is 100 bytes.

Fields `d` and `h` each contain state, queue count and service category.
`d` describes the direct destination. Only a right in transit can
trigger one further try-lock for `h`. The probe never walks a second
hop. `r` reports that hop's candidate PID, current generation and
image code. The direct candidate remains in RWAIT. All locks are
released before image lookup and printing.

| State | Meaning |
| ---: | --- |
| 0 | No additional hop |
| 1 | Missing, invalid or cyclic destination |
| 2 | Queue lock busy |
| 3 | Inactive port |
| 4 | Receive right in limbo |
| 5 | Receive right in transit |
| 6 | No active receiving space |
| 7 | No positive receiver PID in an active space |
| 8 | Positive receiver PID in an active space |

Only states 4–8 have a measured `imq_msgcount`. The count is a snapshot
of the port and cannot identify the request. For a service port with
an available label, the probe compares the complete name against 13
fixed endpoints in the 24A446 launchd cache. Category zero means
unknown. Categories 1, 2 and 3 identify the helper, diagnostic monitor
and reporting endpoints of the same server job. The probe reads no
message data and prints no service strings or port addresses.

The [decoder](../scripts/nx769j_biomed_footprint.py) attaches the result
under `exit_snapshot.sync_receive.reply_link.destination`, with optional
`via`. Check `invalid_destination_rows` and `unmatched_destination_records`
when present. Conflicting or unmatched rows leave the original wait
intact. Check the live server job, effective session and check-in before
attributing the wait to an endpoint. Both affected objects compiled
using the R348 recipes on temporary source copies.

### R349 physical observation

R349 (`r349-cooling`, 24A446, physical 16 GiB Data) used kernel
`be7608a94509de1689d17f0ac864eb0962093e39a00ca31ad15315fe882fd073`.
The USB capture stopped and later resumed on the same console. Keep
the files separate. The timestamps below bound an 80.999749 s gap in
the available timed records. The number of lost bytes is unknown.

| File under handset-cdc | Bytes | SHA-256 prefix | Boundary (device seconds) |
| --- | ---: | --- | --- |
| cdc.raw | 8,252,460 | 8fd0acc90ea3 | Last complete timestamp 108.617064 |
| resume.raw | 31,794,846 | 917cabfdd7a0 | First complete timestamp 189.616813 |

The first stream recorded ReportCrashService slot 2, route 4, PID 289,
generation 817 at 74.078343 s. The resumed stream alone recorded the
matching watchdog exit 75 at 202.707874 s. The sibling sample at
202.707932 s covered five threads with no lock misses. Its single
synchronous receiver had been off CPU for 2,428,003,678 ticks
(126.458525 s), with both timeout bits clear. This value comes from
the exit sample. It cannot show whether the same port linkage existed
throughout the recording gap.

At 202.708000 s the resumed stream recorded the following companion
to `p=1/0/0/0`.

```text
NX769J RDEST n=2 pid=289 gen=817 d=5/1/0 h=8/1/0 r=1/1/1
```

Both destination locks succeeded. The direct receive right was **in
transit**. The port carrying it had an active receiver, PID 1,
generation 1. The image matched launchd's 24A446 UUID. Both queue
counts were one. XNU reserves a slot before enqueue in
`osfmk/ipc/ipc_mqueue.c`, so these counts cannot identify the messages.
Neither port matched a service category. The probe checks strong and
weak service labels only. An ordinary port, a bootstrap port or an
unrecognized service can all produce category zero.

XNU moves a receive right into transit in `ipc_port_mark_in_transit`.
During copyout, `osfmk/ipc/ipc_right.c` calls
`ipc_port_mark_in_space` to install the right in a receiver's space.
At the sample this transfer had not completed. A pending XPC check-in
is one explanation. The same state code also covers a service right
returning to launchd after a port-destroyed notification.
`io_state_in_transit` in `osfmk/ipc/ipc_object.h` includes both
`IO_STATE_IN_TRANSIT` and `IO_STATE_IN_TRANSIT_PD`.

The available evidence identifies the owner of the carrying port.
It leaves the intended job and the cause of the pending transfer
unknown. Distinguish ordinary transfer from a returned right, and
bootstrap from service ownership, before changing launch behavior.
For a confirmed service, check its session, throttling, launch and
check-in. For a returned right, check the preceding owner's exit.
No observed endpoint links this sample to the OSAnalytics helper.

### Registration and transfer checks after R349

The 24A446 system registry `81561bec7c7c` and the saved board registry
`ace2f9da4e30` each contain 729 launch daemon jobs. The only semantic
difference was the device-tree condition on `com.apple.spaceattributiond`.
All 22 endpoints listed in the revised probe have a single owner each.
They belong to 18 jobs with 17 distinct executable paths. All paths
appeared in the system volume listing. None of these jobs has a
device-tree condition or a disabled value in the registry. None was
disabled in the saved R295 overrides. These are offline checks. They
cannot establish the effective session, live overrides or service
activation during the R349 capture.

The R349 sources for port construction, service labels, receive-right
movement, notifications, message queues and turnstiles match XNU
`ac9718fb1af618d5ce8678d0dc6e8a58f252216f`. The local change to
`ipc_kmsg.c` observes selected delivered MCM messages. The change to
`kern_event.c` adjusts the buffer size for Wi-Fi association events.
Neither change registers a missing service or returns a receive right.
NX789J T120 removes the diagnostics daemon, and its T155 substitute
handles two of the candidate endpoints. That does not establish a
working handoff to their original jobs.

### Extended RDEST format

Patch SHA-256 prefix `714e753ddda1` adds the optional suffix
`x=direct_flags/hop_flags`. It preserves the single-hop and lock bounds.
The maximum payload is 108 bytes. Both values come from the existing
locked port snapshots. R349's original rows omit this suffix and do
not establish any of these new fields.

| Mask | Meaning |
| ---: | --- |
| 3 | Low two bits. Zero is unavailable, 1 other, 2 bootstrap, 3 service. |
| 4 | State 5 is a port-destroyed notification returning a receive right. |
| 8 | The service label provides a throttle flag. |
| 16 | The throttle flag is set. Requires mask 8. |

On an ordinary transfer to a known service, verify that its launch
conditions hold and the intended job checks in. For a service marked
throttled, first check the launch history and previous termination.
On a returned right, check why the former receiver relinquished it
and whether the backup received it. A bootstrap hop points to the
bootstrap exchange and does not identify a named job. An unavailable
throttle flag remains unknown. No flag changes service policy.

The nine additional service IDs come from literal references in
ReportCrashService, ReportCrash or the reporting frameworks in the
24A446 shared cache. Names are compared under the lock. No label text
is copied to the console.

| ID | Endpoint category | Registry owner |
| ---: | --- | --- |
| 14 | Core symbolication | coresymbolicationd |
| 15 | System memory report | ReportSystemMemory |
| 16 | Diagnostic services | diagnosticservicesd |
| 17, 18 | MetricKit and MetricKitSource | metrickitd |
| 19 | Crash mover | crash_mover |
| 20 | OTA tasking | OTATaskingAgent |
| 21, 22 | Image and video conversion | Respective Photos conversion jobs |

The [decoder](../scripts/nx769j_biomed_footprint.py) adds `port_kind`
and `service_throttled` to observed ports. Only state 5 has a
`transfer` field. Old rows retain their earlier output. The
[fixtures](../scripts/test_nx769j_service_delivery.py) verify both
transfer types, label availability, bootstrap handling, malformed
flags and the 22 owner mappings. The extended probe compiled with
the R349 arm64e object recipes on temporary copies. The R349 device
capture used the earlier patch.

## R350b identifies the CoreSymbolication service

R350b (`r350b-wire`, 24A446, physical 16 GiB Data) ran kernel
`da588fa7beb8ae8c16a449de5fbbd6c6294827fd16ec9c4624a3cadc21ca3cc1`.
The main capture closed at 62,026,412 bytes, SHA-256 prefix
`b4ce82e2baeb`. It used the extended destination probe `714e753ddda1`.
The main report records biomed PID 47's triage returning 5 after
128.643633 s. The separate linkd result was still outstanding.

ReportCrashService slot 2, route 4, PID 323, generation 893 ran from
80.283039 to 208.805578 s and took the watchdog exit 75. Its one
synchronous receiver had been off CPU for 127.481125 s of the
128.522539 s lifetime. Both timeout flags were clear. The full
five-sibling sample at 208.805640 s had no lock misses.

```text
[  208.805713]: NX769J RDEST n=2 pid=323 gen=893 d=5/1/0 h=8/1/14 r=1/1/1 x=1/27
```

The direct port was in ordinary transit. The port-destroyed bit was
clear. The carrying port had an active receiver, PID 1 generation 1,
with the launchd UUID. Category 14 identifies the exact service label
`com.apple.coresymbolicationd`. Its throttle flag was available and set.
Both queues counted one slot. This identifies a pending transfer at a
throttled launchd service port. The record cannot date the start of
throttling or identify an earlier server exit.

### Startup before check-in

The 24A446 launchd job runs
`/System/Library/PrivateFrameworks/CoreSymbolication.framework/coresymbolicationd`.
The executable has UUID `12bc3dbd-20aa-32f1-a3c6-eff81f61f2b9` and SHA-256
`48a63ff528da6f46d8f652846d33e9cbb921973d28683beb232a61258753038d`.
The program is present on the OS volume and the job has one Mach
service. The session condition depends on `UserManagement/SystemSessionD1`.
The job excludes the device-recovery environment. The on-disk job
configuration alone cannot establish that a listener checked in.

In the 24A446 shared cache, the CoreSymbolication client names this
service at `0x1caef4784`, creates the connection at `0x1caef478c`
and has a synchronous request at `0x1caef49c4`. The following unslid
addresses describe the daemon itself.

| Address | Operation |
| --- | --- |
| 0x100004b0c | Initialize storage before attempting to acquire the service port. |
| 0x1000025bc | Read `kern.osversion` to construct the cache file name. |
| 0x1000026bc, 0x1000026f4 | Walk the directory prefixes and try the final directory with mode 0700. A prefix error other than EEXIST stops that walk. |
| 0x100002c98 | Open the existing archive for validation. A missing or invalid archive can trigger a rebuild. |
| 0x100006378 | Open a replacement with read-write, create and truncate, mode 0600. |
| 0x10000649c, 0x100006508 | Size the initial 256-entry archive to 16 KiB and map it shared read-write. |
| 0x100004b24, 0x100004c28 | Create and resume the listener if initialization succeeded. |
| 0x100004c14 | Exit with code 1 after storage or listener setup failure. |

The daemon uses `/private/var/root/Library/Caches/com.apple.coresymbolicationd`.
The two verified `r348-restart/preboot/catalog*/data.bin` extents
contained 24,397 catalog objects. The `root`, `Library` and `Caches`
parents were directories owned by UID and GID zero, mode 0755. The
daemon cache directory was absent in that snapshot. The daemon tries
to create it itself. R350b's volume metadata samples do not include
those catalog extents. The earlier absence cannot establish a current
directory failure. No protection-class request was identified in the
examined initialization sequence.

The XNU unnest message uses the shortened command name
`coresymbolicatio`. It describes a VM map operation and is rate-limited
in `bsd/vm/vm_unix.c`. It cannot establish whether storage opened or
whether the process died. The general exit hook also excludes most
unlisted processes with PIDs above 64.

## R351 CoreSymbolication lifecycle

The revised [lifecycle patch](../patches/xnu-12377/nx769j-resident-report-lifecycle.patch)
adds a separate pool of 32 activation slots. Each requires the exact
saved path and UUID, the existing early CDC selection and the same
PID, PID version and unique process identity. It does not consume
ReportCrash slots. `NX769J CSYM exec` records successful exec notification,
`NX769J CSYM exit` records the raw wait status and `NX769J CSYM io`
summarizes the observed returns at exit. This code was absent in R350b.

In the Resident development build, the normal syscall return and
continuation use the same classifier. It counts mode-0700 directory
attempts and starts counting the remaining operations only after the
first such return. The fields are `d` for directory creation, `o` for
read-write open without create, `c` for read-write create, `t` for
ftruncate and `m` for file-backed shared read-write mmap. These are
operation shapes. They cannot identify a specific file. Each hexadecimal
word contains, from low to high byte, successes, failures, first failure
errno and expected mkdir EEXIST count. A concurrent update or overflow
sets `lost=1`. No syscall result, privilege, file, port or throttle changes.

The [decoder](../scripts/nx769j_biomed_footprint.py) reports
`coresymbolicationd` and `invalid_symbol_rows` when present. Compare
only matched lifetimes with an I/O summary and no reported loss.
An initial open returning ENOENT can precede a successful create.
Exit 1 alone cannot distinguish listener failure from storage failure.
Missing rows cannot prove that launchd never attempted activation.

Build `kern_exec.o` and `bsd/dev/arm/systemcalls.o` together and keep
the existing `kern_exit.o` lifecycle hook. The inherited systemcalls
object in the R350b file list predates this classifier. Confirm that
the new systemcalls object references `_nx769j_symbol_return` and the
exec object defines it. Temporary R350b copies compiled and reversed
cleanly. The host fixtures check the stock image and job, operation
filters, slot boundaries, mixed generations and partial records.

### R351 and R352 on the same physical volume

R351 identified 24 complete CoreSymbolication runs in its main console.
The first started at 75.878894 s and exited 21.900 ms later. Their
operation words were identical, `d=1e0100 o=20100 c=20100 t=0 m=0 lost=0`.
One directory call failed with EROFS (30) before any EEXIST or success.
Both opens failed with ENOENT (2). The service started again at roughly
ten-second intervals. Its exit status alone was zero. The biomed
delivery from 74.550978 to 203.148273 s ended with `kr=5`. ReportCrashService
exited with status 75 and RDEST still identified the throttled endpoint.

Both the pinned and the reference APFS implementations converted a final
CREATE miss to EROFS. The verified SystemOS root lacks `private`. The
covered OS root has it. In `bsd/vfs/vfs_lookup.c` only ENOENT can enter
`lookup_traverse_union`. A stock `mkdir1at` in `vfs_syscalls.c` returns
EEXIST after finding an existing vnode. The directory walk described
above needs this lookup to reach the writable cache.

R352 applies the [APFS lookup patch](../package/storage/Nx769jApfsUnionMkdir.patch)
to the staged NX789J sources. Only `apfs_vnops.c` in the 24A446 Resident
alias build enables it. The exception requires a final directory CREATE
for `private`, a matching OP_MKDIR nameidata and normal union traversal.
The parent must be the live, verified SystemOS root. The signed device,
cache identity, covered root, both read-only mounts and their live
relationship must agree. The filesystem leaves the miss as ENOENT.
XNU then acquires the covered vnode and performs its usual search and
authorization. Neither APFS volume gains a write operation.

The [host test](../scripts/test_nx769j_apfs_union_mkdir.py) uses the
staged lookup and optional matching XNU source. On GCC with ASan and
UBSan and on Clang, the lower hit reached EEXIST, the lower miss kept
EROFS and an I/O error remained EIO. The old lookup returned EROFS
even with the lower directory present.

```sh
NX769J_XNU_WORK="$RUN/release-src" python3 -B -m unittest scripts.test_nx769j_apfs_union_mkdir
```

R352 used the same physical Data profile with both repair options off.
The first two route 4 services exited with zero wait status. The
second served the biomed report. Delivery ran from 78.288993 to
80.894183 s and returned `kr=0` after 50,018,557 ticks at 19.2 MHz.
At 77.643517 s biomed still reached 12,585,664 bytes against the
unchanged 12,582,912-byte soft limit. The 2,752-byte overage and
the successful delivery are separate observations.

The single R352 symbolication lifetime lasted 242.769 s. Its exec echo
carried PID 279, generation 790 and slot 1. The timestamped copy was
interleaved with a route message. The matching shutdown record at
314.690095 s shows signal 9 during system shutdown. Its operation
summary at 314.690144 s has `d=17000001 o=20103 c=1 t=1d m=4 lost=0`.
It contains 23 EEXIST returns and one successful directory creation,
one absent and three successful opens, one creation, 29 successful
resize calls and four shared mappings. The executable did not repeat
the R351 ten-second startup cycle. The last route 4 instance exited
with status zero at 127.398008 s. The linkd report returned `kr=0` in
888.200 ms. The original 14 MiB threshold remains in force.

Spotlight updater PID 106 reached its 24-operation trace limit from
56.960238 to 83.205804 s. The queries recorded no VFS error. The
only captured exit was signal 9 during shutdown at 314.808503 s.
See the [R351 memory and updater review](NX769J-SERVICE-MEMORY.md)
for the scope of these observations. They do not measure index progress.

## LaunchServices file-class requests

Each of these runs logged seven timestamped `lsd` returns with errno 45.
Five were `sys_crossarch_trap` (38). XNU returns `ENOTSUP` for a valid
namespace in `bsd/kern/kern_crossarch.c`. Two were `fcntl` (92) with
`F_GETPROTECTIONCLASS` (0x3f).

R331 recorded both file queries at 56.085931 and 58.666963 seconds.
Both involved a regular file on the read-only APFS root. The mount
lacked `MNT_CPROTECT`. Each `VNOP_GETATTR` returned zero and omitted
`va_dataprotect_class`, which leads to `ENOTSUP` in `kern_descrip.c`.
The OwnerData fallback does not apply to this mount. The probe emits
at most eight failure records per boot and records no file names.

The 24A446 root scan counted 1,398,481 records. All 227,414 regular
files had a zero default protection class and a clear explicit-class bit.
The volume had `APFS_FS_UNENCRYPTED` and no `com.apple.system.cprotect`
attributes. XNU defines class D as 4. A zero default cannot justify
reporting class D. No related `lsd` exit was captured.

Replay any of these closed CDC captures with the first command. On
Linux the optional test inputs select the R330 tree before this patch
and the unmounted 24A446 root image. The tests apply and reverse the
patch on temporary copies and open the image read-only.

```sh
python3 -B scripts/nx769j_biomed_footprint.py "$RUN/handset-cdc/cdc.raw"
NX769J_ACCOUNTING_XNU="$R330/release-src" NX769J_ACCOUNTING_ROOT="$ROOT_APFS" \
  python3 -B -m unittest scripts.test_nx769j_service_accounting scripts.test_nx769j_biomed_footprint
```
