# D94AP desktop and lock screen on 24A446

The two-icon report predates the staged app mount. The last saved black lock
screen used the older whole-directory wallpaper mount. Neither RAM27 nor RAM30
captured a home screen or a lock screen with the current pair of patches.
The available evidence leaves both UI outcomes open.

## What changed between captures

The [run log](EARLY-CDC.md#d94ap-ram-runs-18-and-19) records the operator's
observations. The frame names below refer to `hw-ramNN/previews/` under
`D:/UniXNU-NX769J/24A446/`. Kernel messages come from the adjacent
`console.log` and `boot.cdc` files.

| Run | Startup evidence | Saved pixels |
| --- | --- | --- |
| 19 | The boot arguments omit `owner-staged-apps` and `nx769j-wallpaper`. The operator saw Settings and Phone. | Copy 65 shows the clock on black. Copy 448 shows Settings opening. Neither shows the icon grid. |
| 20 | `apps union=5 status=0` and `wallpaper union=5 status=0`. The saved `ram20/edited/kern_exec.c` mounts the entire `Wallpapers` directory. | Copy 180 shows the clock on black. |
| [27](EARLY-CDC.md#d94ap-ram-run-27) | Ten layer mounts. The last GOP report counts five copies and five retires. | The only saved frame, copy 1, shows the Apple logo. |
| [30](EARLY-CDC.md#d94ap-ram-run-30) | Ten layer mounts. GOP still reports zero opens and swaps at 96.967 seconds. | No preview. |

`out/ios27/ram30/status.json` selects `ios-27.0.1-24A446`, XNU 12377.121.6,
[desktop](../patches/xnu-12377/nx769j-desktop.patch) then
[runtime](../patches/xnu-12377/nx769j-ios27-runtime.patch). RAM27 console
lines 907 through 952 and `out/ios27/ram30/hw.log` lines 209 through 218 agree.

## App visibility and registration

The [base seed builder](../scripts/build-data-seed.py) excludes
`staged_system_apps`. The [desktop profile](../scripts/build-nx769j-storage-desktop.py)
marks migration complete and leaves `lsd`, `installd` and `iconservicesagent`
enabled. With `owner-staged-apps=1`, `nx769j_apps_mount` exposes the sealed
staging directory over `/Applications` before RAM Data covers `/private/var`.

Both later captures show `apps union=5 status=0`. The root, Weather directory
and Weather, Photos and MobileSafari plist file IDs round-trip through
`VFS_VGET`. Preferences and Phone pass path checks. Both WebKit paths resolve.
The pre-launch scan reports `roots=1 caches=0 hits=0 ready=1 moved=0 rejected=0 errors=0 status=0`.
`ready` records mount prerequisites. The scan found no existing store to move.
It runs before `lsd` builds a database.

RAM27 records `lsd` at line 2018, `iconservicesagent` at 2251 and `installd`
at 2275. Of 31 distinct `/Applications/<name>.app/` names, 29 occur in
`PlugIns/*.appex/` paths, including WeatherWidget at 3881 and SafariWidgetExtension
at 4253. The other two are InputUI and PosterBoard. These paths show extension
activity. They cannot establish parent app registration or icon placement.

## Wallpaper inputs

The packed seeds in `out/ios27/ram20`, `ram27` and `ram30` have SHA-256
`ac37c25070fda5c3ae24776a28de61cefe6c93beee10c994b12d0dc02348dbf2`.
Each 23,982,176-byte seed matches the bytes at offset `0x11a400` in the
corresponding `D:/UniXNU-NX769J/24A446/ramNN/payload.img`. The logical 1 GiB
RAM30 hash matches `data.json`. The following checks used local fixtures
under `out/ios27/`.

- `ram21/metadata/Library/Wallpaper/DefaultWallpapers~iphone.plist` selects
  7565 by default and has no `iPhone17,2` override. Its collection UUID matches
  `ram20/stock/Library/Wallpaper/Collections/iOS_17~iphone.wallpaperCollection`.
- `wallpaper_files` accepted the pinned 100 stock files. All five variant
  plists name the Background and Floating directories used by the patch.
  Rewriting the HEIC references as in `wallpaper_overlay` reproduced ten
  complete `main.caml` byte strings in `ram30/data.dbr`. They reference 65
  sibling PNG paths. All 13 embedded PNG streams passed `check_png`, including
  alpha checks on the 11 smaller images. Byte matches alone cannot verify APFS
  directory links or the variant chosen at runtime.
- RAM27 and RAM30 report `wallpaper layers=0x3ff`. The mount helper looks up
  `main.caml` and one PNG per layer. Union lookup can also find the sealed
  `main.caml`. All ten raw captures from RAM21 through RAM30 contain the full
  layer mask. None contains `NX769J wallpaper open=caml` or `open=png`.
  RAM27 records PosterBoard starting at line 2464. The capture
  does not identify its selected poster or show a store creation result.

## Reference ports and remaining evidence

`3rds/UniXNU-houji-ios27-hannana26` matches SM8650 and the phone build.
Its `package/BootWatchdogPolicy.c` enables staged apps and data protection.
Its `porting.toml` r69 entry at line 195 records Settings on the home screen
and Phone in the Dock. It provides no evidence of additional icons in that frame.
The inherited `zzzz-sheng-ipados27-bringup.patch` lines 171 through 185 describe
an old database on reused iPadOS Data. The fresh RAM scans found no such
store. Keep the existing cache and validation boundaries.

The Kizashi3, lonzzi and SAKAYORILROHA Houji trees target 20H392. SM8650
`UniXNU-caihong-huohua135` and SM8550 `UniXNU-sheng` select iPadOS 24A446
and the 7570 iPad animation. Their asset names do not match the phone plists.

A decisive capture would pair a post-unlock grid with a parent app registration
or launch result for Weather or Safari. For wallpaper, correlate the selected
poster and store result with both asset-open markers and a lock-screen frame
from the same boot. A black frame after both opens would narrow the next check
to image decoding and composition. No cache reset or trust change is indicated.

## R37 framebuffer power transition

R36f reached `GOP disp0 match=1 attach=1 start=1` and opened four clients,
but did not invoke `setPowerState(1)`. The CDC log never contained `pm=3` or
`pm=4`, and every frame counter stayed at zero. R37 adds one checked fallback
in `LegacyDisplayProbe.cpp`. After the family starts, it reads the actual power
state and calls `setPowerState(1, display)` only when that state is still zero.

The hardware run used candidate SHA-256
`31c66115d34f6fc65e1e9c49db8b4fbe26f4c777415dfa9ee8ef45323e79c2b3`.
The full 96 MiB `boot_a` readback matched. The log then contained `pm=3` and
`pm=4` with status `0x0`. The first accepted swap arrived at 71,374,493 us,
the first complete copy at 71,411,107 us, and the first retire at 71,634,503 us.
By 1,877,228 us the counters reported 713 swaps, 711 copies, 712 retires and
zero refused or error events.

The fifth RGB565 preview, copy 595, is a complete Settings frame with readable
text and the Apple Account card. Its SHA-256 is
`5f1d2628d0a8baaa65dffec050615f1ab5a798c3868e8e52042b5c3ff2cba950`.
A later Home Screen frame at copy 1126 contains the wallpaper, the Settings
icon and the Phone icon in the Dock. Its SHA-256 is
`37494fa496bf3fee63ad552685ec2520254488ee41f753a2f9d30ac450350700`.
Copy 1486 then shows a composed Control Center with readable controls and
blurred wallpaper. Its SHA-256 is
`d98779f91c020d18b4743027745fded6023edb1bda98fd1807c016a5a6c86aef`.
These later frames rule out a general failure to compose icons or wallpaper.
UFS timeouts still make updates slow, and the battery and radio state widgets
remain functionally incomplete. Those are separate problems and do not change
the R37 proof that the framebuffer power transition reaches visible scanout.
