# PID 1 cache verification on NX769J

## R374 first stages

The R93b firmware includes a second wait before the UniXNU selector.
In this Mu BdsDxe, BootOptionSupport is 0x12. The generic hotkey
event is null and the separate Volume Up boot manager application is
absent from both volumes. The default path stalls for three one-second
iterations. For the qualified split carrier, pass `--single-fv-menu` to
both the resident packager and the pair checker. Without the option,
both expect the original BDS.

The [board helper](../scripts/nx769j_bds.py) verifies the original
unsigned module and the Tiano tool. Only the null-event branch at RVA
0x6c14 advances directly to the existing decrement. The callbacks run
with 3, 2, 1 and 0. Event-backed waits are unchanged. The pre-menu
Volume Up recognition interval becomes shorter. The normal eight-second
selector and its six actions remain intact. The replacement file fits
the same 80,512-byte slot. Reject inconsistent keys, changed firmware,
another manager, a different selector or an unknown compressed module.

The isolated QEMU wait path ran for 3.000374 s before the change and
0.000101 s afterward. The menu fixture covered 13 cases including a key
at 7.9 s. On R374 all 61 file offsets matched the control. Only BdsDxe
and the candidate-specific loader binding differed. The following phone
measurements include the independent menu.

| Stage in seconds | R367–R372 median | R374 |
| --- | ---: | ---: |
| DXE to FV | 11.315146 | 8.318159 |
| First XNU timestamp | 31.708316 | 28.675720 |
| Data stage 4 | 34.428587 | 31.407443 |
| SpringBoard activation | 47.683773 | 44.136865 |
| First GOP copy | 51.621810 | 47.958916 |
| First positive PRESENT | 53.800754 | 50.679583 |

R374 also selected an A720 clock step after Data mounted. The
2.996987 s DXE reduction precedes that change. The later timestamps
include scheduling and clock effects. The [IRQ incident](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#r374-startup-fault)
prevents a desktop startup or motion claim. The restored R370 image
uses the original BDS.

```sh
NX769J_BDS_SOURCE="$OUT/r370-clean" python3 -B -m unittest scripts.test_nx769j_bds
```

## R367 compressed cache reads

On the handset R367, R368 and R369 each processed 5,633 full chunks
across 39 files. The R369 read sum was 8.745 s and the overlapping
hash work was 5.144 s, including 5.095 s already covered by reads.
The two-slot host variant remained out of these images.

The R365 handset recorded 5,633 full chunks across 39 files. The
8.803 s read sum overlapped 5.093 s of the 5.139 s of signature work.
The last file, `dyld_shared_cache_arm64e.77.dyldlinkedit`, took
1.754 s for its 645 full chunks. Its type 14 resource fork contains
10,350 pieces. A separate scheduling trial issued 14,850 more helper
requests without a measured benefit. R367 keeps the original worker
policy and removes a copy in the compressed path.

Under `NX769J_CS_DIRECT_READ=1`, the [vnode reader](../package/storage/Nx769jApfsCsDirect.patch)
can give the decoder the unpublished 1 MiB destination of the original
PID 1 scan. Require a prepared LZBITMAP resource fork, a complete piece
index, matching inode and logical size, no active read-ahead fill, a
whole aligned chunk and the same authenticated system iovec. A cold,
ineligible or tail read uses the buffered path. The compressed path
never borrows a [verification workspace](../package/storage/Nx769jApfsCsScratch.patch).
The normal credential, per-page root verification, decode-size check,
residual, join and code-signature paths remain in place.

The private `ufs-r366-queue` comparison matched 5,633 full chunks against
independent files. Both sides made 20,606 physical range requests,
1,323,941 verified page checks and 19,800 scratch loans. Direct chunks
increased from 4,950 to 5,594. The 644 additional chunks saved 644 MiB
of final copying. Injecting a malformed length at each of 16 piece
positions gave EIO, a full residual and a successful subsequent read.
The comparison excludes 38 short tails and the UBC signing worker.
Eight alternating host pairs saved a median 25.241 ms for the compressed
file. This does not predict the hardware boot time.

Build APFS from NX789J `2399474b` before the private kernel objects.
Check the two patch digests in `logs/apfs.json` and the paired
`nx769j_cs_borrow` import. R367 linked archive `dd5f1717907a` and
kept ShengUfs `c884c6858902`. On a new capture check the 645-chunk
CSPIPE row and the CSSCRATCH counts together. The host comparison
reached `direct=5120 offered=4950 loans=19800 faults=0`. Compare
PID 1 check to mapping against the R365 interval 10.169–10.370 s.

### Entry timing

R366 and R367 use entry `6126438492b9`. Clang unrolls the aligned
32-byte CRC loop four times. The initial byte alignment, tail lengths,
kernel prefix, relocation and eight-second menu remain unchanged.
The private `ufs-r365-study` checked 12,288 split vectors and seven
entry cases with the saved R365 payload. R367 also passed a separate
replay of its own shifted gzip pair. The R365 count to entry already
included 13.779 s. Its 11.314 s DXE-to-FV interval includes the menu.
Neither interval is a measurement of UFS throughput.

## SystemOS to the physical HFSX request

The R356 device clock reached the first timed XNU row 189,843 µs earlier
than the R355 restart. The HFSX request arrived 663,796 µs later.
The interval between the two markers below grew by **867,017 µs**.
The intervening slider message comes from a different worker.

| Capture | First XNU (s) | SystemOS system mount (s) | HFSX request (s) | Between markers (ms) | Request to mounted (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| R355 mainline | 31.982081 | 34.612809 | 34.901809 | 289.000 | 26.354 |
| R355 restart | 31.934280 | 34.579232 | 34.868122 | 288.890 | 3.434 |
| R356 private | 31.744437 | 34.376011 | 35.531918 | 1,155.907 | 11.302 |
| R357 alias | 31.654702 | 34.290450 | 34.398365 | 107.915 | 26.516 |
| R358 queue | 31.844239 | 34.460893 | 35.378055 | 917.162 | 27.977 |
| R359 rate | 31.756259 | 33.976907 | 34.084920 | 108.013 | 8.774 |
| R360 packet | 31.782927 | 33.998438 | 34.106453 | 108.015 | 8.810 |
| R361 scratch | 31.696138 | 33.906695 | 34.014571 | 107.876 | 8.991 |
| R362 free | 31.735922 | 33.945341 | 34.053412 | 108.071 | 8.835 |
| R364 slices, journal replay | 31.709392 | 33.924879 | 34.032775 | 107.896 | 72.351 |
| R365 ranges | 31.667479 | 33.877812 | 33.985854 | 108.042 | 9.341 |

Read the timestamped rows of `handset-cdc/cdc.raw` under
`D:/Unixnu-build/out/{r355-main,r355-cadence,r356-private}`.
The kernel digests start with `d055a9dfeb54` on both R355 runs and
`25275a2477ca` on R356. The corresponding CDC digests start with
`e918101daa93`, `e57ec80581cb` and `e491995a137c`. From UFS layout
acceptance to the HFSX JIB row the same three captures took 556.789,
556.688 and 557.073 ms. Both durations between the SystemOS and HFSX
markers occurred before the mainline merge. R346 took 1,155.596 and
1,155.510 ms, R348 took 287.694 and 287.608 ms and R352 took 1,158.556 ms.

In the resolved 24A446 XNU tree, `native_owner_cache_prepare` in
`bsd/kern/kern_exec.c` rechecks the original read-only root after
`NX769J SystemOS system mount=1`. It calls `native_owner_publish_boot_manifest`
in `iokit/bsddev/IOKitBSDInit.cpp` before `native_owner_data_prepare`
can reach `NX769J HFSX request`. The publisher computes SHA-384 over
two already resident [root envelopes](../package/storage/Nx769jResidentRoot.cpp),
combines the digests in OS and SystemOS order and checks the published
value. The inputs contain 79,872,544 and 47,055,392 bytes, including
each 544-byte signed header. The linked R356 provider selects
`_ccsha384_ltc_di` and `_cc14_ccsha512_ltc_compress`. There is no explicit
delay in this sequence. The captures do not time the two digests
individually or identify the CPU doing this work.

### Optional manifest measurement and hardware SHA-384

Set `NX769J_MANIFEST_SHA384=1` when rebuilding the 24A446 arm64e Resident
[ShengUfs archive](../scripts/build-nx769j-sheng-ufs.py). Omit the flag
for the original provider path. The [adapter](../package/storage/Nx769jManifestSha384.inc)
uses the pinned corecrypto SHA-512 compression function for complete
16 KiB chunks of SHA-384 input. Each call checks the executing CPU
while preemption is disabled and interrupts remain enabled. The first
chunk on each CPU must match the normal provider at the same prefix.
The provider always handles the 544-byte tail and finalization.
An ineligible CPU, unavailable context or mismatch restarts that entire
envelope through the original provider. Neither the signed root checks
nor the per-page verifier, storage geometry or deadlines change.

For both `NX769J MANIFEST` rows, check the ordered volumes 0 and 1,
the byte counts above, `sha512=1`, equal nonzero `seen` and `checked` CPU
masks and `failed=0` before crediting acceleration. A zero `sha512`
means the original provider computed the result. Compare the sum of
`us` to the elapsed SystemOS-to-request interval. `peak_us` is the
largest single guarded update, including interrupt time. Continue
checking the HFSX journal, Data stage 4 and normal storage shutdown.

The [host test](../scripts/test_nx769j_root_manifest.py) compares
synthetic data at both input lengths with OpenSSL. It exercises CPU
migration, loss of instruction support, an incorrect result and full
fallback. The separate QEMU `-cpu max` test executed the archive's
arm64e object on 66 inputs and preserved all 32 SIMD registers.
The object text SHA-256 was
`6fd0fbb5b237921c1ea7b1318cf884487f9d157b0f4159d36a7c17da16e9f540`.
In `r357-alias` the handset selected the accelerated path twice. Both
rows read `sha512=1 seen=4 checked=4 failed=0`. The first envelope
took 67,789 µs and the second 39,919 µs. The peak guarded intervals
were 36 and 35 µs. Their sum of 107,708 µs accounts for all but 207 µs
of the gap between publishing SystemOS and requesting HFSX. Relative
to R356 this gap decreased by 1,047,992 µs. CPU selection on earlier
boots was not measured.

R358 used `sha512=1 seen=1 checked=1 failed=0` on both envelopes.
The operation took 576,850 and 339,912 µs on logical CPU0, the A520.
The R357 mask 4 identified logical CPU2, an A720. The EPSS report
followed both checks. These samples cannot determine the transient
frequencies or isolate the effect of processor selection.

### Optional APFS helper for the SHA-384 envelopes

Set `NX769J_MANIFEST_HELPER=1` with `NX769J_MANIFEST_SHA384=1` and
`NX769J_CS_POOL=1`. Only PID 1 on logical CPU0 can offer work to the
[existing pool](../package/storage/Nx769jBootPool.inc). The adapter checks
the seven-CPU topology, boot CPU, interrupt state, preemption and wait
eligibility. It leaves thread bindings and frequency requests unchanged.

PID 1 can start immediately. An A720 or X4 helper with matching MIDR and
MPIDR can take over until PID 1 has checked its first 16 KiB prefix.
Each worker can start once even if assigned both pool items. The winner
hashes the complete envelope from byte zero. The pool joins all workers
before returning. A failed self-check or pool error restarts the complete
hash through the original provider.

Read `NX769J MHELP` alongside `MANIFEST`. `cpu`, `aff` and `part` show the
caller and helper at admission. CPU `-1` means no usable sample.
`owner=helper` with `early` or `prefix` confirms a handoff. A `late` helper
leaves the work with the caller. `owner=provider` records a full software
fallback. Use `MANIFEST seen` for the actual CPUs of the selected updates.

R359 ran both checks on logical CPU1 at affinity 0x200. The caller
was already an A720 and took 67,777 and 39,940 µs. R360 recorded the
first helper handoff. The A520 at affinity 0x000 offered volume 0
to the A720 at 0x200. The row reported `owner=helper reason=prefix`,
`seen=2 checked=2 failed=0` and 67,816 µs. The caller for volume 1 was
an A720 at 0x300 and took 40,077 µs. Both boots published SystemOS
and mounted the physical HFSX with the expected free block count.
Physical CPU1 at 0x100 remains the independent observer.

## Optional paired reads before root publication

The 24A446 arm64e Resident build loads two signed hash tables before
publishing either disk. This happens earlier than the SHA-384 measurement
above. The [builder](../scripts/build-nx769j-sheng-ufs.py) applies the
[table patch](../package/storage/Nx769jRootTablePair.patch) to a private
copy only with `NX769J_ROOT_TABLE_PAIR=1`. Omit it or use `0` for serial
loading. Both builds can keep paired file reads and page verification.

Use the resolved Resident environment with `XNU_RESIDENT_IO=1` and
`NX769J_UFS_ROOT_PAIR=1` in the UFS and display builds. Use the board
script and a fresh output directory. The replay uses Linux host tools.

```sh
out=$(mktemp -d)
NX769J_ROOT_TABLE_PAIR=1 python3 -B "$DEVICE/scripts/build-nx769j-sheng-ufs.py" \
    --tree "$TREE" --output "$out/ufs/libShengUfs.a"
PATH="/usr/bin:/bin:$PATH" NX769J_ROOT_TREE="$TREE" \
    python3 -B "$DEVICE/scripts/test_nx769j_root_tables.py" -v
```

Each pair covers two adjacent 128 KiB reads within one table. A refused
reservation leaves the rest of that table on the serial path. Any failure
after reservation aborts publication. The transport retains its private
DMA slots, tag checks and timeout quarantine. Both complete tables must
pass `vr_open`, image size and UUID checks before publication.

Check both `NX769J ROOTTABLE` rows. With no reservation refusals, expect
`serial=0` and the counts below. The short tail always uses single commands.
`read_us` covers loading and `verify_us` covers authentication and identity.

| Volume | Table bytes | Pairs | Singles | READ(10) commands |
| --- | ---: | ---: | ---: | ---: |
| 0 OS | 79,872,000 | 304 | 2 | 610 |
| 1 SystemOS | 47,054,848 | 179 | 1 | 359 |

The [host replay](../package/tests/Nx769jRootTables.cpp) used the R357
settings, ShengUfs `31f953f4` and VerifiedRoot `974f043d`. All 13 table
and six stop cases passed ASan and UBSan. Full pairing took 486 disk lock
acquisitions for the same 969 commands. R358 reported both expected
counts with `serial=0`. OS table reading took 38,018 µs and verification
286,177 µs. SystemOS took 22,297 and 168,652 µs. The original `vr_open`
still authenticated both complete byte sequences.
The [shutdown](NX769J-ORDERLY-EDL.md) budget stays at five seconds.
At 4,999 ms the simulated FUA write completed in time. At 5,000 ms and
after 5,146.75 ms of retries the manager reported dirty even though the
transport drained. A stalled read or write retained its outstanding slot
and blocked persistence eligibility.

### Optional SHA-256 for the two resident tables

| Session | OS table read / verify (µs) | SystemOS read / verify (µs) | Total verification (µs) |
| --- | ---: | ---: | ---: |
| R358 | 38,018 / 286,177 | 22,297 / 168,652 | 454,829 |
| R359 | 38,632 / 36,334 | 22,175 / 21,531 | 57,865 |
| R360 | 39,313 / 36,316 | 22,161 / 21,501 | 57,817 |

All three boots retained 304 and 179 pairs and three single reads.
Both R359 and R360 reported `sha256=1 seen=2 checked=2 failed=0` and
`hash_ok=1` on both volumes. The later volume publication and Data
mount also succeeded. These times cover the signed root tables only.

Set `NX769J_TABLE_SHA256=1` with `NX769J_RESIDENT_SHA2=1` and
`NX769J_CS_PIPELINE=1` when rebuilding arm64e 24A446 Resident storage.
This option works with either read mode. The default keeps the original
provider. On R358 corecrypto finished initialization at 32.147385 s,
before UFS accepted the layout at 33.817042 s. The protocol stage also
checks both signed headers before the service stage opens the tables.

The [adapter](../package/storage/Nx769jTableSha256.inc) changes the
SHA-256 callback only for the two `vr_open` calls. It checks the exact
resident address after the 544-byte header, table length and image size.
The 395-byte key and 160-byte header still use the original SHA-256
provider. The original RSA callback verifies each signature. The standard
`vr_open` comparison rejects an incorrect table digest before publication.

The kernel compressor processes 4,875 and 2,872 consecutive 16 KiB
chunks. Each CPU's first update must match the normal provider from
the same prefix. A failed check or unavailable instruction restarts the
entire table through the original callback. The provider initializes
and finalizes each stream. No digest survives the call.

For each `NX769J TABLESHA` row require the table length above, `sha256=1`,
equal nonzero `seen` and `checked` masks and `failed=0` to count acceleration.
`hash_ok=1` reports digest completion. Check both `ROOTTABLE` rows and
the verified mounts separately. `us` measures the table hash within
`verify_us`. `peak_us` covers one guarded update including interrupt time.

The [host replay](../scripts/test_nx769j_table_sha256.py) uses the selected
VerifiedRoot implementation, temporary signatures and unaligned tables.
All 17 publication cases and two unrelated hashes passed ASan and UBSan.
They cover migration, failed first updates, full fallback, provider errors,
bad signatures and changed bytes at both ends of the table set.

```sh
PATH="/usr/bin:/bin:$PATH" NX769J_ROOT_TREE="$TREE" \
    CXXFLAGS="-fsanitize=address,undefined -fno-sanitize-recover=all" \
    python3 -B scripts/test_nx769j_table_sha256.py -v
```

## Direct reads into the PID 1 signature buffer

The [APFS change](../package/storage/Nx769jApfsCsDirect.patch) removes
one 1 MiB copy for each eligible shared-cache read. R351 and R352 spent
10.566 and 10.563 seconds reading 5,633 full chunks respectively. The
corresponding pipeline times were 10.691 and 10.686 seconds. These are
the full-chunk totals in the saved `cspipe_before_map` records. R352's
overall startup report was incomplete. Neither run used direct reads.

Set `NX769J_CS_DIRECT_READ=1` for both the Resident BSD objects and APFS.
The [builder](../scripts/build-nx769j-resident-apfs.py) requires arm64e
24A446, APFS aliases, four-way boot reads, paired UFS and root verification,
accelerated SHA2, the CS pool and the signature pipeline. The default is
off. Rebuild `ubc_subr.o` and `libNX769JApfs.a` together. The UBC object
imports `_nx769j_apfs_cs_read` and the APFS archive defines it.

The [pipeline](../patches/xnu-12377/nx769j-resident-cs-pipeline.patch)
still enters `vn_rdwr` with `UIO_SYSSPACE`, `IO_NOCACHE` and the original
credentials. Only the submitting thread can lend its private buffer for
the matching vnode, offset and single aligned iovec. APFS must already
know that the complete range belongs to an uncompressed file. Cold,
contended, nested and ineligible reads keep the mount buffer and
`uiomove`. A direct read advances the iovec by the actual completed bytes.
The grant ends when the call returns. An error or remaining residual
rejects the chunk before the signature worker can use it.

The controller still owns its DMA slots. Each paired read retains two
independent 128 KiB verification buffers. Every 4 KiB root check, signed
16 KiB slot check, derived 4 KiB hash and worker join remains in place.
The first complete direct read and every 1,024th print
`NX769J CSDIRECT chunks=` after releasing the grant. This counts completed
transfers. Check the separate CS and root results for verification errors.

### Physical direct reads since R353

All seven captures contain 39 CSPAR reports, 5,671 completed requests,
5,928,321,024 bytes, zero cancellations and zero errors before mapping.
CSPIPE covers 5,633 full chunks and 5,594 reads ahead. CSDIRECT logged
at least 4,096 grants. Short tails and fallback reads remain eligible
for ordinary verification. The two totals represent different sets.

| Session | Read sum (s) | Pipeline sum (s) | Data stage 4 (s) | SpringBoard (s) | Positive PRESENT (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| R353 before IRQ fault | 10.085716 | 10.202931 | 35.370571 | 49.931014 | 54.071039 |
| R354 native replay | 10.117155 | 10.234022 | 35.236489 | 49.902511 | 53.924296 |
| R355 mainline | 10.004314 | 10.118918 | 35.364680 | 49.962043 | 53.979998 |
| R355 restart | 10.042473 | 10.157131 | 35.259594 | 49.805331 | 53.936043 |
| R356 private | 9.991563 | 10.106556 | 35.966964 | 50.633915 | 63.841207 |
| R357 alias | 10.025571 | 10.141764 | 34.790431 | 49.227627 | 54.045546 |
| R358 queue | 10.000522 | 10.115572 | 35.644792 | 50.193585 | 63.986392 |
| R359 rate | 10.080679 | 10.198175 | 34.603484 | 48.861219 | 53.858787 |
| R360 packet | 10.034584 | 10.151684 | 34.708926 | 49.064871 | 53.840033 |
| R361 scratch | 8.782586 | 8.910974 | 34.423801 | 47.646724 | 53.796425 |
| R362 free | 8.817644 | 8.944093 | 34.470767 | 47.765143 | 53.733212 |
| R364 slices, journal replay | 8.852698 | 8.976465 | 34.716887 | 48.164381 | 53.763325 |
| R365 ranges | 8.802873 | 8.924694 | 34.494548 | 47.909190 | 53.761794 |
| R367 fork | 8.789065 | 8.910692 | 34.390910 | 47.663483 | 53.802255 |
| R368 table | 8.767490 | 8.887603 | 34.437377 | 47.854502 | 53.855591 |
| R369 edges | 8.744622 | 8.868247 | 34.579976 | 48.073486 | 53.801533 |
| R370 clean | 8.781539 | 8.904957 | 34.566903 | 47.628487 | 53.799974 |
| R371 writers | 8.741378 | 8.864868 | 34.345774 | 47.636010 | 53.731373 |
| R372 front | 8.786561 | 8.906958 | 34.419797 | 47.704063 | 53.773566 |

R360 activated SpringBoard twice. The first PID aborted at 70.971820 s.
The first copy at 52.386417 s predates that failure. R360 has no motion
comparison.

The periodic positive PRESENT report can lag the first copy. R356
copied at 54.589903 s, R357 at 53.101886 s. Compare matching milestones.

Use `nx769j_startup_timing.py` on the original CDC files. The R353
capture has a later fatal fault. R354 includes native journal replay.
The R355 restart reached the board entry at 13.733392 s, DXE at
20.290820 s and the resident call at 31.602860 s. The last interval
includes the boot menu. The loader spent 298,319 us before CPU1.
First XNU output appeared at 31.934280 s. Overlapping signature worker
time must stay separate from elapsed startup time.

### Host evidence

The [host replay](../scripts/test_nx769j_apfs_cs_direct.py) compared the
125 full chunks of the 24A446 `.01` subcache with a separately extracted
reference. All 131,072,000 bytes matched across 500 quarters. One cold
read used the mount buffer and 124 skipped the final copy. Synthetic
cases covered short reads, denied access, failed transfers, nested and
concurrent callers, and cleanup. The volume test uses a host file and
dispatches the four quarters in reverse order. It excludes the tail and
signature and cannot measure handset UFS performance.

```sh
NX769J_SYSTEM_OS="$SYSTEM_OS" NX769J_VERIFY_DYLD="$DYLD01" \
  python3 -B -m unittest -v scripts.test_nx769j_apfs_cs_direct
```

### Optional scratch reuse during direct signature reads

On R361, the direct counter reached 4,096 offers and 16,384 loans with
zero reported faults. This periodic sample leaves the final count open.
The 39 scans completed all 5,633 full chunks and 5,594 lookaheads with no
cancellations or errors. The wall sum decreased by 1.241 s from R360.
R361 again used an A720 helper for the first envelope. The 57,757 µs of
root table verification precede signature scanning.

Set `NX769J_CS_SCRATCH=1` when rebuilding both APFS and ShengUfs with
the existing 24A446 direct read settings. The default is off. Check
`NX769J_CS_SCRATCH` and both `cs_scratch_inputs` digests in `apfs.json`.
The storage build checks the archive digest and the matching imports.

After the direct buffer check, APFS still owns an idle 1 MiB mount
buffer. The [four-way read](../package/storage/Nx769jApfsCsScratch.patch)
can lend one 256 KiB quarter to each synchronous strategy call. The
[owner](../package/storage/Nx769jCsScratch.inc) matches the generation,
thread, item, offset and both pointers. The controller keeps its own DMA
slots. Both halves must pass their page checks before copying to the
destination. Each worker clears its loan before returning. A missed
return fails the request and the owner clears its buffer after the join.
Ordinary reads keep the existing 512 KiB idle pool.

The private `cspipe-r359-study/summary.json` replay compared 5,633 full
chunks with the extracted subcaches. All 4,988 plain chunks consisted
of contiguous quarters. The first read of each of 38 plain files used
the mount buffer. The compressed file accounted for another 645 buffered
reads. The two ASan and UBSan runs verified 1,323,941 root pages each
and made the same APFS data requests. With 19,800 loans the number of
128 KiB scratch allocations fell from 20,532 to 758. These host counts
exclude the 38 tails and do not measure handset latency.

Run the [ownership tests](../scripts/test_nx769j_cs_scratch.py) with
`NX769J_ROOT_TREE` set to the resolved tree. On a device compare the
`CSPIPE` read and wall sums with the same signed ranges. Each sampled
`NX769J CSSCRATCH` row must have `faults=0`, `offered <= direct` and
`loans <= 4 * offered`. Retain the original root and signature checks.

## SpringBoard and LaunchServices timing on 24A446

R347 used temporary LaunchServices stores. Its activation and first
poster lookup occurred at 51.864459 and 101.671168 s. The R346 physical
pair retained the existing stores. It reached the same markers at
51.598102 and 54.945675 s. The two successful swaps occurred at
53.347568 and 53.368213 s on R346. These observations follow the
original comparison below and do not measure Home rendering.

R348 preserved the two old stores and both expired cache directories
on disk. The first poster lookup followed activation by 50.630702 s
on the repair boot and 3.319349 s on its first ordinary restart.
The two DXE-to-FV intervals independently changed from 11.313741 to
5.404550 s. Both boots used the same kernel and menu. Preserve that
distinction when comparing time since reset.

Across 17 closed boots, the median interval from SpringBoard activation to
its first poster file-class observation was **5.183492 s** in 11 runs
that kept the saved LaunchServices stores and **50.015261 s** in six
that moved both aside in RAM. The largest difference occurred before
the first two successful `lsd` swaps. In the six runs with moved stores,
the second swap preceded the SpringBoard observation by 130.397–158.916 ms.

### Capture comparison

All times use the device clock. The first four time columns are seconds
since boot. The final two columns measure elapsed time to the first
`CLASS poster` row. The kernel column gives the SHA-256 prefix of the
candidate `kernel.macho`.

| Run | Kernel | LS stores | Activation (s) | Swap 1 (s) | Swap 2 (s) | Class (s) | From activation (s) | From swap 2 (ms) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `r320-clutch` | `8271bddd5e49` | Kept | 111.529506 | 116.804968 | 116.818479 | 116.937410 | 5.407904 | 118.931 |
| `r322-fresh` | `245bfb303aff` | Kept | 111.233229 | 116.475696 | 116.503785 | 116.605000 | 5.371771 | 101.215 |
| `r323-runs` | `f797f9893230` | Kept | 111.620739 | 116.712785 | 116.725014 | 116.850555 | 5.229816 | 125.541 |
| `r324-pipe` | `883b572777f3` | Kept | 85.308901 | 90.588395 | 90.604854 | 90.717793 | 5.408892 | 112.939 |
| `r326-demand` | `5e494a243af6` | Kept | 86.403141 | 91.460761 | 91.472357 | 91.586633 | 5.183492 | 114.276 |
| `r328-aperture` | `09838c89c3de` | Kept | 85.923927 | 91.082762 | 91.089919 | 91.217788 | 5.293861 | 127.869 |
| `r329-efi` | `09838c89c3de` | Kept | 86.123022 | 91.139186 | 91.151516 | 91.276543 | 5.153521 | 125.027 |
| `r331-sha2` | `16c6efc0d772` | Kept | 53.811579 | 58.710396 | 58.729835 | 58.836418 | 5.024839 | 106.583 |
| `r332-orderly` | `f4cb31bbd127` | Kept | 53.926533 | 58.980898 | 58.990205 | 59.104570 | 5.178037 | 114.365 |
| `r334-park` | `f16f839dd731` | Kept | 52.929708 | 57.675364 | 57.695237 | 57.803838 | 4.874130 | 108.601 |
| `r336-lsfs` | `46ca3a1c9a50` | Moved | 54.428412 | 104.438125 | 104.439503 | 104.573651 | 50.145239 | 134.148 |
| `r337-wfi` | `c6e90e7b073c` | Moved | 54.343380 | 103.554273 | 103.555565 | 103.689913 | 49.346533 | 134.348 |
| `r338-grow` | `ae7eff5fadf4` | Kept | 52.867969 | 54.684534 | 54.686294 | 56.222837 | 3.354868 | 1536.543 |
| `r339-pair` | `de9de951c9a6` | Moved | 51.376640 | 102.186740 | 102.188630 | 102.319027 | 50.942387 | 130.397 |
| `r341-alloc` | `17d3875bd1d3` | Moved | 51.462677 | 101.204879 | 101.205603 | 101.347960 | 49.885283 | 142.357 |
| `r342-pack` | `03dd1354225a` | Moved | 52.106835 | 101.788994 | 101.790148 | 101.949064 | 49.842229 | 158.916 |
| `r343-widget` | `913f52453d2a` | Moved | 52.683683 | 103.026407 | 103.027199 | 103.159891 | 50.476208 | 132.692 |

For each run, check the length of `handset-cdc/cdc.raw` against
`handset-cdc/record.json`. Use the [startup decoder](../scripts/nx769j_startup_timing.py)
to split the console stream. Use only timestamped lines and exclude
echoes and the separate shutdown stream. Each main stream had one boot
lease and no reported drops.

1. Match the first `NX769J SpringBoard activation` to the timed
   `stages.springboard` entry in `logs/startup.json`.
2. Take the first two successful `NX769J VAR proc=lsd` rows with
   `sc=488 op=2 errno=0` from the same daemon instance. These are
   `renameatx_np` calls with `RENAME_SWAP` in `bsd/kern/syscalls.master`
   and `bsd/sys/stdio.h`. The [observer](../patches/xnu-12377/nx769j-resident-var-trace.patch)
   records return times and flags. It omits paths. All 11 retained-store
   runs had a third swap after the first class row.
3. Match the first `NX769J CLASS poster client=1` to the same
   SpringBoard process. In `bsd/vfs/kpi_vfs.c`, `nx769j_poster_class`
   assigns client 1 to SpringBoard and client 0 to PosterBoard.
   The marker records a file-class lookup. It cannot establish the
   first Home frame, a blocked thread or a display stall.
4. Require `NX769J WIDGET LS ready=1 apps=0 moved=2 status=0`
   for the moved group. The other 11 kernels lack that trial marker.
   The [two-store helper](../package/storage/Nx769jWidgetLsShadow.inc)
   runs before launchd. These early moves are separate from the later
   swaps made by `lsd`.

### What the comparison supports

R338 and R339 both used root identity mode 1, application aliases and a
16 GiB shadow. R338 kept the stores and reached the class observation
in 3.354868 s. R339 moved both and took 50.942387 s. Kernel, I/O and
other inputs also differed. The timing makes repeated registration
work a priority for investigation. It cannot identify the files that
`lsd` swapped or assign the entire delay to one function.

In R343 the first GOP copy at 55.904393 s occurred during this interval.
SpringBoard IOKit records bracketed a separate 47.723740 s gap from
55.642650 s through 103.366390 s. The
[KonaSynthesizer exit](NX769J-BIOMED.md#report-triggers-and-shutdown)
came later at 108.955674 s. Its preference lookup stack cannot identify
the cause of the earlier gap.

### Calendar and registration choices

No run in this set combined mode 1, both original stores and isolation
of just the expired Calendar directories. [R322](NX769J-CALENDAR-REFRESH.md#what-r322-established)
moved those directories without mode 1 and showed a placeholder.
[R338](NX769J-WIDGET-LSFS.md#r337-and-r338-home-observations) used mode 1
and retained both stores and the old Calendar cache. Its labels and
date stayed stale. [R343](NX769J-WIDGET-LSFS.md#r343-expired-calendar-cache)
moved both stores before moving the two Calendar directories.

The R343 [combined path](../patches/xnu-12377/nx769j-resident-widget-refresh.patch)
runs only after both stores moved. The [Calendar helper](../package/storage/Nx769jCalendarCache.inc)
then requires both saved names and empty original names. The standalone
R322 path excludes the grown shadow. The [reader build](../scripts/build-nx769j-hfs-reader.py)
and [image verifier](../scripts/build-nx769j-resident-image.py) enforce
these combinations. A boot argument alone cannot isolate the Calendar
step on the R343 kernel. A separate comparison would need to verify
both originals in place, preserve the registration data and check the
Calendar date and labels as well as startup time.

## R344 parallel page verification

Select `NX769J_ROOT_VERIFY_PAIR=1` with paired reads, accelerated SHA2,
the pooled cache pipeline and the 24A446 arm64e Resident target.
Each eligible 256 KiB PID 1 request starts verification only after both
DMA completions and release of the disk lock. Two independent 32-page
checks run on the pinned NX789J APFS pool. The initiating thread can
execute both checks alone. No bytes are copied into the caller until
both halves have joined and succeeded. An error on both halves reports
the lowest failed block. Ordinary I/O, masked interrupts and other
processes retain serial verification.

| Build | PID 1 check to map, s | Reads of 5,633 full chunks, s | Pairs with helper | Verification overlap, ms |
| --- | --- | --- | --- | --- |
| R343 | 12.285–12.431 | 10.862 | Disabled | Unmeasured |
| R344 | 11.827–12.014 | 10.477 | 4,664 / 6,078 | 873 |
| R345 | 11.924–12.124 | 10.552 | 4,636 / 6,031 | 878 |
| R347 | 11.873–12.062 | 10.510 | 4,581 / 6,154 | 867 |
| R346 physical | 11.939–12.157 | 10.583 | 4,645 / 6,089 | 881 |
| R346 second mount | 11.957–12.164 | 10.572 | 4,657 / 6,097 | 878 |
| R348 repair | 11.946–12.160 | 10.576 | 4,601 / 6,177 | 871 |
| R348 second mount | 11.965–12.129 | 10.572 | 4,619 / 6,134 | 874 |
| R349 ordinary | 11.917–12.001 | 10.566 | 4,609 / 6,058 | 871 |
| R350b ordinary | 11.888–11.921 | 10.543 | 4,459 / 6,201 | 841 |

The overlap sums common time inside two workers on the same request.
It can include preemption. Other startup changes prevent attribution of
the full time difference. R344 later failed during shutdown. R345 hit a
scheduler ticket timeout after the third direct latch.

Use the private tree and pinned NX789J source for
[the host replay](../scripts/test_nx769j_root_verify_pair.py).
It covers nested callers, a pool with no helpers, all 64 page failures,
two failed pages in reverse order and interrupted dispatch.

## R339 paired verified reads

Set `NX769J_UFS_ROOT_PAIR=1` for the Resident UFS and display builds
together. The display archive contains the serialized BSD transport.
An eligible 256 KiB read takes two independent 128 KiB CPU buffers from
the same bounded pool. No caller buffer becomes a DMA target. When both
ordinary slots can be reserved without waiting, each request uses a
separate catalog READ(10) and its own tag, response and deadline. The
last slot stays available for panic I/O. An unavailable slot or scratch
buffer selects the existing serial path before either doorbell.

The controller owner collects every issued command. A fatal completion
or an expired deadline quarantines the affected DMA slot. A permanent
error in either response also prevents retries of the other command.
Only BUSY and TASK SET FULL use the original retry policy. The disk
lock covers I/O only. Both halves must pass all 64 page checks before
the destination receives any bytes. HFSX requests remain serialized.

The host test uses the selected driver with simulated MMIO and separate
device memory. It exercises both the cached list with entries 0 and 2
and the write-combined list with entries 0 and 1. On R339 the device
reported 32 slots and the latter layout. At least 20,480 pairs retired
with no outstanding command at the observation points. A pair count
alone cannot establish hardware execution overlap.

```sh
SHENG_UFS_SOURCE="$TREE/drivers/ShengUfs" python3 -B scripts/test_nx769j_ufs_root_pair.py
python3 -B scripts/test_nx769j_root_io.py
```

## R331 accelerated page checks

Set `NX769J_RESIDENT_SHA2=1` for both the resident BSD objects and ShengUfs
when building the 24A446 pipeline. The compression routine comes from the
selected XNU tree. The build checks its source and both assembly headers,
then compiles a separate kernel instance with SIMD save and restore. The
hibernation object and the system provider remain unchanged. The registered
provider still initializes, updates and finishes the digest. Only the full
input's compression callback changes. The adapter checks EL, FP/SIMD,
SHA2, interrupt and preemption state. A processor cannot change between
the feature check and update. The first result for each CPU and length
must match the normal provider. Ineligible requests retain that provider.

Only complete 4 KiB VerifiedRoot pages, and 16 KiB signed slots and their
4 KiB subpages in the matched PID 1 scan, use this path. Signature lookup,
the two complete authenticated tables, error order and read-only publication
are unchanged. `SHA2 pages` counts both sources of 4 KiB work. The lower
eight mask bits identify CPUs for 4 KiB and the upper eight for 16 KiB.
The seven XNU CPUs reported `pass=7f7f failed=0`. CPU1 in the boot contract
is the separate physical observer. XNU logical indices are 0 through 6.

| Measured milestone | R329 | R331 | R332 |
| --- | ---: | ---: | ---: |
| PID 1 check to shared map, seconds | 41.923–42.199 | 15.043–15.208 | 15.006–15.188 |
| Full-chunk hash, seconds | 37.469 | 5.157 | 5.195 |
| Overlap, seconds | 24.683 | 5.121 | 5.160 |
| SpringBoard activation, counter seconds | 86.123 | 53.812 | 53.927 |
| First positive PRESENT, counter seconds | 98.215 | 64.306 | 64.292 |

All three scans completed 5,671 chunks across 39 files. R331 verified
5,928,321,024 bytes. The kernel reported zero errors and zero fallback
updates. The independent loader work also changed between R329 and R331.
Do not attribute the entire change in the activation timestamp to hashing.
R332 later panicked on shutdown. Its boot timing ends before that request.

The host tests use the original `.01` subcache and an earlier prepared
tree already containing the pipeline. They compare 75 cases, including
short I/O, malformed signatures and cancellations. A separate QEMU test
executes the archive's arm64e compressor for 64 digest vectors and checks
all 32 SIMD registers. Supply the directory containing `Nx769jResidentSha2.o`
and `ccsha256_initial_state.o` to the machine-code test.

```sh
NX769J_SHA2_XNU="$R330/release-src" NX769J_VERIFY_DYLD="$DYLD01" python3 -B scripts/test_nx769j_resident_sha2.py -v
NX769J_SHA2_OBJECTS="$OBJECTS" python3 -B scripts/test_nx769j_resident_sha2.py ResidentSha2.test_kernel_object
```

R334 allows aligned 256 KiB reads to borrow up to four independent
128 KiB CPU buffers. The return path clears the entire buffer. A partial
allocation or failed read is never pooled. The transport's DMA allocation
and its 32-sector command limit are unchanged. The four-thread host model
reduced 1,024 allocations to four with 2,048 transfers and 65,536 verified
pages in each case. The allocation result does not establish a device gain.

R334 measured 13.866 to 14.011 seconds from the PID 1 check to the
shared map. Full-chunk read time was 12.521 seconds. All 5,671 chunks
completed. The first SpringBoard activation was at 52.929708 seconds,
and the first positive PRESENT report was at 64.419852 seconds. The
comparison includes the shutdown and root reference changes. There is
no device count of buffer reuse. See `r334-park/logs/startup.json`.

## R324 pipeline

R324 (`r324-pipe`) targets iOS 27.0.1 build 24A446, D94AP, XNU
12377.121.6. The Resident build opts in with `NX769J_CS_PIPELINE=1`
for `ubc_subr.c` only. The default is off. The patch requires Resident
I/O, parallel code signing and the existing APFS worker pool.

| R324 shadow build input or output | SHA-256 |
| --- | --- |
| [Pipeline patch](../patches/xnu-12377/nx769j-resident-cs-pipeline.patch) | `5709a1d753e1f3c168357751cf3fdbafbddac1a36c455f671159179bd1f4e090` |
| Prepared `bsd/kern/ubc_subr.c` | `bd2eea2fe4c5ece79d3408e93636dcae97829a8e07d4abce29ebff600bbd3ec9` |
| `kernel.macho` | `883b572777f3f7b9d70fadf36e0029e3e4ac72bfa12838585501c63ee3d546ba` |
| `candidate/boot.img` | `ccad32330acc0ed67b93a71e021d0564210af26be9b2c5adf1af7d9d9e8d0db6` |
| `candidate/vendor_boot.img` | `d7bf3f302115f43f8184b74c303789a26d65090f96f0de3781cbafd566784571` |

## What can overlap

The PID 1 non-exec `CPU_TYPE_ANY` path selects the original, zero-offset
regular vnode on read-only APFS. The signed range must exceed 32 MiB
and the CodeDirectory must match the 24A446 universal arm64e cache layout.
The caller reads the next full 1 MiB chunk into a second buffer while a
private thread call hashes the previous chunk. Each job uses at most four
workers drawn from its owner and a shared pool of five helpers.

In R324, [`nx_disk_lock`](../package/drivers/Nx769jResidentIo.c) permitted
one Resident DMA command at a time. R339 added the paired submission
path above. Each command transfers at most 32 pages of 4 KiB.
An aligned 1 MiB read therefore needs at least eight commands.
[VerifiedRoot](../package/storage/Nx769jResidentRoot.cpp) checks every
page after releasing the disk lock. The pipeline can hide at most the
shorter of concurrent read and hash intervals. The first read, final hash
and short tail remain outside that overlap.

## Host replay

Run from the board repository in Linux. Use the R323 tree after
`parallel-verify` and before `cs-pipeline`. The test stages the APFS
scheduler from NX789J revision `2399474bf91ca7bde0b535b628e609440dfd3cf6`
in `3rds/nx789j-hakios-ios26` or `NX769J_REFERENCE`.

```sh
export NX769J_PIPELINE_XNU="$HOME/unixnu-out/r323-runs/release-src"
export NX769J_VERIFY_DYLD="$HOME/unixnu-out/r250-root/owner-symbols/cache/dyld_shared_cache_arm64e.01"
python3 -B scripts/test_nx769j_cs_pipeline.py -v
NX769J_VERIFY_HELPERS=0 python3 -B scripts/test_nx769j_cs_pipeline.py -v
```

The test pins the complete `.01` file to SHA-256
`50f8a3a098ebc097ac729ee85e9199fcbf3419b8e9e4cfa6f256f4c6b5848074`.
It verifies 131,284,992 signed bytes against 8,013 original 16 KiB slots.
The 32,052 derived page digests must hash to
`257ee115ddf8ff2145398371b35dcaa4e95725cea5366632820db204e58a902f`.
All three modes matched across 75 cases and 110 result lines with both
five and zero helpers. ASan and UBSan reported no errors. GCC TSan passed
all three modes after retries for WSL runtime failures before `main`.

### Host timings

On WSL2 with GCC 13.3.0 (`-O2`) and OpenSSL 3.0.13, the fixture serializes
128 KiB memory copies and checks each page against a precomputed digest.
The timed interval covers the verifier call. It excludes reference table
construction. A separate run used only the real-input cases, five helpers
and all six mode orders twice. Each sample uses the successful `RUN` case.

| Mode | Median of 12 (ms) | Range (ms) |
| --- | ---: | ---: |
| R323 pooled verifier | 85.799 | 83.708 to 89.594 |
| R324 option off | 86.034 | 83.705 to 93.564 |
| R324 option on | 70.596 | 66.785 to 79.218 |

The median paired reduction against the disabled control was 18.12%.
These measurements cover a host memory model. Handset DMA latency and
boot time require a separate capture.

## Acceptance checks

- Join or cancel every call before reusing either buffer. Recompute a
  canceled hash synchronously. If the spare allocation fails, use the
  existing verifier. A bad signature takes precedence over an error on
  the following read. Any failure leaves the derived table unpublished.
  Publish only after all slots pass and the table is read-only.
- For `.01`, expect 125 full chunks, 124 lookaheads and one short tail.
  Corrupting the last byte must return `EBADEXEC` after 8,012 good slots.
- Run `python3 -B scripts/nx769j_startup_timing.py "$RUN/handset-cdc/cdc.raw"`
  on a closed capture. Require zero root and signature errors, balanced
  `CSPAR` counts and the same cache workload. R322 and R323 each recorded
  39 files and 5,928,321,024 requested bytes. Their 5,671 chunks contain
  5,633 full chunks and 38 tails, allowing up to 5,594 lookaheads.
- Successful `CSPIPE` records satisfy `chunks = ahead + 1`,
  `canceled <= ahead`, `overlap <= min(read, hash)` and
  `read + hash - overlap <= wall`. Device counters use 19.2 MHz ticks.
  Check actual overlap and compare repeated PID 1 check-to-map time
  bounds. Cumulative `ROOTIO` and `CS4K` work overlaps. Record
  `SpringBoard[...]` and a positive `NX769J PRESENT` separately.

## Device comparison

R323 and R324 used the same cache input. R323 measured 67.150 to
67.421 seconds from the PID 1 check to the shared map. R324 measured
41.571 to 41.853 seconds. R324 recorded 39 scans, 5,633 full chunks,
5,594 lookaheads and no cancellation or failure. The measured overlap
was 25.057 seconds. Read and hash totals were 27.536 and 37.193 seconds
across those full chunks. The full-chunk wall time was 39.785 seconds.
The first positive PRESENT report occurred at 99.035 seconds.

R324 logged eight ROOTIO samples inside the next read. In every such
sample the byte count was exactly 1 MiB ahead of the verified prefix.
The first post-map CS4K sample at 84.303445 seconds reported 5,942,558,720
bytes and 362,705 verified 16 KiB blocks. The totals include earlier
executables. The decoder reports an in-flight chunk only when a measured
pipeline window covers the timestamp and the first post-map sample
settles the full count. Keep the original raw equality field visible.
Use `r324-pipe/logs/startup-pipeline.json` for this interpretation.

R326 confirmed the timing on a second candidate. The same 39 scans
reported 25.263 seconds of overlap with 5,671 completed chunks and
no cancellations or errors. The PID 1 interval was 41.598 to 41.806
seconds and SpringBoard activation was at 86.403 seconds. The first
positive PRESENT report was at 98.987 seconds.
