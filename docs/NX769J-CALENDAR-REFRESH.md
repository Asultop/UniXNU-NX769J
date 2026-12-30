# Calendar Up Next refresh on NX769J

Applies to iOS 27.0.1 build 24A446, D94AP. Addresses below are unslid
addresses from the matching system cache or MobileCal executable.

## R348 cache scope

The [R348 build and boot record](NX769J-WIDGET-LSFS.md#r348-physical-repair)
covers the physical 16 GiB HFSX image. It binds
`NX769J_WIDGET_LS_PERSIST=1` to `--widget-ls-persist` and a single
`nx-widget-repair=1`. It uses the ordinary alias view, root identity
3 and orderly shutdown. Both `NX769J_CALENDAR_CACHE` and
`NX769J_WIDGET_REFRESH` remain zero. Those switches belong to the
earlier RAM trials. No separate Calendar boot option is active.

The R346 restart showed Monday 21 and two Waiting labels on Sunday
27. Both saved LaunchServices databases lacked parent links and all
three cached Up Next payloads still matched the previous backup. The
last pinned timeline entry was December 22, 2026 at 07:59:59 UTC.
The [physical helper](../package/storage/Nx769jWidgetLsPersist.inc)
requires a clock after that entry and before 2100 UTC for a new attempt.

| Up Next data | Parent ID | Directory ID | Required files and logical bytes |
| --- | ---: | ---: | --- |
| Timeline | 26897 | 26898 | 29447 (18,744) |
| Snapshots | 30368 | 30369 | 59724 (19,864) and 30374 (19,864) |

The [cache checks](../package/storage/Nx769jCalendarCache.inc)
use exact IDs, parent relationships, child counts, owner and group,
link counts, regular file sizes and SHA-256 pins. The physical build
binds 59724 to its verified payload. The shadow build still expects
53538. A changed ID or digest causes refusal. The only target name
is `com.apple.CalendarWidget.CalendarUpNextWidget` under each of the
two verified parents. The operation preserves both directories under
exclusive names and leaves events, calendar configuration, accounts,
placeholders and permissions untouched.

R348 moved both directories after preserving both LS stores. It returned
`NX769J WIDGET cache moved=2 status=0` on the first boot. That boot
stayed on the lock screen. Before restart the read-only catalog
check found the original children in both archived directories and a
fresh timeline name under 26897. It found no replacement snapshot
name under 30368. The readback checked names and file identities only.
It did not parse a new timeline or establish an extension activation.

On the [first retained-Data restart](NX769J-WIDGET-LSFS.md#r348-restart-on-retained-data),
both steps returned `EALREADY` with zero moves. The first Home sample
at 92.608979 seconds already showed 27, Weather and Calendar. All 53
Home MINI frames retained those masks. The full-size frames confirmed
Sunday 27. The previous Monday 21 and Waiting labels were absent.
This result verifies what Home rendered on December 27, 2026 after
one restart. It leaves refresh across midnight, process ownership of
the new timeline and behavior on later dates unmeasured.

The [ordinary R349 boot](NX769J-WIDGET-LSFS.md#r349-ordinary-boot)
also retained Sunday 27 and both widget labels with repair disabled.
Five consecutive MINI samples matched the successful reference before
the CDC interruption. This check covers the same local day only.

## What R322 established

R322 isolated the saved Up Next timeline and snapshot directories
in the volatile HFSX shadow. The driver reported physical writes
disabled. Home showed the current Calendar icon and a placeholder
widget. Eight PMIC-backed samples advanced from a time more than
four days after the last saved timeline entry.

The trace confirms chronod activity and a Calendar Intents process.
Neither identifies a CalendarWidgetExtension run. The script returned
Home and swiped between pages without launching Calendar. LaunchServices
knowing the bundle identifier does not establish successful descriptor
discovery, an extension session or a completed reload.

The R291b backup contains two matching configured host entries. Both use
the default refresh strategy with disabled and once-only flags clear.
These flags describe saved configuration. The backup has a pending HFSX
journal, and R322 used a volatile overlay.

## Bundle visibility and registration

NX789J `27f726f` publishes same-volume aliases for staged applications
in `userland/init.c`. NX769J also exposes MobileCal under `/Applications`.
R326 checked 219 native and 52 staged applications. Its `APPDIR info=1`
probe checks Safari. The separate offline APFS replay below walks the
entire `MobileCal.app` tree using the board's lookup and directory code.
Eight cold file IDs resolve through the expected parents. All 269 entries
match an independent extraction, including 37 files totaling 6,492,943 bytes.
The projected executable modes allow read and execute access for mobile.

| Bundle relative to MobileCal.app | Saved data container ID | Class |
| --- | ---: | ---: |
| Main app | 9284 | 2 |
| `PlugIns/CalendarWidgetExtension.appex` | 9301 | 4 |
| `PlugIns/FacetimeExtension.appex` | 9292 | 4 |
| `Extensions/CalendarIntentsExtension.appex` | 9310 | 4 |

In the R295 rollback, the main LaunchServices store (53739) and
SystemDataOnly (43754) contain all three extension paths and identifiers.
The two older archived main stores lack them. Each plugin's
MobileInstallation metadata names `com.apple.mobilecal` as its parent.
The saved chronod HostConfigs record names the widget. The five cached
descriptor rows cover controls only. These observations establish saved
metadata and readable bundle files. Live extension discovery, sandbox
access and delivery of a new descriptor remain unverified.

## Why the saved widgets can show Waiting

The R331 preview `05-218724ms.png` shows **Waiting…** under Calendar and
Weather. The Calendar icon shows Saturday 26 and the widget shows Monday
21. The capture SHA256 is
`8aa73df81c5d0dd4731fae6d2aba9c6f89663e857a9846662558ee3e53236435`.
The matching kernel SHA256 is
`16c6efc0d7729f6397482ad9b28f146155c4ddd69df1709accea9e6b3b430cbc`.

At `0x1c505e9d8`, SpringBoardHome asks for the containing bundle of the
widget extension. A nil result takes the `WAITING_ICON_LABEL` branch
at `0x1c505ea14` and skips the successful name cache. The helper at
`0x1c505eacc` creates an LSApplicationExtensionRecord by identifier.
Its resolver at `0x186df2154` tries an existing weak reference first.
The database path reads the parent unit at Plugin offset `0xe0` and
requires Bundle type 2 at `0xa8`. The type 14 placeholders cannot pass.

The following counts use the CSStore unit maps in the R295 rollback,
excluding deleted slots. The app subset counts paths with an exact
`.app/` prefix match to a type 2 record. An extension inside a framework
can legitimately have no parent app.

| HFSX file | Plugin records with zero parent | Bundle records with zero plugin list | App extensions with zero parent | Distinct matching apps |
| --- | ---: | ---: | ---: | ---: |
| 53739 main | 918/918 | 346/346 | 308/308 | 93 |
| 43754 SystemDataOnly | 918/918 | 346/346 | 308/308 | 93 |
| 30721 earlier archive | 768/768 | 294/294 | 158/158 | 50 |
| 39172 R281 archive | 768/768 | 294/294 | 158/158 | 50 |

In the first two stores the Calendar and Weather app units are `0x420`
and `0x42c`. Their widget units are `0x458` and `0x48c`. All four share
container 4, state 1 and device `0x01000001`. MCM file 9309 still names
the correct Calendar parent. The missing LS links also affect applications
that predate the staged aliases. The saved bytes can explain the nil
lookup. The active R331 shadow and the value actually returned to
SpringBoardHome were unavailable.

## Where the links are built

* R288 validated the same-volume application view and archived the
  original main store before launchd. The archive routine verifies and
  renames one file. The ordinary HFSX path in `nx769j_d94_runtime` skips
  both recovery branches. R331 sets the HFSX flag passed to
  `native_gpu_addon_prepare`, which skips the legacy store removal.
  NX789J `27f726f` publishes same-volume aliases before switching root in
  `userland/init.c` and supplies its own job directories. Neither startup
  path reviewed constructs a LaunchServices plugin dictionary.
* The saved launchd cache, file 546, has all 729 stock LaunchDaemons
  entries. Its sole change removes `_LimitLoadToDeviceTree` from
  `com.apple.spaceattributiond`. The saved overrides in file 559 leave
  lsd, chronod, containermanagerd and mobile.installd enabled. The R331
  log reports that it retained these overrides at 35.619878 s.
* The 24A446 built-in scan calls InstalledContentLibrary at
  `0x186f86028`. The callback at `0x1ab0c7800` delivers an available
  main record first and then each extension. LaunchServices creates
  LSInstallInfo with **one record per callback** at `0x186f86184`.
  Applications and standalone extension records take different paths at
  `0x186e7fe30` and `0x186e7fdfc`. A main record alone can therefore have
  no `_LSBundlePlugins` dictionary. Grouped registration can construct that
  key from `extensionBundleRecords` at `0x186f4262c` through `0x186f427ec`.
* Individual registration reuses an existing plugin's parent at
  `0x186f3f3c0` or searches for the last `.app/` prefix. For a new record
  the path goes through `_FSNodeCreateWithURL` and `__LSBundleFindWithNode`
  at `0x186f3f4e8` and `0x186f3f4fc`. The latter can check container state,
  volume identity and canonical path. Registration passes the unit through
  `w2` and `w7` into offset `0xe0` of the 236-byte plugin. If the parent
  resolves, the code appends to or creates the list at Bundle offset
  `0x1f0`. The two system export callbacks use a four-byte null write
  at `0x90`. That write leaves both link fields intact.

These checks found no missing board step for assembling
`_LSBundlePlugins`. The unresolved question is whether the initial
individual registration found the parent and whether that link survived.
The saved stores cannot distinguish these stages. The useful runtime
observations are the result of the app node lookup, the parent returned
to the widget and any later extension activation.

The private workspace methods have side effects. `registerApplication:`
calls LSRegisterURL. `registerPlugin:` first unregisters plugins at the URL
and then passes nil install information to its registration helper.
Grouped built-in registration accepts app and extension records but
checks for secured system content and a caller entitlement. A successful
registration changes LaunchServices state. None of these calls was issued.

### Native invalidation on 24A446

The read-only check of the matching dyld subcaches found three distinct
operations. None provides a targeted repair of a missing parent link.

* `_LSPrivateDatabaseNeedsRebuild` reads status bit 9 for an incomplete
  seed at `0x186e717fc` and `0x186e7184c`. That check does not inspect
  the Calendar extension or its parent.
* `_LSPrivateRebuildDatabaseAtNextRestart:` requests
  `removeDatabaseStoreOnNextOpportunity:` at `0x186e71938`. The server
  checks the caller's entitlement at `0x186eec818`. On startup, the
  loader consumes the request and attempts to remove the main store at
  `0x186eb959c`. The sequence does not preserve the two original stores
  as a pair.
* An immediate database rebuild also checks the caller's entitlement
  at `0x186ee6518`. It can detach application extension records before
  resetting the server at `0x186e7c0f0`. A successful rebuild saves
  state and sends plugin registration notifications.

The physical R346 profile issues none of these requests. It preserves
the active databases and leaves registration to LaunchServices.
Normal Calendar foreground activation can request a new timeline
without a database reset. A refreshed timeline and a valid parent link
remain separate acceptance checks.

## Refresh decisions

| Check | Evidence in 24A446 |
| --- | --- |
| Extension discovery | ChronoCore at `0x22b43cb00` admits an Apple extension with implicit discovery enabled. A restriction before first launch applies to some extensions. Its presence on this Calendar instance is unknown. |
| First unlock and file access | Descriptor and subscription paths check `hasUnlockedSinceBoot` at `0x22b29299c` and `0x22b2a0718`. The scheduler checks the maximum unlocked protection level at `0x22b238cd8` and can defer work. R322 did not capture these results for the widget. |
| Time and network | ChronoCore consults the last requested reload and significant time change at `0x22b3a10a8` and `0x22b3a10f8`. Scheduled activities receive a per-request network requirement at `0x22b270b8c` and related call sites. Offline status alone cannot explain this result. |
| Request scheduling | Visibility, foreground throttling and a subsequent background transition affect pending reloads. A request can precede new pixels by a substantial interval. |

MobileCal declares background fetch and registers `com.apple.mobilecal.refresh`
at `0x100004d20`. It schedules the request when entering the background
at `0x100134d6c` and again in the background handler at `0x100137bbc`.
That handler updates the calendar model without a direct event-widget
reload call. The saved DuetActivityScheduler class C database had no
activity rows after applying committed SQLite WAL frames in memory.
The 24A446 launchd registry starts chronod on demand. Its services and
notifications include registration and environment changes. No verified
boot job requests a Calendar Up Next reload.

## Native verification

R323, R324 and R326 restored the original cache selection. The upper
right Home widget region matched the earlier R318 preview. R326 logged
chronod and a widget renderer. The capture has no confirmed MobileCal
foreground launch, CalendarWidgetExtension activation or new timeline.

The later source recognizes the exact 23-character executable name
`CalendarWidgetExtension` in the GPU owner counters. The existing
`CalendarWidget` label remains unchanged. The R326 and R327 images
predate this diagnostic update. A GPU submission alone cannot establish
a successful refresh.

Open Calendar normally from Home. Wait for its initial view, then return
to the page containing Up Next. Leave permissions, events, preferences
and caches unchanged. Compare the icon and widget before and after.
Record a new extension activation, a successful timeline reload and a
fresh rendered widget as separate checkpoints where observable.

The two foreground handlers in ChronoServices request descriptor
refresh at `0x18bf822b8` and `0x18bfb2a00`. MobileCal requests event
widget refresh during normal launch completion at `0x10001bc48` and
during eligible activation at `0x100135288`. Up Next belongs to the
event group. The separate date group contains Month and Date only.
No verified SpringBoard or chronod launch argument forces an offline
refresh. A network transition can prompt reevaluation without proving
that any particular timeline was regenerated.

## Read-only checks

For the optional namespace test, set `ROOT_APFS` to the unmounted,
decrypted 24A446 root volume `043-69909-664.dmg` on Linux. The ordinary
unit tests need no system image. The volume test reads the original
files without mounting the volume.

```sh
python3 -B scripts/test_nx769j_apfs_namespace.py --volume-check "$ROOT_APFS"
```

Use the original R295 rollback of R291b and one closed capture. The
optional host check verifies a pinned 31,089-byte HostConfigs record
assembled from eight ranges before reading the strategy flags. It
requires no mount or journal replay. The ABI check takes the local
24A446 subcaches, their matching symbol index and the MobileCal executable.
The parent check emits JSON for the four pinned stores and the Calendar
container. Its optional stock input compares the saved launchd cache
and disabled job list with the original system jobs. The ABI option also
requires subcaches 01, 11, 38 and 39.

```sh
python -B scripts/nx769j_display_calendar.py --rollback "$ROLLBACK" --host-flags --capture "$RUN/handset-cdc/cdc.raw"
python -B scripts/nx769j_display_clock_abi.py "$CACHE" --mobilecal "$MOBILECAL" --widget-parent
python -B scripts/nx769j_display_calendar_parent.py --rollback "$ROLLBACK"
7z x -so -tAPFS "$ROOT_APFS" System/Library/xpc/launchd.plist | python3 -B scripts/nx769j_display_calendar_parent.py --rollback "$ROLLBACK" --stock-launchd -
python -B -m unittest scripts.test_nx769j_display_calendar
```
