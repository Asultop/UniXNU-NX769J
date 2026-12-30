# Aligned transfers on physical HFSX

`NX769J_HFS_ALIGNED=1` lets the 24A446 Resident driver skip the
`nxStage` copy for whole, aligned HFSX requests. The default is off.
This build option changes neither the disk layout nor the boot arguments.
The [physical Data volume](IOS-ROOT-STORAGE.md) remains at LUN 0 LBAs
119807744 through 124002047, with 4,194,304 blocks of 4 KiB each.

## Build and identify the transport

Use the arm64e iOS 27.0 Resident build environment for D94AP, with
`UNIXNU_IPSW_BUILD=24A446`, `XNU_RESIDENT_IO=1`, `NX769J_HFS_16G=1`,
`NX769J_HFS_BV4=1` and `NX769J_APFS_APP_ALIAS=1`. Leave shadow, shadow
growth and packing disabled. The normal build supplies the OS and
SystemOS volume UUIDs and SHA-256 values from the
[OS profile](../os-profiles/ios-27.0.1-24A446/profile.toml).

For an incremental build, use a fresh candidate output and the current
board script. A previously assembled tree can contain an older script.
Keep the prepared tree, root identities and other Resident options unchanged.

```sh
NX769J_HFS_ALIGNED=1 python3 -B "$DEVICE/scripts/build-nx769j-sheng-ufs.py" \
  --tree "$TREE" --output "$OUT/ufs/libShengUfs.a"
```

Link the resulting `ufs/libShengUfs.a` and `ufs/resident-apfs/libNX769JApfs.a`.
The UFS archive already includes all 35 HFS objects.
Admission logs `NX769J HFSX 16GiB admitted first=119807744 end=124002048 aligned=1`.
This identifies the enabled build. Individual requests can still take
the original path.

## Request and DMA ownership

The [BSD strategy](../package/drivers/Nx769jResidentDisk.inc) maps each
buffer and holds `nx_disk_lock` through the synchronous transfer. The
[transport](../package/storage/Nx769jResidentDirect.inc) checks health,
authorization, the HFSX window and the entire byte range first.

* The mapping address, offset and length must all be multiples of 4096.
  Each command covers at most 32 blocks (128 KiB). Unaligned requests
  retain staging and partial writes preserve adjacent bytes.
* ShengUfs uses its private DMA slot. A read copies to the caller only
  after successful SCSI completion. A write copies from the caller into
  the slot and uses a bounded, one-command FUA grant. BUSY and TASK SET
  FULL retries keep that grant. An error returns only the completed prefix.
* Resident startup clears `gZeroCopy`. The upstream setter remains linked.
  If enabled, the aligned path declines the request and the staged path
  applies. The [Resident command guard](../scripts/build-nx769j-sheng-ufs.py)
  rejects caller PRDs, coherence probes and commands without quarantine
  before publishing a doorbell.
* A timeout or fatal completion leaves the pending bit set and the
  controller poisoned. The single-command slot returns to the software
  pool, but the DMA allocation remains pinned. Subsequent transfers fail
  before reuse. No command is canceled or retried on timeout.

## Shutdown budget

ShengUfs `31f953f472bc6c06a0483585583283a7fb3ff2ce` uses 10 s per
ordinary READ(10) attempt and 15 s per FUA WRITE(10) attempt. The
[paired verified root reads](../package/storage/Nx769jRootPair.inc)
use separate 1 s deadlines. The [driver manager](../package/drivers/Nx769jDriverManager.h)
checks the shared 5 s final stop deadline before and after each callback.
The [storage callback](../package/storage/Nx769jUfsAdapter.cpp) can wait
longer on the disk lock. The deadline cannot interrupt an in-flight DMA.

At expiry the manager records a dirty driver and retains its dependencies.
A local UFS state of `0x1e5b` alone cannot establish a successful
[orderly shutdown](NX769J-ORDERLY-EDL.md). The full receipt also depends
on the other drivers, the service acknowledgement and BSD buffer state.
Check the next volume checkpoint separately. All deadlines remain unchanged.

## Host checks

Run the fixture from the board directory with a native C++20 compiler.
Use the resolved ShengUfs checkout. The linked replay uses Unicorn and
the candidate's `logs/link.json`, `logs/linked.list`, `kernel.unstripped`
and `candidate/kernel.macho`. Set `RUN` to the directory containing those files.

```sh
PATH=/usr/bin:/bin SHENG_UFS_SOURCE="$TREE/drivers/ShengUfs" \
  python3 -B scripts/test_nx769j_hfs_aligned.py -v
python3 -B scripts/verify-nx769j-ufs-linked.py "$RUN" \
  --require-final-fence --require-aligned --sheng-ufs-archive "$OUT/ufs/libShengUfs.a"
```

The R355 comparison used UniXNU `fed8ee0a` and the pinned ShengUfs above.
The disabled arm64e `ResidentTransport.o` text matched R355 byte for byte.
The enabled text matched the member in the R356 private archive.

| Input | Bytes | SHA-256 |
| --- | ---: | --- |
| R355 and disabled `__text` | 27,044 | `b76933d23235255581aa994e9f04058b02e0e279495c5d822346bbf75ccb7dd3` |
| R356 enabled `__text` | 27,420 | `688d938d772d34500b6e52e56cbf7a43c7e0279ec4ba1bc8ed7c4631b0a773c6` |

All 168 host comparisons agreed on bytes, commands, residuals and
shutdown state. Successful aligned cases avoided 3,751,936 bytes of
intermediate copies in this synthetic workload. The four fixture tests
also passed with AddressSanitizer and UndefinedBehaviorSanitizer.
Six queued stop cases exercised the storage pack callback through the
driver manager. A clean return at 4,999 ms succeeded. At 5,000 ms it was
rejected even with a successful local drain. A stale acknowledgement
and simulated 10 s and 15 s timeouts also retained the memory dependency.

The final R356 kernel and an isolated link using R355 objects with the
new storage archives each copied a 33-block request twice per direction,
once per command. R355 copied it four times per direction. All three
used three copies for a 4 KiB write at a 512-byte offset and preserved
adjacent data. The linked check rejects R355 with `--require-aligned`.

| R356 private artifact | SHA-256 |
| --- | --- |
| `ufs/libShengUfs.a` | `e595d294fd7512f7f7f895d80f5ef84c517419d08991f248d52dfe6db39bef4e` |
| `candidate/kernel.macho` | `25275a2477cafacd4458f7a6f7e800591003b8105c01a3c96649549b9c50ae93` |
| `driver-pack.bin` | `016fdad2fd07f18c8ce0d17e2f88824b370a40550378eed2f92b58cc800be08c` |
| `logs/ufs-linked.json` | `1e9b326173b383cf66a106aaf0b263d656a68f2b87e3374059b140a125312ed9` |

A separate Unicorn check executed the R356 storage module from the
driver pack against the linked kernel with simulated I/O. A stale
service acknowledgement, a pending request or a nonzero doorbell made
the callback fail. A failed write or a fatal status at the final fence
could still leave an empty queue. The callback returned success for
the drain in those two cases. The UFS error flags remained set
(`0x2e3b` and `0x2f9b`) and the [host receipt decoder](../scripts/request-nx769j-edl.py)
rejected both. Keep the complete receipt check.

These measurements cover host fixtures and linked instructions. Device
timings, journal recovery and application performance require separate evidence.
