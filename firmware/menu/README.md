# NX769J menu sources

The image builders select a mode-specific TOML file from this directory and
copy it, or generate the final menu from it, into
`EFI/UniXNU/unixnu.toml` on the payload FAT.

| File | Consumer |
| --- | --- |
| `bootstrap.toml` | Selector and firmware-only payload images |
| `power-on.toml` | Normal v4 power-on image seed. `build-power-on-image.py` replaces the XNU entry with the report-bound title, initrd, arguments and final reset/shutdown actions |
| `recovery.toml` | Dedicated recovery image and FAT probe |
| `ram-probe.toml`, `ram-progress.toml`, `ram-cdc.toml` | RAM entry, progress and CDC probes |
| `lockscreen.toml` | Supervised RAM desktop image |

`package/unixnu.toml` is a historical schema sketch. No current builder reads
it. The authoritative inputs are `board.toml` `[payload]` values and the menu
selected by `scripts/build-power-on-image.py`,
`scripts/build-ram-probe-payload.py` or `scripts/verify-menu64-payload.py`.

The common payload writer lives in UniXNU `scripts/unixnu/payload.py`. A menu
change is complete only after rebuilding the payload and reading
`unixnu.toml` back from the resulting FAT image.
Recovery is user-selected. The `boot-recovery` action first uses the recovery
ramdisk supplied by ABL when that protocol is present. Otherwise it records the
recovery request and cold-resets so ABL can supply the ramdisk. No startup path
starts TWRP before the menu; a request or handoff that returns leaves the menu
available.
