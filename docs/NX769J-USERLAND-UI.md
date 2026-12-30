# NX769J iOS 27 userland UI checkpoints

This note records the user-space work for SpringBoard, Settings, wallpaper and
persistent Data. It separates host validation from device evidence.

## Reference comparison

The local `3rds/UniXNU-caihong-breezeczz` checkout provides the SM8650 storage
startup ordering and signed root policies, but it boots macOS and has no iOS
`Preferences`, `spaceattributiond` or SpringBoard implementation to copy.

The local `3rds/nx789j-hakios-ios26` checkout contains the relevant iOS
implementation. `docs/settings_audit_t113.md` records 27 of 27 `Preferences`
pages reaching `OK_IDLE`, and `scripts/userland/build_settings_fix_t113.py`
contains the reference nil-path, `SASupport`, `STStorageDiskMonitor` and
`PSGAboutDataSource` fallbacks. Its `kern.exec_inject` row loads a companion
dylib only into `Preferences`.

## Current implementation

`package/userland/` ports the bounded Settings fallbacks to the 24A446 target.
The root builder now requires a Data userland report when a writable Data
window is packaged. The report checks the four first-run preferences and the
complete 100-file, 34-payload D94AP wallpaper collection.

The existing `build-nx769j-storage-desktop.py` remains the authoritative APFS
Data seed builder. Its host tests verify CAML sibling resolution, PNG geometry,
deduplication, numeric ownership and the rule that `SpringBoard`,
`PosterBoard`, `backboardd` and watchdog jobs are never disabled by the normal
profile.

## Evidence

Verified on the Windows build host:

- `scripts.test_nx769j_userland_ui`
- `scripts.test_nx769j_root`
- `scripts.test_nx769j_storage_desktop`
- `scripts/test_nx769j_settings_timing.py`
- `scripts/test_nx769j_render_worker.py`

Not verified yet:

- The arm64e dylib build against the installed iOS 27 SDK.
- Runtime delivery of the board-default `kern.exec_inject` mapping in the
  NX769J 24A446 kernel. The patch and host checks establish that the persistent
  Data path is wired; only a handset `Preferences` load can prove delivery.
- Runtime selector signatures in the deployed iOS 27 `Preferences` cache.
- Nonzero iPhone Storage values, persistent wallpaper pixels and a stable
  SpringBoard session on the handset.

Use the hardware acceptance list in `package/userland/README.md` before
claiming the userland UI is complete.
