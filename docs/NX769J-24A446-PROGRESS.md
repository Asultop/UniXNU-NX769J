# NX769J 24A446 progress through R377

2026-12-29, Asia/Shanghai. iOS 27.0.1 (24A446), D94AP, XNU 12377.121.6.
The checkout is on `asultop/nx789j-resident-handoff` at
`f3f61cde9fcc6c4dbfc935ad17e4ef37f261367d` with local changes. The commit
alone cannot reproduce the tested images. Preserve the working tree, the
native build inputs and the original evidence.

**R377 is installed on A. HFSX Data is physically 16 GiB.**
The [migration](NX769J-HFS-GROWTH-EDL.md) verified all 92 changed extents
and sealed the original ledger. Both R346 boots admitted 4,194,304 blocks
with FUA. Only a physical 16 GiB pair can use this generation. Preserve
R346 as the recovery pair. Do not boot R291b or any RAM growth image.
R370 omits the spent R348 archive helper. It uses UniXNU `44ed3bf2`,
the [rebuilt NativeMetal pair](NATIVEMETAL-IOS27.md#r357-coreanimation-observation),
seven external modules and the local power and cooling owner. The driver plan still lists ADSP, battery,
Wi-Fi, Bluetooth, baseband, audio, sensors and camera as pending.

The [R377 installation](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#r377-selected-graphics-and-startup)
retains the R370 graphics path, a shorter firmware wait, earlier
voltage publication and a refreshed RTC reference. It reached Data
at 31.336 s, SpringBoard at 44.640 s and positive PRESENT at 50.817 s.
It confirmed the first DPU page at 64.863 s. All 3,538 GPU jobs drained
and UFS returned the complete final stop receipt. The [full-contact
comparison](NX769J-DISPLAY-DIRECT-AUDIT.md#r376-and-r377) measured
93 new confirmations against 90 on R376 and 102 on R370. Keep R370
as the motion reference. Sustained 120 fps remains open.

The earlier [R375 installation](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#r375-recovery)
restored both original R370 images and verified the full readbacks.
The [R374 interrupt timeout and R375 replay](NX769J-HFS-POSTMOUNT.md#r374-and-r375)
ended with a clean six-page checkpoint and 2,903,820 free blocks.
R375 reached SpringBoard at 47.748 s, positive PRESENT at 53.791 s
and a first confirmed DPU slot at 68.229 s. All three sampled pixels
matched. Recovery used no synthetic gestures. Use R370 for motion.

The [writer and frontend trials](NX769J-DISPLAY-DIRECT-AUDIT.md#r371-and-r372)
measured 58.324 and 61.006 fps. Both had 14 long intervals against
11 on R370. R373 restored R370 before the separate R374 startup trial.
The [shorter pre-menu wait](NX769J-BOOT-PIPELINE.md#r374-first-stages)
saved 2.997 s and [earlier local power delivery](NX769J-ADSP-RESIDENT.md#r374-local-power-and-standalone-dsp-placement)
took 105 ms after the first sample. The CPU3 fault preceded any DIRECT
confirmation. Neither timing change is in the installed R370 pair.

R363 stopped on a CPU0 interrupt timeout after mounting Data. R364
bounded the unbound scheduler walk and [replayed the preserved journal](NX769J-HFS-POSTMOUNT.md).
R365 found a clean checkpoint, booted to SpringBoard and completed an
orderly shutdown. R367 and R368 also returned matching shutdown receipts.
The [R369 pair](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#r369-edges)
restores R367 buffer tables and reuses GPU parent lookups. Its final
CDC receipt is missing. The [independent checkpoint](NX769J-HFS-POSTMOUNT.md#r369-missing-shutdown-tail)
reports a clean HFSX and no pending journal. R370 verified the same
six pages before installing the [new pair](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#r370-clean).
Its own orderly stop confirmed GPU drain, UFS final sync and a matching
CPU1 acknowledgement.

R361 reached SpringBoard in 47.647 s and first GOP copy in 51.488 s.
The mount workspace reduced the full-chunk read sum from 10.035 s to
8.783 s. Four matched horizontal contacts reached 58.994 fps. A 64.733 ms
GPU submission spent 63.835 ms waiting for the global lock. See the
[R361 handoff](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#r361-scratch).
The R360 SpringBoard abort during a poster snapshot did not recur on
this boot. The error path remains open.

R358 used paired reads for both complete signed root tables. All
83 four-post windows showed at least three sources. The same motion
test measured 58.324 fps. First GOP copy took 54.048 s. The long
manifest interval recurred on logical CPU0. See the [R358 checkpoint](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#r358-queue-and-release)
and the [two-run display comparison](NX769J-DISPLAY-DIRECT-AUDIT.md#r358-closed-attachment).

R353 ended with a CPU0 IRQ timeout. The HFSX volume had committed
journal entries. The [bounded preservation record](NX769J-HFS-POSTMOUNT.md)
covers the six-page checkpoint, the journal and all replay destinations.
R354 completed native journal replay and reached SpringBoard. Keep
the full A backups and readbacks, B slot, Android data, GPT and Recovery.
The [local assertion change](NX769J-PSET-HANDOFF.md#r353-and-r354-assertion-delivery)
leaves the original interrupt limit enabled.

R313 returned to COM10 after 410 seconds. Its paired readback is in
`r313-map/handset/install-record.json`. The user confirmed physical touch.

## Current evidence

| Area | Handset observation | Still open |
| --- | --- | --- |
| Boot | R370 reached Data at 34.567 s, SpringBoard at 47.628 s, first GOP copy at 50.940 s and positive PRESENT at 53.800 s. | The [full-chunk read sum](NX769J-BOOT-PIPELINE.md) was 8.782 s. Boot and menu stages still dominate. |
| EFI | R370 entered at 13.963 s, spent 3.194 s in validation and relocation and reached XNU at 31.774 s. | DXE to FV took 11.309 s including the dual boot menu. |
| CPU and storage | R370 mounted 4,194,304 blocks with 3,023,489 free and ended with UFS 0x1e5b. CPU1 owns CDC. The peak clutch section was 162.812 µs. | The free count belongs to the mount. Long-duration storage and pressure testing remain open. |
| EFI memory | R313 checked 73 descriptors and confirmed 16 reserved low regions outside both XNU donations. | Allocation exclusion does not grant remote execution or DMA. |
| Display | R370 observed 1,765 direct confirmations, 58 matching pixel samples and 576 timing pairs. All 93 four-post windows had at least three source IDs. | CA option 200 is on. Retain source and page ownership checks through confirmation. |
| Motion | R369 and R370 confirmed 65.581 and 65.635 fps at 120 Hz. First latch lower medians were 41.481 and 35.148 ms. | 98 of 99 R370 enqueue intervals exceeded one period. Ten of eleven long intervals were already late before Begin. |
| Time | R377 used the revised RTC offset. Six readings were within 339 ms of host UTC, with XNU time within 126 ms. | Keep the 2 s limit. Check the device zone, midnight within one boot and full power loss. |
| Physical touch | R313 delivered all 62 presses and lifts. R349 reported 43 paired presses and lifts including an injected close. Physical activity stopped further scripted input. | The R349 stream gap prevents a continuous motion trace. Measure physical latency and cover suspend and resume. |
| Power | R370 acknowledged 267 of 267 high votes. The 59 eligible jobs measured near 834 MHz. Peak was 51.3 C. R375 observed 3,936 mV and estimated 67 percent. | USB was present with charging disabled. Live Battmgr, measured capacity and DDR throughput remain open. |
| Regulators | R309 matched eleven PMIC controls including the 3200 mV touch request. Local cooling passed the five applicable stages. | These aggregate settings cannot recover the original DRV2 votes. No charger setting changed. |
| Interconnect | R311 collected 27 paired requests. R312 measured a temporary LP0 bandwidth request and exact withdrawal. | Complete shared path control and the remote processor handoff before testing audio. |
| Services | R370 through R372 each observed 24 [Spotlight](NX769J-SPOTLIGHT.md) operations without native errors. The updater exit followed shutdown. [biomed](NX769J-BIOMED.md) exception delivery returned zero. | R372 exceeded the soft limit by 2,496 bytes. Index completion, R360 poster reliability and speech remain open. |
| Peripherals | The standalone ADSP host fixture placed all 56 signed loads including two partial-word tails and propagated the PAS result to the same SMP2P endpoint. | No DSP or modem launch. Live ownership is missing for audio, Wi-Fi, Bluetooth, sensors, battery and camera. See the [battery prerequisites](../package/battery/adsp/BatteryReadiness.md). |

The [handoff](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md) contains the run
identities, changes and limits. The [Data procedure](NX769J-DATA-PROVISION.md)
covers the active layout. Keep the old 32-chunk rollback, the new Data
generation, the verified R346 pair and all spent migration markers intact.

### Calendar evidence

The [calendar audit](../scripts/nx769j_calendar_rollover.py) decodes
CRC-checked MINI frames and compares the widget, Calendar icon and
labels against timed WALL records. Under the historical fixed UTC−08:00
offset, the first 23 captures end on December 27, 2026. R346 restart showed
Monday 21 alongside an icon showing 27 in 20 frames. R348 restart had
53 matching Sunday 27 previews and R365 had 28. Of 715 complete previews,
514 had matching date masks. Of these, 426 were time-qualified and
bracketed by WALL records in complete sessions. R352 exceeded the
two-second clock tolerance. R367 had 28 matching Monday 28 samples and
R369 had 29 and R370 had 28. R371 added 28 qualified matches and R372
added 29 on Monday 28. R376 and R377 each added 28 qualified matches.
The 28 R368 matches are diagnostic because the old RTC
offset exceeded the tolerance. The date advanced between boots.
There is no continuous midnight crossing in these captures.

Use `--require-home` to check a recorded four-frame Home selection.
`--require-rollover` needs matching widget and icon dates on both
sides of midnight in one boot. It correctly fails on R365. The current
reference set covers icons 26, 27 and 28 and widgets 21, 26, 27 and 28 in
December 2026. Other dates remain unknown until independently reviewed.
The recorded offset is an assumption. Verify the device zone before
interpreting an apparent one-day difference from the host.

## Historical R291b baseline

R293 lost its wallpaper and was rolled back before the R295 comparison.
The following tables describe the earlier physical build.

### Earlier results

| Area | Evidence | Remaining work |
| --- | --- | --- |
| Boot and memory | R291b reported 14,971,551,744 bytes in hw.memsize, 16,384 outside pages adopted and zero refused. The seven logical CPUs reached ready, timer and IPI masks of 0x7f. The EPSS mask reached 0xe without a reported failure. | Retain CPU1 for the observer, the thermal limits, the Android entry and the independent R89 and R255 paths. Complete pressure and long-duration qualification. |
| Startup | The PID 1 check to the 39th preparation took 136.093 s on R289, 112.806 s on R290 and 113.501 s on R291b. R291b completed 5,671 tasks over 5,928,321,024 bytes. | Separate verification time, storage time and scheduling before changing the path again. Keep all integrity checks. |
| Data | R291b mounted writable journaled HFSX at /private/var. Both LaunchServices archives, all 52 staged paths and the icon layout survived ordinary restarts. The two 3 GiB captures bracketing R293 match. | Two database checks lack platform tokenizers. Recheck settings and SQLite with clean and interrupted restarts. R295 later completed the upper-half rollback. |
| Display and touch | The R291b home screen had wallpaper and populated icons. The lock screen showed the date without the large clock. The first horizontal contact took 93.069 ms to the first staging store. | Slow swipes, the clock, widgets, glass and sustained scanout remain open. One probe latched and restored. The CPU copy path is still active. |
| Service health | R291b recorded one Spotlight updater corpse. R293 recorded six corpse admissions and two failures. Neither trace showed a panic, watchdog reset or type 76. | Investigate the updater independently from lsd and deviceaccessd memory limits. Do not treat a missing process as a successful run. |
| Storage growth | macOS replayed and grew a private R291b clone to 16 GiB. The inventory and four high-offset probes passed. The original two historical stores remain separate. | Complete a fresh verified rollback and migration before any physical layout change. The phone still uses a 3 GiB grant. |
| Later stages | The current image uses the R272 NativeMetalV2 addon and skips prelink. | Finish the source and ABI audit, peripheral bring-up and a clean reproducible 24A446 build. |

### R291b timeline

Times use the device trace clock. Untimestamped lines are bounded by
neighboring records. Host-driven unlock timing depends on the test script.

| Marker | Seconds |
| --- | ---: |
| First captured console row | 35.657 |
| HFSX Data stage 4 | 39.125 |
| First PID 1 shared-region check | 39.148 |
| dyld mapping message | 152.649 to 152.857 |
| Personal registration | 154.607 |
| First SpringBoard message | 156.320 to 156.744 |
| First GOP copy | 160.431 |
| CollectionsPoster execution | 176.991 |
| Wallpaper PNG open | 177.326 |
| ClockPosterExtension execution | 177.922 |
| First retained wallpaper MINI | 188.107 |

The wallpaper thumbnail is a sampled upper bound on visible staging
content. The preceding first copy does not establish a usable lock screen.
The four 400 ms horizontal contacts produced 12/19/20/18 staging stores,
then 21/18/20/18 on repeat. These counts and the 120 Hz panel setting
measure different things. Physical smoothness and tearing need observation.

## Evidence index

All paths in the table are relative to `D:/Unixnu-build/out`. Keep device
captures, private images and user data outside Git.

| Path | Purpose |
| --- | --- |
| `r291b-event/candidate/` | Retained boot.img, vendor_boot.img, kernel.macho and manifest.json |
| `r358-queue/handset/install-record.json` | R358 full A verification and original R357 images |
| `r358-queue/logs/direct-audit-stopping.json` | Exact shutdown echo check, original report retained |
| `r358-queue/logs/vm-reclaim.json` | Linked metadata lifetime and unchanged footprint callback |
| `r357-alias/handset/install-record.json` | Verified R357 pair and original R356 A images |
| `r357-alias/logs/depth.json` | CA option, 95 source IDs and the first swap of each gesture |
| `r357-alias/logs/direct-audit.json` | Closed scanout and shutdown audit |
| `r357-alias/logs/overlap.json` | All 88 matched motion intervals |
| `r356-private/logs/contact-only.json` | Partial full audit and separate gesture evidence |
| `r355-main/handset/install-record.json` | Full A install verification and R354 backup |
| `r355-main/logs/link.json` | New kernel, drivers and signature binding |
| `r355-cadence/logs/contact-only.json` | Restart timing with partial full-stream audit |
| `r355-cadence/handset-cdc/record.json` | First mainline restart and orderly return |
| `r354-ast/handset/install-record.json` | R354 pair, complete backups and readbacks, GPT and recovery |
| `r354-ast/logs/ast-linked.json` | 32 linked assertion cases |
| `r353-stream/panic-preserve/` | Original bounded checkpoint, journal, 79 further pages and read records |
| `r353-stream/logs/irq-stack.log` | Saved R353 IRQ stack and clock ticks |
| `r352-union/logs/service-stop.json` | Symbolication operation counts at shutdown |
| `r329-efi/handset/install-record.json` | Historical R329 boot transaction |
| `r329-efi/logs/loader-timing.json` | DXE, resident loader and first XNU counter times |
| `r328-aperture/logs/matched-contacts.json` | Four paired Home contacts and differences in supply and vote mix |
| `r326-demand/logs/` | startup.json, desktop-pacing.json, interaction.json, clock-check.json and verified-windows.json |
| `r330-data16/logs/pair-binding.json` | Offline pairing of the R329 full readback and R330 physical candidate |
| `r324-pipe/logs/startup-pipeline.json` | First measured pipeline overlap and subsequent counter reconciliation |
| `r330-data16/preflight.log` | Physical transport, 12 rejection cases and two QEMU entries checked on the host only |
| `r293-attributes/restore-r291b/install-record.json` | Earlier return to the physical 3 GiB layout |
| `r291b-event/logs/` and `r293-attributes/logs/` | startup.json, verified-windows.json, final CDC audits, swap and frame-cost records |
| `r291b-event/logs/review-result.json` | Both archives verified, SQLite 244/246 and nonempty WAL 115/117. Overall verification is false. |
| `r291b-event/handset-cdc/gop/` | Historical lock and home frames at copies 35 and 385 |
| `r293-attributes/handset-cdc/gop/` | Failed shadow trial, black desktop at copy 3083 |
| `r292-tail-study/` | exact-growth.json, r291b-16GiB-host.json, legacy-apfs.out, legacy-inventory2.out and the incomplete survey-current directory |
| `r294-codec-study/` | Isolated host implementation, normal, ASan/UBSan and TSan logs. No accepted device candidate. |

| R291b artifact | SHA-256 |
| --- | --- |
| boot.img | `2c0e6d95aa8a4241f8eee697539ae4bca7a353b8c7fafb600c7b0cc7382fbedc` |
| vendor_boot.img | `36d7734eb6a91333a2871236599da1646c8cb87bd5ebdc6a0e5fb73874897f0a` |
| kernel.macho | `7640fa09c5d608bef02d0150d1b239477a50c1ca9392334f8865d7c6c6bc877f` |
| GPU addon | `d0975010b355939a736bcd6316c99f02518bd586b2d535f0a5b4cefcf1701c9d` |
| Raw HFSX | `2dd1a0dbd75747342a6f99bb33106c9f642929f236d3019bcc5c572517b3151e` |

## Continuation

1. Use the latest paired readback, current USB enumeration and the actual
   local source tree. Never replay the old migration commands.
2. Keep the physical 16 GiB HFSX grant. Preserve R295 and the mounted
   generation separately. A 3 GiB kernel cannot use the current volume.
3. Derive ADSP, WCN and modem startup from SM8650 hardware ownership,
   current power and transport evidence. The R300 observation alone grants
   no firmware, rail, DMA or reset operation.
4. Use R352 as the last full comparison before R353. Keep all three
   display leases, the verified GOP fallback and the [orderly shutdown](NX769J-ORDERLY-EDL.md)
   procedure.

## December 27 build cleanup

`D:/Unixnu-build/handoffs/20261227-cleanup-r347` records the scoped
removal of 794 Windows build artifacts across 121 versions, including
128 temporary QEMU disks. The WSL cleanup covered 471 redundant artifacts
and 215 temporary files. Signed candidates, recovery inputs and raw
device evidence were retained. The WSL result measures guest free
space. The virtual disk was not compacted.

## Backup retention after the second cleanup

The December 26 rotation log is under
`D:/Unixnu-build/handoffs/20261226-rotation`. The earlier 3 GiB generation
had identical R291b and R293 physical captures. R290 holds the preceding
distinct generation. R291b and R293 retain the recent boot transactions,
including the final R291b restoration. The signed boot candidates, Android
recovery inputs, R255 seed, historical APFS stores and separate R257
partition rollback were retained.

The second pass removed 31 old HFSX capture sets and older boot backups,
readbacks and build scratch files. Windows free space increased from
12.34 to 89.80 GiB on D and from 8.26 to 28.94 GiB on C. The macOS
and WSL guests recovered about 17.71 and 2.08 GiB internally. Guest free
space is separate from host free space.

The post-check read both 16 GiB halves of the frozen R257 layout and all
three retained HFSX captures. It also checked the R291b and R293 CDC
digests. The partial later survey still lacks its volume pass. Historical
snapshot receipts do not imply that the old raw files remain available.
See the [Data procedure](NX769J-DATA-PROVISION.md) before running old
replay commands. No phone operation was performed during rotation.

## First cleanup receipt

The private record is in `D:/Unixnu-build/handoffs/20261226-r293`.
Across 83 historical runs, 286 duplicated files were removed after exact
comparison. The retained candidate images and kernels can supply all
19,478,427,136 logical bytes. Actual free space on D increased from
5,348,352,000 to 13,252,870,144 bytes. Six unconfirmed staging files
were retained. The recovery check reconstructed every removed range
in memory. That receipt covers only the first cleanup.

Run `python -B recover_history.py verify` in that local directory to check
the retained sources. If a historical local helper needs one of the removed
paths, `python -B recover_history.py restore r248-apfs-serial` illustrates
how to recreate a first-pass staging copy. It cannot recover backups
deleted during the later rotation. Do not run the older R191 cleanup script.
