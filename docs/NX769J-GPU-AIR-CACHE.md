# NX769J Resident AIR cache

On iOS 27.0.1 24A446, R341 through R343 each recorded 29 calls to the NativeMetal AIR
compiler in `backboardd`. The preceding R337, R338 and R339 captures
recorded none with the same GPU addon. The saved Data volume already
contains a shader cache. New entries in these supervised boots live
only in the volatile HFSX shadow.

## R346 on physical Data

The first `r346-data16` boot followed R347 and used the R272 addon
without a development seed or an exporter. All 85 distinct COST
reports through 117.216247 s showed zero compiler calls. The last
report had 88 queries and 354,261 µs of cumulative writer time. The
[recorded lock clock](NX769J-WIDGET-LSFS.md#r346-on-physical-data)
advanced across the hour. There were no scripted gestures or confirmed
Home samples. This run cannot establish a warm Home transition or
explain slow gestures on a later boot.

The [ordinary restart](NX769J-WIDGET-LSFS.md#ordinary-restart) on
the same image did include Home. All 929 COST reports through
314.515174 s showed zero compiler calls. The last report recorded
70 queries, 1,982,944 µs of cumulative writer time and zero writer
timeouts. First latch times for gestures 346108–346111 were 39.242,
41.648, 46.348 and 47.278 ms. The old widget date and both Waiting
labels persisted. These samples do not implicate cold AIR compilation
in the widget failure.

## First desktop gestures

These are the final cumulative samples in each closed CDC capture.
The last column gives milliseconds from contact to the first recorded
latch for the first two horizontal gestures on Home.

| Run | Unique COST rows | AIR queries | Compiler calls | Compile µs | First latches, ms |
| --- | ---: | ---: | ---: | ---: | --- |
| `r337-wfi` | 963 | 68 | 0 | 0 | 62.714, 53.266 |
| `r338-grow` | 951 | 68 | 0 | 0 | 47.568, 48.365 |
| `r339-pair` | 1,013 | 70 | 0 | 0 | 93.800, 41.003 |
| `r341-alloc` | 1,125 | 113 | 29 | 8,816,338 | Neither contact had a latch |
| `r342-pack` | 1,129 | 114 | 29 | 8,260,262 | None, 12.885 |
| `r343-widget` | 1,123 | 114 | 29 | 9,015,640 | Neither contact had a latch |
| `r347-ticket` | 110 | 129 | 8 | 3,153,994 | None, 24.589 |
| `r346-restart` | 929 | 70 | 0 | 0 | 39.242, 41.648 |

### R347 with the private seed

At 36.551592 s the R272 installer reported `added=31 count=31 status=0`
in the volatile shadow. The private build record `logs/seed-embedded.json`
lists 205,743 bytes. The source was a separate review of complete R344
records before reboot. R344 lacked an orderly receipt. The ordinary
reader still rejects that capture. R347 completed orderly shutdown.

The archived `logs/frame-cost.json` covers all 18,121,580 bytes of the
main capture. It contains 110 distinct COST reports and 110 echoes.
The last report was at 244.118498 s. The compiler count stayed at zero
through the first two [Home samples](NX769J-WIDGET-LSFS.md#r347-lock-screen-and-calendar).

| COST sequence | Boot seconds | Queries | Calls | Compile µs | Writer µs |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 576 | 236.559629 | 97 | 0 | 0 | 2,343,064 |
| 606 | 239.458692 | 108 | 7 | 2,490,950 | 2,492,202 |
| 640 | 239.940196 | 115 | 7 | 2,490,950 | 2,744,020 |
| 650 | 240.695749 | 116 | 8 | 3,153,994 | 2,787,105 |
| 735 | 243.214675 | 129 | 8 | 3,153,994 | 3,499,712 |
| 736 | 243.751451 | 129 | 8 | 3,153,994 | 3,523,812 |
| 746 | 244.118498 | 129 | 8 | 3,153,994 | 3,813,101 |

The [timing reader](../scripts/nx769j_ui_fps.py) counts a first
response only when both the swap and latch occur during contact.
Each of the four contacts had 50 movement records.

| Gesture | Contact in boot seconds | All in-contact latches | Swaps started and latched in contact | First response, ms |
| --- | --- | ---: | ---: | ---: |
| 347008 | 238.237488–238.638168 | 0 | 0 | None |
| 347009 | 239.896442–240.296985 | 15 | 13 | 24.589 |
| 347010 | 241.556494–241.957135 | 14 | 12 | 44.114 |
| 347011 | 243.217659–243.617644 | 1 | 0 | None |

The first contact fell inside a 2.899063 s interval with seven calls.
The next recorded latch was 603 at 239.463472 s, 825.304 ms after
lift. COST 640–650 overlapped the second contact and added 663,044 µs
in one call. Sampling cannot place an entire compile inside a gesture.

During 347011 the only latch was 732 at 243.222906 s. Its swap began
5.770 ms before contact. Latch 733 followed 138.513 ms after lift.
COST 735–736 bracketed that contact with unchanged query and compiler
counters. The missing first response therefore also occurred without
a sampled compile increase. The writer timeout counter stayed at zero.

R347 recorded fewer compiler calls than R343. Input timing, sampling,
the kernel and the displayed scenes differed. The two runs cannot
isolate the effect of the seed or identify per-entry hits.

### R341

R341 recorded 52 touch points each for 341008 at 204.619218–205.019352 s
and 341009 at 206.290115–206.690124 s. The first subsequent `TL l` was
373 at 206.795734 s, 105.610 ms after the second lift. Gestures 341010
and 341011 had 29 and 21 in-contact latches.

| R341 COST sequence | Boot time, s | Queries | Calls | Compile µs | Lock wait µs | Writer timeouts |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 352 | 203.076611 | 95 | 19 | 4,956,659 | 8 | 0 |
| 376 | 206.790686 | 106 | 28 | 8,206,850 | 11 | 0 |

The 3.714075 s interval includes both gestures and 3.250191 s of
reported compilation. It starts before the first contact and ends after
the second lift. Neither gesture has a separate pair of samples inside
its contact. The trace cannot assign that time to either gesture or
establish a single cause. Compiler calls had already increased by 18
across sequences 291–296.

The nearest complete MINI images bracket the two gestures at 202.381323
and 212.022484 s. A dark banner covers the top of the earlier sample
at rows 6–38 of 320. The gesture path runs at row 176. The later
sample shows Home with the banner gone. No image establishes what
remained visible during either contact. The first Home GOP still showed
the old Monday date. GOP 6 and 7 show Sunday, December 27, 2026 and
both widget labels. No image or private UI text is included.

### R342

The first long interval on Home, COST 213–214 at 198.288658–201.480018 s,
included 11 compiler calls and 3,155,642 µs of compilation. By sequence
217 the count had increased by another seven. The first horizontal swipe,
342008 at 205.366052–205.766772 s, had no recorded latch.

| R342 COST sequence | Boot time, s | Queries | Calls | Compile µs | Lock wait µs | Writer timeouts |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 320 | 204.047215 | 95 | 19 | 4,753,104 | 6 | 0 |
| 330 | 207.049556 | 106 | 28 | 7,642,444 | 11 | 0 |

The 3.002341 s interval containing 342008 included nine more calls
and 2.889340 s of compilation. The next `TL l` was 327 at 207.052180 s,
1.285408 s after the lift and 2.822 ms before 342009 began. The last
three horizontal swipes had 29, 13 and 21 in-contact latches.
Both runs had the same increases in call count on Home (11, 4, 3,
9 and 1). The samples do not identify the shaders or isolate time
inside the contacts. See the [R342 screen checks](NX769J-WIDGET-LSFS.md#r342-clock-and-widget-refresh).

### R343

After the two [Calendar cache moves](NX769J-WIDGET-LSFS.md#r343-expired-calendar-cache),
R343 still showed the same increases in compiler calls. One call
preceded touch. The first long interval on Home (226–231 at
197.346471–200.971452 s) added 11 calls and 3,310,640 µs.
The next two increases added four and three calls.

| R343 COST sequence | Boot time, s | Queries | Calls | Compile µs | Lock wait µs | Writer timeouts |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 288 | 203.063017 | 93 | 19 | 4,981,880 | 8 | 0 |
| 315 | 206.850771 | 104 | 28 | 8,339,173 | 12 | 0 |

These samples bracket 343008 at 204.547386–204.948279 s and 343009
at 206.366662–206.767287 s. The nine calls added 3,357,293 µs.
One more call appeared by sequence 397. The last two contacts
had six and 18 in-contact latches.

The first Home swipe began at 226.122–232.386 s in R337–R339 and
204.547–205.366 s in R341–R343. All six runs selected the same
gesture sequence. Their preview gate inspected rows 90–316 of 320,
outside the top banner. Allowing a longer hands-off interval after
Home could separate automatic rendering from the first swipe.
That experiment would change the time of input. It would not
demonstrate a reduction in compiler time.

## R344 without scripted swipes

The [lock screen dialog](NX769J-WIDGET-LSFS.md#r344-lock-screen-dialog)
prevented automation. `r344-air` recorded 69 unique COST reports and
no scripted contact in `logs/latch.json`. The counters below are
cumulative. The final sample precedes shutdown.

| COST sequence | Boot time, s | Queries | Calls | Compile µs |
| --- | ---: | ---: | ---: | ---: |
| 23 | 124.073695 | 38 | 1 | 373,000 |
| 32 | 130.507315 | 65 | 12 | 2,105,076 |
| 42 | 276.281482 | 71 | 13 | 2,253,731 |
| 44 | 305.936037 | 72 | 13 | 2,253,731 |
| 81 | 308.399126 | 83 | 14 | 2,586,258 |
| 184 | 314.606201 | 128 | 29 | 6,563,777 |

Eleven calls added 1,732,076 µs between sequences 23 and 32 before
the first image with the dialog. Thirteen calls accumulated before any
observed physical contact. The final 16 calls occurred in the late
interaction window. The total of 29 also appeared in R341–R343, but
the scenes and timing differed. No first-swipe rate can be derived.

The export started with a snapshot of 29 eligible records. The sender
finished 31 records totaling 205,743 bytes before the reboot marker.
The 31 completed files and 29 sampled compiler calls cover different
time windows. The shutdown receipt remained false. The normal offline
reader requires a successful orderly receipt.

## What the counters cover

The [frame cost patch](../patches/nativemetal/ios27/main-24d15979/0009-nx769j-frame-cost.patch)
counts actual `nm_air_compile` calls, including failures. Compiler creation
failure and cache-only refusal do not increment `cold`. `compile` sums
elapsed nanoseconds around the calls before conversion to microseconds.
These process-wide counters are sampled independently. Durations can
overlap. `q - cold` cannot establish disk hits. The original R337–R342 captures
contain no per-tier `nmv2-air-cache` reports or individual miss records.

The 17-member R341 addon (SHA-256 prefix `d0975010b355939a`) contains
the same plugin as `r272-metal/signed.tar.gz`. The plugin SHA-256 is
`8e3b758a03c0094fc44cc12285b331b70a1df8bd14f7fc1ddd450366d26258de`.
The source archive `r272-metal/sources.tar.gz` matches the nine patches
in [series](../patches/nativemetal/ios27/series) on NativeMetal
`24d15979cf470f90b312c2c5db42f41a80638e0b`. See
`NativeAdrenoMetalV2.mm` lines 699–859 and 19807–19934 and
`air_cache.cpp` lines 1222–1383 in that archive.

## Saved Data and restart behavior

The six HFSX chunks in `r295-reader/rollback` matched the R295b receipt
over 3,221,225,472 bytes, SHA-256
`2dd1a0dbd75747342a6f99bb33106c9f642929f236d3019bcc5c572517b3151e`.
The read-only audit checked the pending journal in memory. All 17
transactions, sequences 1533165–1533181, passed header and payload
checks across 324 records and 155 distinct pages. Applying those pages
in memory left the catalog digest and cache counts unchanged.

The directory `/var/mobile/Library/Caches/com.apple.backboardd/air-v3`
had catalog ID 852, UID 501 and mode 0755. All 114 shader files
(724,102 bytes) passed format 12, ABI 6, chip 0x43051401, key-to-path,
length and file digest checks. They shared one stored compiler revision.
All 42 populated slots of the 48-slot read-ahead index corresponded to
files. The backup cannot establish which entries R341 requested.

The [cache implementation](../patches/nativemetal/ios27/main-24d15979/0003-nx769j-cache.patch)
keeps up to 128 blobs or 4 MiB in memory. It can read an entry directly
from disk even when the prewarmer skipped it. R341 reported
`shadow base=read-only volatile=1` at 34.805404 s and
`physical_writes=disabled` at 49.806605 s. A successful write to the
[shadow](../package/storage/Nx769jHfsShadow.h) expires on restart.

No existing switch guarantees a warm boot. `NATIVE_METAL_CACHE_DIR`
overrides the directory and disables the [recent-entry and prewarm
path](../patches/nativemetal/ios27/main-24d15979/0006-nx769j-frontend.patch).
`NATIVE_METAL_AIR_CACHE_ONLY=1` rejects misses. The plugin accepts
read-only seeds via `NATIVE_METAL_SEED_CACHE_PACK` or
`NATIVE_METAL_SEED_CACHE_DIR`. The addon supplies neither
`air-cache.nmpack` nor an `air-cache` directory.
The [Resident builder](../scripts/build-nx769j-resident-image.py)
pins the addon, plugin and trust cache. `R272_CACHE` identifies the
trust cache. Before testing a new seed, measure missing entries and
successful compilation under the same chip, ABI and compiler revision.
Keep the physical Data volume read-only and qualify any new package
separately.

## Offline collection

The opt-in [exporter](../package/storage/Nx769jAirCapture.inc) checks
the compositor, shadow, file and directory. The [reader](../scripts/nx769j_gpu_air_seed.py)
requires a closed orderly shutdown and a matching R272 shadow profile.
It reads the pinned R295 catalog to exclude existing files. Provenance
depends on the local producer and run records. A valid NMAC checksum
alone cannot identify the process that wrote a file.

```sh
python -B scripts/nx769j_gpu_air_seed.py "$run/handset-cdc/shutdown.raw"
python -B scripts/nx769j_gpu_air_seed.py "$run/handset-cdc/shutdown.raw" --out "$private"
```

The first command reports counts. The second requires a new private
directory and writes only validated files and their manifest. A capture
can contain up to 32 entries and 512 KiB total. Each file needs a complete
begin, ordered 96-byte chunks with a bounded last chunk and an end record.
Matching echoes are harmless. A damaged file cannot qualify by summary
count or by the presence of another complete file. Keep output private.
Neither command installs a cache.

To check a complete export for a separate build, use a new private
directory outside the checkout. The [converter](../scripts/nx769j_gpu_air_header.py)
replays the closed stream, checks any producer counts, rebuilds the
manifest and compares every file with the original bytes. A partial
audit can retain good records for inspection. It cannot produce an
include if any record failed or the file set changed.

```sh
python -B scripts/nx769j_gpu_air_header.py "$run/handset-cdc/shutdown.raw" \
    --private "$private" --out "$new_private_directory"
```

The sole output file is `NX769jAirSeedData.inc`. Its offsets refer to
the exact input bytes concatenated in ascending key order. The include
contains private compiled data. Keep it out of Git and shared reports.
This step performs no installation, signing or device access.

### Incremental review on the host

The optional `--base-include` input is for offline review only. The
R272 reader requires a closed shadow capture declaring `nx-air=3`,
one timestamped confirmation of 31 installed records in the main log,
matching producer counts around the shutdown records and an orderly
receipt. It checks the private R344 include and its 205,743 bytes of
packed records independently. The saved R295 inventory, R344 base and
new entries must be disjoint. The combined limit is 63 entries and
512 KiB. The converter rejects an empty or partial addition.

The sole incremental output is `NX769jAirSeedReview.inc` in a new
private directory. The current [builder](../scripts/build-nx769j-hfs-reader.py)
accepts only the pinned R344 seed. The exporter and installer have
separate boot modes, and the installer holds at most 32 entries.
Only synthetic runs exercised the combined mode. R347 supplies the
install observation only. Keep all compiled data outside the checkout.

```sh
python3 -B -m unittest scripts.test_nx769j_gpu_air_seed scripts.test_nx769j_gpu_air_header
```

## Recheck the captures

Use the private run directories under `D:/Unixnu-build/out`. Match the
byte count to `handset-cdc/record.json` and SHA-256 to
`logs/interaction.json`. Compare `cost.reports` in `logs/frame-cost.json`
with the output of `python -B scripts/nx769j_frame_cost.py <cdc.raw>`.
Check the contact windows in `logs/desktop-latches.json` against
[the timing reader](../scripts/nx769j_ui_fps.py). SHA-256 prefixes below
identify `logs/source.sha`, the installed image pair and the capture.

| Run | Source list | boot_a | vendor_boot_a | CDC |
| --- | --- | --- | --- | --- |
| R337 | `209e3ca5d0af4f47` | `80a18e500b98e760` | `e5db01c36fc18db5` | `307945d7467f59d3` |
| R338 | `6445f57b672efcd2` | `01187a9ff5e475ef` | `e16c521bb07a9c42` | `3887c6b907014c91` |
| R339 | `7f6d703f18c70d34` | `ee094d573b98365a` | `5c6f783123608033` | `2e19635b73305d20` |
| R341 | `009edf88aaa3ab79` | `25d5ee0f1a1ed5ee` | `18b4e2de50f65b51` | `41ee0f8dc4c4b603` |
| R342 | `3df7f4236bbd48c4` | `a64626cdd36a7f41` | `ca1b0287a7c93faa` | `5371600f19e29769` |
| R343 | `e620816555efbe69` | `369a40bd7b93d8db` | `68db9e4ffd7693a5` | `43ac4c1017d6a9d2` |
| R344 | `fbc9eae57261367a` | `3ac1ec72a6701b17` | `b2cf695a60ef7b41` | `b13e51c6e4e662b4` |
| R347 | `dfb7571adf9bcd83` | `09e9a36640ed73f6` | `b801016e0008ed86` | `58b407cacf67a2f8` |
| R346 | `e6bdda1c362ca5de` | `e6f2fcfcdefcedda` | `0c542fd009f8164f` | `33a1529234c0c25a` |
