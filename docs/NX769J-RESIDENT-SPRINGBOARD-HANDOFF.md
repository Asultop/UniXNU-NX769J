# NX769J resident SpringBoard handoff

Date: 2026-12-23 18:54 Asia/Shanghai
Branch: `asultop/nx789j-resident-handoff`, based on `2ca7066` with a large
uncommitted resident tree. No commit of the r204-r207 SpringBoard work was
made before this note.

This is the current transfer record for the 24A446 resident desktop attempt.
Older SpringBoard claims in `docs/NX769J-XNUP-MIGRATION.md` belong to earlier
images. Host checks and QEMU runs do not establish device behavior.

## Bottom line

- The handset currently runs r207. CDC `1209:316e` serial `NX769J24A446` is
  on COM30/COM31 at USB `1-2.1`. The last capture ended with the watchdog
  still fed and no panic.
- Pack bring-up passed. Personas 99, 1000 and 1001 exist. launchd adopted 99.
  SpringBoard pid 29 and backboardd pid 64 adopted 1000 and stayed alive
  through the 240 s capture.
- lsd still aborts in a loop: 34 exits, status `0x6`. The abort stack is the
  same LaunchServices path as r204, with `STK_ASC` still `com.apple.Laun`.
- r207 proved the persona syscalls now succeed. First lsd pid 117 dumped
  `proc=1000 current=1000`. `persona` PIDINFO (`c=494 a0=0x6`) and GET
  (`c=494 a0=0x4`) both returned `e=0`. r203 had the same calls returning
  ESRCH (`e=3`).
- SpringBoard UI was not reached. The capture has no `NX769J PRESENT` line
  and no decoded Home Screen frame.
- Remaining lsd failures after persona success: two `stat64` ENOENT calls,
  `sem_open` ENOENT for `com.apple.lsd.firstboot`, two `openat` ENOENT
  calls, then `__pthread_kill` signal 6. The r207 ring did not copy the
  `stat64` paths; r203 recorded those paths under
  `/private/var/mobile/Library/Preferences/com.apple.MobileCoreServices/`.

## Current hardware state

| Item | Value |
| --- | --- |
| Target | iOS 27.0.1 24A446, Darwin 25.5.0, XNU 12377.121.6, iPhone17,2 / D94AP, 4K resident |
| Installed pair | r207 `boot_a` + `vendor_boot_a` |
| USB after capture | CDC COM30/COM31, not 9008 |
| Flash window | 2026-12-23 18:49:30 to 18:53:43 Asia/Shanghai |
| Writes | LUN4 `vendor_boot_a` LBA 281670/24576, then `boot_a` LBA 112006/24576 |
| Readback | both hashes matched |
| Untouched | userdata, unixnu, UEFI, slot B, recovery, GPT |

r207 hashes:

- kernel `50766edb3f2371ff415224bf4dd2bcc6211b44690b4524ce11074403b4dcc82e` (23836944 bytes)
- pack `d3955f0287c5878b2a4bcfe8137e7d9f0e609bf84fe9534eaadbc0a8094d82b7`
- loader `d0252f8b603e92729132c1a5072df85cbd8def5e701b2b2a0e88943dd344ddf3`
- `boot_a` `6d44c67e6e2cbde06962f28c88555b1402401d4b367dc3f1a98439c2c95085dd`
- `vendor_boot_a` `d22316f4acf68bd3011c0a08b1dedc9ec8e088a6ee5fab929fb7cf45e5759b89`

Local artifacts, not in Git:

- Windows candidate: `D:\Unixnu-build\out\r207-bank\`
- CDC: `D:\Unixnu-build\out\r207-bank\handset-r207-flash\cdc-r207.raw` (241579 bytes)
- install record: `D:\Unixnu-build\out\r207-bank\handset-r207-flash\install-record.json`
- WSL kernel: `/home/alivn/unixnu-out/r207-bank/relink/`
- WSL pack: `/home/alivn/unixnu-out/r207-bank/pack/`

## Flash and recovery rules

Write only the active A-slot `vendor_boot_a` and `boot_a`. Verify GPT first.
Require SHA-256 readback of both partitions. Never write `userdata`,
`unixnu`, UEFI, slot B or recovery.

CDC to EDL: drain COM30/COM31, then
`python scripts/request-nx769j-edl.py --port COM31`. Match `05c6:9008` at
USB `1-2.1`. COM numbers change.

The r207 flash helper is `D:\Unixnu-build\out\r207-bank\flash-r207.py`. It
follows the r194/r206 pattern: EDL, write vendor_boot_a, write boot_a,
readback, reset, 240 s CDC on COM31.

Rollback images still on disk:

- r206 `boot_a` `fe5a6d4da821caff1369375c1950d68e8628c0cbf10f8c0e43b20c226c4ff1ac`
- r206 `vendor_boot_a` `e054d2b99343f5c0cde97466d7c2ca863bab1b65cd44eb15b8a5ed0b2af6697f`
- R93b `boot_a` `2c907cca7f3280ea22015241096ca90567e7557393f2dd037bd9a9ee6f419bff`

r206 is the last image before the spawn bank-order change. R93b is the older
bootable rollback named by the XNUP migration notes.

## What r204 through r207 established

### r204 diagnosis

Resident boot reached SpringBoard activation and AppleCLCD 1116x2480, then
lsd aborted. r201/r203 syscall dumps showed persona PIDINFO/GET ESRCH,
LaunchServices prefs ENOENT, getuid 501, then abort. Leading theory: missing
personas and missing container directories.

### r205 persona and seed

`package/drivers/Nx769jPersona.c` creates persona 99 (`system`, uid 0),
1000 (`FEEDEEEE-DDDD-CCCC-BBBB-0000000001F5`, uid 501) and 1001
(`systemproxy`). `nx769j-resident-persona.patch` adopts after spawn and
execve. The seed gained mobile
`Containers/Data/{InternalDaemon,TempDir,XPCService,VPNPlugin}`,
`Containers/{Temp,Staging,Bundle/Application}`,
`Library/Preferences/com.apple.MobileCoreServices`, and the matching system
container roots.

r205 panicked immediately after `DRIVERPACK definitions=pack`. The reused
r204 pack still called r204 `SecureDTLookupEntry` `0xfffffff007c071a0`.
r205 moved that symbol to `0xfffffff007c071c0`. The packed call landed in
`SecureDTFindNodeWithStringProperty`. Any kernel relink that moves pack
symbols requires rebuilding all seven pack modules.

r205 also omitted `--owner-disk ro`, so `nx-owner-disk=1` disappeared from
the command line. Later prepares restored it.

### r206 pack rebuild

r206 rebuilt the pack against the r205 kernel and restored `--owner-disk ro`.
Handset CDC: pack PASS, `SystemGroup directories added=108` (r204 was 96),
`persona ready system=99 mobile=1000 proxy=1001`, launchd adopted 99,
SpringBoard/backboardd/lsd adopted 1000. lsd still aborted on the same
unslid frames. The r206 kernel no longer printed the lsd syscall ring.

r206 hashes: kernel `9d575c732173659329308a9ef9a0c4c6b9e2ce688dfacc109f8b0d30f9d40b3f`,
pack `5db8e1578c2c5b1dd1c2ec7f2c1906d71cd28a556d4f468caa7ea68a7a88300f`,
boot_a `fe5a6d4da821caff1369375c1950d68e8628c0cbf10f8c0e43b20c226c4ff1ac`,
vendor_boot_a `e054d2b99343f5c0cde97466d7c2ca863bab1b65cd44eb15b8a5ed0b2af6697f`.

### r207 spawn bank order

`posix_spawn` calls `task_bank_init` before `NOTE_EXEC`. Persona GET reads
the bank snapshot, then falls back to the proc persona only when no voucher
is present. r206 adopted after that snapshot, so GET could still see the
parent persona.

r207 adopts on the spawn path immediately before `task_bank_init`. execve
already adopted before its bank init. The later NOTE_EXEC call remains and
logs `persona keep` for lsd.

Handset result: at abort, lsd persona is 1000 and GET/PIDINFO succeed.
Adopt-time logs still print `current=99` because the spawn bank is not
initialized yet, and the later keep log can still observe 99. The abort
dump is the userspace value: `current=1000`.

r207 moved `_SecureDTLookupEntry` to `0xfffffff007c07360`. The pack was
rebuilt and the platform module bound that address. `NX_KERNEL_SPAN` became
`0x17f0000`. Pack slots stayed at `NX_PACK_TEXT_OFFSET=0xcf8000` and
`NX_PACK_DATA_OFFSET=0xd90000`.

## Source that the next boot depends on

Uncommitted repository files for this wall:

- `package/drivers/Nx769jPersona.c`
- `package/drivers/Nx769jResidentBootstrap.c` weak `nx769j_persona_ensure`
- `patches/xnu-12377/nx769j-resident-persona.patch`
- `patches/xnu-12377/series` ends with that patch
- `package/storage/Nx769jResidentSeed.inc` container and prefs directories
- `scripts/build-nx769j-driver-framework.py` compiles `Nx769jPersona.c` in
  resident mode
- `scripts/test_nx769j_resident_prereqs.py`

Live XNU tree, not the Git repository:

`/home/alivn/unixnu-out/r130-resident-4k/nx769j/ios-27.0.1-24A446/nx769j_ios27_resident/tree/.cache/xnu-work`

Temporary diagnostic edits live only there:

- `bsd/kern/kern_exec.c` spawn/execve persona hooks; backups `*.r205.bak`
  and `*.r207.bak`
- `bsd/dev/arm/systemcalls.c` lsd abort stack plus a 64-entry syscall ring;
  backup `systemcalls.c.r207.bak`
- `bsd/kern/kern_exit.c` dumps the ring on lsd exit

A clean patch apply from Git will not restore those diagnostic dumps. The
persona adopt order is in the repository patch and must be reapplied to a
fresh tree.

## Rebuild sequence used for r207

WSL Ubuntu-24.04, tree above, toolchain
`/opt/unixnu-linux/CommandLineTools/usr/bin` and `/opt/unixnu-linux/llvm/bin`.
`llvm-nm` is `/usr/bin/llvm-nm`.

1. Compile `kern_exec.o` and `systemcalls.o` from the XNU compile records.
   Strip the trailing comma from the JSON first.
2. Rebuild `libNX769JDrivers.a` with
   `scripts/build-nx769j-driver-framework.py` and `XNU_RESIDENT_IO=1`.
3. Relink with `scripts/relink-nx769j-resident.py --ufs-build`. `--out`
   must not already exist. r207 reused the r205 UFS, display and APFS
   archives and rebuilt only the driver archive.
4. Rebuild all seven pack modules against the new unstripped kernel.
   Confirm platform `SecureDTLookupEntry` matches the new kernel.
5. Copy kernel, `kernel.json` and pack to Windows.
6. Prepare with `--bringup pack --owner-disk ro` and the r190 seed
   `D:\Unixnu-build\out\r190-resident-seed\data.dbr`.
7. Rebuild the resident loader against the new inputs. Kernel span or
   binding changes require a new loader.
8. Package with the r93b base, stock `vendor_boot_a` backup, r197 menu,
   r198 entry, UniXNU FV core and avbtool.

Packaging uses
`uv run --no-project --with pyfatfs==1.1.0 --with "setuptools<81"`.

Helper scripts from this round, untracked under repo `out/`:
`r207-apply.py`, `r207-rebuild.py`, `r207-pack.sh`, `r207-loader.sh`.

## Next repair

Persona allocation and GET/PIDINFO are no longer the lsd abort cause.
Continue from the r207 dump:

1. Restore path copies for `stat64` (`c=338`) and `openat` (`c=463`) in the
   live syscall ring. Confirm whether the two ENOENT stats are still
   `/private/var/mobile/Library/Preferences/com.apple.MobileCoreServices/com.apple.launchservices.s`
   and `com.apple.LaunchServices.p`.
2. If those files are absent, seed empty or first-boot LaunchServices
   preference files, or create the semaphore behind
   `com.apple.lsd.firstboot`.
3. Keep SpringBoard/backboardd lifetime and `NX769J PRESENT` as the UI
   acceptance checks. An activation line alone is not a Home Screen.
4. After any kernel relink, rebuild the pack and loader. Confirm
   `--owner-disk ro`.
5. Flash only `vendor_boot_a` and `boot_a`, read back both hashes, then
   capture CDC.

Do not treat r207 as a SpringBoard success. Do not drop the persona work:
lsd now has persona 1000, and later daemons still depend on that adopt.

## Host checks run for this handoff

- `scripts.test_nx769j_resident_prereqs` persona and seed cases passed after
  the spawn bank-order patch.
- r207 pack platform bind matched `SecureDTLookupEntry` `0xfffffff007c07360`.
- r207 pair readback matched the candidate hashes.

`scripts/check-repository.py` previously failed on missing historical
evidence files. That failure is older than r207.

## Device observation boundary

The r207 capture proves pack bring-up, persona bootstrap, persona adopt,
successful lsd persona syscalls, AppleCLCD 1116x2480, SpringBoard and
backboardd remaining alive, and a continuing lsd abort loop. It does not
prove a visible lock screen, Home Screen, touch unlock or persistent Data.
