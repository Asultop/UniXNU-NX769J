# NX769J recovery after a 16 GiB HFSX mount

## R374 and R375

R374 reached Data at 31.407443 s, then hit the CPU3 interrupt watchdog
at 64.088079 s. It returned to the original 9008 location without a
host reset command. The capture has no shutdown stream or EDL command
log. The initial incident seal and the separate preservation seal cover
the raw panic, empty input trace, host log, board binding and metadata.
The new programmer generation had to match both preservation and recovery.
An absent command log cannot be used to qualify an orderly shutdown.

The journal at offset 0x1a000 held 1,400,832 committed bytes from
1,884,160 to 3,284,992. The 17 transactions ran from sequence 1,578,675
through 1,578,691. All 182 entries passed their checks. The 165 distinct
targets included the saved primary header. Only 164 more pages were
read in 67 contiguous ranges, covering 130 catalog, 20 attribute and
14 bitmap pages. The checkpoint, journal and target reads totaled
9,080,832 bytes. The two GPT fragments and root identity used 32,768
additional bytes. Never apply these preimages to the mounted generation.

R375 restored the hardware-tested R370 A pair and verified both full
images. Native HFS replay took 36.703 ms from 34.008121 to 34.044824 s.
HFS removed 41 unlinked or orphaned files and 107 directories. The
journaled mount reported 2,936,954 free blocks. Data reached stage 4
at 34.499361 s. The host performed no Data writes. The device drained
82 of 82 GPU jobs, restored level 1 and reported UFS 0x1e5b. CPU1 returned
0x91e5b with the matching token before REQUESTED.

A new 24 KiB checkpoint after that shutdown was clean. Its endpoints
were both 7,053,312, sequence 1,578,977 and write count 37,091,407.
There were 2,903,820 free blocks. This checks journal and mount state.
The rest of Data and application consistency were outside the read set.

```sh
python3 -B scripts/nx769j_hfs_replay_audit.py "$OUT/r374-start" "$OUT/r375-replay"
```

## R369 missing shutdown tail

The main capture completed. The second attachment logged STOPPING,
the Data unmount, the end of the non-system unmount pass and a final
CPU1 heartbeat with no recorded fault. Windows saw COM10 on the same
USB path. The log ends before the system unmount completion, GPU drain,
UFS final fence, QUIESCED or REQUESTED. Keep `orderly_receipt=false`.

The separate read-only check in `r369-edges/stop-preserve` matched both
GPTs and the root manifest. Only six 4 KiB Data pages were read. The
production journal and clean-volume checkers agreed on HFSX with
4,194,304 blocks. The write count advanced from 34,542,154 to 35,115,160.
The journal start and end both equal 5,656,576, sequence 1,577,636.
There were 3,023,489 free blocks. The checkpoint SHA-256 is
`b3f0ba3e645127147dfbd9562b9bdf9ee7e8451e42a88b16f0b152231fb2b76c`.
No additional log, replay target or Data content was requested.
This establishes clean admission independently of the missing receipt.

For the next pair, bind the incident, the retained USB instance,
programmer acknowledgement and exact post-stop checkpoint. Keep the
normal full A backup and readback checks. A changed instance invalidates
the retained session. A dirty checkpoint requires preservation before
another boot. No host-side replay or inverse delta is appropriate.

R370 compared the same six pages byte for byte before updating A. It
mounted the expected 3,023,489 free blocks without replay. Both images
matched full readback. The retained session is spent. The R370 stop
confirmed 3,639 completed jobs, UFS state 0x1e5b and CPU1 status 0x91e5b.
The 344 timed shutdown reads included 35 empty reads and accounted for
all 70,565 bytes. The largest interval between reads was 223.2 µs.

The [orderly reader](../scripts/request-nx769j-edl.py) now keeps reading
through idle timeouts while the console remains open. An inventory call
during unmount can outlast the final USB burst. The new regression test
reproduces that gap. The old trace has no per-read host timing to prove
the cause. The same token, status, receipt order and new matching USB
attachment are still required for success.

## R363 panic and R364 native replay

R363 admitted a clean checkpoint and mounted Data, then hit the
[scheduler timeout](NX769J-PSET-HANDOFF.md#r363-clutch-maintenance)
before the first scripted swipe. There was no orderly shutdown.
The preboot checkpoint is not a post-panic consistency check.

After the panic the same physical USB path returned. The primary
volume header had attributes `0x80002000`, writer HFSJ and 3,165,953
free blocks. The journal wrapped from 7,413,760 to 827,392. Page zero
of the journal is its header. The 1,798,144 committed bytes covered
17 transactions, sequences 1,576,097 through 1,576,113. All 231 entries
passed their checksums. No additional valid list followed the end.

| Physical Data reads | 4 KiB pages | Bytes |
| --- | ---: | ---: |
| Checkpoint including journal header | 6 | 24,576 |
| Remainder of internal journal | 2,047 | 8,384,512 |
| Unique additional replay targets in 79 ranges | 219 | 897,024 |
| Total | 2,272 | 9,306,112 |

The primary header was already covered. The other 219 pages comprised
13 bitmap pages, 188 catalog pages and 18 attribute pages. The separate
device and root identity checks read 32,768 bytes. These saved metadata
pages do not form a full volume backup.

| Private record under `r363-smmu` | SHA-256 |
| --- | --- |
| `panic-preserve/checkpoint.bin` | `ed3d24bdc11f49cc5734a986bf34f5720d074bb5f8518ff407488caaf13e5ccf` |
| Journal including its header | `b55c5efadc3bd4a688329069c78392542b08fee838df8a9319a0ebc5680164c9` |
| `logs/pending-plan.json` | `f95d7073f78ae1d1598d21c9bdc3d9a92f0831b4a09393a613684083d4e96ab3` |
| `panic-preserve/preimages.json` | `a99e23802af5a8bf189e2d6369fa59ccc51a1b5a13e14c923519a162b97dac98` |

R364 used the same attached instance and the saved journal evidence.
The host updated only the two A boot images. Native HFS replay began at
34.033489 s with the expected endpoints and offset 0x1a000. It finished
at 34.080677 s. HFS removed 43 orphaned or unlinked files and 106
directories. The journaled mount at 34.105126 s reported 3,184,738 free
blocks. Data reached stage 4 at 34.716887 s. No host tool replayed or
reversed a Data write. Do not restore the saved preimages on this mount.

The next 24 KiB checkpoint, taken before R365, was clean. It reported
3,149,427 free blocks, write count 32,744,112 and journal sequence
1,576,406. Its SHA-256 was
`19eb695cedd783a339e768780a87e6c0ce4a328a79f78211184eb4c09208e8e1`.

The [recovery auditor](../scripts/nx769j_hfs_replay_audit.py) compares
the archived read requests to the actual read and ACK records, rebuilds
the transaction plan, and binds the replay and shutdown to the installed
pair. Its two accepted examples use the R353 to R354 linear log and the
R363 to R364 wrapped log. It does not contact the device.

## R353 panic and R354 native replay

The R353 IRQ panic followed a physical Data mount without a clean unmount.
Recovery kept the existing iOS 27.0.1 (24A446) HFSX volume at 16 GiB.
The authorized host work preserved the pending journal and its referenced
pages, then installed the verified R354 A-slot boot pair. The host made
no manual Data writes. XNU replayed the journal during the next mount.

### Bounded capture before reboot

The private `r353-stream/panic-preserve/capture.json` and
`preimages.json` receipts record the following reads from LUN0.
Offsets count 4 KiB pages from Data LBA 119807744.

| Saved evidence | Relative pages | Bytes |
| --- | --- | ---: |
| [Checkpoint](../tools/nx769j_hfs_checkpoint.py) | 0, 1, 25, 26, 4858 and 4194303 | 24,576 |
| Rest of the 8 MiB internal journal | 27 through 2073 | 8,384,512 |
| Original contents of additional replay targets | 79 pages in 24 ranges | 323,584 |
| **Total Data read** | **2,132 pages** | **8,732,672** |

The [offline checker](../tools/nx769j_hfs_pending.cpp) used the
[production 16 GiB checks](../package/storage/Nx769jHfsWindow.h).
The primary header had attributes `0x80002000` and writer `HFSJ`.
The [read planner](../tools/nx769j_hfs_pending.py) found 17 committed
transactions, sequences 1572883 through 1572899, in 1,110,016 bytes.
All 151 entries passed checksum verification. The first list after the
advertised end failed its header checksum, so the scan added no further
transactions. The entries referenced 80 distinct pages. The checkpoint
already held page 0. This evidence covers selected metadata and journal
contents only. It cannot restore the whole volume.

| Private evidence | SHA-256 |
| --- | --- |
| R353 checkpoint | `75e69b67d42166695487e2e8858c55eba9a9174f3839f2b7fea44cdcda56850f` |
| Complete journal | `a00a5a62134fee073bc1c1bfb2d515eef28b1e9200e8c132593e4a05288ca02a` |
| `r353-stream/logs/pending-plan.json` | `2d561b1b364ad86cb66188e1028e3c8a5f135c96c29f0a4bb5c2093671416640` |
| `r353-stream/panic-preserve/preimages.json` | `f1fd41d54cfb151e1926deaaf412e2df2e7ca5f571ac717f8e4dd09572dbda94` |

### R354 mount on the retained volume

`r354-ast/handset/install-record.json` binds the same checkpoint to
`physical16=true`. Readback matched the candidate SHA-256 prefixes
`7ce016e0422b80a4` for `boot_a` and `c0bb5a1298a5434a` for `vendor_boot_a`.
The R354 kernel SHA-256 starts with `16ae03b41d32d5c3`.

| Boot seconds | Native observation |
| ---: | --- |
| 34.452652 | HFSX admitted JIB 25, journal page 26, 2048 blocks, 4096-byte sectors and `dirty=1`. The device reported `FUA=1`. |
| 34.847197 | `replay_journal: from: 7024640 to: 8134656 (joffset 0x1a000)` |
| 34.865962 | `journal replay done` |
| 34.900305 | HFS reported removal of 40 orphaned or unlinked files and 119 directories. |
| 34.901188 | Mounted with `dev=16777218 flags=0x14809000 journal=1`. |
| 34.901695 | `statfs` reported 4,194,304 blocks and 3,529,125 free. |
| 35.236489 | `Data path=/private/var stage=4 status=0` |

The native replay offsets match the saved journal. These observations
establish a journaled mount and Data startup. They cannot identify which
operation changed each block, establish application consistency or rule
out data loss.

## Retired 3 GiB migration

R346 first mounted the grown volume after the last R347 shadow session
on 2026-12-27. The [active boot pair](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md)
belongs to the 16 GiB geometry. The R347 pair in `migration/pair/backup`
belongs to the previous 3 GiB geometry. Do not restore those two images
on the mounted volume.

Treat a sealed transaction, an attempted boot, journal replay or an
uncertain mount as a new Data generation. Keep the original
[migration ledger](NX769J-HFS-GROWTH-EDL.md) sealed. Never use its
reverse delta on that generation. The following offline exercise
concerns restoration of the previous geometry only.

### Preserve the later generation first

1. Stop further changes. Preserve the original R295 capture, the old and
   new boot pairs, their receipts and the migration ledger separately.
   Without an independent, verified recovery copy of the later generation,
   leave the phone unchanged.
2. Plan an authorized capture of new and modified files, names, permissions,
   extended attributes, protection metadata, links and deletions. Capture
   databases with a consistent checkpoint and all matching WAL and sidecar
   files. Include application and container state. Retain any unreadable
   data for separate recovery. Check readability and hashes on a private
   copy, then have the owner review conflicts and potential losses.
3. An independent recovery procedure must account for the entire prior
   upper 16 GiB. The first six 512 MiB chunks hold the original HFSX
   filesystem. Two hold its guard, eight hold OwnerData and sixteen hold
   the historical tail. Keep both GPTs, the signed root, Android, recovery
   and slot B outside the recovery scope. The R295 HFSX journal was
   pending. Only a private working copy may be used for a replay check.
4. Require verified restoration of the old Data geometry and contents
   before pairing it with the matching 3 GiB boot and vendor boot images.
   Check both images and the protected partitions independently before
   considering a boot. Keep later files separate for an owner-approved,
   capacity-aware merge. Never overwrite a newer revision or resurrect
   an intentional deletion automatically.

### Rehearsal

Supply the archived R295 rollback, R315 plan, the previous 3 GiB shadow
run and the grown candidate. Use the pairing digest retained independently
at review time. The historical example pairs R334 with R335. A different
installed pair requires new evidence.

```sh
python3 -B tools/nx769j_hfs_postmount.py \
  --rollback "$R295/rollback" --plan "$R315/plan" \
  --previous "$R334" --candidate "$R335" --binding "$BINDING"
NX769J_POSTMOUNT_ROOT="$ARCHIVE_ROOT" python3 -B scripts/test_nx769j_hfs_postmount.py -v
```

The tool reads nine small local receipts and checks payload file types
and lengths. It reuses the recorded digests without reading the payloads.
The R315 delta covers parts of 13 chunks and leaves 19 chunks untouched.
Two synthetic sector changes demonstrate how an inverse can destroy a
new revision inside its coverage and leave unrelated later bytes outside it.

The rehearsal uses six synthetic preservation records, the 32 original
chunk identifiers and both old image identifiers. Tests reject missing
files, mismatched transaction groups, reordered chunks and mixed pairs.
No current files are captured, restored or merged. The tool cannot open
a device, change a ledger, write an image or authorize a boot.
`ready_to_restore` remains false even when every check passes.
