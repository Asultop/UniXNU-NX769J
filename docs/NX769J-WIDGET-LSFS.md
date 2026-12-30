# Widget registration on NX769J

R337 restored the Weather and Calendar labels and displayed the current
Calendar date after both saved LaunchServices stores were set aside in
the shadow. R338 kept those stores and still showed Waiting and an old
date despite the same root projection. R339 combined the grown shadow
with store isolation and displayed Sunday 27 after midnight. All three
used read-only physical Data. Keep the store experiment out of ordinary
startup.

## R356 and R357 Home regions

The physical restarts preserved the two LaunchServices originals and
the two archived widget directories. The normal kernel did not request
another rebuild. Relative to R343 MINI 17, all 29 R356 Home samples
(MINI 8–36) and all 28 R357 samples (MINI 7–34) matched the Sunday 27
and both label masks. The two date regions matched all RGB bytes.
These local-day checks do not establish a midnight rollover.

## R355 mainline previews

Both R355 sessions used the same installed 24A446 pair with the
[mainline NativeMetal build](NATIVEMETAL-IOS27.md#signed-host-result).
Local OCR checked only the large clock. The 279 × 620 LIVE previews
used half-open bounds `(37,93)–(242,161)`. The 144 × 320 MINI previews
used `(18,48)–(126,84)`. Times come from the saved filenames.

| Session | Samples | Boot seconds | Visible clock |
| --- | --- | --- | --- |
| `r355-main` | LIVE 3–7 | 77.688, 103.808, 163.858, 223.795, 283.799 | 9:29, 9:30, 9:31, 9:32, 9:33 |
| `r355-main` | MINI 6–14 | 77.929–284.053 | Same five consecutive minutes |
| `r355-cadence` | MINI 4 | 71.780 | 9:36 |
| `r355-cadence` | MINI 6 and 7 | 79.847, 88.581 | 9:37 |

The first session had no Home observation. The second saved 34 of
35 MINI frames. The index reports one drop and zero bad rows. MINI 5
is absent, so the adjacent samples only bound the minute change.

All 26 Home samples in `r355-cadence`, MINI 10–35 at 105.930–213.322 s,
retained **Sunday 27**, **Weather** and **Calendar**. The comparison
used R343 MINI 17, the [R348 rectangles](#r348-restart-on-retained-data)
and the [R349 weekday rectangle](#r349-ordinary-boot). All four
rectangles stayed byte-identical across these 26 samples. The weekday
and day number also matched the reference RGB values exactly.

The label backgrounds differed from R343. At the standard threshold
of all RGB channels above 218, Weather lost one bright pixel and gained
one at the left edge. Calendar gained one at the top edge. At a second
threshold above 250, all 25 Weather and 21 Calendar bright pixels
matched the reference exactly. The samples show no missing label or
change in either label over time. They cannot establish the cause of
the RGB differences, physical scanout or Core Animation buffering depth.

## R351 and R352 preview checks

The lock clock in `r351-service` read **7:40** in MINI 4–6
(73.429–89.184 s). In `r352-union`, MINI 4 and 5 read **8:07**
at 73.996 and 80.151 s. MINI 6 and 7 read **8:08** at 90.129 and
90.387 s. GOP 3 confirmed **8:08** at 90.134445 s. All three GOP
digits were 262 pixels high with two 53-pixel colon marks.

Local OCR used the large clock with each RGB channel above 240.
The half-open clock bounds were `(18,48)–(126,84)` on MINI and
`(145,370)–(971,645)` on GOP. MINI times use the saved filenames
at millisecond precision. GOP times use the preview index.

The four Home masks matched **Sunday 27**, **Weather** and **Calendar**
in each sample below. The comparison used R343 MINI 17 and GOP 7,
the [R348 rectangles](#r348-restart-on-retained-data) and the
[R349 MINI weekday rectangle](#r349-ordinary-boot). The final column
counts exact RGB matches across all four rectangles together.

| Run | Preview IDs | Boot seconds | All masks match | Exact RGB |
| --- | --- | --- | ---: | ---: |
| R351 | MINI 7–59 | 98.829–313.027 | 53 | 36 |
| R351 | GOP 4–9 | 112.528924–277.936212 | 6 | 3 |
| R352 | MINI 8–60 | 98.620–312.835 | 53 | 53 |
| R352 | GOP 4–9 | 100.229493–265.628406 | 6 | 1 |

R351 GOP 3 at 98.835575 s differed from the reference masks by
19 pixels for Sunday, 6 for 27, 5 for Weather and 13 for Calendar.
It is excluded from the exact matches. R352 GOP 10 marks a capture
boundary and supplies no frame result. These previews establish
rendered labels and a visible minute change in R352. They leave
absolute clock accuracy, midnight refresh and physical scanout open.

## R350b ordinary boot

`r350b-wire` retained the physical 16 GiB volume, root identity 3,
the alias view and the plain clock. It used the [revised entry](../firmware/power-on/README.md#r350b-device-timing)
without the widget repair option. SHA-256 prefixes for the source list,
kernel, verified `boot_a` and `vendor_boot_a` were `e88217b287d978ae`,
`da588fa7beb8ae8c`, `828ac60344dbfd76` and `a57c86158b6e1bd0`.
The 62,026,412-byte CDC stream closed with an orderly receipt and
SHA-256 `b4ce82e2baebcd08b2c33c73403ba57380b680fb96880703e8d34e11c49b139f`.

MINI 4 showed 7:15 at 73.160662 s. GOP 3 showed 7:16 at 76.898622 s.
The three digits measured 253–262 pixels high and both colon marks
measured 53 pixels. Seven WALL offsets agreed within 15 µs.
All 53 Home MINI frames (7–59, 98.324426–312.534164 s) and six
Home GOP frames (4–9, 98.393482–263.634487 s) matched the Sunday 27,
Weather and Calendar masks of R343 MINI 17 and GOP 7 respectively.
The comparison uses the [same rectangles](#r348-restart-on-retained-data)
and the R349 MINI weekday region. No MINI rows failed or frames
dropped. Exclude GOP 10 at 1,068 of 2,480 rows. The date remained
correct on the same local day. Midnight refresh remains untested.

## R349 ordinary boot

`r349-cooling` retained physical 16 GiB Data with root identity 3,
the app alias view and the plain clock. The image omitted the repair
and Calendar options. SHA-256 prefixes for the source list, kernel and
verified A images were `b2c0467a130f78c4`, `be7608a94509de16`,
`4276e925853f643d` and `de33b57f4d3baab0`, respectively.

The first CDC file ended after Win32 error 995. Its 8,252,460 bytes
have SHA-256 `8fd0acc90ea30fa041dec09a5e29ca9690b670593548305b9e1db854a0c53497`.
All 11 MINI images passed the row checks. MINI 4 and 5 showed 6:24.
MINI 6 was inconclusive. On MINI 7–11 at 90.939159–107.030729 s,
the Sunday, 27, Weather and Calendar regions matched R343 MINI 17
pixel for pixel. The [restart rectangles](#r348-restart-on-retained-data)
were reused with `(85,27)–(115,35)` for the weekday. These observations
precede the gap at 108.617064 s. The resumed stream was excluded.

## R348 physical repair

R348 is the first 24A446 D94AP image to archive the
[verified R346 pair](#physical-repair-for-the-closed-r346-generation)
and the [two expired Up Next directories](NX769J-CALENDAR-REFRESH.md#r348-cache-scope)
on physical Data. The original 16 GiB HFSX volume remained in place.
The install receipt verified the A images against full readback. The
first restart showed Sunday 27, Weather and Calendar on Home with no
further moves.

| R348 record | SHA-256 |
| --- | --- |
| Source list | `e11370d5c6be6f1b16dfd91ed2469e8bc6f895f1c37fe0da6a9b7c2c0adcbe50` |
| Kernel | `453733ba9f763128076da5e160849fade3394b9959f4089410463d713454506f` |
| `boot_a` | `5180f2a3befca78db66b8fce52be2b2bab256df7f036ca98049a1e7c20c9fa9c` |
| `vendor_boot_a` | `3227447817b4001ae92e34257656b990363aeca8a18919ea9af7eed7f79bfde3` |
| First CDC | `b1ed1c2047798c1dc6b19c775d8da56ea9d24cca47952897525fca634767e059` |
| Restart CDC | `5e01f819ce8dd4e8409a8d63de9e7c4870038b1c3d15764fb4050abef3e5d88d` |

### Build selection and limits

The [reader](../scripts/build-nx769j-hfs-reader.py) binds this operation
to a separate `persistent-16g` build. These are the relevant selections
from `r348-repair/settings.sh` and `host-settings.ps1`.

| Stage | R348 selection |
| --- | --- |
| OS and resident drivers | `UNIXNU_IPSW_BUILD=24A446`, `XNU_RESIDENT_DRIVERS=1`, `XNU_RESIDENT_IO=1` |
| Mounted Data and app view | `NX769J_HFS_16G=1`, `NX769J_HFS_BV4=1`, `NX769J_APFS_APP_ALIAS=1`, `NX769J_ROOT_IDENTITY=3` |
| Physical repair | `NX769J_ORDERLY_EDL=1`, `NX769J_WIDGET_LS_PERSIST=1` |
| Disabled experiments | `NX769J_HFS_SHADOW=0`, `NX769J_HFS_SHADOW_GROW=0`, `NX769J_HFS_SHADOW_PACK=0`, `NX769J_WIDGET_LS_SHADOW=0`, `NX769J_WIDGET_REFRESH=0`, `NX769J_CALENDAR_CACHE=0`, `NX769J_AIR_CAPTURE=0`, no AIR seed or older archive selection |
| [Image preparation](../scripts/build-nx769j-resident-image.py) | `--hfs-mode persistent-16g --app-namespace alias --root-identity 3 --widget-ls-persist` |
| Separate display selections | R272 addon, `--plain-clock`, `--gpu-display-vote`, `--gpu-bo-walk 1` |

The build includes the D94 runtime, preboot checks and app directory
validation. The image must carry exactly one `nx-widget-repair=1`.
The [pre-launch hook](../patches/xnu-12377/nx769j-resident-widget-persist.patch)
checks readiness before the helper runs. A kernel without the repair
selection or a command line without that option cannot request the move.
The archived generation is specific to this device and backup. Do not
change the pins to admit different contents or reuse a shadow profile
for physical writes.

### First boot and pre-restart catalog

The first capture closed with 21,344,956 bytes and an orderly receipt.
The cache and LS markers both reported `moved=2 status=0` at 35.730131
and 35.730160 seconds. Data reached stage 4 at 35.946360 seconds.
The two markers report the result after all four operations.

The five complete GOP frames and 13 MINI frames contained no Home
sample. GOP 6 stopped at 790 of 2,480 rows. No scripted gestures ran.
GOP 3 showed 5:58 at 126.392719 s. MINI 7 showed 5:59, GOP 4 showed
6:00 and GOP 5 showed 6:01. The final MINI showed 6:02 at 308.417864 s.
The clock area's peak channel minimum fell from 255 to 205 at MINI 7.
Subsequent clock masks used a threshold 12 below the observed peak.
The full-size digits were 253–262 pixels high with two 53-pixel colon
marks. The rendered clock remained legible through the change of hour.

Before the next boot, the read-only catalog check in
`r348-restart/logs/rebuilt.json` found new active file IDs 63748 and
63744 and both saved originals, 59917 and 43754, at their expected
extents. The check also found both archived Up Next directories and
a new timeline directory. It did not read the contents of replacement
files. Fresh IDs alone cannot prove the new plugin links.

### R348 restart on retained Data

`r348-restart` reused the same image and volume. Both markers reported
`moved=0 status=37` at 29.238130 and 29.238168 seconds. Darwin error
37 is `EALREADY`. With the two original archives present and a live
replacement name, the helper returns before reading any replacement
contents. Data reached stage 4 at 29.725320 s. The 62,103,792-byte
capture closed with an orderly receipt, nine complete GOP frames and
60 MINI frames. No MINI rows failed and no MINI frames were dropped.
Exclude GOP 10 at 1,065 of 2,480 rows.

| Sample | Boot seconds | Pacific time on December 27, 2026 | Visible evidence |
| --- | ---: | ---: | --- |
| MINI 5 | 67.400790 | 06:05:28.790 | Lock clock reads 6:05 |
| GOP 3 | 72.200759 | 06:05:33.590 | Same clock with 257–262 pixel digits and two 53-pixel colon marks |
| MINI 8 | 92.608979 | 06:05:53.998 | First Home sample shows 27, Weather and Calendar |
| GOP 4 | 92.615880 | 06:05:54.005 | Sunday 27 and both widget labels |
| GOP 5 | 122.634206 | 06:06:24.023 | All four regions match R343 GOP 7 pixel for pixel |
| GOP 9 | 257.932885 | 06:08:39.322 | Same weekday, date and labels |
| MINI 60 | 306.832600 | 06:09:28.222 | Date and both labels retained |

The nearest of seven WALL readings gives each local time. Their offsets
from boot time agreed within 29 µs. The following checks use half-open
RGB rectangles and the same reference frames for all samples.

* On 144 × 320 MINI images, the date rectangle was
  `(85,35)–(107,49)`. Label rectangles were `(23,78)–(49,85)` and
  `(93,78)–(119,85)`. All 53 Home samples matched the three masks of
  R343 MINI 17. The R338 Waiting state differed at 25, 35 and 36 pixels.
* On GOP images, the [date and label rectangles](#r337-and-r338-home-observations)
  used all channels below 100 for the date and above 218 for labels.
  The weekday rectangle `(655,210)–(890,269)` used red above 200 and
  both other channels below 120. Relative to R343 GOP 7, GOP 4 differed
  by 8, 2, 1 and 3 mask pixels for weekday, date, Weather and Calendar.
  All four masks matched exactly in GOP 5–9. GOP 5 and 6 also matched
  the raw RGB values throughout those regions.

This confirms the rendered date and labels across one physical restart
of the repair image. The samples do not show a live midnight update,
an acknowledged timeline delivery or the outcome of switching to
another kernel. No calendar events or notification contents were used.

## R346 on physical Data

The first `r346-data16` boot after R347 used the 24A446 D94AP
physical 16 GiB volume. The kernel SHA-256 starts with
`0337dc8aa5941ac5`. See the [image and capture identifiers](NX769J-GPU-AIR-CACHE.md#recheck-the-captures).
All four GOP and nine MINI frames passed row checks and matched the
saved images. There were no dropped MINI rows. Seven WALL offsets
agreed within 16 µs.

| Sample | Boot seconds | Pacific time on December 27, 2026 | Visible clock |
| --- | ---: | ---: | --- |
| MINI 4 | 79.780117 | 03:59:50.135047 | 3:59 |
| MINI 5 | 89.147262 | 03:59:59.502192 | 4:00 |
| GOP 3 | 89.153700 | 03:59:59.508630 | 4:00 |
| GOP 4 | 111.592100 | 04:00:21.947030 | 4:00 |

In both full-size clock samples, thresholding each RGB channel above
240 produced three digits 254, 262 and 262 pixels high and two 53-pixel
colon marks. The clock had advanced about half a second before the
WALL hour boundary. The nearest host timestamp at WALL poll 12 was
636.508 ms ahead of XNU. These samples show a visible hour change.
They leave the exact transition time and panel presentation unknown.

The image selected root identity mode 3, with no widget or Calendar
isolation. It checked 219 native and 52 staged apps at 36.162929 s
and reached Data stage 4 at 36.645453 s. Four successful `lsd` rename
samples ended at 56.304114 s. Their paths were absent. The first of
13 sampled chronod surface operations occurred at 69.512384 s.
No automated gesture ran. Neither of the final two MINI samples
matched the known Home date and label regions. The last image came
at 117.220770 s. The saved timeline in `logs/calendar.json` describes
the historical rollback. It cannot establish what chronod loaded from
the mounted volume or what appeared on Home.

### Ordinary restart

`r346-restart` used the same physical image and retained Data. The
closed capture has 45,004,029 bytes and SHA-256
`f8029765aa57693549f08e16df2e8902e6082fe40b8ca1544d31850575cf244b`.
Seven GOP frames and 32 MINI frames completed. Exclude GOP 8 at
1,313 of 2,480 rows. Seven WALL offsets agreed within 17 µs.

| Sample | Boot seconds | Visible evidence |
| --- | ---: | --- |
| MINI 5 | 80.380262 | 5:33 |
| GOP 3 | 86.922982 | 5:34 |
| GOP 4 | 146.975575 | 5:35 |
| GOP 5 | 206.960015 | 5:36 |
| MINI 13 | 228.804276 | First Home sample matches the old R338 widget state |
| GOP 6 | 232.028837 | Monday 21 and both Waiting labels on Sunday 27 |
| GOP 7 | 262.129086 | Same date and labels |
| MINI 32 | 310.628776 | Same old state at the end of sampling |

Both Home GOP frames matched R338 GOP 7 exactly in both label
rectangles. The date region differed at zero and 35 of 19,008 pixels
respectively. Thresholding all channels below 100 produced identical
digit masks. All 20 Home MINI images matched the corresponding R338
date and label masks. No new date appeared during 81.8245 seconds of
sampling. The four recorded `lsd` renames and 15 chronod surface
operations therefore coexisted with the stale display.

The closed post-restart backup in `widget-backup` confirmed that both
stores had zero parent links in all 918 plugins, including all 308
app-hosted records. Both type 2 apps were present alongside placeholders.
All four selected extension records still had parent zero. The main
store changed from ID 53739 to 59917, starting at block 399254.
The SystemDataOnly store kept ID 43754. In the two Up Next directories,
file 59724 replaced 53538. All three cache payloads matched the older
digests. This distinguishes changed file identities from fresh content.

### Physical repair for the closed R346 generation

The [repair](../package/storage/Nx769jWidgetLsPersist.inc) is disabled by
default. It requires a separate physical 16 GiB configuration with
`NX769J_WIDGET_LS_PERSIST=1`, root identity 3, the verified application
alias view, orderly shutdown support and `nx-widget-repair=1`. It runs
before launchd. Ordinary builds keep all four names intact.

1. Check the live volume and transport, the two recorded LS identities,
   allocations, extents and digests, both Up Next directories, all
   three child identities and digests and the expired timeline.
2. Flush the original stores and parent directories. Preserve the main
   and system stores under `.nx769j-widget-main` and
   `.nx769j-widget-system`. Only after both succeed, preserve the
   timeline and snapshot directories under
   `.nx769j-com.apple.CalendarWidget.CalendarUpNextWidget` within their
   respective parents. Each rename is exclusive and constrained to the
   held directory. Each attempt is followed by a directory flush and
   verification. No event database, preference or permission is changed.
3. On error, verify the actual names and restore only a proven prefix
   in reverse order. The four renames do not make one atomic operation.
   After a power loss the same repair build can recognize one, two
   or three completed moves, restore the exact originals and stop that
   attempt. A nonzero pending count with an error blocks launchd.
   Changed or conflicting inputs receive no replacement. Existing
   regenerated LS files and a completed archive prevent a repeat.

The success markers are `NX769J WIDGET cache moved=2 status=0` followed
by `NX769J WIDGET repair moved=2 status=0`. They establish successful
preservation only. Confirm the two labels and current local date on
Home, then check them again on an ordinary restart. Do not restore an
older store over a regenerated one.

The [in-memory VFS test](../scripts/test_nx769j_widget_ls_persist.py)
exercised 114 cases with synthetic content and the five read-only
R346 files separately. Both runs passed again with address and undefined
behavior sanitizers. The suite covers all three interrupted prefixes,
invalid order, stale identities, short reads, changed content, denied
moves, late errors, failed flushes, failing rollback and replacement
collisions. It never mounts a volume.

```sh
NX769J_WIDGET_REPAIR_BACKUP="$run/widget-backup" \
  python3 -B -m unittest scripts.test_nx769j_widget_ls_persist
```

## R347 lock screen and Calendar

The closed `r347-ticket` capture on 24A446 contained four complete GOP
images and 13 complete MINI images. The row checks passed for all 17
and no MINI rows were dropped. Physical Data stayed read-only. At
36.525076 s both LS stores moved in the shadow. At 36.530825 s the
Calendar step moved both directories. Both operations returned zero.
Data reached stage 4 at 37.106787 s.

| Sample | Boot seconds | Pacific time on December 27, 2026 | Visible evidence |
| --- | ---: | --- | --- |
| GOP 3 | 150.028200 | 03:14:59.495 | Lock clock reads 3:15 |
| GOP 4 | 210.027808 | 03:15:59.495 | Lock clock reads 3:16 |
| MINI 11 | 231.964553 | 03:16:21.431 | Home with Weather and Calendar labels and a dark banner |
| MINI 12 | 235.976029 | 03:16:25.443 | Same labels and banner over the date |
| MINI 13 | 244.160955 | 03:16:33.628 | Different card layout with 27 visible on the left |

Local times use the nearest of seven WALL readings. The offsets from
boot time agreed within 15 µs. Both lock clocks already showed the
next minute about 505 ms before its WALL boundary. Each had three
bright digits 253–262 pixels high and two 53-pixel colon marks.
The samples leave the exact transition times unknown.

On the 144 × 320 MINI images, the bright label masks matched R343
MINI 17 in both Home samples. The weekday was covered. In the exposed
Calendar area (x 85–106, y 39–45), all 19 dark pixels matched the
verified 27 in R343. The mask differed from the old 21 in R342 MINI 14
at 31 pixels. These checks use RGB channels above 218 for labels and
below 100 for the date. In MINI 12 all 3,480 pixels in the two lower
card regions and labels matched R343 MINI 16 exactly.

The last MINI showed the full day number. The weekday remained too
small to verify. No complete image fell inside any of the
[four horizontal gestures](NX769J-GPU-AIR-CACHE.md#r347-with-the-private-seed).
These previews cannot confirm physical scanout, the precise refresh
time or persistence after restarting.

## R344 lock screen dialog

In `r344-air`, the two LS moves succeeded at 36.613044 s and the
two Calendar moves at 36.619381 s. The primary capture closed with
six complete GOP and 14 complete MINI samples. Exclude the partial
seventh GOP (465 of 2,480 rows) and fifteenth MINI (51 of 320 rows).
The subsequent orderly shutdown failed.

* MINI 4–6 matched the expected lock screen in rows 90–316. MINI 7 at
  130.570850 s showed a centered system information dialog. It was
  still present in MINI 13 at 305.944013 s. GOP 4–6 retained the lock
  screen wallpaper with dimmed edges. The large clock advanced from
  2:23 in GOP 3 to 2:26 in GOP 6. The dialog covered the area used for
  scene matching. No automated gestures ran.
* At 302.751754 s touch delivery still showed zero presses. Physical
  contact occurred near the end. MINI 14 at 308.440972 s showed a
  Home grid and all 308 pixels in the Calendar day-number region were
  white. This matches R343's initial placeholder. The capture contains
  no later complete Home sample to confirm a refreshed date or labels.

The [timing results](NX769J-GPU-AIR-CACHE.md#r344-without-scripted-swipes)
cover a different interaction. Keep the scene check in place. A dialog
over the lock screen is ineligible for the scripted sequence.

## R343 expired Calendar cache

`r343-widget` retained the R342 shadow, root projection and R272 addon.
The command line changed from `nx-widget-ls=1` to `nx-widget-ls=2`.
The kernel and driver pack changed too. The read-only physical base
was reported at 34.754596 s. The shadow grew at 36.113642 s. At
36.797164 s both LS stores had moved with status zero. At 36.802846 s
the [Calendar step](../package/storage/Nx769jCalendarCache.inc) reported
`moved=2 status=0`. Data reached stage 4 at 37.388859 s.

The combined step verifies the saved LS pair, two Up Next directories
and three pinned cache files. It preserves the directories under
exclusive names in the shadow before launchd. On failure it checks
restoration in reverse order. An uncertain rename or rollback with
nonzero `moved` stops the trial. It leaves events and preferences alone.

The closed capture contained 42 complete MINI and eight complete GOP
samples. GOP 9 stopped at row count 328 of 2,480. Times below use
Sunday, December 27, 2026 in US/Pacific.

| Sample | Boot seconds | Local time | Observation |
| --- | ---: | ---: | --- |
| GOP 3 and 4 | 123.734635, 134.350883 | 01:56:11, 01:56:22 | Large 1:56 digits and colon visible |
| GOP 5 | 172.032153 | 01:56:59.504 | Large clock already reads 1:57 |
| MINI 15 | 197.442982 | 01:57:24.915 | First Home sample has an empty date region |
| GOP 6 | 200.976292 | 01:57:28.448 | White Calendar card, both widget labels present and Calendar app icon at 27 |
| MINI 16 | 201.234613 | 01:57:28.707 | Upper widget area covered by a dark banner |
| MINI 17 | 212.217139 | 01:57:39.689 | First stable Sunday 27 match |
| GOP 7 and 8 | 231.025310, 271.025844 | 01:57:58, 01:58:38 | Sunday 27, Weather and Calendar confirmed |

All 19,008 pixels in the GOP 6 day-number rectangle were white.
The old Monday 21 seen in R341 and R342 was absent from the visible
date samples. The refreshed date was also absent from the first Home
sample. From MINI 17 through 42 both widget bodies and labels matched
the stable R341 reference. GOP 7 and 8 matched R339 GOP 7 in those
regions. The capture leaves a gap around the transition. It establishes
neither an exact refresh time nor persistence across boots.
The [first swipes](NX769J-GPU-AIR-CACHE.md#r343) still overlapped
compiler activity.

## R342 clock and widget refresh

The closed `r342-pack` capture on 24A446 yielded seven complete GOP
frames and 41 complete MINI frames. The eighth GOP frame had only 1,724
of 2,480 rows. The following times use Sunday, December 27, 2026 in
US/Pacific (UTC−08:00). Estimates from the adjacent WALL readings
agreed within 11 µs. The [AIR report](NX769J-GPU-AIR-CACHE.md#recheck-the-captures)
identifies the source list, installed images and CDC capture.

| Sample | Boot seconds | Local time | Local image check |
| --- | ---: | ---: | --- |
| GOP 3 | 124.777210 | 01:25:26.207 | Large lock clock reads 1:25 |
| GOP 4 | 138.836011 | 01:25:40.266 | Same visible digits and colon |
| MINI 12 | 180.710979 | 01:26:22.141 | Final minute digit changed to 6 |
| GOP 5 | 201.485941 | 01:26:42.916 | Weather and Calendar labels present. Calendar widget still shows Monday 21 while the app icon shows 27 |
| MINI 15 | 203.110935 | 01:26:44.541 | Dark banner across the upper part of both widgets |
| MINI 16 | 212.718826 | 01:26:54.149 | First stable Sunday 27 match |
| GOP 6 | 226.527030 | 01:27:07.957 | Sunday 27 and both widget labels |
| GOP 7 | 256.527243 | 01:27:37.957 | Same date and labels |

In full-size lock frames, the three bright digits were 254, 258 and
257 pixels high with two 53-pixel colon marks. Their masks matched the
corresponding digits in R341 GOP 4. On Home, local OCR read Monday in
GOP 5 and Sunday in GOP 6 and 7. The initial day number matched the
R338 digit shapes. Both final widget regions and their labels matched
R339 GOP 7 pixel for pixel. The corresponding MINI regions matched
the stable R341 reference from sample 16 through 41. There is no
complete screen sample during the first horizontal swipe, so the
banner's duration and effect on input remain unknown.

## R339 on the grown shadow

R339 used the same mode 1 root projection and 16 GiB volatile geometry
as R338. The mount grew to 4,194,304 blocks at 35.159579 s. The two
saved stores moved aside at 35.521122 s with `ready=1 apps=0 moved=2
status=0`. Data reached stage 4 at 35.901796 s. The last observed shadow
report at 284.693704 s still showed physical writes disabled.

The ordinary root FSID changed from `0x01000001` to `0x01000000` at
52.798338 s. The explicit real-device sample retained `0x01000001`.
All five allowlisted application and extension paths matched. The trace
contains 12 aligned, timestamped LSFS rows and a further untimed
MobileCal observation without a full path. Console echoes add no samples.
The last successful sampled `lsd` rename swap occurred at 102.188630 s.
Chronod surface activity appeared at 115.272656 s. The final PRESENT
report at 304.649079 s had 1,312 offers, three completions and 1,312 copies.

All three verified Home frames showed **Sunday 27**, the Weather and
Calendar names and **Location Access Needed** inside Weather. Times below
use the recorded WALL values of 1798360097.815874 at 216.294468 s and
1798360160.019993 at 278.498588 s. The first two frames fall between
these anchors. The final time extends the last anchor by 10.125686 s.

| GOP | Sample in seconds | Pacific time on Sunday, 2026-12-27 | PNG SHA256 |
| --- | ---: | --- | --- |
| 5 | 233.525895 | 00:28:35.047 | `2d410fcbc07bc8ef8385d40b7b2389ef832ef2ec0d4b87b486656b0f2dac12b9` |
| 6 | 258.624042 | 00:29:00.145 | `55e9304047b1e262225e1f6cf38cd8e94204d3b0836e7747c71be28bd090c90d` |
| 7 | 288.624274 | 00:29:30.146 | `232bd20fbcad194560232e531b312b7827821e2f8dc0a27f1560459a36db35b7` |

R338 and R339 provide a same-geometry comparison. In the two runs with
isolation, R337 and R339, the widget date matched the boot's local day.
R338 retained the old records and old date. These separate boots do not
establish a live midnight transition, an extension process launch, a new
timeline receipt or persistence across an ordinary restart.

The R339 install receipt verifies the A pair. Its final CDC receipt
reports completion and orderly shutdown. The 41,519,599-byte capture
has one lease and a one-byte trailing fragment, with no explicit loss
marker, panic or watchdog reset.

| R339 record | SHA256 |
| --- | --- |
| `boot_a` | `ee094d573b98365a4893fbeb80e87815cdf02dc553948cc8366d0a05519560b7` |
| `vendor_boot_a` | `5c6f7831236080331f375ec36bb9765b743f42618185f15200ec4f4d1065d27e` |
| Kernel | `de9de951c9a638a73e84b24845a61a90b66ff113e78e1442341ad1d7fbbecfb4` |
| Root identity patch | `92a06304833f9db2b301045f07098875d5030a4aeb1cefe631052ba01dd5c147` |
| Widget isolation helper | `70c1176b5cb41c6eee388415754175d82d5c81db42c0c40a5449e026e3bc8f9f` |
| CDC | `2e19635b73305d20a8071745dd4f98c594f60561c410fd9d20f732b3054df63f` |

## R337 and R338 Home observations

Both boots used 24A446 D94AP, root identity mode 1 and application aliases.
Both closed captures have matching final byte counts and orderly receipts.
The table uses verified full-size GOP files, with the date and label regions
read locally. Boot seconds are the GOP sample time. Pacific dates use the
saved `US/Pacific` setting at UTC−08:00 and the kernel WALL samples on
either side of each frame. The before and after estimates agree within
10 microseconds. The times below are rounded to a millisecond.

| Boot and GOP | Sample in seconds | Pacific time on Saturday, 2026-12-26 | Calendar date | Weather and Calendar labels |
| --- | ---: | --- | --- | --- |
| R337 5 | 237.438139 | 23:28:34.906 | Saturday 26 | Weather, Calendar |
| R337 6 | 262.529638 | 23:28:59.997 | Saturday 26 | Weather, Calendar |
| R338 6 | 229.133525 | 23:58:24.558 | Monday 21 | Waiting…, Waiting… |
| R338 7 | 259.225008 | 23:58:54.649 | Monday 21 | Waiting…, Waiting… |

For each frame, add the difference between its sample time and the
timestamp on a WALL row to that row's Unix time. Both runs bracket
the two frames with polls 36 and 48. The two estimates measure agreement
between the device clocks. They do not measure absolute clock accuracy.

| Run | WALL 36 boot s | WALL 36 Unix s | WALL 48 boot s | WALL 48 Unix s |
| --- | ---: | ---: | ---: | ---: |
| R337 | 216.295149 | 1798356493.762918 | 278.508499 | 1798356555.976273 |
| R338 | 216.333621 | 1798358291.758017 | 278.508559 | 1798358353.932962 |

The R338 samples precede midnight. Both date crops and both label pairs
match R331 GOP 5 exactly. In 1116 × 2480 RGB coordinates the three
rectangles use half-open bounds `(655,270)–(831,378)`,
`(180,603)–(375,655)` and `(720,603)–(922,655)`. The date and label
regions of the last five lower-resolution MINI samples were stable within
each boot. These are host-side captures of rendered buffers. No physical
panel measurement or calendar event data is included.

The Weather body read **Location Access Needed** in both boots. Saved
launchd overrides in file 559 disable `com.apple.locationd` and
`com.apple.geod`. The 24A446 job cache contains both jobs. This limits
location service availability. The widget text cannot identify the
app's authorization state, prove an extension launch or establish that
forecast data was available. No permission or service setting was changed.

### What changed between boots

* R337 isolated both historical stores at 36.680004 s and reached Data
  stage 4 at 37.243002 s. The 13 LSFS records include matching root,
  MobileCal, Weather, Preferences and extension paths. The ordinary root
  query returned `0x01000000` at 55.696121 s. The explicit real-device
  query retained `0x01000001` at 55.748206 s. MobileCal and Weather
  path matches occurred from 79.342793 to 79.944006 s, after all three
  MCM sample windows closed. Two successful rename swaps at 103.554273
  and 103.555565 s have no path attribution. A chronod surface operation
  appeared at 115.529831 s. The last PRESENT report at 307.336139 s
  recorded 1,273 offers, three completions and 1,273 copies.
* R338 grew the volatile view to 4,194,304 blocks at 35.260035 s.
  The original 3 GiB backing remained read-only. There was no widget
  store isolation request. The sole timed LSFS sample at 54.333367 s
  returned the same projected root device. No allowlisted application
  or extension sample appeared. Four successful `lsd` rename operations
  ended by 58.068403 s. Fourteen timed chronod surface rows start at
  66.790437 s. This activity alone did not restore either label. The
  last PRESENT report at 297.396980 s recorded 1,210 offers, three
  completions and 1,210 copies.

Both volatile storage geometry and store selection differ. The R338
result establishes that the projection alone did not recover this saved
state in that run. The R337 pixels establish a visible recovery. The
captures do not contain a readback of newly created LS records, a direct
CalendarWidgetExtension activation or an acknowledged timeline reload.

Mode 3 uses the same projection without the LSFS probe or any database
operation. Host checks cover both 16 GiB configurations. This mode has
no device result in this comparison. A persistent recovery would need
the system to retain the repaired records across an ordinary boot.
Repeatedly moving the saved stores would discard that benefit. Keep
`NX769J_WIDGET_LS_SHADOW` and `nx-widget-ls` out of ordinary builds.

### Closed inputs

The installation receipts verify both image pairs. The CDC captures
contain 40,422,197 bytes for R337 and 45,610,819 bytes for R338.
R337 used the closed trace parser. R338 was checked directly against
the closed WALL, HFSX, LSFS, service and PRESENT rows. The comparison
uses no new device operation.

| Record | R337 SHA256 | R338 SHA256 |
| --- | --- | --- |
| `boot_a` | `80a18e500b98e76047935232cdd05cf631278021f82b23194f2304fed10f6a75` | `01187a9ff5e475ef754664f75fbd15839cf094e4cfff9376e675e6350afaccb4` |
| `vendor_boot_a` | `e5db01c36fc18db51965e86f11d1b193a30c7d220c3c784eeae0024c36ae13b6` | `e16c521bb07a9c427f8c1dc7fa1b975f2f0515955451837ef5b4a77471bf69d4` |
| Kernel | `c6e90e7b073c3220f29b70a0a8eb7443e28b2b9843c235dc9e1e3f11b5f29068` | `ae7eff5fadf46d8090bdaaf5861aa3235f931bfd5eb8ea578089e2831d844cca` |
| Root identity patch | `269db1baac2c79014ab7b69c8ffe8791435b5858ce05f7920a027331f69fb8cc` | `92a06304833f9db2b301045f07098875d5030a4aeb1cefe631052ba01dd5c147` |
| CDC | `307945d7467f59d302d49f0558ee71e8b973ec5fa93294a0664bf39a3e641373` | `3887c6b907014c91881c66cac7f5f48da5e2589de5b649dc2965f15efbaad7bb` |
| Earlier GOP in the table | `5adf5291168060aaaf5375526bf15a1eadbbafaabdafcba94bde159f36efa278` | `d2d450dca492024a0e07ec5f8e32745e66cb8993aa58379db4fd943835dc7e1a` |
| Later GOP in the table | `512d8aceb52c264827d6f4ef32334eb72f0758c1d325d1340931641f6ab00b4f` | `1ff0d8932d90b8764ee6fd9b5769bf5610116e52720757f066ca84a47e7f54c2` |

## Offline R292 clone and shadow boundaries

The host-only R292 16 GiB clone contains both original stores at their
original locations. Its recorded image hash begins `9bb0a32f5a86`.
The check read the HFSX header, catalog and two data forks from
`r291b-16GiB-host.raw.gz`. It stopped at logical byte 2,810,310,656.
It did not mount the clone, read the remaining tail or recompute the
whole image hash. None of the 92 ranges in the R315 growth plan overlaps
the three store extents.

The catalog parent chain is `2 → 53 → 281 → 291 → 294 → 6728 → 6730 → 6732`.
Both files have owner and group 501 and permissions 0660. Both exclusive
archive names are vacant. Extents below use 4 KiB blocks relative to HFSX.

| Catalog ID | Logical bytes | Start block × count | SHA256 of logical contents |
| --- | ---: | --- | --- |
| 53739 | 11,726,848 | 367733 × 2863 | `cde1bde478f1fa4445d12f96e4e4952911654cc3215f25115da9be708011c5fc` |
| 43754 | 11,152,876 | 682626 × 1537 and 684925 × 1186 | `2243912e92a7c08bb08bd49bc7cb13470b0cabab1ddd4c7e348125c2e663ddec` |

Matching contents do not authorize the widget experiment on a pre-grown
or physical disk. The ordinary trial accepts 786,432 mounted blocks.
The growth variant requires an admitted 786,432-block original, a
successful native shadow extension, 4,194,304 blocks in both the mounted
view and the owner report, and a live shadow with remaining budget.
Both profiles check the original file locations and digests before
renaming either file. Neither profile modifies the original backing.

The in-memory VFS tests cover 91 original and 98 grown cases with both
synthetic bytes and the pinned R295 rollback. A second visit to the same
shadow makes no further move. With the pair already archived it returns
`ENOENT` before regeneration or `EEXIST` after new stores appear. A new
pair with different IDs and no archives returns `ESTALE`. These refusals
leave `moved=0`. A new volatile boot starts from the old base again.

### Preflight and interrupted-state interpretation

The read-only [archive audit](../scripts/nx769j_display_widget_archive.py)
can reconstruct selected windows of the 16 GiB target without decoding
the entire compressed clone. It checks the canonical R315 plan, validates
the digest of each overlapping target range and reads unchanged bytes
from the R295 backup. The saved plan required 65,970,293 input bytes and
14 of 92 delta rows. The primary and alternate headers, internal journal
metadata, allocation map and catalog matched the reference windows.
Both original stores and the older archives 30721 and 39172 retained
their IDs, names, data extents and digests.

The result `pinned_pair` means the limited offline preconditions matched.
It cannot establish a current device, a userspace authorization, a complete
filesystem check or permission to write. The planned view always describes
the original target. After an interruption only a separate, closed raw
snapshot can supply evidence of the resulting names. A pending journal
requires recovery on an independent copy before any name-based decision.
The audit performs no recovery.

| State | Observed condition and interpretation |
| --- | --- |
| `journal_replay_required` or `unclean_snapshot` | The audit stops before reading the catalog. The name state is unknown. |
| `pinned_pair` | Both exact originals occupy the active names. Both destinations are vacant. Only this state passes the bounded preflight. |
| `pinned_pair_changed_context` | The two originals match, but at least one reference metadata window changed. Preserve this snapshot for review. |
| `interrupted_after_main` | Only the first original moved to its exclusive name. Preserve both originals. The snapshot cannot establish the interrupted operation's durability. |
| `both_archived` | The two verified originals occupy the saved names. Neither active name exists. No further move is needed. |
| `partial_replacement` or `replacements_present` | One or both new names exist alongside the pinned archives. Preserve the new records. The audit does not open their contents or certify registration. |
| `changed_or_missing` or `conflicting_names` | The identities or order do not match the expected transaction. Avoid automatic retries or replacement. |

Malformed metadata, crossed IDs, changed digests and missing historical
archives fail the check. Every report keeps `authorizes_write=false`.
The earlier R281 recovery verified one file. Two exclusive renames can
leave an intermediate state, even after the first rename succeeds. An
offline name comparison cannot provide atomicity across a power loss.

```sh
python3 -B scripts/nx769j_display_widget_archive.py --plan "$PLAN" --rollback "$ROLLBACK"
python3 -B scripts/nx769j_display_widget_archive.py --image "$CLOSED_16G_RAW_CLONE"
NX769J_WIDGET_LS_PLAN="$PLAN" NX769J_WIDGET_LS_ROLLBACK="$ROLLBACK" \
  python3 -B -m unittest scripts.test_nx769j_display_widget_archive
```

## R336 capture and build

R336 verified a consistent device number and canonical path for the root,
three apps and both widget extensions as seen by `lsd`. The kernel stopped
before a complete Home preview.

The 24A446 D94AP run on 2026-12-27 used XNU 12377.121.6, the application
aliases and the original 3 GiB HFSX shadow. The candidate manifest and
resident object receipt both select `root_identity=1` and
`widget_ls_shadow=true`. The installation receipt verifies the A pair.
The closed CDC receipt reports a boot fault, 908,674 bytes and a return
to the recovery port. One boot lease and no explicit drop reports were
found. The receiver has no independent lost-byte count.

| R336 input or record | SHA256 |
| --- | --- |
| `boot_a` | `1530f031902da0958a8ed322d81ca45eed58ee1b4260dbad7df7f8ce4af42282` |
| `vendor_boot_a` | `096035ba87a9afd7c6a6055ead9d35dbe02fbe7fada2a79374cf46641a79dace` |
| Kernel | `46ca3a1c9a50a0f61a93dffab403c449c76f35ee0139b6a4993323da948c3963` |
| Root identity patch, entry 165 | `269db1baac2c79014ab7b69c8ffe8791435b5858ce05f7920a027331f69fb8cc` |
| Widget shadow patch, entry 166 | `005832681a89cc9c59f1e78a77e81e63918158534e07c210a5d73906e1d5fd0c` |
| `handset-cdc/cdc.raw` | `d011edc176f3c6cbe73bd6a48ba950bbdb4570fbe4048fa9163630f834f4b320` |

### What LaunchServices saw

The original OS sits below the SystemOS union. The visible root vnode
belongs to SystemOS. The apps under `/Applications` belong to the lower OS.
Mode 1 changes the device number in the user-visible root metadata to
match the lower OS. The live mounts, non-root file IDs and explicit real
device queries retain their original identity. Mode 2 observes the
original answers. Both modes collect fixed, bounded `LSFS` samples.

At 36.119557 s the namespace check accepted 219 native and 52 staged
applications. At 36.789567 s `WIDGET LS ready=1 apps=0 moved=2 status=0`
confirmed that the two saved stores had been moved aside in the volatile
shadow. Data reached stage 4 at 37.354708 s. At 104.431090 s the last
shadow report still showed physical writes disabled.

The 13 unique samples comprise the following six pairs plus one explicit
real-device query. Times are kernel log seconds since startup. Each pair
contains one query without a full path and one with an exact path match.
The device columns show the physical mount ID and the first word of the
actual `ATTR_CMN_FSID` buffer returned to `lsd`.

| Slot and target | No path | Exact path | Raw | Returned |
| --- | ---: | ---: | --- | --- |
| 0 root | 55.816274 | 55.816455 | `0x01000001` | `0x01000000` |
| 3 Preferences | 69.539227 | 69.539545 | `0x01000000` | `0x01000000` |
| 1 MobileCal | 79.895289 | 79.895552 | `0x01000000` | `0x01000000` |
| 4 CalendarWidgetExtension | 79.956695 | 79.956546 | `0x01000000` | `0x01000000` |
| 2 Weather | 80.391292 | 80.391565 | `0x01000000` | `0x01000000` |
| 5 WeatherWidget | 80.454931 | 80.454831 | `0x01000000` | `0x01000000` |

Slot 6 at 55.859387 s used `real=1` and returned `0x01000001` unchanged.
Slot 7 covers a volume query that substitutes the mount root for a child.
No slot 7 sample was captured. These samples establish the metadata
answers. A query for an extension's directory does not establish an
extension process launch.

### Relationship to the earlier stores

The [saved-store audit](NX769J-CALENDAR-REFRESH.md) reads the original
R295 rollback of R291b with its pending journal. Main file 53739 and
SystemDataOnly file 43754 each contain one root container at
`0x01000001` and zero parent units for both widgets. The new stores
created during R336, if any, were confined to the volatile overlay.

The built-in scanner obtains a volume node at `0x186eb2884` and checks
it against the root volume. It reads the volume node's device ID at
`0x186eb22cc`. Parent lookup reads the app node's own ID at
`0x186dea93c`. The URL provider's cold lookup at `0x18ff818e4` asks
for `ATTR_CMN_FSID` using a 12-byte buffer and flags `0x21`.
The first 32 bits of the returned FSID supply the device number.
At `0x186deafb8` a device mismatch rejects the record before alias
comparison. Offline execution of that comparison on saved container
data rejected all 304 paths under `/Applications` per newer store when
given the lower OS ID. Modeling the same lower OS ID for the new
container let all 304 reach the next check. This replay stops before
alias comparison and makes no registration calls. The broader count
of 308 in the earlier audit includes four paths outside `/Applications`.

The five allowlisted file IDs begin with `0x0fffffff`. R336 packs
64-bit object, link and parent IDs. The 24A446 URL routines load the
inode and file ID into 64-bit registers at `0x18ff858cc` and
`0x18ff85168`. An isolated instruction replay preserved all five
values through both the link-ID and fallback paths. The LS bookmark
path uses a canonical string. No high-bit truncation was observed here.

### R334 and R336 service and display checkpoints

| Observation | R334 seconds | R336 seconds |
| --- | ---: | ---: |
| Personal persona 1000 registered | 51.320785 | 52.844147 |
| SpringBoard activation, PID 30 | 52.929708 | 54.428412 |
| First sampled chronod surface activity | 70.665792 | Unobserved |
| SpringBoard opened IOCoreSurfaceRoot | 76.376584 | 110.777755 |
| SpringBoard opened AGXAccelerator | 78.347319 | 112.274002 |
| First GOP phase change to other | 79.956907 | 113.845279 |

R334 used the existing stores. Its kernel SHA256 was
`f16f839dd731ffaaadb735a1e8d54e6cfced0ae15d4831c66f8a230b3f98b109`
and its closed CDC SHA256 was
`5deceb3a83135af831b163715499ce1eb09dd364b329118208fde4ddc0e07e0c`.
R336 changed both the root identity and the startup store selection.
The two observations cannot isolate the time spent in either change.

The three MCM counters reached their limits of 40 by 60.014102 s for
system requests, 61.324451 s for replies to `lsd` and 61.382990 s for
ordinary requests. No sampled reply reported an error. These windows
ended before the Calendar and Weather lookups. They cannot establish
the outcome of later class 4 requests.

Both `lsd` syscall error quotas reached 72 by 61.562117 s. Eight bounded
file-protection probes saw regular files on read-only root APFS with
successful getattr and an unsupported protection-class request. The
separate update counter recorded successful renames at 58.454103,
104.055110 and 104.432160 s, then successful rename swaps at 104.438125
and 104.439503 s. The syscall diagnostics contain no filenames. They
cannot identify which database, if any, was published. No direct
`lsd` or MCM service exit was captured.

Both SpringBoard opens in the table returned zero. Backboard framebuffer
selectors 72 and 6 returned the same nonzero results in both boots.
The last R336 PRESENT sample was at 104.736900 s with one offer, one
completion and one copy, before the observed transition away from the
logo. The preview index lists only the first image as complete. The last
timestamp was 114.311869 s and the capture ended in a ticket-lock panic.
The trace cannot establish Home, a new parent record, Calendar or Weather
widget activation, a fresh timeline or a panel image.

## Offline replay

Use a closed capture with a matching sibling `record.json`. The optional
rollback supplies historical records in a separate JSON section. The
optional gate replay needs Unicorn and the matching owner cache. The
ordinary synthetic tests require neither private data nor an emulator.

```sh
python3 -B scripts/nx769j_display_widget_trace.py "$RUN/handset-cdc/cdc.raw" --rollback "$ROLLBACK"
python3 -B scripts/test_nx769j_root_identity.py --gate "$CACHE" "$ROLLBACK"
python3 -B -m unittest scripts.test_nx769j_display_widget_trace
```
