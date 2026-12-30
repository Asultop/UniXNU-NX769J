# Spotlight updater on 24A446

R362 PID 189 completed 24 observed file-class operations with no native
error. The shutdown stream began with 512 bytes of a MINI transfer.
CPU1 inserted its greeting before the remainder of the row. The two
parts matched the MINI geometry and the original CRC32 of 0x6ad76096.
The [decoder](../scripts/nx769j_spotlight.py) accepts this case only on
the shutdown stream, checks the original header and rejects a second
lease. It retains the hashes of both unmodified streams.

The R362 reboot and paging-off markers preceded the updater's signal 9
at 217.592564 s. R364 PID 112 showed the same ordering at 217.464183 s.
Neither run recorded an updater corpse. This evidence does not measure
successful indexing or rule out a failure outside the captured interval.

## R355 through R357

R356 PID 113 and R357 PID 112 each reached the 24-row observation
limit with no native errors. Both exited with signal 9 after the
kernel reboot and paging-off markers. Neither main capture shows an
updater corpse. Index progress remains unmeasured.

Both [R355 boots](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#r355-merged-mainline-and-restart)
recorded successful native vnode operations by `spotlightknowledged.updater`.
Neither main stream recorded an updater exit or corpse admission. The only
observed updater exits followed the kernel shutdown markers. The traces
leave index progress and completion unknown.

The paired A images had SHA-256 prefixes `eb5138ac3371` and `40ccb86d42ee`.
Both boots used 24A446, D94AP, kernel `d055a9dfeb54` and physical 16 GiB
HFSX Data. The updater owns the Mach service described in the
[service registry review](NX769J-SERVICE-MEMORY.md#spotlight-updater).

## File-class observations

Times are device seconds. Each count uses complete timestamped records.
The column for sets covers other vnodes. Neither run logged a regular-file set.

| Run | PID | First to last | Regular queries | Other queries | Sets | Total |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| `r355-main` | 111 | 55.813428 to 82.103742 | 14 | 8 | 2 | 24 |
| `r355-cadence` | 104 | 54.804569 to 78.402491 | 12 | 2 | 2 | 16 |

The [VFS probe](../patches/xnu-12377/nx769j-resident-hfs-file-class.patch)
uses one 24-row counter per boot, shared by all updater processes. Only the
first run reached that limit. Both runs reported `error=0 supported=0` on
every row. The native operation succeeded without providing a protection
class. The get probe runs before the effective-class fallback. The set
probe omits requests handled earlier. The trace contains no returned client
value, document count or index commit. The 16 rows on restart establish
neither a stall nor a completion.

The [R290 trace](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#r289-ordinary-restart-and-r290-startup-comparison-2026-12-26)
identified a Swift assertion at line 924 of `UpdaterDaemon.swift` during
a DocumentProcessing protection-class check. Neither R355 capture showed
that failure. The HFSX mount still lacks class C protection. Preserve the
native support mask and the existing scoped fallback.

## Shutdown and service attribution

| Run | Kernel reboot | Paging off | Updater exit | launchd SIGTERM |
| --- | ---: | ---: | ---: | ---: |
| `r355-main` | 314.759678 | 314.759834 | 314.812644 | 314.839432 |
| `r355-cadence` | 217.418689 | 217.418842 | 217.705113 | 217.629152 |

Each updater PID matched the corresponding file-class trace. Both exits
reported `status=0x9 reason=2/0x9`. The first exit preceded launchd's
SIGTERM by 26.788 ms. Use the earlier kernel reboot and paging-off
records when checking the order. All ten nonzero timestamped stack
frames matched across boots after subtracting the recorded slides
`0x1bfe0000` and `0x9a8000`. Frame zero was `0x237ef8cd4`.
The [exit hook](../patches/xnu-12377/nx769j-boot-exit.patch) omits normal
updater exits and reports only the first abnormal one for eligible PIDs
up to 1024. PID equality alone cannot rule out reuse.

[Biomed](NX769J-BIOMED.md) PID 47 exceeded its 12 MiB active soft limit
by 2,816 and 2,432 bytes respectively. Both nonfatal notifications
completed with `kr=0`. The first run also recorded a separate linkd
event for PID 237. Shutdown messages for Reminders and PassKit index
extensions and the Spotlight app refer to separate processes.

## Offline replay

Run the [decoder](../scripts/nx769j_spotlight.py) on each pair separately.
It compares the four firmware timing rows, rejects overlapping console
intervals and reports the two streams independently.

```sh
python3 -B scripts/nx769j_spotlight.py "$RUN/handset-cdc/cdc.raw" \
  --shutdown "$RUN/handset-cdc/shutdown.raw"
python3 -B -m unittest scripts.test_nx769j_spotlight scripts.test_nx769j_updater_exit
```

| Run | Main SHA-256 prefix | Shutdown SHA-256 prefix | Last main time | First shutdown time |
| --- | --- | --- | ---: | ---: |
| `r355-main` | `e918101daa93` | `cba6247cda0c` | 314.469853 | 314.759678 |
| `r355-cadence` | `e57ec80581cb` | `962c72f762c0` | 217.117661 | 217.217852 |

Each main stream ended with a one-byte fragment. Neither reported a
console drop. Keep the intervening gaps separate. For a functional
check, correlate a known test document with a completed indexing
request and a search result that survives restart. Record the request
outcome and counts without logging document contents.
