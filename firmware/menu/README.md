# NX769J menu sources

The image builders select a mode-specific TOML file from this directory and
copy it, or generate the final menu from it, into
`EFI/UniXNU/unixnu.toml` on the payload FAT.

| File | Consumer |
| --- | --- |
| `bootstrap.toml` | Selector and firmware-only payload images |
| `power-on.toml` | Legacy normal v4 power-on seed. For 24A446, `build-power-on-image.py` generates the menu from the verified payload and board settings. |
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


## Current application in the UEFI FD

Build the current power-on application and replace only the embedded
application GUID in an accepted 3 MiB FD. The integrator rejects a changed
module count, preserves every unrelated FFS record byte-for-byte and verifies
the replacement PE through a decode round trip.

~~~sh
export UNIXNU_EDK2=/path/to/Mu_Basecore
bash firmware/menu/build-selector.sh --power-on "$HOME/unixnu/UniXNU" out/r38-menu
python3 -B firmware/menu/integrate-fd.py --core "$HOME/unixnu/UniXNU" \
  --base /path/to/accepted/normal.fd --menu out/r38-menu/Nx769jPowerOnMenu.efi \
  --out out/r38-menu/normal.fd --report out/r38-menu/menu-fd-report.json
~~~

The accepted transport has two root FFS files and a 42-file compressed
`FVMAIN`; 40 of those files are loaded images. The menu GUID is
`9B665204-A133-47A2-9396-9E2B370A4E25`, and DarwinBoot is
`1B64AF87-8415-4B57-9B16-680D70913B9F`. The output must remain exactly
3,145,728 bytes.

## TWRP (Recovery)

The A-slot recovery partition uses `TWRPNX769J.img`, 100 MiB,
SHA-256 `cbd81f25fa8b6746e26eb2eaf5deec9a13ab1e08965b18fda867cc601030df6b`.
The normal `boot_a` menu discards queued boot keys and defaults to UniXNU
after eight seconds. **Android** hands the current Android initrd to Tango.

1. Choose **TWRP (Recovery)**. The firmware requests recovery, checks the
   restart reason and cold-resets. ABL supplies the `recovery_a` ramdisk.
2. When the driver recognizes the pinned ramdisk length and CRC, the menu
   waits without a countdown. Choose **TWRP (Recovery)** again to hand that
   ramdisk to Tango. A failed request or handoff returns to the menu.

In this second menu, **Android** clears the recovery request and cold-resets
to the normal menu. Choose **Android** there to boot HyperOS. **EDL** and
**UniXNU** keep their regular actions in both menus.

`NX769J-recovery-menu.img` is a separate UEFI menu for host/QEMU checks. It is
not TWRP and must not be installed over `recovery_a` when the menu's TWRP entry
is expected to boot `TWRPNX769J.img`. The builder rejects `recovery.img` and
`TWRPNX769J.img` output names to prevent that substitution.
