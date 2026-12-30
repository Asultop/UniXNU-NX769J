# Resident service memory and Spotlight

## R357 deferred reclamation and the R358 object

R357 used XNU `ac9718fb` on arm64e 24A446. The unstripped kernel
SHA-256 starts with `ed61e055d4a2` and the main CDC capture with
`28d0b2c09703`. The task build defines `CONFIG_DEFERRED_RECLAIM`.
The linked `vm_reclaim_enabled` byte is one and the 980-byte command
in `candidate/NX769J.XNUP` contains no override. The normal and pressure
sampling intervals start at 1 s and 500 ms. These are boot defaults.
The trace cannot establish the current sysctl value or ring enrollment.

PID 47 crossed the 12 MiB active soft limit at 72.174298 s. Net internal
memory grew from 9,412,608 to 11,972,608 bytes after the warning.
The 2,560-byte excess matches the low bits of the page table charge.
The [report](NX769J-BIOMED.md) completed successfully. The callback checks
for a ring, drains it if present, then rereads the ledger before sampling.
The drain retains and releases its own reference. The capture has no
record of this task's drain result, bytes reclaimed or flush requests.

The separate user-requested flush acquires a metadata reference at
`osfmk/vm/vm_reclaim.c` line 1334. In the original source the final gate
handoff at line 1374 leaves that reference outstanding. The metadata holds
a reference to the VM map until its last release. This explains a lifetime
error after a flush. Its contribution to the biomed charge is unknown.

Set `NX769J_VM_RECLAIM_RELEASE=1` for the [private object build](../scripts/build-nx769j-resident-objects.py).
The [helper](../scripts/nx769j_vm_reclaim.py) checks the original source
digest `59410239be2d` and the read-only copy `3e62f84f492c`. It inserts
one release after the last handoff and unlock. A retry retains ownership
of the reference while yielding the gate. The patch series, footprint
limits and reporting paths stay unchanged. Omit the option to use the
original object. Both builds keep the same 1,067 file list positions.

R358 kernel `314c90f973e3` includes the release at
`0xfffffff0074f8f30`, following the handoff and unlock at
`0xfffffff0074f8f20` and `0xfffffff0074f8f28`. The 17 other private
objects in the isolated host build matched R357. The host replay
exercised 16 scenarios per implementation under ASan and UBSan. After
1,024 flushes and a simulated task detach, the original retained 1,024
metadata references and one map reference. The private copy retained
zero of either. These counts describe the harness.

```sh
PATH="/usr/bin:/bin:$PATH" NX769J_XNU_WORK="$TREE/.cache/xnu-work" \
    CFLAGS="-fsanitize=address,undefined -fno-sanitize-recover=all" \
    python3 -B scripts/test_nx769j_vm_reclaim.py -v
python3 -B scripts/nx769j_vm_reclaim.py --stock "$R357/kernel.unstripped"
python3 -B scripts/nx769j_vm_reclaim.py "$R358/kernel.unstripped"
```

## R351 reference

R351 ran iOS 27.0.1 (24A446, D94AP) with physical 16 GiB HFSX Data.
The records support keeping the stock 12 MiB biomed limit. They identify
no unused cache whose release would reduce the charged footprint.

## Evidence

SHA-256 prefixes under `out/r351-service/` identify the inputs.

| Record | SHA-256 prefix |
| --- | --- |
| `handset/install-record.json` candidate and readback | boot_a `cc0e51762c26`, vendor_boot_a `864877491628` |
| `kernel.json` native kernel | `37a3b0cade10` |
| `handset-cdc/cdc.raw` and `handset-cdc/shutdown.raw` | `737546fe3cca`, `49069fb0269d` |
| `logs/footprint.json` and `logs/startup.json` | `c671866d0bec`, `71c4db310161` |

The main console ended at 314.321877 s with a one-byte fragment and no
reported drops. Both PID 47 samples have complete rows and matching
before and after balances. Times use the timestamped `BIOME HWM` rows.

## Biomed PID 47

| Bytes | Warning at 59.165299 s | Crossing at 73.973956 s | Change |
| --- | ---: | ---: | ---: |
| Footprint | 10,139,648 | 12,585,472 | +2,445,824 |
| Internal less alternate accounting | 9,469,952 | 11,866,112 | +2,396,160 |
| Page tables | 534,528 | 567,808 | +33,280 |
| Nonvolatile purgeable | 147,456 | 36,864 | −110,592 |
| Unreconciled balance | −12,288 | 114,688 | +126,976 |

Internal rose by 277 pages and alternate accounting fell by 308 pages.
Each page was 4,096 bytes. The interval included 5,598 faults, 183
page-ins and five copy-on-write faults. The 2,560-byte excess matches
the page-table charge modulo 4,096. The [samples](../patches/xnu-12377/nx769j-resident-biomed-footprint.patch)
use `LEO_NO_SETTLE`. The residual includes uncertainty from separate
ledger reads. Neither the final allocation nor a leaking object is known.

Resident memory rose by 12,058,624 bytes. In the prepared R351 XNU
12377.121.6 tree, `osfmk/arm/pmap/pmap.c` lines 6666–6712 credit ordinary
external mappings to resident and external balances. This path charges
internal pages without alternate accounting to the footprint. Dropping
clean file pages could cause extra reads without clearing the soft limit.

The linked `_task_footprint_exceeded` checks for a deferred reclamation
ring at `0xfffffff0073dcce4`. If present at a critical crossing, XNU calls
the drain at `0xfffffff0073dccf4`, rereads the balance and returns if below
the limit. The sample call follows at `0xfffffff0073dcd94`. The records
omit ring presence, drain status and bytes released. A source-level fix
needs evidence of retained charged pages and their owner. [Exception
delivery](NX769J-BIOMED.md#r351-and-r352-on-the-same-physical-volume)
began later at 74.550978 s.

## Spotlight updater

In the unmounted 24A446 OS image `043-69909-664.dmg`, the launchd registry
`System/Library/xpc/launchd.plist` (`81561bec7c7c`) assigns the
`com.apple.spotlightknowledged` Mach service to the updater running
`/usr/libexec/spotlightknowledged.updater -u`. The similarly named
background job uses a separate executable. Both files exist.

PID 112 reached the [observer](../patches/xnu-12377/nx769j-resident-hfs-file-class.patch)
cap of 24 timestamped rows from 55.053210 to 81.737820 s. Ten queries
involved regular files, twelve queried other vnodes and two sets involved
other vnodes. All reported `error=0 supported=0` at the native operation.
The query probe runs before the effective class fallback. The set probe
omits class D requests handled early. The records cannot show the final
class returned to a client or completion of an indexing job.

The main stream recorded no abnormal updater exit. The [exit hook](../patches/xnu-12377/nx769j-boot-exit.patch)
omits normal exits and records only the first abnormal exit for each
selected service. The shutdown stream logged SIGTERM for launchd at
314.609950 s, then signal 9 for updater PID 112 at 314.639669 s and
biomed PID 47 at 314.886757 s. These events occurred during shutdown.
