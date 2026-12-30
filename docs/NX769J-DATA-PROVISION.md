# NX769J Resident Data

## Ordinary physical mounts after R348

The one-time registration work is complete. The standard profile keeps
`NX769J_WIDGET_LS_PERSIST=0`, root identity 3 and physical 16 GiB Data.
Each preboot sample covers six fixed sectors totaling 24 KiB. The clean
sample and the following HFSX mount agreed on each available block count.

| Boot | Free 4 KiB blocks | Change from preceding row |
| --- | ---: | ---: |
| R349 | 3,655,683 | |
| R350b | 3,623,381 | -32,302 |
| R351 | 3,594,889 | -28,492 |
| R352 | 3,560,955 | -33,934 |

These counts include setup, caches and ordinary storage use. They do
not identify the files responsible for growth. Keep the 32 original
rollback files and the sealed R315 ledger. The R352 [union lookup](NX769J-BIOMED.md#r351-and-r352-on-the-same-physical-volume)
affects the read-only root namespace. No data migration or store move
was performed for this change.

### Temporary audio caches and physical growth

From the R367 preboot snapshot through the R373 restoration checkpoint,
six short boots used a net 182,647 additional blocks, 713.46 MiB.
The R372 interval alone used 26,404 blocks. The six-page checkpoints
exclude directory records. In particular, that last change is smaller
than the historical 29,008-block audio cache. An archived journal shows
22 matching relative paths and sizes in an earlier cache. It does not
identify every file in the recent boots.

The NX789J reference cleaner limits traversal depth to eight. The two
complete NX769J catalogs contain rotated audio files at depths nine to
fourteen relative to the orphan root. Importing its audit would miss
all 22 files. No cleanup policy or cached user data was changed. Assess
normal service delivery and retention before considering any purge.
The [R375 clean checkpoint](NX769J-HFS-POSTMOUNT.md#r374-and-r375)
follows native replay and a separate recovery boot.

Two saved 24A446 HFSX catalogs account for the interval from the second
R346 stop to the R348 repair stop. The kernels were `0337dc8aa594` and
`453733ba9f76`. The volume lost 41,228 free 4 KiB blocks. File and
resource fork allocations increased from 462,157 to 503,385 blocks,
matching the full change. The five volume-header metadata forks retained
their original extents over this interval.

| Change over this one interval | Blocks | MiB |
| --- | ---: | ---: |
| New `mobile/tmp/com.apple.audiomxd/Cache` files | 29,008 | 113.3125 |
| Two new LaunchServices stores | 5,524 | 21.578125 |
| All other net changes | 6,696 | 26.15625 |
| Total | 41,228 | 161.046875 |

The [catalog reader](../scripts/nx769j_display_widget_archive.py) checked
23,600 and 24,397 objects respectively. The saved R346 catalog under
`out/r346-restart/widget-backup` has SHA-256 prefix `5da3a9cfd69f`.
The two R348 extents under `out/r348-restart/preboot/catalog{1,2}` match
`logs/rebuilt.json` prefixes `bf05161d3474` and `df1b2f24e92d`.

The original `mobile/tmp` directory, ID 59835, moved under
`/private/var/dirs_cleaner`, ID 565. Its 22 audio files retained their
IDs and extents. The replacement `mobile/tmp`, ID 62891, had 22 new
files with matching relative names and sizes. The number of older sets
under `dirs_cleaner` rose from three to four. All five sets in the second
catalog, including the active set, occupy disjoint extents. The new set
accounts for 70.36% of the net increase. The comparison used metadata only.
It cannot establish byte identity or the process that wrote each file.

The stock 24A446 `launchd` (`c640246d38aa`) runs `dirs_cleaner` on
`/var/mobile/tmp` without `--init`. In `dirs_cleaner` (`1b5d0bebb849`),
the ordinary successful `RENAME_SWAP` at `0x100000a50` can leave the old
tree in place. The branch at `0x100000af8` skips the initialization-only
space check. The stock `com.apple.deleted_helper` job owns the orphan
directory service. Its launch events include an 86,400-second maintenance
activity and VFS disk-space events. In `deleted_helper` (`7d15503a0406`),
the daily and VFS handlers call `_purge_orphans` at `0x100004a0c` and
`0x100004f58`. The R352 kernel retains the HFS notification call to
`_vfs_event_signal` at `0xfffffff007d20180`.

The clean R353 preboot checkpoint (`bc772e502f23`) had **3,522,422 free
blocks**, down 38,533 blocks (150.52 MiB) from preboot R352. Those 24 KiB
samples omit catalog records. They cannot attribute later growth to the
same cache. The short sessions establish neither a missed maintenance
deadline nor an HFS cleanup failure. Check native activity delivery and
the helper result at the next eligible maintenance interval before
proposing a filesystem change. Preserve both the active and rotated trees.

## R348 one-time registration repair

R348 boots the same physical volume as R346. The second R346 stop
left 3,726,385 available 4 KiB blocks. The R348 mount matched that
count at 35.201435 s. The device accepted the 4096-byte journal with
`dirty=0`. Its physical transport and orderly final fence are unchanged.

Only the separately approved repair uses `NX769J_WIDGET_LS_PERSIST=1`
and `--widget-ls-persist`. Set `--root-identity 3` and
`--hfs-mode persistent-16g`. The reader, object receipt and final image
must agree. The isolated overlay, shader trials and old archive modes
cannot be combined with this profile. The normal physical build omits
the repair selection.

The private `r346-restart/widget-backup` holds the clean checkpoint,
bitmap, catalog, two current stores and three expired widget files.
The read covered 36,065,280 bytes in the Data volume. The old main
store ID and one image ID had changed since R295. The two active stores
each had 308 app-hosted extension records without parents. All three
cache contents still matched the expired snapshot.

R348 preserves the exact two stores and two cache directories by
exclusive rename under their original parents before launchd. It uses
the HFS full sync operation and rechecks all four names after each step.
Both pairs returned `moved=2 status=0`. Leave the saved names in place.
Recovery follows the verified prefix only. Never restore an original
over a replacement made by the system.

## R346 physical Data and second mount

The installed physical HFSX uses 4,194,304 4 KiB blocks on LUN0 at
`[119807744,124002048)`. The first R346 boot mounted with 3,800,383
available blocks. It unmounted and completed the final synchronization.
R345 and R347 used the old 3 GiB medium with a volatile shadow. They are
incompatible with the current volume.

The original physical pair `r346-data16` replaced the R340 candidate. It includes the
SystemOS lifetime fix, 24A446 AGX close handling, paired root checks,
production root identity and the normal final write fence. The two
LaunchServices stores, Calendar cache and shader cache are left alone.
It does not contain RAM growth, RAM compression, shader capture or shader
seeds. Its geometry requires a separately migrated 16 GiB physical volume.

Both QEMU entries passed, including 64 native address samples. Twelve
invalid profiles were refused. The linked kernel ran against simulated
SCSI at 4, 8, 12 and 16 GiB, with eight out-of-bound or invalid requests
and eight final-stop cases. The successful FUA path produced `0x1e5b`.
The [migration coordinator](../tools/nx769j_hfs_growth_pair.py) now
checks the physical kernel's system-mount marker and the matching UFS
replay before a new migration. Recovery of older transactions remains
possible.

The saved LUN0 GPT leaves only 251 unallocated 4 KiB sectors.
The 32 GiB Unixnu partition has less than 16 GiB left even if all space
other than the signed image and the original HFSX were available. The
R315 plan overlaps the existing HFSX, OwnerData and the historical tail.
The owner authorized this one migration. See the [sealed transaction](NX769J-HFS-GROWTH-EDL.md).
Retain all 32 original recovery chunks. Never reuse the original 3 GiB
installer, the old shadow or the inverse delta after this mount.

### Clean checkpoint

The [bounded reader](../tools/nx769j_hfs_checkpoint.py) takes four
read-only requests for six Data pages, totaling 24 KiB. The offsets
are 0, 1, 25, 26, 4858 and 4194303. The caller holds the device lease
and checks the USB generation, both LUN0 GPT copies, root manifest,
active LUN4 slot and paired image identity. The reader has no attach,
reset or program operation. It verifies both ACKs and the recorded
command. The [offline checker](../tools/nx769j_hfs_checkpoint.cpp)
uses the production 16 GiB admission code and additionally requires a
clean primary header and an empty journal. It accepts older alternate
header counters. A failed checkpoint does not authorize a repair.

| Observation | Before first mount | After first shutdown |
| --- | ---: | ---: |
| Available blocks | 3,800,383 | 3,763,313 |
| Files | 7,010 | 7,071 |
| Folders | 15,987 | 16,173 |
| Header write count | 18,150,401 | 19,011,696 |
| Journal sequence | 1,561,675 | 1,569,358 |
| Journal sector bytes | 512 | 4,096 |

The first column uses the archived R315 output. The second comes from
the handset after a clean stop. The subsequent R346 boot reported
`sector=4096 dirty=0`, `shadow=0` and exactly 3,763,313 available blocks.
The HFSX checkpoint digest is
`7d3af4039a48771e5fd78c060d7a038a7cb1f4a189d0857c376d221fdae31ee6`.
This establishes persistent metadata and a clean remount. It does not
qualify individual application databases or sudden power loss.

Run `python -B scripts/test_nx769j_hfs_checkpoint.py -v` for the
synthetic media and transport cases. Older procedures below describe
pre-migration layouts.

## R342 memory use

R341 had 10,765 available 4 KiB blocks at the last shutdown sample.
The same 16 GiB logical volume can now use
`NX769J_HFS_SHADOW_PACK=1` with `NX769J_HFS_SHADOW_GROW=1`. Rebuild the
reader and transport together. The image receipt must contain
`shadow_pack=true`. The option is unavailable for physical media or an
already grown disk. The 1 GiB hard limit is unchanged.

The controller mutex serializes a 32 KiB private workspace. Each written
pair of aligned pages can use one slot if raw LZ4 produces at most
4096 bytes and immediate decode returns precisely 8192 matching bytes.
The encoder receives 12288 bytes. The decoder receives an extra output
byte so a truncated longer result cannot pass the length check. A codec
miss retains both originals. A later failure to decode a stored pair
stops access without reading stale media. The volume headers, journal,
information block and slab owners retain their backing allocations.
Any write touching one half reserves the entire expansion first.
Neither the device command limit nor the write authorization changes.

At each logged sync, `HFSX packed current` counts live pairs. Each
represents a logical saving of one page. `recycled` counts available
pages within already charged slabs. `total` counts successful operations,
including repeated writes. Only the live count measures the current
reduction. Do not add it to the already adjusted `budget_blocks`.
The host fixture `scripts/test_nx769j_hfs_shadow_pack.py` covers
incompressible pages, odd endpoints, expansion, budget exhaustion and
corrupt or failed round trips. It never accesses a device.

## R338 native HFSX growth in RAM

The 24A446 kernel in `r338-grow` mounted the original 3 GiB volume on
the handset. It replayed the dirty journal, validated the R255 seed and
called the NX789J HFS implementation of `hfs_extendfs`. At 35.260035 s
the mounted filesystem reported 4,194,304 blocks of 4 KiB. The initial
free count was 3,800,031. The shadow budget limited available space to
241,208 blocks. Stage 4 followed at 35.862396 s. All changes disappear
when the phone restarts. No historical APFS or tail extent was replaced.

Use a fresh output directory with `NX769J_HFS_SHADOW=1`,
`NX769J_HFS_16G=0`, `NX769J_HFS_SHADOW_GROW=1`, `NX769J_HFS_BV4=1`
and `NX769J_APFS_APP_ALIAS=1` in the Resident build. Prepare with
`--hfs-mode shadow --shadow-grow --app-namespace alias`. The pair
checker requires a matching manifest, transport, native resize function,
mount object and `nx-hfs-grow=1`. Keep the old physical source ID.
Exclude physical store migration, cache expiration and reader probes.
R339 adds the optional `--widget-ls-shadow --root-identity 1` combination
on the same original backing, with `NX769J_WIDGET_LS_SHADOW=1` and
`NX769J_ROOT_IDENTITY=1`. The live and driver block counts must agree
after growth. Each original store still has to match its exact file ID,
extent list and hash. The separate `shadow-16g` profile requires an
already grown disk and rejects this trial.

The block device presents a 16 GiB memory-backed address space. During
HFS access the SCSI layer rejects a read past the old alternate header.
The shadow splits a spanning read, zeroes its new sectors, then serves
dirty pages from RAM. It reserves the original and new alternate sectors.
Keep the 1 GiB allocation limit and the HFS available-space cap. No
physical write path is linked. See `scripts/test_nx769j_resident_flush.py`
and `scripts/test_nx769j_hfs_shadow_grow.py` for the boundary, fault,
shutdown and mount tests. A physical migration still requires its own
[pair and delta procedure](NX769J-HFS-GROWTH-EDL.md).

## R340 physical candidate

The physical candidate `r340-data16` uses the original 24A446 HFSX
identity with the 4,194,304-block layout. It excludes all RAM packing,
shadow growth and LaunchServices store moves. Its UFS replay exercises
the final ARM64 instructions with a simulated SCSI target. The ABI can
be a single call or separate issue and await calls. The latter must
match on disk lock, slot, command length, deadline, DMA address and
direction. Both R335 and R340 had the same simulated boundary and
shutdown results. Neither replay qualifies the live media.

## R315 offline delta and R335 16 GiB transport

R335 is the separate physical candidate originally checked against R334.
That previous-pair binding has expired. In the R334 shadow
shutdown the controller drained successfully but the last write had no
later explicit synchronization. R335 checks for exactly that condition
under the disk mutex. It calls the existing FUA completion check before
draining, at most once. It neither issues another media command nor
grants write access to any other LUN range.

The linked R335 arm64e code ran against a simulated SCSI target. The
4, 8, 12 and 16 GiB boundaries preserved the 32-sector limit. Eight
out-of-range operations issued no command. The eight final-stop cases
included an already synchronized write, an unsynchronized write and
a later write. Each healthy written case produced `0x1e5b`. A failed
write, fatal status, outstanding command or doorbell prevented eligibility.
The private result is `r335-data16/logs/ufs-linked.json`.

```sh
python3 -B scripts/verify-nx769j-ufs-linked.py --require-final-fence "$R335"
```

The handset still uses a 3 GiB read-only base with a RAM overlay. R323's last
allocation report recorded 339,871,744 bytes against a 1 GiB memory
limit. The 392,263 free 4 KiB blocks reported by HFSX describe the disk
allocator. A sparse write can exhaust the overlay sooner.

R324 assigns 4 KiB page slots from 16 KiB allocations, reserves the journal
and both volume headers and accounts for directory growth and an 8 MiB
margin. The initial usable budget was 254,965 blocks. HFSX reported
254,715 available blocks after replay. The 1 GiB ceiling is unchanged.
The regular write preflight can return ENOSPC before changing the file.
Concurrent mmap, delayed writes or metadata can still exhaust the hard
limit. A rejected over-budget transport request publishes no changed
pages and freezes writes and sync. Reads of existing pages and the clean
base remain possible. A hard memory or media failure still stops the disk.

`D:/Unixnu-build/out/r335-data16` supersedes R330 as the physical
candidate. It includes the scheduler repair, pooled verification with
read-ahead and a primary volume writer check. A nonempty journal now
requires the primary HFSJ writer. An older backup writer alone does
not disqualify a volume. The known R295 journal is nonempty with HFSJ.
R335 also includes the bounded touch cooling request, first abnormal
speech extension exit records, the cache aperture walk and the measured
EFI loader. It omits the optional display ticket probe.
It passed the offline pair check, 12 negative cases and two QEMU entry
cases. The native trace recorded 64 address samples before its timeout.
No physical migration was run. Keep R319 out of the installation path.
Use `tools/nx769j_hfs_growth.py --rollback R295/rollback --study R292 --out NEW`
to create an offline plan only. The existing result is
`D:/Unixnu-build/out/r315-growth/plan`. Keep its data files private.

All 32 local rollback chunks produced the upper-half SHA-256
`70a35019b20fc15094c2137cb463b02455e95c930b6a29f8187d6c41ddf99d42`.
The grown clone SHA-256 is
`9bb0a32f5a86d759ae738ab77cc855f8731a320be9ac4c68df5e5ff0ecc38a33`.
The plan stages 92 ranges totaling 2,653,945,856 bytes in each direction.
It leaves 14,525,923,328 bytes outside those ranges. It does not open USB.
The host callback tests cover torn writes, rollback interruption and
sealing the rollback journal before mount. They cannot establish device
identity or continuous EDL attachment. After the first boot, the
pre-mount inverse delta cannot recover subsequent user writes.
See [EDL migration sessions](NX769J-HFS-GROWTH-EDL.md) for the bounded
write adapter and failure handling. Use existing local rollback chunks
and compare the changed ranges. No full 16 GiB reread is required.

The installed R291b layout has 3 GiB HFSX, a 1 GiB guard, 4 GiB APFS
OwnerData and an 8 GiB historical tail. A 16 GiB HFSX volume occupies
that entire upper half of `unixnu` on LUN0, from LBA 119807744 through
124002047 inclusive. It cannot coexist with the original stores at their
old addresses. Preserve all three stores in the independent R295 rollback
and retain the R291b image pair. Keep the signed lower half, both GPTs,
Android, slot B and recovery outside the migration. The host-only R292
resize did not import the historical stores into the live directory tree.

The 24A446 build defaults to the original layout. To build the grown
profile, apply the updated HFSX bv41 patch in the ordered XNU
sources. Use the original installed 3 GiB seed for its Finder ID. The
seed does not install or resize a volume. Run in a fresh output directory.

```sh
export UNIXNU_IPSW_BUILD=24A446 UNIXNU_XNU_ARCH=arm64e UNIXNU_IOS_VERSION=27.0
export XNU_RESIDENT_IO=1 NX769J_HFS_16G=1 NX769J_HFS_BV4=1 NX769J_APFS_APP_ALIAS=1
export NX769J_HFS_SHADOW=0 NX769J_CS_POOL=1 NX769J_APFS_BOOT_QUARTERS=1
export NX769J_CS_PIPELINE=1 NX769J_CALENDAR_CACHE=0
export NX769J_FAN_AUTO=1 NX769J_LOCAL_POWER=1 NX769J_FAN_TOUCH=1
export NX769J_GPU_PREPARED_RUNS=0 NX769J_DISPLAY_TICKET_AUDIT=0
export NX769J_GPU_CACHE_RANGES=1
export NX769J_RESIDENT_SHA2=1 NX769J_ORDERLY_EDL=1 NX769J_GPU_POLL_BACKOFF=1
python3 -B scripts/build-nx769j-resident-objects.py --tree "$TREE" --xnu "$REPLAY" --baseline "$BASELINE" --out "$OUT"
python3 -B scripts/build-nx769j-sheng-ufs.py --tree "$TREE" --output "$OUT/ufs/libShengUfs.a"
```

Use an existing qualified 24A446 resident link list for `BASELINE`. See
the [candidate build procedure](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#incremental-resident-link)
for the inherited inputs and both link passes.
Rebuild the resident I/O object in the display archive, the keys and driver
framework, all pack modules and the loader against that same configuration.
Use the new BSD link list. Supply `--owner-disk ro` to preparation and
`--hfs-mode persistent-16g --hfs-seed "$ORIGINAL" --app-namespace alias`
to both preparation and the pair checker. Packaging also requires
`--app-namespace alias`. For a volatile overlay on the **already grown**
volume, use `NX769J_HFS_SHADOW=1` and `--hfs-mode shadow-16g` together.
Both profiles require the read-only bv41 decoder. Omit file probes, explicit
D, session trials, persona and LaunchServices migrations. The old
`persistent` and `shadow` selections still use the 3 GiB geometry.

The pair checker verifies the BSD call into the transport for the admitted
block count. The 16 GiB kernel requires `nx-hfs-16=1`, the installed Finder
ID and creation time, matching GPT and root validation, both HFSX headers,
the 8 MiB journal, both allocation extents and their reserved bits. The
alternate header can lag the primary. A pending journal remains eligible
for native replay. This profile never opens a second APFS view and keeps
the standalone APFS transfer limit at 4 GiB. Physical writes still require
a single in-range LUN0 command of at most 32 sectors with FUA. A short
transfer poisons the session. The overlay has no physical write command.

The device checks do not prove that migration completed. Before activating
either grown profile, require an authorized transaction, the independent
rollback, the target digest and a receipt covering the changed extents.
Verify each actual write, including the primary header written last, and
account for unchanged ranges from the frozen baseline. Do not reacquire
the full upper half to check a partial write. A rollback must restore the
matching data **and** boot pair. Never run the blank-volume installer.

The offline fixture reads six metadata sectors from four hashed ranges of
`after.bin`. It also exercises synthetic pending-journal replay admission,
bad headers and bitmaps, stale root checks, cross-boundary I/O at 4, 8 and
12 GiB, last-sector I/O and failures. It does not open a handset.

```sh
NX769J_HFS_16G_PLAN="$PLAN" python3 -B -m unittest scripts.test_nx769j_resident_flush
PYTHONPATH=scripts NX769J_REPLAY_XNU="$REPLAY" python3 -B -m unittest scripts.test_nx769j_hfs_reader scripts.test_nx769j_hfs_geometry
```

Hardware qualification requires the actual 4194304-block mount and
successful replay, high-block I/O, a responsive SpringBoard, and
consistent user files, SQLite sidecars and preferences after restart.
The offline tests establish none of these device outcomes.

## R295 rollback and ordinary shadow

The December 26 acquisition completed in a new private directory,
`D:/Unixnu-build/out/r295-reader/rollback`. The two reserved-range passes
matched across 18 chunks each. The final 14 HFSX and APFS chunks matched
the saved R291b and OwnerData digests. The combined coverage is the upper
16 GiB. The 25 GiB transfer includes the independent reserved-range pass.
The evidence is `survey.json`, `../logs/overlay.json` and
`../logs/rehearsal.json`. The local rehearsal restored the 3 GiB HFSX window
to a guarded temporary file, wrote its primary header last, rejected six
bad ranges and compared the complete readback, both headers and journal.
The old SHNGDATA overlay still has 52 marked pages. Keep all old stores
and the original seed. No reuse or physical growth was authorized.

The physical volume read after R295 control and R295b matched R291b over
all 3,221,225,472 bytes. Its receipt is
`D:/Unixnu-build/out/r295b-reader/var-read/snapshot.json`. This is a
pending journal snapshot, suitable for replay only in a private copy.
See `logs/unchanged.log` for the comparison. Subsequent read-only trials
use the same bounded transport. They do not each have a fresh disk digest.

### Compressed read comparison

Apply the four board series in their declared order. R295 added patch
152, `nx769j-resident-hfs-bv4.patch`. The kernel builder requires a
24A446 Resident tree with the original BSD object records. Supply a clean
patched source tree and the matching ordinary alias link list. Keep the
device-specific HFSX geometry. Run from the device checkout.

```sh
export NX769J_HFS_SHADOW=1 NX769J_HFS_BV4=1 NX769J_APFS_APP_ALIAS=1
export UNIXNU_IPSW_BUILD=24A446 UNIXNU_XNU_ARCH=arm64e UNIXNU_IOS_VERSION=27.0
python3 -B scripts/build-nx769j-hfs-reader.py --tree "$TREE" --xnu "$REPLAY" --baseline "$BASELINE" --out "$OUT"
NX769J_REPLAY_XNU="$REPLAY" PYTHONPATH=scripts python3 -B -m unittest scripts.test_nx769j_hfs_reader
```

Build ShengUfs and its HFSX archive with the same selection. Relink with
the new list, rebuild all seven modules and use the matching loader. Keep
`--app-namespace alias --hfs-mode shadow`. Leave explicit D, session
trials and archival moves off. The control sets `NX769J_HFS_BV4=0`.
The optional `--probe-manifest` accepts only the pinned private R291b
logical file report. It reads one file of each type through HFS, checks
their SHA-256 digests and performs two beyond-EOF reads. Omit the option
for normal builds. The read-only adapter refuses conversion, unsupported
encodings and files above 128 MiB. The physical kernel does not include it.

## R291b and R293 baseline

The 3 GiB journaled HFSX volume is already provisioned. Never repeat the
install or reformat either volume. The original 4 GiB APFS OwnerData holds
existing state including preference files and databases. Its two independent
readbacks matched before the first HFSX write. Keep both copies private.
The 8 GiB tail and Android partitions remain reserved.

R291b is the last ordinary physical boot. The R293 rollback restored that pair without rebooting.
The R291b raw snapshot and all six physical chunks read after the R293
shadow run match. Their 3 GiB SHA-256 is
`2dd1a0dbd75747342a6f99bb33106c9f642929f236d3019bcc5c572517b3151e`.
The raw journal is pending. Recover only a private copy. Keep the R291b
and R293 snapshot directories identified by their own `snapshot-root.txt`.
Each contains `var-read/snapshot.json` and six raw chunks.

The December 26 rotation retained R290 as the preceding distinct
generation. Full older HFSX snapshot sets were deleted. The historical
reports below describe checks made while those inputs existed. The
separate frozen R257 disk rollback and the original seed still exist.
Do not infer acquisition completeness from a remaining JSON receipt.

R281 lost the 52 staged paths in its primary LaunchServices store.
R288 archived that specific file. Ordinary restarts through R291b retained
both archives and all 52 paths. The persona and both LaunchServices
migrations are spent. The commands below document earlier preparation
and recovery. Do not apply those migrations again to the current store.

The seed builder runs on macOS. Use a fresh regular file and a private
copy of the R255 packed seed. The following commands only prepare host files.

```sh
python3 -B scripts/build-nx769j-hfs-seed.py --source "$R255" --inspect
sudo python3 -B scripts/build-nx769j-hfs-seed.py --source "$R255" --output "$NEW_IMAGE" > "$NEW_JSON"
python3 -B scripts/build-nx769j-resident-hfs.py --tree "$TREE" --device "$PWD" --out "$NEW_BUILD"
```

Supply the **original installed seed** to the image preparation and pair
checker via `--hfs-seed`. Both commands also require the same explicit
`--hfs-mode`. Select `--owner-disk ro` during preparation.
New seed images have different identities. Preserve the installed one.
The one-time `tools/nx769j_hfs_window.py` installer checks the LUN0 GPT,
root manifest, APFS header, guard pages and complete blank target before
programming any extent. It verifies the full readback and installs the
primary volume header last. Its default mode only plans the transaction.

After a CDC-EDL return to the same USB path, use a fresh directory for
each read-only capture. Supply the saved installation receipt and the
original 4096-byte APFS container header. Omit all options for a dry run.

```sh
python3 -B tools/nx769j_hfs_snapshot.py --read-only "$NEW_DIR" \
  --install-record "$HFS_INSTALL/verified.json" --owner-head "$OWNER/nxsb/data.bin" \
  --seed-id 145e162485db3cbd
python3 -B -m unittest scripts.test_nx769j_hfs_window scripts.test_nx769j_hfs_snapshot \
  scripts.test_nx769j_resident_flush scripts.test_nx769j_hfs_mount
```

Archive all six 512 MiB reads and the SHA-256 report locally. Check the raw
digest after decompression. Replay the journal only on a separate working
copy. After unmount, check that copy with `fsck_hfs -fn`. Inspect database
and WAL pairs together. Compare timestamps, IDs and content hashes across
boots. A pending journal is expected after the CDC reset. Match its exact
offsets to the next handset replay. This reset does not test a cold power cut.

## Offline restore rehearsal

For the matching R265 and R266 snapshots, run the following from the
board checkout with at least 3 GiB free in the temporary directory.

```sh
python -B tools/nx769j_hfs_restore_check.py R266/var-read R265/var-read
python -B -m unittest scripts.test_nx769j_hfs_restore_check scripts.test_nx769j_persona_archive
```

The check verifies two independent gzip streams in six chunks and
simulates the 16 to 19 GiB window in a private file. It checks the
guards before writing the volume header and reads the entire file back.
It does not replay the journal or expose any device write interface.
The archive policy tests original-only, saved-only and rebuilt states
with synthetic file identities. The R273 migration hook uses this policy
only for the first two states. Keep the original manifest and backups.

## Isolated user session trial

R261 and R262 used the same physical volume as a read-only base.
Starting with R263 the storage mode and session trial are separate.
The preparation record stores the mode. Packaging checks the kernel
against it and the independent pair checker repeats that check on the
extracted carrier. A mode mismatch must stop the build.

| Mode | Build flags | Behavior |
| --- | --- | --- |
| `shadow` | Define `NX769J_HFS_SHADOW=1` in the transport and kern_exec.c | Replay into memory with the existing session manifest. |
| `shadow-trial` | Same as shadow, also define `NX769J_HFS_SESSION_TRIAL=1` in kern_exec.c | Ask the native service to regenerate the manifest in isolation. |
| `shadow-ls` | Enable shadow and define `NX769J_HFS_PREBOOT=1` and `NX769J_HFS_LS_REBUILD=1` in kern_exec.c | Test an independently identified LaunchServices main store in the overlay. Supply private recovery metadata. |
| `persistent` | Omit both defines | Use the bounded physical Data transport. No automatic manifest migration. |
| `persistent-archive` | R273 only. Define `NX769J_HFS_PERSONA_ARCHIVE=1` in kern_exec.c and supply the private recovery header | Perform a single guarded archive before native registration. Refuse both-leaf and unverified states. |
| `persistent-ls` | Enable `NX769J_HFS_LS_ARCHIVE=1`, validated preboot and APPDIR without shadow. The alias view requires the dedicated R281 slot. | R280 used the original slot for the R274 store. R288 uses the second slot for the R281 store. Each migration is single-use. |

Check the linked transport for the shadow backend and the absence of
the physical write path before either isolated run. Only the trial can
rename the manifest in an overlay. Keep the original volume ID and reject
a different seed, a missing shadow transport or a mixed pair.
The isolated mount redirects sector writes to a bounded 1 GiB overlay.
The session trial requires that backend to be active. It moves persona.kb
to .nx769j-persona.kb exclusively in the overlay, leaving usersession.kb
in place. Native initialization runs on the private view. Reset discards
the view, including journal replay and all trial changes.

Check the registration records, the lookup results, first primary
container response, lsd exits and continuous desktop presentation.
After reset compare all six chunks, the full SHA-256 and journal positions
with the input. A successful rename alone does not qualify the trial.
R261 and R262 registered Personal but still returned INVALID_PERSONA.
Never use an overlay run as cold restart or
durability evidence. Preserve the existing OwnerData and historical tail.

## Completed R273 archive and R274 restart

R265 and subsequent isolated runs qualified the native registration path.
The independent R271 and R272 full snapshots agreed. The offline restore
rehearsal checked both guards and all six chunks. On the Mac a private
clone replayed the journal. Inspection confirmed the directory, the two
regular files, permissions and absence of security attributes. An exclusive
rename and two full syncs survived an independent remount of the clone.

The private header `Nx769jPersonaRecovery.h` is deliberately outside the
repository. It supplies `nx_recovery`, the original and session sizes and
the corresponding 32-byte SHA-256 values from the checked clone. Only the
migration translation unit uses it. Never reinstall the migration image on
the rebuilt store. The hook has no boot argument that enables a second move.
Run `python -B -m unittest scripts.test_nx769j_persona_migration` for the
mock vnode tests, including simultaneous close, sync and recheck failures.

The physical move used the same verified directory and an exclusive rename.
Both files remain on the volume. The archive matches the old manifest and
the new live file has one foreground Personal entry. The hook only read
`usersession.kb`. Subsequent device snapshots have the same bytes and mode
but a different file ID. Preserve that distinction in offline reports.
The R274 LUN0 journal replay covered offsets 2883584 to 5505024, matching
R273. Both private recovery copies passed the read-only filesystem check.
Two databases still require a tokenizer unavailable on the Mac. No full
power-loss or clean-shutdown qualification is implied by a CDC reset.

The previous `shadow-trial` images expect the saved name to be absent.
Keep them paired with their original snapshots. Use ordinary `shadow`
for isolated tests of the rebuilt store. Retain R255 RAMFS and R89 as
independent fallbacks. Never deploy the old R257 growth fixture on a live volume.

## Application registration and restart checks

The current check reads the 64-bit directory records of 52 staged bundles
and compares them to the returned file IDs. Safari's Info.plist must have
file ID `0x0fffffff000874fd`. The old low-32-bit observation was incomplete.
Check both WebKit paths and Cryptex stage 5 before attempting registration.
An existing preboot mount skeleton must have the expected root-owned
directories and exact child counts. Do not follow symlinks or cross mounts.

Use the same `--app-namespace` in image preparation, packaging and pair
verification. `bind` keeps the historical application union. `alias` requires
`NX769J_APFS_APP_ALIAS=1` for all APFS units and kern_exec.c, and the
matching full-width ID and APPDIR probes. Recompile the entire APFS
archive whenever the namespace changes. The mount and vnode operations
must agree on their structure layout. R283 predates the explicit layout
check. Keep that run as historical evidence.

R280 moved one file to its exclusive archive name after full readback
and a successful private restore exercise. It did not move the companion
or the icon layout. The native boot produced a new companion with the same
52 staged paths but a different hash and file ID. R281 retained that
companion and both archives. After a reset the replacement main store
no longer contained the 52 paths. Keep the R280 and R281 snapshots with
their individual receipts. A file-path count alone does not prove active
registration. Require the populated SpringBoard screen on an ordinary
boot as well as an offline comparison after journal replay.

NX789J commit `27f726f` exposes staged applications as same-volume names
before covering the Data mount in `userland/init.c`. Sheng commit `4c68819`
uses a read-only union and file-ID lookup in
`zzzz-sheng-ipados27-bringup.patch`. The union recovered the main registry
on R280 but lost the 52 staged paths on R281. R284 and R285 both recovered
the populated screen with the same-volume view in a volatile overlay.

The R281 comparison uses a separate `.nx769j-r281-` destination. It requires
the alias namespace and a successful dedicated volatile LS test. Put the approved
single-file ID, size and SHA-256 in the private `Nx769jLsRecovery.h` build
input. Do not ship a cache file in the boot image. A different file,
another main store, a short read or an occupied destination aborts the move.
The dedicated physical build also requires `NX769J_HFS_LS_ARCHIVE=1`,
`NX769J_LS_R281_SLOT=1`, D94 preboot, the full Safari ID and the application
directory check. Leave the shadow, session and persona macros undefined.
Use `--app-namespace alias --hfs-mode persistent-ls` only for the authorized
move of inode 39172 after full recovery and readback. The earlier archive
of inode 30721 stays in its original slot. Build and verify the ordinary
`--app-namespace alias --hfs-mode persistent` pair before installation.
Omit both migration macros and the private input from that pair. Compare
both archived inodes, the new main store, companion, layout, session,
personas and SQLite databases after journal recovery on independent copies.
Do not repeat the migration if a close, flush or post-move check fails.

R288 and the ordinary R289, R290 and R291b restarts retained the two archived
files byte for byte, including their file IDs. The live main store changed
from inode 43756 to 46886 to 50144 to 53739. Each contained all 52 staged paths.
The system refreshed the companion during R288 and kept the new 43754
copy on the three restarts. The icon layout stayed identical. Live persona
and session contents matched the pre-move baseline with metadata changes.
Personal 1000 registered on each boot. The ordinary startup checks cover
CDC resets. A clean shutdown and a controlled power loss remain untested.

| Run | Raw HFSX SHA-256 | SQLite OK / examined | Nonempty WAL OK / examined |
| --- | --- | --- | --- |
| R288 | `6b6f9e0e6fa5f9d8de92c1834093ea06c6573b50c149905ae8295599b6b679c2` | 245/247 | 122/124 |
| R289 | `40f0276860b5b69472766e5a7ef64085fd20aa7513ebc704d572d2a24fac53a0` | 245/247 | 115/117 |
| R290 | `9da9d438538d63e7e6c6ab43a070d532bb72dedd4f26a750a4a3cb049b86d128` | 244/246 | 115/117 |
| R291b | `2dd1a0dbd75747342a6f99bb33106c9f642929f236d3019bcc5c572517b3151e` | 244/246 | 115/117 |

Each raw capture had a pending journal. Independent clones replayed cleanly
and passed the filesystem check. Two SQLite checks required an unavailable
platform tokenizer. No all-database pass is claimed.

The R289 comparison rejected a divergent R281 copy in the macOS guest.
The local compressed streams and all raw chunks for R281, R284 and R285
still reconstructed the same 3 GiB digest. Two bytes differed in the old
guest compressed stream and the unpacked control differed by two bytes in
chunk 3. The cause is unknown. The rotation kept the difference report
and retired the two rejected image copies.
The replacement R285 transfer passed its own compressed and raw checks
before the comparison. Never substitute the rejected transfer as a source.

R283's first post-boot snapshot differed from R281 at 17 bytes. Two
additional full reads matched R281 and R282. Keep the discrepancy in the
record and never use that first read as recovery input. Before deletion,
the original gzip still matched the first snapshot receipt and showed
the 17-byte difference. The loose chunk had diverged by ten bytes from
that gzip. The rejected snapshot is excluded from both retained generations.

## Frozen R257 layout and recovery

The offline legacy reader now identifies the historical seed inside both
`boot-legacy64.img` and `boot-legacy64-epoch.img`. The two DBR members
match. The R257 survey, verification and rollback streams agree on the
guard and tail. The 52 overlay pages reconstruct the historical 4 GiB
stream with SHA-256
`f2a6bb04abf3b65d21464ba138acb251efe30dc5c38652a07d3724a789f4d9e0`.
This stream is separate from the APFS OwnerData volume at 20 GiB.
Use a new output directory only when saving compact evidence or explicitly
exporting a local image. The default operation only reads local files.

```sh
python -B tools/nx769j_hfs_legacy.py --boot-dir "$CARRIERS" --survey "$SURVEY" --rollback "$UPPER16" --out "$EVIDENCE"
python -B tools/nx769j_hfs_legacy.py --evidence "$EVIDENCE"
python -B -m unittest scripts.test_nx769j_hfs_legacy
```

The historical 4 GiB reconstruction passed a separate macOS
`fsck_apfs -n` at transaction 14. The read-only inventory found 49 files,
170 directories, one symbolic link and one entry with an ACL. The digest
was unchanged. These results apply only to the reconstructed historical
volume. The 4 GiB APFS OwnerData at 20 GiB is a separate store.

## R292 growth and partial survey

The R291b host copy was replayed, checked and grown to 16 GiB on macOS.
The pre-growth and post-growth inventories from that replay matched across
22,954 entries including 321 WAL files. All ten compressed regular files
decoded, two of type 15 and eight of type 16. A separate copy passed four
4 MiB write and readback probes above 3, 4 and 8 GiB and near the 16 GiB
end. The transferred gzip expanded to 17,179,869,184 bytes with SHA-256
`9bb0a32f5a86d759ae738ab77cc855f8731a320be9ac4c68df5e5ff0ecc38a33`.
This host image omits the two historical stores. It is unsuitable for
installation. Preserve the separate raw snapshots and their sidecars.

The later `r292-tail-study/survey-current` capture on 2026-12-26 finished
both reserved-range passes. All 18 chunks per pass matched the corresponding
R257 rollback bytes. Before, scan and verify checks matched the LUN0 GPT,
root header and volume headers. The free-space check stopped before the
14-chunk HFSX and APFS backup pass. There is no final `survey.json`.
The two reserved-area passes cannot qualify a new full rollback. Keep the
partial evidence and use a fresh directory for another acquisition.
Budget 25 GiB of raw reads plus scratch if there is no host compression.
The tool rechecks the whole upcoming pass and an additional 2 GiB margin.
Do not count expected compression as free space.

Use private directories. Preserve the original snapshots and the original
seed identity. The survey opens no port in planning or inspection mode.
The acquisition mode reads LUN0 from the paired 9008 device and leaves it
in EDL. Supply the unchanged HFSX snapshot from that same stop and the
independent APFS backup. Never reuse a previous output directory.

```sh
python -B tools/nx769j_hfs_survey.py
python -B tools/nx769j_hfs_survey.py --read-only "$SURVEY" --var-backup "$VAR" --owner-backup "$OWNER"
python -B tools/nx769j_hfs_survey.py --inspect-only "$SURVEY" --verify-overlay-pages
```

Use the verified decompressed 3 GiB HFSX file on macOS. The resize script
replays only the private copy and uses a separate copy for high allocations.
Transfer the verified output and report locally. Use absolute canonical
paths without links. The second command is specific to the frozen R257
fixture. Never pass a later live capture to that recovery tool.

```sh
sudo -n python3 -B scripts/resize-nx769j-hfs-clone.py --source "$RAW" --sha256 "$VAR_SHA" --out "$NEW_GROW" --size-gib 16
python -B scripts/recover-nx769j-data-clone.py --survey "$SURVEY" --var-backup "$VAR" --owner-backup "$OWNER" --output "$NEW_ROLLBACK" --report "$NEW_REPORT" --candidate "$NEW_GROW/data.raw" --candidate-sha256 "$GROW_SHA"
```

The original R257 command above requires the retired independent
`var-read/chunk-*` inputs. It cannot be replayed from the remaining
snapshot receipt. Never manufacture an independent read from a copy of
the rollback. The rotation independently checked the retained
`rollback-16-32.raw` against all 32 recorded chunk hashes and the aggregate
in `recovery-check.json`. It checked all 32 lower chunks against
`root-backup/snapshot.json`. These are checks of the historical image only.

With original inputs the recovery tool checks both GPTs, both identities, all original
chunks, the two reserved-area reads and the reconstructed upper 16 GiB.
Keep the original lower half separately. A newer boot changes the live
HFSX image. Refresh the backups before any layout change. The recovery
tool pins the R257 inputs and has no handset write mode.

The original host geometry test simulated 4194304 blocks without changing
the physical grant. The R315 profile above binds the actual transport and
BSD publication to the admitted volume. Use the corresponding profile
and receipts for each layout.

## Historical APFS provisioner

The following describes the earlier APFS path. Do not run its write mode
on this handset. No APFS provisioning is part of the Resident HFSX workflow.

`tools/nx769j_data_provision.py` owns the transaction that expands the R38
DBRDISK1 Data seed into its 4 GiB logical stream and can provision the pinned
window inside `unixnu`. The default mode performs no device access.

## Current input and target

| Item | Value |
| --- | --- |
| Encoded input | `D:\Unixnu-build\out\r38-data\data.dbr` |
| Input size | 24,244,464 bytes |
| Input SHA-256 | `630404bf839e01bbebd280a646e667194e57783cecd1cba2f38750d558e92cd9` |
| Logical size | 4,294,967,296 bytes |
| APFS Data UUID | `8B08A137-2902-40D5-8DC1-44B8F570ABB8` |
| LUN | 0 |
| Start LBA | 120856320 |
| Sector count | 1048576 |
| Sector size | 4096 bytes |
| Last LBA | 121904895 |

The tool reads the `[userdata]` table in `board.toml`. It requires the target
start to equal the reserved Data tail start and requires the target end to stay
inside the 32 GiB `unixnu` GPT entry.

## Host-only dry run

Run this before requesting a handset or EDL authorization.

```powershell
py -3 tools/nx769j_data_provision.py --dry-run `
  --output D:\Unixnu-build\out\r38-data\provision-dryrun
```

The dry run performs these checks:

1. It hashes the encoded DBR and rejects a mismatch.
2. It validates `DBRDISK1` version 1, page size, logical size, extent count,
   table bounds, logical ordering, alignment, payload bounds and trailing bytes.
3. It scans resident 4 KiB blocks for `APSB`, checks each matching APFS
   Fletcher-64 value, and requires the supplied UUID to carry the Data role.
4. It calculates the logical SHA-256 over resident extents and zero-filled gaps.
5. It writes `firehose/program.xml` and `firehose/readback.xml`.
6. It writes `plan.json`, `transaction.json` and `record.json` without opening a
   serial port or loading the Windows programmer.

The dry run does not create the 4 GiB `logical.img`. Execute mode materializes
that file only after all host validation passes.

## Guarded execution

Execution requires an explicit `--execute`. The default backup mode reads the
existing first and last Data sectors, stores both files, and records separate
and combined SHA-256 values before the program command.

```powershell
py -3 tools/nx769j_data_provision.py --execute --backup-mode required `
  --output D:\Unixnu-build\out\r38-data\provision-run01
```

The transaction requires exactly one `05c6:9008` interface with device `COM10`
and USB location `1-2.2`. It rechecks that identity after Firehose configure and
stops if the port moved. It reuses the validated Windows sequence from
`scripts/nx769j-9008-loop.py`:

1. `QSaharaServer.exe` uploads the pinned programmer.
2. `fh_loader.exe --configure` opens the UFS Firehose session.
3. With `--backup-mode required`, a program descriptor is converted to a read
   for sectors 120856320 and 121904895.
4. The full sparse logical image is programmed at LUN 0 start LBA 120856320.
5. A second program descriptor is converted to a 1,048,576-sector read.
6. The tool rejects an absent, short, stale or mismatched readback and records a
   successful transaction only after the full file SHA-256 matches.

The readback XML uses the program element plus `--convertprogram2read`. That is
the validated `fh_loader` interface. It does not use a separate parser or another
EDL transport.

`--backup-mode skip` is an explicit waiver for cases where no pre-write metadata
read is possible. The record marks that state clearly. The normal transaction
uses `required` and stops when either sector cannot be stored and hashed.

The tool never sends a reset or power command. A failure leaves the transaction
record and any completed backup files in place. The first/last-sector backup is
not a full rollback image and is not sufficient to restore prior Data contents.

## Transaction artifacts

| File | Meaning |
| --- | --- |
| `plan.json` | Input, geometry, safety gates and planned Windows commands |
| `transaction.json` | Continuously updated phase journal |
| `record.json` | Final dry-run or committed result |
| `logical.img` | Full 4 GiB stream, present only in execute mode or after explicit materialization |
| `firehose/program.xml` | LUN 0 program descriptor |
| `firehose/readback.xml` | LUN 0 read descriptor for `--convertprogram2read` |
| `metadata-backup.json` | First and last sector hashes when backup is required |
| `edl/` | QSahara, configure, backup, program and readback logs and images |

Every output directory must be new. This prevents a stale readback or XML file
from being accepted as part of a later transaction.

## Tests

Run the focused fault suite with:

```sh
python3 -m unittest -v scripts/test_nx769j_data_provision.py
```

The suite covers range escape, reordered or overlapping extents, input hash
mismatch, absent EDL, wrong EDL location, stale readback, readback hash mismatch,
the repository geometry, exact accepted EDL identity, XML bounds, and a small
logical-stream reconstruction.

The R38 host dry run recorded input SHA-256
`630404bf839e01bbebd280a646e667194e57783cecd1cba2f38750d558e92cd9`
and logical SHA-256
`734c293bc8b6548d0c1a0167264b4d45b998ebbf82e3e8ccbd3f1955ccad90fc`.
It found 13 extents and ten resident APFS superblock copies with UUID
`8B08A137-2902-40D5-8DC1-44B8F570ABB8` and role `0x40`. The final host
record is
`D:\Unixnu-build\out\r38-data\provision-dryrun-final\record.json`.
Its program XML SHA-256 is
`882e7b3bd2b896169084b9d0595498c1b36122844aacf5202a0c7ef14e995c94`
and its readback XML SHA-256 is
`6994b538888575ee10d6abc5fc954f66b1148519dc2cecae75319bda3cf3308e`.

No device write or readback was performed while adding this tool.
