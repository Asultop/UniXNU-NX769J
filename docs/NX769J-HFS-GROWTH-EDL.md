# NX769J HFSX migration session

## R346 completed migration

The handset now runs the physical `r346-data16` pair on A. The one-time
R347 to R346 migration finished on 2026-12-27 at 19:57:57 Asia/Shanghai.
The read-only production check against `r347-ticket` produced
`r346-data16/logs/pair-binding-r347.json`. The binding is
`0361cc4b176ceecd05f98a8d7af55aa51ceb02ff41759efe63be27d5a8acdc45`.
This is a spent binding. The ledger contains `000-mounted`. The first
mount and a later clean remount both succeeded. **Never replay this
migration, restore its old pair, or apply the inverse delta.** Continue
with the physical 16 GiB profile and preserve the current generation.
See [post-mount recovery](NX769J-HFS-POSTMOUNT.md).

The operator authorized the A pair and 92 changed LUN0 extents. The
coordinator verified the 32 archived chunks locally and checked all 92
live preimages. It backed up GPT, Recovery and both A images, installed
vendor boot then boot with full readbacks, and verified each changed
Data range. The 2,653,945,856 bytes of Data readback include the primary
header written last. The transaction did not change either GPT, slot B,
Recovery or Android data. No complete 16 GiB readback was performed.

The sealed `migration/migration.json` describes the instant before reset.
The later `logs/physical-result.json` binds the first boot and shutdown
to that receipt. The second boot has its own `r346-restart` directory.
Both are private. The procedures below document the original transaction.

Use `inspect_pair(previous, candidate, production=True)` to check the
actual kernel, linked geometry, system mount and matching
`logs/ufs-linked.json`. The evidence includes explicit FUA writes,
the four boundary cases, rejection cases and final synchronization.
New transactions recheck before the first write and before the seal.
Historical audit and recovery retain their previous format.

## Authorization and extent plan

The 24A446 adapter has no command-line entry
point. Importing it does not enumerate USB devices. A real operation needs
separate approval for replacing the HFSX, OwnerData and historical overlay
ranges and an independently checked boot and data rollback.

## Scope

`tools/nx769j_hfs_growth_edl.py` accepts only the R315 delta derived from
the R295 rollback and the R292 grown host clone. The original signed root
and its manifest stay read-only. The new HFSX volume uses LUN0 inside
`unixnu`, from LBA 119807744 through 124002047 inclusive. No Android,
GPT, boot, vendor boot, recovery, slot selection, reset or power command
is available through this adapter.

| Input | Bound value |
| --- | --- |
| Canonical delta SHA-256 | `e42a41ef610f6b5aa2fd4663003adcdd9f61af0d92847bd83ae7477f6a6b8582` |
| Ordered rows SHA-256 | `ac4061b66c0e367c3ab05eba2e3e9027101b9c44febe6eb96ebc2dc236c1fcef` |
| Changed extents | 92 covering 2,653,945,856 bytes |
| Unchanged bytes | 14,525,923,328 retained from the frozen baseline |
| Final write | Primary HFSX header sector at LBA 119807744 |

The adapter checks the existing rollback receipt and the lengths of the
32 retained chunks. It authenticates both staged delta streams before
attachment. It checks live preimages for every affected extent before any
write. The untouched ranges depend on continued validity of the frozen
baseline. No full-device or 16 GiB readback occurs. A changed baseline
invalidates the plan. The two historical stores must remain independently
recoverable outside the grown filesystem.

## Interface for an authorized coordinator

Use `open_session(plan_dir, rollback, work, authorized=..., resume=...)`
as a context manager. The default authorization is false. Supply absolute
private paths to the R315 plan, R295 rollback and a fresh working directory
with enough space for the bounded transfer files and tool logs. Keep the
working directory until the recovery decision is final. Do not nest a
second device lease. The adapter takes the board pipeline lease itself.

| Method | Conditions and effect |
| --- | --- |
| `grow()` | Fresh ledger. Compares all old extents, writes the pinned new payloads and reads each back. |
| `reverse()` | Same completed ledger, before any boot or mount. Compares all new extents and restores the old bytes, primary last. |
| `recover()` | Interrupted growth, reversal or rollback. Checks both recorded prefixes and every remaining preimage before restoring changed extents. |
| `seal()` | Irreversibly closes a completed growth ledger before releasing the device for **any** boot or mount, including read-only use. |

The coordinator must verify the matching image pair, loader and recovery
path separately. Closing the context releases the lease and leaves the
device in its existing state. A rolled-back ledger is terminal. After a
mount, journal replay or an uncertain boot, the changed extents alone
cannot restore user data. Keep both volume generations and use a separate
recovery procedure.

## Paired boot and Data handoff

`tools/nx769j_hfs_growth_pair.py` coordinates the two LUNs in one EDL
generation. It has no CLI. Importing it and calling `inspect_pair(previous,
candidate)` only read local artifacts. The previous directory must contain
an installed shadow pair on the 3 GiB base, its verified record and full boot,
vendor boot, recovery and primary GPT readbacks. The candidate directory
must contain a checked physical 16 GiB pair, candidate-specific QEMU results,
the host preflight log and the linked source archive. The R344 shutdown failure
requires the verified SystemOS mount fix before physical testing. The
old R340 physical candidate lacks that fix. All previous bindings
through `r340-data16/logs/pair-binding-r343.json` expired on installation
of R344. Those checks assumed a 3 GiB HFSX. The historical R334 example is
`r335-data16/logs/pair-binding.json` in the private output tree. The
R329 to R330 binding is obsolete. R335 checks the final write fence
after filesystem shutdown and includes the shared root reference repair.
An actual installation still requires the live preimage checks. R338
expanded only an in-memory view of the same 3 GiB base. That result
does not authorize a physical write. All earlier installed-pair bindings
are stale. The one-time coordinator cannot update a mounted 16 GiB pair.

R329 changed only the EFI carrier. An installation record listing only
`boot_a` must declare `vendor_boot_a` unchanged. The vendor backup, final
readback and candidate must all match, including the full file lengths.
This exception applies only to inspecting the old pair. A migration
still verifies both new images.

Inspect the returned digests and retain the approved `binding` separately.
A different current pair needs fresh evidence and its own binding. Directory
names, a host preflight pass and an old installation record cannot establish
what is installed now. Confirm that the frozen R295 baseline still applies
outside the delta. The coordinator hashes all 32 retained local chunks.

`open_pair(plan_dir, rollback, work, previous, candidate, ...)` requires
the matching `binding` and separate explicit authorization for the Data
migration and boot writes. The `authorized` and `pair_authorized` gates both
default to false. Opening the context acquires the single pipeline lease
and configures the programmer once. It makes no partition writes. Do not run
a separate pair installer first or nest a second lease. Reusing its resident
Firehose would lose proof of the original Sahara upload.

Keep the phone in EDL throughout the following sequence.

1. `prepare_pair()` reads only LUN4. It confirms the GPT and active A
   slot, saves the current pair, recovery and GPT under
   `work/pair/backup`, and verifies them against the previous readbacks.
   Neither LUN is written during preparation.
2. `grow()` checks LUN0 metadata and compares all 92 Data preimages once,
   including the primary header. A mismatch anywhere stops both LUNs
   before any partition write. After publishing `000-grow` and checking
   the first staged payload, the coordinator rechecks the live old pair,
   GPT, recovery and backup. It installs and reads back `vendor_boot_a`
   first, then `boot_a`. Each spans 24576 sectors of 4096 bytes starting
   at LUN4 LBA 281670 and 112006 respectively. After the boot write it
   verifies the vendor image again, checks GPT and recovery, then records
   `pair/installed`. Only then may the first Data intent be published.
   The coordinator checks the pair again before committing the primary
   HFSX header. Each changed Data extent has one write readback. The
   session token binds both image sets to the Data ledger. The LUN0
   adapter has no LUN4 write path. Recovery, slot B and GPT remain read-only.
3. For a successful migration, `seal()` rechecks the installed pair and
   closes the completed Data ledger. A later boot requires a separate
   handoff. No coordinator method resets the device or selects a slot.
4. For an unsealed reversal, call `reverse()` after complete growth.
   For an interrupted Data transaction with a confirmed raw-mode exit,
   reopen the same paired workspace with `resume=True` and call
   `recover()`. Both paths restore Data first. Only after the rollback
   record is complete can `restore_pair()` restore and verify the original
   boot images from the live backup in the same context.

If the host stops after `pair/installed` but before `000-intent`, the
same-generation recovery checks the old extents and records a zero-write
Data rollback before restoring the old pair. A missing `pair/installed`
record after a boot write requires independent review. Never create that
record manually or rerun installation to continue a failed transaction.

These writes cannot be atomic across LUNs. After a failure, stop all
operations on that handle. Do not boot a mixed pair, a 16 GiB pair on
3 GiB Data or an old pair on a partially changed volume. Loss of the
generation, an incomplete boot write, interruption before the first valid
Data ledger or interruption between terminal Data rollback and boot
restoration needs independent recovery review. Paired resume cannot
reconstruct those states. Keep the original private logs and backups.
The mount seal also prohibits inverse-delta recovery after any possible
boot of the new volume.

## Connection and failure handling

The Windows path reuses the board's `nx769j-9008-loop.py` runner and
pins the two toolkit executables and UFS programmer. A new session
requires one Sahara upload with a UFS configure ACK. An unknown resident
Firehose cannot initialize it. The session binds the upload and configure
logs to the sole 05c6:9008 device at COM10, USB path 1-2.2, its Windows
instance and `DEVPKEY_Device_LastArrivalDate`. The host checks identity
before and after each tool command. A lost identity retires the session.
Neither a reused COM number nor a matching path is enough to resume.

Major checkpoints check both LUN0 GPT copies, the root manifest and the
first and last sectors of the unchanged 19–20 GiB guard. Every program
requires a matching durable intent, a bounded pinned LBA and sector count,
and the correct payload digest for the direction. The adapter verifies
the single Firehose XML request, logged command and both raw-mode ACKs.
Only a complete new readback can confirm an extent. Each private transfer
directory retains the request, trace and small receipt. Successful transfer
files are removed after validation. Failed directories can contain private
data. Do not publish them.

With `resume=True`, the coordinator reuses the original workspace and
uninterrupted PnP generation without uploading or configuring again.
Reconcile an interrupted transaction only when the programmer is known
to have left raw mode. A remaining `firehose-in-flight` record prohibits
all further commands, including reads. Sending XML during an unfinished
raw write could damage the outstanding extent. A missing final ACK,
disconnect, changed GPT, foreign bytes, expired session or damaged
journal requires independent recovery review. Never remove a ledger
marker to force a retry.

For a confirmed interrupted write, every byte of a mixed extent must
equal the byte at the same position in the old or new staged stream.
Only the single pending write in each direction qualifies. The original
torn extent stays pinned while earlier rows are restored. A second
interruption can resume from the first unconfirmed restore. Already
restored bytes are compared and skipped.

## Offline checks

Run from the board checkout.

```sh
python -B -m unittest scripts.test_nx769j_hfs_growth scripts.test_nx769j_hfs_growth_edl scripts.test_nx769j_hfs_growth_pair
```

The mock uses the board XML encoder, synthetic GPTs, a simulated Windows
arrival property and a five-sector in-memory delta. It exercises rejection
before the first write and before the final header, reconnects on the same
port, incomplete Firehose exchanges, damaged readbacks, recovery interrupted
twice, reverse recovery and the mount seal. Windows PnP behavior, actual
programmer timing, power-loss durability and a 16 GiB handset mount remain
unverified.

Set `NX769J_PAIR_PREVIOUS` and `NX769J_PAIR_TARGET` to the two archived
run directories to include the local pair evidence test. The simulated
LUN4 tests cover every source mismatch in a 92-row synthetic delta,
single-pass ordering, duplicate uploads, changed image bindings,
raw-mode interruption, torn writes, precommit checks and Data-first rollback.
