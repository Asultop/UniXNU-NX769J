# NX769J Preferences compatibility

This component targets iOS 27.0.1 `24A446`, the `Preferences` process only. It
keeps the reference runtime class and selector names used by the NX789J
`23G90` Settings fix and adds no global process hooks.

`Nx769jSettingsCompatCore.h` contains the overflow-safe storage arithmetic used
by both the Objective-C++ runtime and host tests. `Nx769jSettingsCompat.mm`
adds bounded fallbacks for these existing classes:

- `NSURL` rejects a nil path instead of passing it to `fileURLWithPath:`.
- `SASupport` fills zero `getDiskCapacity` and `getDiskUsed` results from
  `statfs("/")` and `statfs("/private/var")`.
- `SAVolumeSizer` and `SAAppSizer` prefer the native 24A446
  `spaceattributiond` path. When that service is unavailable in `Preferences`,
  they receive the same live capacity from the NX769J fallback. App-detail rows
  remain a separate data-migration problem.
- `STStorageDiskMonitor` fills a missing or inconsistent `STStorageSpace`.
- `PSGAboutDataSource` returns `iPhone` only when the device name is empty.

The implementation preserves a valid nonzero original result. It does not
synthesize app sizes, installers, container paths, or device identities beyond
the displayed fallback name.

## Build

Build the arm64e dylib on macOS with Xcode command-line tools:

```sh
python3 scripts/build-nx769j-settings-compat.py \
  --out-dylib out/nx769j-settings/libnx769j_settings_compat.dylib \
  --out-inject out/nx769j-settings/inject.conf
```

The output install name and injection row are:

```text
/private/var/nx769j-settings/libnx769j_settings_compat.dylib
; /private/var/nx769j-settings/libnx769j_settings_compat.dylib Preferences
```

The desktop builder stages the same row under
`/private/var/nx769j-settings/inject.conf`, while the dylib remains at the
install name above. NX769J has no separate userland init before launchd, so the
board kernel patch initializes `kern.exec_inject` with that persistent Data
path. A write to the sysctl can still replace the default at runtime. Houji
owns only the generic `containers/Shared/SystemGroup` parent; MCM creates
concrete group containers and their metadata. The builder reports
`requires_kernel_exec_inject: true` and does not claim that a device has loaded
the dylib until runtime logs show it.

## Persistent Data gate

`scripts/build-nx769j-root.py --userland-report` checks that the writable Data
container used by a 24A446 image includes all four first-run preference domains
and the exact five-variant D94AP wallpaper collection. The expected inventory
is 100 files, 34 distinct payloads and source SHA-256
`3e662ecec5ed67910a479a16a27d79ae7691631d070efab9a904ae2e153ed0eb`.
The following example omits the required `data_sha256` digest. Compute it on the exact raw APFS image supplied to the root builder.

```json
{
  "build": "24A446",
  "preferences": [
    "com.apple.migration",
    "com.apple.purplebuddy",
    "com.apple.purplebuddy.notbackedup",
    "com.apple.springboard"
  ],
  "wallpaper": {
    "source_sha256": "3e662ecec5ed67910a479a16a27d79ae7691631d070efab9a904ae2e153ed0eb",
    "files": 100,
    "unique": 34,
    "bytes": 123456
  }
}
```

`bytes` must be the measured nonzero payload size. The signed root image ends before Data.
A staging report only describes offline inputs.

## UI renderer compatibility

NX789J records that `FORCE_SOFTWARE_RENDERER=1` for `SpringBoard` and
`iconservicesagent` removed incomplete icon output and a large amount of GPU
contention. NX769J now supplies the same variable from the board XNU exec path,
scoped to those two exact executable names. The patched matcher has a host C
test for exact-name, lookalike, unrelated-process and short-buffer cases.

## Host verification

```sh
python -m unittest -v scripts.test_nx769j_userland_ui scripts.test_nx769j_root
python -m unittest -v scripts.test_nx769j_storage_desktop
python scripts/test_nx769j_settings_timing.py
python scripts/test_nx769j_render_worker.py
```

## Hardware acceptance

The host tests do not establish that iOS 27 retains every selector or that the
injection interface works. A device run must record all of the following:

- `Preferences` starts, remains alive for 30 seconds and returns without a
  watchdog or `SIGABRT`.
- `iPhone Storage` reports positive total and used values, and the value is
  stable across two page openings.
- `spaceattributiond` remains alive and `statfs` reports the mounted Data
  volume.
- Wallpaper logs contain ten `wallpaper open=caml` and `wallpaper open=png`
  observations with `wallpaper layers=0x3ff`.
- The Settings page and desktop frame are captured after a real bottom-edge
  swipe, with no white frame, tearing or SpringBoard respawn.
