# iOS root storage on UniXNU devices

## NX769J 24A446 root wait

The [strict fileset](EARLY-CDC.md#strict-fileset-on-nx769j) reached APFS
registration and waited for `IOMedia` with the OS UUID below. No BSD root
selection was recorded. In `fileset01/long.cdc` the wait began at kernel time
34.279466 s. At 94.280661 s, XNU printed `Still waiting for root device` and
panicked with `Failed to mount root device @IOKitBSDInit.cpp:1001`. The
second long run reproduced the timeout. In the assembled 12377.121.6 tree,
`IOFindBSDRoot` reads `/chosen/root-matching` at line 802, waits for the
service at line 975 and takes the iOS panic path on timeout. These captures
show no attempt to mount a selected 24A446 volume.

Two more [automatic captures](EARLY-CDC.md#capture-through-a-kernel-fault)
reproduced the same wait. The timestamps in `until-fault.cdc` were 34.275173
and 94.276369 seconds. In `handoff-check.cdc` they were 34.266954 and
94.268144 seconds. Neither capture reported NativeUfs publication or BSD
selection. The decoder can identify both volumes, `disk5s1`, the APFS
mount call and PID 1 in the older `20F66` trace. Those observations apply
only to that image.

Two independent conditions prevented a match in the initial fileset builds.

1. `configs/nx769j_ios27.config` disables native UFS, RAM block and source
   storage. The device needs a storage provider to publish the volumes.
2. The 32 GiB `unixnu` partition held the 20F66 root during these tests. A read-only EDL
   check verified the GPT header and entry CRCs, a single non-overlapping
   `unixnu` extent, the SHNGROOT v2 manifest and one APFS sector per volume.
   The two sectors matched the saved 20F66 image byte for byte.

| Volume | 20F66 backup | Required by the 24A446 profile |
| --- | --- | --- |
| OS | `97A3EB1A-5218-4936-BC85-9574EC2C8CC9` | `E3F4AED0-4454-4D5B-833C-E27E99C4F67B` |
| SystemOS | `556915A0-5005-4DE5-B3E4-6B489DBB4C1A` | `8B599D21-9ABD-4050-8BA2-C61349890BED` |

The 4096-byte manifest hashes to
`19b877cd517c9281e524052a9f448f8328d3ba9c149fac135217f2e1ddf7669f`.
The read sampled the partition. Preserve and verify a full 34,359,738,368-byte
backup before replacing it. The 8,423,211,008-byte 20F66 image covers only
its declared windows and tables. Keep Android `userdata` outside every range.

### ARM64e read-only UFS on NX769J

`ufs01` runs `nx769j-ufs-ro=1` after `vfsinit()` on DEVELOPMENT kernels.
It uses one polled DMA slot and checks every UPIU before submission. It
allows LUN 0 reads of GPT sectors 1 and 2 and the measured `unixnu` extent,
one 4096-byte sector at a time. A power query and device wake can change
controller state. The probe issues no media writes. It does not publish disks.

Set `SHENG_UFS_SOURCE` to the resolved ShengUfs checkout and run
`python scripts/test_nx769j_ufs.py` before building. The tested catalog
revision was `8f7ea0f20edef952a62233275c2e1ac659f281e2`. A 4096-byte GPT
scratch buffer kept native `__DATA` below the retained Libm segment.
All eleven QEMU entry checks and both menu paths passed. The complete
`boot_a` readback matched the tested image, SHA-256
`6b66a1599225332324e01e535eee3a7080fc556ee831241da9a02ea729f3b355`.

The 24A446 kernel completed ten commands. SMMU slot 106 used bank 70.
LUN 0 ended at LBA 124002303. The GPT placed `unixnu` at 115613440 through
124002047 inclusive. The following samples matched the earlier EDL reads.

| 20F66 sample | LBA | SHA-256 |
| --- | ---: | --- |
| Manifest | 115613440 | `19b877cd517c9281e524052a9f448f8328d3ba9c149fac135217f2e1ddf7669f` |
| OS | 115634373 | `0ff51f7444eca78f2f236a14989b85f5b2c352a30991c71c9347dc1c853224cf` |
| SystemOS | 116991705 | `bded4d650cd35fb3ef8a63f43c815fe4f88ef9cb75298d0ea0b1ec61bef7085a` |

`out/ios27/ufs01/boot.cdc` contains 32,484 bytes, SHA-256
`5b50830c49f68e6bbb7138adde63668ee6aa93b9553f4bce7f94b990d1eed678`.
XNU timed out waiting for the D94AP OS UUID. The observer sent the 21st
ACK after panic. With FEED stopped, USB 1-2.2 returned from `1209:316d`
to `05c6:9008` in 15.460 s. No panel capture, key, touch or GPU result
was recorded on this run. Keep persistence off during root bring-up.

### 24A446 read-only root media

`ufs02` used `nx769j_ios27_defconfig` with `NX769J_VERIFIED_ROOT=1`.
The camera, display driver, keys, touch, GPU and persistent Data were outside
this test. The observer retained CPU1. Both QEMU menu paths and eleven
entry checks passed before the handset run.

Build the image on the signing host. Supply raw APFS disks matching the OS
profile, a VerifiedRoot checkout and its host verifier library. The local
owner key pair lives in `.cache/verified-root`. Keep the private key there.
The builder refuses to replace an existing output or policy directory.

```sh
python3 scripts/build-nx769j-root.py --os "$OS_DISK" --systemos "$SYSTEMOS_DISK" \
  --kit "$VERIFIED_ROOT" --library "$VR_LIBRARY" --output "$NEW_DIRECTORY"
```

The C verifier checked both RSA signatures and all 3,966,464 blocks. The
image contains two APFS disks and their two SHA-256 tables. The build host
needs only the six public files in
`.cache/verified-root/policies/ios-27.0.1-24A446/`. Keep both persistence
flags off. Pass `nx769j-ufs-ro=1 nx769j-root=1` to the media build.
The driver checks GPT and the exact manifest, validates both signed policies,
protects the hash tables and verifies each 4 KiB block before copying data.
Only a single sector is allowed for either GPT read and the manifest. Other
reads are limited to 32 sectors inside `unixnu` per command.

The full 32 GiB backup of LUN 0, sectors 115613440 through 124002047, was
rehashed before deployment. SHA-256 was
`195a116af249843352fedb4d999e7aa7f7a0ea9e532213f12c0f74cf6c5a9665`.
The new image ends at sector 119611391. Its 16 chunks were read back in full.
The 16,375,611,392-byte readback matched
`61f1af1110f91817ac28bba344fe6c64f46442706a0b9f90776f097823c2f29b`.
GPT0 and GPT4 retained their original hashes. No repartitioning was needed.
The 96 MiB `boot_a` readback matched
`ebb011e70485dd8e5464992123a536c8ebf5c9915dc187f84068fab89be7d561`.
Returning to the old system requires its matching root and kernel together.

In `out/ios27/ufs02/boot.cdc`, both `vr_open` calls returned 0. SystemOS
IOMedia appeared first. The OS provider chain reached NativeUfsBlock and BSD
selected `disk3s1`. APFS logged `mount-complete volume Rave24A446.D94OS` at
34.982617 s. APFS also reported a missing `system-volume-auth-blob`. XNU
panicked at `bsd_init.c:1107` with `rootvp not authenticated after mounting`.
This build had no mounted-device binding. The observer recorded 39,224 bytes,
SHA-256 `aacfbc5a798380ea09d9daf05d05c3845564ff3c0a34c112c9acfbf517c3f11f`.
It acknowledged a new FEED after panic. USB 1-2.2 returned to `05c6:9008`
15.479 seconds after the last ACK.

### 24A446 mounted-device checks and PID 1

Select `nx769j_ios27_root_defconfig` with the public policy files above.
Use the same strict fileset and dual-menu checks as `ufs02`. This target
has no writable Data. It checks the UUID and BSD device queries against the
same unique IOMedia, walks to the matching verified block and hashes its
protected policy and table for the owner boot manifest. This is the UniXNU
development owner path, not Apple hardware authentication.

On `ufs03` the OS mounted at 35.020654 s on `disk3s1` and SystemOS at
35.037879 s on `disk1s1`. Both device bindings, the OS recheck and both
manifest queries returned 1. The `shared_region` messages named PID 1
`launchd`. The logger could not bind its socket under read-only Data.
`tzinit: Last resort force_system_dataset() failed: Read-only file system`
preceded `tzinit[19] exited` with status 30. This is not a desktop result.
The observer reported the 1116 x 2480 boot framebuffer. No panel capture,
input, CPU scaling or GPU test ran.

Only `boot_a` was written after backup. Its full readback matched
`abc050e3b07a8de78842513fdb72c3c5f2c1c67d4fa8e4b87e9ab7edf21ef164`.
`out/ios27/ufs03/boot.cdc` has 106,546 bytes, SHA-256
`2e474d4471dc5ae9f99735ec24f38918efc7a807d3d04b71c85b1834915855c9`.
The observer acknowledged a fresh token after panic. USB 1-2.2 returned
to 9008 in 15.460 s after the last ACK.

### Volatile OwnerData on 24A446

Use `nx769j_ios27_ram_defconfig` with the same read-only root policies as
`ufs03`. The staged RamBlock source accepts a packed sparse disk up to 2 GiB.
The builder checks the two input file hashes and rejects store and loader
reclamation symbols. No overlay persists across boots. The 20F66 adapter
is unchanged.

Create a roleless APFS volume on the build host and copy the 24A446
`private/var` tree with its numeric owners, modes and symlink, excluding
`staged_system_apps`. Verify it on a read-only remount. Use the **volume**
UUID for `CONFIG_XNU_OWNER_DATA_VOLUME_UUID` and rebuild the kernel.
Pass the packed disk to `unixnu payload --data-ramdisk` and the same file
to `build-power-on-image.py --data-seed` with the kernel and payload reports.
Keep `data-persist=0` and `sheng-data-persist=0`. The packer checks extent
bounds, APFS geometry, UUID, payload digest and `PackedRAMDisk` mapping.
Run `python -m unittest test_nx769j_ufs test_power_on_capacity` in `scripts`
with `RAM_BLOCK_SOURCE` and `SHENG_UFS_SOURCE` pointing to the pinned drivers.

For the SpringBoard comparison, start with the **original** ram01 packed
volume, not a phone backup. On the build Mac, with `D` set to the device
repository and the working directory at the UniXNU root:

```sh
sudo python3 "$D/scripts/build-nx769j-storage-desktop.py" --unixnu "$PWD" \
  --source /path/to/ram01/data.dbr --output /path/to/ram18/data.dbr
```

The tool checks the original seed digest. It mounts a private scratch copy,
adds the 24A446 migration version, first-run UI and no-auto-dim preferences,
then verifies the four binary plists and 501:501 ownership on a read-only
remount. It uses the profile from UniXNU `scripts/seed-data-skip-setup.py`
and houji `7f433e5` (`package/BootWatchdogPolicy.c`, r66). It does not
change launch jobs, management settings or watchdogs. No kernel writer or
synthetic Home event is required. Use the new DBRDISK1 file at both packaging
steps above. Keep the same kernel and volume UUID. Boot with a supervised
[CDC capture](EARLY-CDC.md) and check a real bottom-edge swipe, UI service
exits and later frames. A successful mount alone is not a desktop.

`ram01` used a 1 GiB volume with 229 source entries, UUID
`8B08A137-2902-40D5-8DC1-44B8F570ABB8`. The 1,155,184-byte seed hash was
`0e9d8ef06ca5051bdaf4082608ba2119bc012d0fdefa577dad6ee55bd20f6f56`.
Both read-only mounts and manifest queries passed. OwnerData mounted at
37.278145 s on `disk1s1`. The log advanced past `tzinit` and showed
`Cache sent to launchd successfully`. PID 1 exited at 100.168993 s with
signal 6. The final task announcement alone cannot identify the cause.
The observer reported the 1116 x 2480 boot framebuffer. There was no panel
capture, input, SMP or GPU result.

Only `boot_a` was programmed after backup. The complete 96 MiB readback
matched `d1c3b67b4961d51decdef526a87187e66de2ad3efb6b0771c1a97e0877b0c4c1`.
`out/ios27/ram01/boot.cdc` has 109,457 bytes, SHA-256
`3be0504c8326fd2e30a16ff870892939daac30fad4cfe00741681c75de851055`.
See [CDC recovery](EARLY-CDC.md#capture-through-a-kernel-fault).

## Other device reports

The following comparisons use maintainer-reported panel observations and serial captures from the UniXNU device directory. [Chinese device directory](https://unixnu.com/zh/devices/)

## OnePlus Pad Pro (caihong, SM8650) — restore root in RAM

On the same SoC as NX769J, Axiang-dev reports that `rd=md0` mounted the iPadOS 17.7.11 (21H461) APFS restore ramdisk. The panel transcript identifies `md0/ram0` and PID 1 running `/sbin/launchd`. This was recovery userspace with a text console. The maintainer lists the full OS and SystemOS volumes and graphical display as unfinished. [Directory entry](https://unixnu.com/zh/devices/caihong) · [Tested build](https://github.com/Axiang-dev/UniXNU-caihong/blob/b57b7656b09133979975d74679e1d37e2b6c5d37/README.md#L33-L41) · [Panel transcript and status](https://github.com/Axiang-dev/UniXNU-caihong/blob/b57b7656b09133979975d74679e1d37e2b6c5d37/README.md#L110-L147)

**Delivery still used Android `userdata`.** Firmware read the `CAIHONGESP` FAT32 payload from UFS. The documented run writes `payload.img` to `userdata` and uses `fastboot boot` for the firmware image. Mounting `md0` therefore demonstrates a RAM-backed recovery root. Delivery with `userdata` intact remains unverified. [Verified payload path](https://github.com/Axiang-dev/UniXNU-caihong/blob/b57b7656b09133979975d74679e1d37e2b6c5d37/README.md#L132-L143) · [Image placement](https://github.com/Axiang-dev/UniXNU-caihong/blob/b57b7656b09133979975d74679e1d37e2b6c5d37/README.md#L248-L255)

## RedMagic NX769J — iOS 16.5 lock screen on internal UFS

In xwsjjctz's reference port, `vendor_boot` supplied the FAT boot payload. Native UFS served the read-only OS and SystemOS windows from Android `userdata`. The November 3 `policy` run mounted the 20F66 APFS OS volume but failed root authentication. The later `cache` run accepted the root and mounted the SystemOS cryptex. [Directory entry](https://unixnu.com/zh/devices/nx769j-xwsjjctz) · [Payload](https://github.com/xwsjjctz/UniXNU-NX769J/blob/841a86ace1caa36c0528fbf6133df36acc41b516/docs/DEVICE-EVIDENCE.md#L12-L20) · [UFS layout](https://github.com/xwsjjctz/UniXNU-NX769J/blob/841a86ace1caa36c0528fbf6133df36acc41b516/board.toml#L142-L163) · [Mount observations](https://github.com/xwsjjctz/UniXNU-NX769J/blob/841a86ace1caa36c0528fbf6133df36acc41b516/docs/DEVICE-EVIDENCE.md#L132-L139)

With a 32 MiB RAM-backed Data volume at `/private/var`, SpringBoard started and crashed repeatedly, and Data filled. The `persist` run used a writable 4 GiB UFS Data window and cleared the out-of-space errors. On November 4, 2026, the `skipsetup` run with a seeded Data volume showed the iOS lock screen on the panel, including the clock, camera button and home indicator. [Data runs](https://github.com/xwsjjctz/UniXNU-NX769J/blob/841a86ace1caa36c0528fbf6133df36acc41b516/docs/DEVICE-EVIDENCE.md#L143-L146) · [Lock-screen observation](https://github.com/xwsjjctz/UniXNU-NX769J/blob/841a86ace1caa36c0528fbf6133df36acc41b516/docs/DEVICE-EVIDENCE.md#L153-L158)

## Orange Pi 5 (RK3588S) — full OS on a physical NVMe drive

Ken-u's November 3 `xnu1` serial capture identifies a 128 GB M.2 NVMe drive. XNU accepted `disk5s1` as the read-only OS root, found SystemOS on `disk1s1` and recorded 650 writes to Data on `disk3s1` without a failure. PID 1 reached early boot completion. A separate November 5 HDMI observation records the visible SpringBoard lock screen. The earlier host test used a sparse file. [Directory entry](https://unixnu.com/zh/devices/orangepi5) · [Drive and capture](https://github.com/Ken-u/UniXNU-orangepi5/blob/729ba25f4d67225ff3853ba1e435b95af97e59e3/evidence/device-first-boot-20261103.txt#L4-L12) · [NVMe I/O and launchd](https://github.com/Ken-u/UniXNU-orangepi5/blob/729ba25f4d67225ff3853ba1e435b95af97e59e3/evidence/device-first-boot-20261103.txt#L167-L200) · [HDMI observation](https://github.com/Ken-u/UniXNU-orangepi5/blob/729ba25f4d67225ff3853ba1e435b95af97e59e3/evidence/device-wallpaper-20261105.txt#L18-L24) · [Host test](https://github.com/Ken-u/UniXNU-orangepi5/blob/729ba25f4d67225ff3853ba1e435b95af97e59e3/evidence/host-nvme-storage-20261101.txt#L38-L40)

**On-demand USB root remains unverified in the directory records reviewed.** The caihong fastboot transfer happens before XNU starts. The Orange Pi USB capture shows mouse enumeration and HID polling. Neither report records XNU reading mounted root blocks over USB after firmware handoff. [caihong transfer](https://github.com/Axiang-dev/UniXNU-caihong/blob/b57b7656b09133979975d74679e1d37e2b6c5d37/README.md#L248-L255) · [Orange Pi USB capture](https://github.com/Ken-u/UniXNU-orangepi5/blob/729ba25f4d67225ff3853ba1e435b95af97e59e3/evidence/device-usb-dvfs-20261105.txt#L5-L14)


## NX769J test plan with handset userdata excluded

The iPhone X D22AP BuildManifest for 20F66 identifies two `RestoreRamDisk` members. The Erase identity selects `096-03566-084.dmg` and the Update identity selects `096-04690-083.dmg`. Their IM4P `rdsk` payloads measure 102 and 104 MiB respectively, with an APFS `NXSB` at offset 32 in each payload. Each identity pairs its image with `Firmware/<image name>.trustcache`. These values come from the ZIP directory, build manifest and member headers. The board profile currently fetches the system trust caches. The revision 21 boot FAT is 64 MiB and its ADT requests a 256 MiB handoff window. [Apple 20F66 IPSW](https://updates.cdn-apple.com/2023SpringFCS/fullrestores/032-85130/6AB0D10A-8AF9-4F6C-8CF5-A1B315CABE88/iPhone10,3,iPhone10,6_16.5_20F66_Restore.ipsw) · [Board profile](../os-profiles/ios-16.5-20F66/profile.toml) · [Boot payload and handoff](UEFI-FIRMWARE.md)

1. Qualify USB reception during normal XNU startup. Reserve a bounded image buffer, receive a 1 MiB test pattern in acknowledged chunks and verify its hash. A disconnect or overflow should discard the partial image. The tested revision 21 console consumes incoming commands during panic. [CDC implementation](../package/usb/Nx769jCdc.c) · [RX capacity](../package/usb/Dwc3.h)
2. Bring up the board's PMGR path and repeat with one recovery image and its matching trust cache. Budget the kernel, ramdisk, VM working memory and reserved regions before choosing the handoff window. Publish the completed image as a plain `RAMDisk` in `/chosen/memory-map` before BSD root selection. XNU's `rd=md0` path can consume this mapping. Verify the APFS mount and the running recovery `launchd` (PID 1) over CDC. Exclude handset UFS and persistent Data callbacks from this test build. [XNU BSD root selection](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.101.5/iokit/bsddev/IOKitBSDInit.cpp) · [Current PMGR checkpoint](UEFI-FIRMWARE.md#pmgr-and-the-reference-lock-screen)
3. For a full system test, a proposed PC-backed driver would serve OS and SystemOS as read-only disks over USB while XNU is running. Limit requests to the two image files and use a disposable writable Data volume in RAM or a separate host image. Preserve the APFS volume UUIDs, root verification and cryptex mounting used by the reference. Record a known root-file read, both mounts, a Data write/read, system `launchd`, backboardd and a visible SpringBoard lock screen with a responding input event. Use host-side logs for I/O and CDC for boot evidence. The board's measured OS and SystemOS images total about 7.78 GiB. A run of this USB-backed root on NX769J remains outstanding. [Root volumes](../device-inputs.md) · [Reference device milestones](https://github.com/xwsjjctz/UniXNU-NX769J/blob/841a86ace1caa36c0528fbf6133df36acc41b516/docs/DEVICE-EVIDENCE.md#L134-L162)

## NX769J dedicated root partition

On December 11, 2026 the handset GPT placed `unixnu` at LUN 0, entry 13, LBA 115613440 through 124002047. Android `userdata` ends at 115613439. Each logical block is 4096 bytes. The first 8,357,150,720 bytes of `unixnu` read as zero before installation. The OS and SystemOS image and its subsequent table and header updates were read back through Firehose. SHA-256 of the resulting 8,423,211,008 bytes is `d9560a7b719a7781047e64676620e97964bb01ca8273ad22c1685434ad9882cd`.

| Manifest entry | Offset in unixnu | Bytes |
| --- | ---: | ---: |
| OS | 1048576 | 5628790272 |
| SystemOS | 5630853120 | 2726297600 |
| OS.vroot | 8357150720 | 43974944 |
| SystemOS.vroot | 8401190912 | 21299200 |

The board archive stages ShengUfs and requires the exact GPT label `unixnu`. Build the two policy headers with `scripts/make-root-policies.py` against the same OS and SystemOS windows. OS uses UUID `97A3EB1A-5218-4936-BC85-9574EC2C8CC9` and SystemOS uses `556915A0-5005-4DE5-B3E4-6B489DBB4C1A`. Rebuild the image with `--object OS.vroot=.cache/verified-root/OS.vroot --object SystemOS.vroot=.cache/verified-root/SystemOS.vroot` and link the matching policy headers into the kernel. Pass its packaged digest to `--root-kernel-sha256` when assembling the power-on image.

In the first signed-root trial COM7 reported both volumes ready, BSD root on `disk3s1`, and a mount of `SydneyF20F66.D22D221OS`. XNU accepted the owner-verified read-only root. The CPU frequency governor then passed a missing processor to `processor_cpu_load_info`. The fault PC resolved to `recount_rollup+0xb4` with fault address `0x4a8`. CDC capture SHA-256 was `52234a0187c62a041510e1fe8fa2acf7c21aeef568993dc3ccf33087e053d83e`.

The next kernel skips absent CPU processor registrations and takes a baseline when a CPU becomes available. The full `boot_a` readback was `aba88ba84a62d8c6245569f8456b6106fd4f68c2202e2f222ed90e9ce039de16`. The same signed OS root mounted. PID 1 executed `/sbin/launchd`. Dyld reported a missing shared cache and could not load `/usr/lib/libSystem.B.dylib`. SystemOS was published as media. The capture did not show its APFS volume mounted in the process namespace. The CDC log contained 38,617 bytes, SHA-256 `ebdf8fb73eeb306d37eceec323c31ae0ba040548eafbd5afca41f1b79cf32b34`.

With signed media binding enabled, the 20F66 kernel looks up the mounted OS device and its authenticated NativeUfs provider. The board dropped the older fallback that accepted a read-only mount after the Apple root-auth ioctl failed. A separate SystemOS mount at `/private/preboot` succeeded in the `d8b8c2a1` trial. Dyld still terminated PID 1 with a missing shared cache. Its 40,321-byte CDC capture has SHA-256 `43c93bef55deb401fa1cc6a9aa8dceaef11b047b64460385605ed255287175fc`.

The next build mounted the authenticated SystemOS volume as a read-only union on `/` before running PID 1. Firehose verified the full `boot_a` image `dd3a36a8e0fd5c35823583007ad353caa297c1a536bd2006eeae711ac3d97d81`. COM7 recorded the OS mount on `disk3s1`, `SydneyF20F66.D22D221SystemCryptex` on `disk1s1`, `launchd` running boot tasks and `FIPSPOST_USER` reporting all tests passed. The iOS `keybagd` process (PID 11) failed to load its system bag, logged `Could not save value:e00002c7` and requested recovery. The log ends during OS unmount. The capture contains 48,830 bytes with SHA-256 `d6a91acc76534578d0aed3e84b4bcae02331064cff482937edfaead949324e2b`. A dedicated writable iOS Data volume, successful keybag initialization and the SpringBoard lock screen are still open checkpoints. Android `userdata` was outside every programmed extent.

## Writable Data candidate for the dedicated partition

The reference checkout at `841a86a` records a 20F66 lock screen on November 4 and Goodix input on the lock and home screens on November 5. Its earlier `aks`, `data` and `persist` runs distinguish a responding keystore, a writable `/private/var`, and sufficient space for SpringBoard. Its `display` run also reports a watchdog restart despite the launchd override. On this handset the last CDC capture still ends after `keybagd` requests recovery. [Reference panel observations](https://github.com/xwsjjctz/UniXNU-NX769J/blob/841a86ace1caa36c0528fbf6133df36acc41b516/docs/DEVICE-EVIDENCE.md#L143-L162)

On macOS, build a 4096 MiB seed from the read-only 20F66 OS volume using `scripts/build-data-seed.py --size-mib 4096 --disable-job com.apple.watchdogd`. Apply UniXNU's `scripts/seed-data-skip-setup.py` to that seed with `--build=20F66 --no-auto-dim`. The reference preference editor mounts with ownership disabled. In the resulting seed, a remount with owners enabled found the launchd override at UID 501. To restore owners from the original OS and write a new packed image, run the following on the build Mac. `--source` is the edited packed seed. `--os-image` is the OS member from the IPSW.

```sh
sudo python3 scripts/build-owned-data-seed.py \
  --unixnu ../UniXNU --os-image 096-04088-077.dmg \
  --source lockscreen.dbr --output owner-final.dbr
```

The final packed seed expands to 4 GiB. A read-only remount of the reconstructed bytes found Data UUID `69971F45-B35F-4712-9051-376F36B9DDBC`, `keybags`, `mobile/tmp`, `run`, and `containers/Shared/SystemGroup`. The launchd override was owned by `0:0`, the mobile preference file by `501:501`. `LastSystemVersion` was `20F66`. Each new APFS seed has its own volume UUID. Build the kernel with the UUID measured from its seed.

| Host artifact or input | SHA-256 |
| --- | --- |
| 20F66 OS DMG | `64354ba3475d3c34d6fc531f75585a7b24af0fdb7a3a8a2bdf95c7f351a3f290` |
| Final Data DBR, 1,458,320 bytes | `09ec91c102655901cf43e05b191de6bf63cd7d0ffe340ae52dbae2bd6e2605dd` |
| Reconstructed raw APFS container | `555c7b598c24ee8e5f7536c51d3b874bfdc7bf7b37ddaa02a157040b46c06341` |
| 20F66 kernel with RamBlock and authenticated boot manifest | `26ad33ed3e0e952f91f2fbcde115673c08966e44d4ad38caf58cb789ed3c7051` |
| Power-on FAT, 67,108,864 bytes | `e9468ede3b92781e9af6458ea15f603012f5c071b6f54ba7c60071174f29865c` |

The experimental kernel was relinked from the signed-root handset build using the Mac compile records. `IOKitBSDInit` publishes the authenticated boot manifest. `kern_exec` selects the seed by UUID, and `KernelConfigTables` publishes the RamBlock personality. The catalog RamBlock revision `00a6e5d` failed to link on XNU 8796 at `ml_static_mfree_prepare`. The candidate uses `8732b3e436a65132ffaa82e8ad3e402aab669e60`. The only source difference from the catalog revision is 13 lines for optional release of the loader's copy. The existing OS and SystemOS policies and trust cache were retained.

The FAT contains the seed at `EFI/UniXNU/Payloads/scratch-data.img`. The menu supplies it as `initrd`, and the ADT reserves a 16-byte `PackedRAMDisk` property in `/chosen/memory-map`. This ShengUfs build reads `data-persist=2`. Its default 1024 MiB tail reservation puts the expected overlay at LUN 0 LBAs 122691295 through 123739903, within `unixnu`. This is calculated geometry. The extent still needs inspection and first-time initialization before writable use. The ordinary menu omits `data-reset` so subsequent boots can resume a matching overlay. RamBlock matches this seed using the `SHNGSEED2` identity `a332d7a8e920f54045d3ebede2fba43127392fa72bc503a2410230cb6541c01b`.

The QEMU fixture used a copy of the candidate FAT with its EFI test drivers. The selector chose UniXNU after eight seconds and DarwinBoot reached `inputs validated; exiting boot services`. The device deployment boundary is earlier. Inspection of the FD inside the `dd3a36a8` handset readback found `Nx769jPowerOnFatDxe`, `DiskIoDxe` and `Fat`. The block driver publishes the in-memory FAT from the A-slot boot bundle. The FD has no UFS or GPT partition driver. The installed menu loads its kernel from this embedded volume. A supported way to deliver the candidate through RAM or the dedicated partition is still required for a handset trial under the Android partition constraint. Device acceptance requires a read-write mount of the measured Data UUID, keybag initialization, backboardd frame swaps and an observed SpringBoard lock screen.

## Power-on candidate for the 20F66 lock screen

The power-on bundle carries a 64 MiB FAT with the 4 GiB OwnerData seed, the 20F66 kernel, its original trust cache and the handset ADT. `firmware/menu/lockscreen.toml` selects UniXNU after eight seconds and offers Android as its second entry. ArmCpu in this build reads `smp=1 armcpu-spi-ipi=1`. The display hands the framebuffer to userspace at the first swap with `sweetfb_noconsole=1`. Goodix uses `nx769j-touch=1`. The reference lock screen uses CPU composition.

The measured ABL trees expose 5 GiB at `0x8c0000000`. The firmware describes the first 4 GiB as conventional memory. The payload requests a contiguous 3 GiB from DarwinBoot. In the linked kernel, `arm_init` selects 4 KiB pages. The ADT carries the eight CPU registers, display scale 3, rotation 0 and a `PackedRAMDisk` slot.

Use the regular `nx769j_defconfig` kernel build with the two installation policies and public anchor in `.cache/verified-root/policies/ios-16.5-20F66`. The Data seed is bound to `69971F45-B35F-4712-9051-376F36B9DDBC`. The build applies the XNU 8796 compatibility change to a temporary copy of RamBlock. Supply the linked and prelinked kernel with the board's existing entry and panic instrumentation to the power-on image builder. `UNION_FAT` is the 64 MiB embedded FAT from the verified `dd3a36a8` normal-boot readback. Firmware and Linux inputs are described in [UEFI firmware](UEFI-FIRMWARE.md).

```sh
python scripts/build-power-on-image.py \
  --boot "$ORIGINAL_BOOT" --entry "$ENTRY" --shim "$SHIM" --dtb "$TRANSPORT_DTB" \
  --abl-fdt "$ANDROID_FDT" --fdt-address 0xb7390000 --fd "$HIGH_RAM_FD" \
  --fat "$UNION_FAT" --lockscreen-kernel "$DATA_KERNEL" --data-seed "$OWNER_DATA_DBR" \
  --root-kernel-sha256 "$DATA_KERNEL_SHA256" --avbtool "$AVBTOOL" --out boot-lockscreen.img
```

The builder verifies the signed OS and SystemOS policies, public key, seed digest, final ADT, trust cache and high bank against its inputs. It reopens the FAT and reconstructs the Android kernel from the completed boot image. The ordinary menu passes `data-persist=2 nx769j-data-init=1`. ShengUfs restricts the store to the `unixnu` GPT entry. On first use RamBlock reads the entire proposed overlay, checks the GPT again, then writes the empty bitmap and header only if every block was zero. Later boots resume the matching overlay. A read failure, foreign page or damaged header leaves the window intact.

On December 11, 2026, a CDC EDL request moved the handset from COM7 to COM10 on the same USB port. Read-only Firehose commands matched both GPTs, the signed root manifest and the installed Android-capable `boot_a` backup. All 1,048,609 blocks at LUN 0 LBAs 122691295 through 123739903 were zero. The SHA-256 of that extent was `e4ebe0ec96793842bd8732a091d04efe4f65f8436324cde4e2d9def3ef2a31e4`.

The macOS build ran `unixnu defconfig`, `status`, `tree` and `build kernel` with cached source checkouts and the iPhone 20F66 kernelcache. Prelink produced SHA-256 `8604de6fb93b58e0b04406e4f90543d49729751b02023343f7a9fb4c16e56603`. The board CDC panic instrumentation produced `2ec15759afc2213c371ef66a75244597f17c3314a51742fdd017cfc977a34c51`. The resulting 96 MiB `boot-lockscreen.img` has SHA-256 `40ff683d6f64068fca5b460f61f74278dba2cb62316b4dd4d56e93213f07d35f`.

The final image passed all eight packed-entry cases. With the selector and DarwinBoot extracted from its FD, the QEMU fixture logged `owned=0xC0000000` and `inputs validated; exiting boot services`. A manual Android selection passed the test kernel's original-header, FDT, initrd, DAIF, MMU and register checks. Installing this bundle with the current firmware requires replacing the custom `boot_a`. The handset results follow below.

## December 11 handset trials with the 4 GiB Data volume

Firehose programmed `boot_a` at LUN 4, LBA 112006 for 24576 sectors of 4096 bytes. The complete pre-flash read matched the saved `dd3a36a8` Android-capable boot image. The complete post-flash read matched `40ff683d6f64068fca5b460f61f74278dba2cb62316b4dd4d56e93213f07d35f`. The same image booted twice through the default UniXNU entry. Both panics accepted a CDC EDL request and returned from COM7 to COM10 at USB `1-2.2`. Android was last tested on the preceding image.

| CDC observation | First boot | Second boot |
| --- | --- | --- |
| APFS checkpoint selected on `disk1` | XID 10 | XID 11 |
| Mounted volumes | OS `disk5s1`, SystemOS `disk3s1`, OwnerData `disk1s1` | Same three volumes |
| User boot | PID 1 ran `launchd`, user FIPS tests passed | Same result |
| `keybagd` | `System Keybag loaded`, then `FATAL KEYBAG ERROR: kb_load` | Same sequence |
| Recovery shutdown | `vnode_rele_ext` panic at `vfs_subr.c:2679` during unmount | Same panic |
| Raw CDC bytes | 42,899 | 48,632 |
| CDC SHA-256 | `c6649e42874a82a18c2652d9c701b86dffd3de237dcb021b681b27b6f370b3bf` | `3af8e3c9ee163ab17920c7967840199a15e5a7fbd8e8449130a786e56d82d0b9` |

On first use RamBlock initialized the previously blank `unixnu` Data window. After the first reset to EDL, both GPTs and the signed root manifest matched their pre-flash reads. The overlay header matched the seed and its CRC, with generation 1 and 13 modified 4 KiB pages. Applying exactly those pages to the packed seed and mounting the result read-only on macOS yielded UUID `69971F45-B35F-4712-9051-376F36B9DDBC` and 4,276,625,408 free bytes. The second boot selected XID 11 without a reflash or overlay reset.

On both boots `keybagd` reported missing `systembag.kb` and `systembag.kb.writing` under `/private/var/keybags`, then requested recovery. The reconstructed volume contained the parent directory owned by `0:0` with mode `0755`. Both filenames were absent. The trace identifies the failed reads. It does not show whether first-boot creation was attempted or what it returned. The next diagnostic should capture creation and rename results for these two paths and compare them with an unmodified first-boot 20F66 Data seed before changing the storage layout.

The first capture reported all eight CPUs available, AppleCLCD at 1116 by 2480 with stride 4464, and Goodix 9916R identification followed by touch polling. It reported GPU speed bin 6. User frame presentation, lock-screen touch input and GPU rendering remain unverified.

## December 11 panel and first-boot file trace

The operator saw scrolling text throughout the boot, with no Apple logo, progress bar or lock screen. The late CDC attachment recorded `NX769J alive 1918s nprocs 2` after the keybag failure and recovery unmount. The stream also reported dropped bytes. SweetFramebuffer logs `HOUJI FB: first present` when the first user frame arrives and `sweetfb_noconsole=1` mutes the panel. The reference device first showed the Apple logo after backboardd presented a surface. The full diagnostic captures below ended before that checkpoint.

The lock-screen menu sets `nx769j-keybag-io=1`. The arm64 syscall trace prints only the operation, recognized basename, flags and return code for keybagd opens, directory creation and renames. An early diagnostic build passed a null length pointer to `copyinstr` and panicked on its first pathname. The corrected build supplies the length pointer required by XNU 8796. Its full `boot_a` readback was `e9b0ffb281c58dcf68e20fd65439ff4db4449faa8c578e2eec34da4e5adb495f`.

| Data supplied to the corrected kernel | Handset result | CDC SHA-256 |
| --- | --- | --- |
| Existing persistent OwnerData, first-boot preferences applied | Two read-only opens of `systembag.kb` and one of `systembag.kb.writing` returned `ENOENT` before `kb_load`. | `9aa9354db360a00a16ac59432c166c8784d92754fe80041fc1c7b63c6cd7a0e5` |
| Original 4 GiB board template before preference and ownership edits, RAM only | The same three opens returned `ENOENT`. User FIPS tests passed. Keybagd requested recovery. | `2ddfdc7a67c33748c5fdfa9fe66a34abadfc8cdff146b61a7cbfb543609fb72a` |
| Same RAM template and kernel, with the APFS Data role applied on a host copy | APFS reported an ungrouped OwnerData and panicked during mount at `apfs_vfsops.c:2669` with `unencrypted data volume is not allowed`. | `868d02d1490c74b4f03e552a2092632bc57d1e88853cc9b31b2a072151e1ef1a` |

The first two traces recorded no create or rename for either bag filename before the recovery request. The read-only 20F66 OS image also lacked `private/var/keybags`. The board template creates that directory. The origin and provisioning step for a valid on-disk system bag on this board remain open. The two RAM controls used `data-persist=0`. After the controls, Firehose restored the persistent diagnostic boot image and verified its full readback. The Android-capable pre-trial backup remains available.

### Empty development bag on 20F66

The dodge 20H392 QEMU [seed builder](https://github.com/lihenggui/UniXNU_dodge_SM8750/blob/6a527866e43734680f3b92ec7445d3d518ca70cd/scripts/prepare_qemu_data.py) creates a `systembag.kb` plist with an empty `KeyBagKeys` data field. Its [QEMU record](https://github.com/lihenggui/UniXNU_dodge_SM8750/blob/6a527866e43734680f3b92ec7445d3d518ca70cd/reports/public/ios16-qemu-data-entry.json) records completed keybag and persona boot tasks. This is not a result for the 20F66 handset.

The handset ran the same traced kernel, `data-persist=0`, and the same original 4 GiB roleless RAM template as the missing-file run. On a host copy, `keybags` was set to `0:0` mode `0700` and the new `keybags/systembag.kb` to `0:0` mode `0600`. A read-only remount verified the original volume UUID, roles, ownership, modes and all 228 plist bytes. The seed contains no device keys. Seed SHA-256: `915176793328fced4eb26f80650378ef898e0727dd8f3fa584a932b75dac0936`. Only the custom `boot_a` was programmed. Its full 96 MiB readback matched `54aa0116d0e74a198341e5913cd25e90f08d96258d6caf00bb43ee447f728f82`. The persistent Data overlay was not used.

| CDC checkpoint | 20F66 handset |
| --- | --- |
| Open `systembag.kb` | Both read-only opens succeeded instead of returning `ENOENT`. The kernel prints two copies of each traced syscall. |
| Validate the bag | `systembag.kb missing wipeID`, then the `.writing` fallback returned `ENOENT`. |
| Continue boot | `FATAL KEYBAG ERROR: kb_load`, recovery request, then the unmount panic at `vfs_subr.c:2679`. No completed `MKB_INIT` or first framebuffer present was captured. |

Raw CDC: 43,616 bytes, SHA-256 `4f4b944525a8cb8ef2fcf983ccadb0895047dc158655645099eef3e97ac7242f`. This isolates file lookup from validation; it does not establish how 20F66 provisions its initial bag. Do not copy this seed into persistent Data. Compare first-boot provisioning from a clean 20F66 install or the successful same-build NX769J run before changing the board storage policy.

### Published seed and small RAM control

Read-only macOS mounts compared the `e13f93e0` 256 MiB seed from the published payload, the `63f75d2b` 4 GiB board template and the 20F66 OS volume. The two seeds had 200 common entries (including the volume root). Types, file hashes, symlink targets, numeric owners and modes matched for all 200. The only extra entry in the board template was `db/com.apple.xpc.launchd/disabled.plist`. Neither template contained a file under `keybags`. The comparison excluded host filesystem bookkeeping and `staged_system_apps`. The published seed is not the 32 MiB volume the reference handset used.

RamBlock uses a sparse page table for packed disks up to 2 GiB. Above 2 GiB its seed-only path can serve reads, but without the direct store it returns `kIOReturnNotReady` on writes. The earlier 4 GiB RAM controls therefore do not establish that volatile writes work. On a host disk-image copy of the original board template, `diskutil apfs resizeContainer` produced a 128 MiB container. A read-only remount confirmed the same volume UUID, empty `keybags` and watchdog preference. No phone partition was resized.

With the same traced kernel and `data-persist=0`, the handset mounted the 128 MiB OwnerData. `keybagd` again opened `systembag.kb` twice and `.writing` once with `O_RDONLY` and `ENOENT`, then requested recovery. Changing to the small disk path alone did not provision the file. The panic console returned the phone to `05c6:9008` at its original USB location. Only `boot_a` was programmed. Its full readback was `958384fbf8a751c1fd4fc5cd69802ba6ae079cf5d2dc2c65bc4f05f4bb7f2dab`; the 40,864-byte CDC capture was `6998d1e4671b6c2e2990c63e2467ae17183505aca0eb16c1cdd7ffd1e8741ac3`. The display checkpoint was not reached.

### Where the 20F66 restore image creates a system bag

The D22AP Erase BuildIdentity selects `096-03566-084.dmg`. Its complete IM4P matched the SHA-384 in the 20F66 BuildManifest (`e8c465df186c212683a39bf86fdf44ff108cb495a9d9e7406d27f5a940136bb1dba66c3f2f119859869e52bb57b7e0b1`). The host mounted its `SydneyF20F66.arm64CustomerRamDisk` APFS volume read-only. It contained no regular `systembag.kb` file. No restore program ran and the image was not sent to the phone.

`nm -um` and `otool -L` identify `MKBKeyBagCreateSystem` as a MobileKeyBag import of `usr/local/bin/restored_external`. Its machine code contains a call to that import. The framework exports the entry; one path in its implementation calls `aks_create_bag`, `aks_set_system` and `KBSaveSystemBagHandle`. This is a same-build candidate for provisioning, not evidence that normal boot invokes the routine or that it will succeed with this board's state-only AppleKeyStore. Test those operations with a new, isolated VM Data volume and the original framework before changing the production seed. A return code alone is not a pass: cold-boot the generated volume and require the original `keybagd` and persona tasks to finish. Do not run the erase workflow against handset storage.

### Shared Data reaches the original user sessions on 20F66

On the handset, `-apfs_shared_datavolume` lets the stock userland finish initial setup without provisioning a system bag on the seed. In the controlled 128 MiB comparison this was the only XNU argument changed. The kernel, seed bytes, roleless APFS volume, `data-persist=0` and Android menu entry were identical. The prior bag-creation experiment is not a prerequisite for this shared-Data path. This is not evidence of passcode or hardware Data Protection.

| RAM Data | Full `boot_a` readback (SHA-256) | CDC bytes / SHA-256 | Observed result |
| --- | --- | --- | --- |
| 128 MiB, no shared argument | `958384fbf8a751c1fd4fc5cd69802ba6ae079cf5d2dc2c65bc4f05f4bb7f2dab` | 40,864 / `6998d1e4671b6c2e2990c63e2467ae17183505aca0eb16c1cdd7ffd1e8741ac3` | `FATAL KEYBAG ERROR: kb_load`; no completed user sessions. |
| Same 128 MiB seed, shared argument | `b29de58b34c23414c20f49294cb3764e79b901f16fb6be152aa407d0ffcbd651` | 232,728 / `641517d5c265f92ea3fe691336ba3141bc72c103f850da61693521e924aebc01` | `DONE MKB_INIT`, `DONE UMD_INIT`, backboardd opened AppleCLCD. OwnerData reported `ENOSPC`. |
| 1 GiB, shared argument, RAM copy of the owner-corrected setup seed | `54576e0249d1a17cc4b4ee358aa37c1900d22ca2846f490f993b24c148830482` | 185,386 / `0c8622ba35f5696429275e3c246a5ae59a62109e0a4a865b78ee5d23eb33e196` | Same completed tasks and AppleCLCD queries, no `ENOSPC` in the capture. |

Both shared-Data runs ended with `AMFI: No PMGR?` at `ConfigurationSettings.cpp:152`, with the same four frames and no first user frame recorded. Loading `com.apple.driver.ApplePMGR` returned zero, but the three sampled classes had zero instances and no matching publication appeared. Increasing Data space alone did not fix this panic. The Android entry was retained but not retested. Only `boot_a` was programmed. Neither run used the persistent overlay or Android userdata. Captures are under `out/power-on/xnu-first/lockscreen/panel-observation/{small-ram,shared-ram,shared-1g}/hardware/cdc.bin`.
