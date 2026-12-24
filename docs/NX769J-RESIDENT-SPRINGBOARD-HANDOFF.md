# NX769J resident SpringBoard handoff

Date: 2026-12-23 18:54 Asia/Shanghai
Branch: `asultop/nx789j-resident-handoff`, based on `2ca7066` with a large
uncommitted resident tree. No commit of the r204-r207 SpringBoard work was
made before this note.

This is the current transfer record for the 24A446 resident desktop attempt.
Older SpringBoard claims in `docs/NX769J-XNUP-MIGRATION.md` belong to earlier
images. Host checks and QEMU runs do not establish device behavior.

## Current memory stage, 2026-12-24

The handset was found running R227, with CDC at USB 1-2.1. Its first
capture reports 14904442880 usable bytes, 127942656 excluded bytes,
3582306 pmap page entries, and zero outside adoption. The supplied R227
flash helper has no final install-record.json. A later flash must compare
full backups with the R227 candidate hashes before writing.

A fresh 180-second CDC capture is saved as
D:/Unixnu-build/out/r227-dram/cdc-resume-0007.raw. It contains 34
PRESENT windows, zero corpse lines and zero panics. Peak TSENS was
61.7 C. The capture has 560324 bytes, SHA-256
f8811f835708973f3699431c690fc53de57e4454d8651d0c26e1da04fabcb1c6.
The R225 reference had 30 PRESENT windows, six corpse lines, 44
memorystatus lines and peak TSENS 64.1 C in a longer boot capture.
The periods differ, so these counts do not establish a rate improvement.

R229 keeps the R225 kernel and the R227 RAMFS input. It changes the
loader and memory pack module to claim and publish a 64 MiB allocation
outside the high span. Adoption must match the allocated ADT run, zero
refused pages and XNU max_mem_actual. The host ownership and driver
framework suites passed 12 tests. Device validation is pending.
The R227 panel screenshot request timed out at 90 seconds. Its partial
sidecar is panel-before-outside.bin. No validated PNG was produced.
R228 was superseded before installation after correcting the labels for
hw.memsize and max_mem_actual against kern_mib.c. R229 passed both
EL1 entry cases and the split carrier check before the next phone test.

The active goal remains seven XNU cores, large DRAM and GPU direct
presentation at measured 120 FPS with valid panel pixels. Complete the
memory evidence before expanding the XNU CPU mask. CPU1 remains the
observer. Establish exclusive XNU UFS ownership before admitting CPU0.
Enable EPSS votes after the seven-core timer and IPI masks agree. Resolve
Resident GPU submission before DIRECT and GPU display votes. Keep the
R89 fileset and prelink fallback separate.

### R229 outside adoption device result

The phone adopted all 16384 outside pages and refused none. Both
hw.memsize and max_mem_actual were 14971551744 bytes. The memory
module checked these against the EFI allocation published in the ADT
and the high-span boot arguments. The high usable total stayed
14904442880 bytes, with 127942656 excluded bytes. The pmap startup
reported 3582267 entries and 31236 excluded entries.

Both startup entry cases and the pair verifier passed. Full boot and
vendor readback matched the candidate. Recovery and GPT hashes stayed
unchanged. See D:/Unixnu-build/out/r229-outside/handset/install-record.json.
The capture has 17 PRESENT windows and five corpse lines. At about
395 seconds launchd requested a userspace panic for unexpected exec of
non-platform /usr/libexec/corerepaird. The watchdog returned to same-path
9008. The collector ended on disconnect before its planned 420 seconds.
This run establishes adoption and size accounting. It does not establish
long-term stability, pressure recovery, pixel correctness or 120 FPS.

R230 uses the same donations and adds the opt-in allocation check. Its
thread was scheduled successfully at 31.382 seconds. The first pass allocated 402653184 bytes, below its 512 MiB ceiling,
checked 98304 high physical pages with zero errors and released them all.
Allocation stopped the test after this pass. No low physical pages were
selected by this allocation test. Long capture is pending.
The checker holds up to 512 MiB, with one 64-bit check word per
4 KiB page, and releases every allocated chunk on every pass. It does
not fill every byte. Its pack and loader were rebuilt and both EL1 cases
and the split carrier verifier passed before flashing.

### Multicore reference review, implementation pending

The clean C:/AsulTop/UniXNU-NX769J-r89 worktree is at main 2ca7066.
Its board.toml selects cpumask=0xfd, smp=1, SPI/self IPI diagnostics and
CPU1 observer. The local NX789J reference tree is at
2399474bf91ca7bde0b535b628e609440dfd3cf6.

The current resident loader has NX_LOADER_XNU_UFS, so it skips its EFI
read loop and marks the page online=2 before CPU2 starts. CPU0 still
runs the EFI screen/service loop and has not been released through PSCI.

XNU assigns logical IDs in enabled ADT order. With 0xfd and physical
CPU2 as boot CPU, physical CPU0 becomes logical 0 and the boot CPU
becomes logical 1. The selected ArmCpu::drainPending starts at logical
1, so it would omit physical CPU0. ObserverSmp.h assumes boot physical
CPU0 at logical 0. Both need topology-aware changes before seven-core
acceptance. A command-line-only change cannot establish this state.
The memory stage is still under device validation. No multicore change
has been installed in this stage.

### R230 completed capture and R232 CPU0 isolation

R230 finished its 360-second capture with 1446904 bytes, SHA-256
c172bb2830b3e8112ad0170ed9c95547406763c98fbfe442e0ee7421e0cdafef.
There were 94 timestamped PRESENT windows, five corpse lines and zero
panics. Window rates ranged from 0.806 to 120.235 FPS. Peak TSENS was
61.7 C. These windows include startup, animation and idle intervals.
They do not establish sustained 120 FPS or validated panel pixels.

R232 used --release-cpu0 and nx769j-epss=0 with the single-core mask.
The loader admitted release only after native UFS ownership and observer
acknowledgement. The memory module reported release_requested=1,
AFFINITY_INFO=1 and storage_owner=2. CPU0 was OFF while CPU1 continued
CDC and CPU2 booted XNU. All seven driver modules reached ready.
The 240-second capture has 240217 bytes, SHA-256
54d0843bb101abee379dae2b5334cdd5d00cd87859d668c21b337b5076ef058d.
It has four corpse lines, zero presents, zero panics and peak TSENS
62.1 C. CPU0 isolation passed; UI behavior still needs validation.
The original kernel and all firmware allocations remain reserved.

R233 stages the seven-core mask with EPSS and GPU display votes disabled.
It also rebuilds the current CDC archive to satisfy the display preview
interface that is absent from the frozen R225 archive.
ArmCpu staging preserves the selected component source checkout and
uses its recorded compiler flags and the IOPlatformExpert compile
working directory. The board inserts the adapter build immediately after
component:ArmCpu. The pending queue now admits logical CPU0 while
skipping the actual boot CPU. ResidentSmp verifies the physical targets,
startup results, processor counts and timer/IPI progress separately.
Device measurement is pending.

### R233 thermal stop, R234 EPSS requests and R235 panel handoff

R233 reported seven available CPUs and reached ready=0x7f, timer=0x7f
and ipi=0x7f by 71.123 seconds. User space subsequently reached
backboardd. At 172.137 seconds TSENS reported 88.8 C, following 39.0 C
five seconds earlier. The host immediately requested EDL under the
70 C stop condition. This run did not complete its 360-second capture.
It establishes CPU startup and interrupt progress, not desktop stability.

R234 added an explicit 1200000 kHz request ceiling after all seven-core
masks were complete. The R89 LUT and single-request-slot checks passed.
Domains 1, 2 and 3 changed requests 28, 36 and 31 to row 6, with matching
readbacks. The steady state registers reported 1190400, 1248000 and
1190400 kHz. Domain 0 was not written. The native thermal worker now
trips at 700 dC and reports individual hot groups.

R234 completed 360 seconds with peak TSENS 51.3 C, five corpse lines and
zero panics. The 370479-byte log SHA-256 is
0876eead8644ff6b2578d65d8c79f047fdbd73b31c3e07823ab2aa03e6338a32.
The periodic PRESENT status rows had zero offers and zero completions.
They do not count as frame windows.

The CPU0 release change omitted the panel acknowledgement. The native
frame path retained its first frame while waiting for display_ack from
the EFI loop, which no longer ran. R235 publishes display_ack after the
last EFI paint and before CPU2_ON, then powers CPU0 off. It retains the
R234 kernel and driver pack. Its loader metadata records the transfer.
The retained EFI mode keeps the original request/ack loop. R235 restored presentation on the device. DIRECT and GPU display votes remain disabled.

### R235 lock screen and R236 allocation handling

R235 kept seven available CPUs with timer and IPI masks at 0x7f, and
reported 14971551744 bytes in hw.memsize. The late attachment has
643295 bytes and SHA-256 23764dc10a16a819cbe335ded7215c67bd625195fc3f38b68294778eb0d16e5c.
There are four CRC-validated 1116x2480 previews under
D:/Unixnu-build/out/r235-panelack/previews. Copy 384 at 346.857 seconds
shows the iOS lock screen. The replay checks every row and does not
synthesize an early boot marker. The preview samples the CPU-copy
presenter. It does not qualify a DIRECT latch or motion.

The measured windows span 0.771 to 119.969 FPS. The last recorded
completion count was 541. Subsequent bindfs reads returned ENOMEM and
ubc_cs_blob_allocate panicked at the null allocation assertion. The
watchdog returned the handset to same-path 9008 before 600 seconds.

R236 propagates KERN_RESOURCE_SHORTAGE from the Resident UBC allocation.
Mach-O load and fcntl retain their original failure handling and
signature validation. A local kalloc diagnostic reports the first 16
failures and subsequent powers of two with the VM return, tag, free
pages and live large allocation bytes. Its source and prior objects
are saved with the trial artifacts. This diagnostic is outside the
ordered repository series.

### R236 kernel VA failure and next comparison

R236 continued past the R235 panic time. At 375.517 seconds the first
large allocation failure was 131072 bytes with KERN_NO_SPACE and
1005889 free 4 KiB physical pages. The private data VA range was
1341 MiB and live large kalloc totaled about 251 MiB at that instant.
A later 49152-byte allocation returned the same error. A free-page
count does not describe the available space inside a VA range.

The R236 600-second capture completed with no panic. Its 2179737 bytes
have SHA-256 48e8849ea1e241b0c037453b07329d5b7e1ca6d1366c5c2264caa1af79a893a9.
It recorded 6421 presentations in 107 rate windows from 0.767 to
120.262 FPS, 12 allowed corpses, 67 refusals and a peak of 44.0 C.
Eleven complete GOP previews show the lock screen prompt at copy 269
and a black screen with a spinner from copy 4288 through copy 6229
at 589.662 seconds.

R237 is a built candidate for a single opt-in lease submission. It
tests one offscreen splash allocation after 120 staging completions,
requires both VIGs to retain the original source and returns the
frame through CPU conversion. It keeps GPU display votes off.
The image has passed the split carrier and both EL1 entry cases.

R238 tests a 262144-page compressor budget and records the private
data VA range size, occupancy and largest gap if the error recurs.
It keeps the lease probe off to isolate the VA change. Both trial
kernels preserve the four high-bank donations and the 64 MiB outside
allocation.

R238's handset reported 3582241 pmap page entries, 31236 excluded
entries, 14904442880 managed bytes and 14971551744 usable bytes. All
16384 outside pages were adopted. The data-private VA range rose from
1341 MiB to 1598 MiB. The first periodic sample with ready, timer and
IPI masks all at 0x7f was at 42.573 seconds, with EPSS domains 1–3 active.

In the 300–384 second kernel interval, R225 recorded 19 PRESENT windows,
2 allowed corpses, 14 corpse refusals and 18 memorystatus messages.
R238 recorded 78 windows, zero allowed corpses, 41 refusals and one
memorystatus message. R236 had 20 timestamped allocation failure
diagnostics in that interval. R238 had zero. The runs are independent
boot captures with no matched UI gestures. R238 previews at 362.088,
387.094 and 457.104 seconds show the iOS lock screen.

The R238 baseline finished at 600 seconds with 6281937 CDC bytes,
SHA-256 f0f46db4593219e295882043f0becfd3e14634ff192ecbdf66e80c4e8ad7c655,
24541 completions, 407 rate windows, 11 allowed corpses and 56
refusals. The peak was 45.9 C. The capture has zero panic or large
allocation failure diagnostics. A separate CDC home gesture received
an end acknowledgement with 27 samples. The 617.150-second GOP
preview still showed the lock screen. The digitizer edge wrapper
reported one edge contact and no skipped children after the gesture.
R89 main at 2ca7066 uses the same Goodix coordinate path. Resident
publishes the IOHIDFamily catalogue from its embedded family, so the
HID report acknowledgement alone does not establish UI handling.

R239 packages the same kernel and driver pack with the three-pass
memory diagnostic enabled. The split carrier and both EL1 cases
passed before handset testing. Both active-slot images matched full
readback. The handset reported 14971551744 usable bytes and 16384
outside pages adopted. The three passes each allocated and released
536870912 bytes. By 244.263 seconds, the cumulative check count was
393216 high pages with zero pattern errors. The allocation selected
zero low pages. These counts describe page checks across passes and
may include physical pages reused between passes.
In the same 300–384 second interval, R239 recorded 51 PRESENT
windows, zero allowed corpses, 15 refusals and one memorystatus
message. The 600-second recording has 6049952 bytes, SHA-256
a50470922457c9d75a3146ea90a2a82ce679ce4da8e93bf4aab8f0aff6cb02fd.
It has 23521 CPU-copy completions in 392 windows, 10 allowed corpses,
26 refusals, five timestamped memorystatus messages and a peak of 44.8 C.
There are no panic or large allocation failure diagnostics. The last
complete GOP preview at 562.547 seconds shows the lock screen.

R240 is the isolated lease follow-up with the R238 compressor budget.
The split carrier and both EL1 cases passed. The handset capture is
6139805 bytes, SHA-256
cb0c55b425191c389526d3f6c3f6197a99e0a642697559780afdc3511bef04c7.
At 341.577 seconds the probe reserved slot 0 after 120 staging
completions, mapped 11071488 bytes, imported the splash span and
returned Method 19 success. PIXEL seq=121 reported 2790 samples and
zero mismatches. The later GOP preview at copy 312 still showed the
lock screen, so the offscreen lease did not blank the panel. The
600-second capture recorded 23821 CPU-copy completions, no panic and
no KERN_NO_SPACE. Eleven complete previews from copy 312 through
copy 22609 show the lock screen with an advancing clock. DIRECT
scanout is still unproven: the probe restored CPU conversion and
left both VIGs on 0xe3940000.

R241 keeps the R240 command line and rebuilds the resident presenter.
After the same successful lease it maps slot 0, writes both VIG
addresses to 0xe43d0000, waits for a paired latch and a frame
advance, then restores 0xe3940000 before the CPU copy. Host tests
cover the latch helper. The rebuilt kernel is
f0e08b374ca8cca35d1cbf954cc4e12394d0641187b1f12f96d403765aa18200,
the driver pack is
637def26a3c6e73d4c131875c1edc13af1a77b3efb00b5cb9c747129fe36ed8e,
the loader is
224fa80c74f2ceee701c422377fe8ddfe7f836520f1a14d3008fbf34b7d4fb56,
boot_a is
e7ec20c5cf22c2be68e54a47877611c04d551b53d378c1bcc2ab555f33f2dff2
and vendor_boot_a is
641a8a3ed9e20468ceec3dd8080e42547a28e469ee2b755773324b9793e01e0a.
Pair check and both QEMU EL1 cases passed. Device latch evidence is
pending.

R242 keeps the same command line and retries a failed splash restore
once before the CPU copy resumes. The rebuilt kernel is
e008ce8f7c2e79cc8ddbe325b134b28cca6a7d1955a9f430c56b5704b8809d99,
the driver pack is
83f00c621f6679f2fdc7728f91a70f3983a67a889418308de1741d1b6e08f253,
the loader is
d3c6e6f986a0bf0a815bc172b6e360c455afef00e0ccec30cfc38279449d9a43,
boot_a is
d05f77fce281accdef8ae3351b7457bf59caca4c6694a473e5c51ccaa3b46a74
and vendor_boot_a is
84b736fb1c7ff4362a600a59e1a02f9d27a8e5d96507ade26e0004f1f511ac22.
Pair check and both QEMU EL1 cases passed. The phone is still on the
HyperOS charging pair. Device latch evidence is pending.

After the R240 capture the phone stayed on the EFI banner
`STARTING XNU ON CPU2` with no later console. That banner is the last
EFI paint: the loader then starts CPU2 and powers CPU0 off, so later
XNU logs appear only on CDC. A read-only A-slot check still matched
the R240 pair. The phone then returned to 9008. On 2026-12-24 the
host restored HyperOS4 boot_a
33509cf0fdaea23a18c204fd79a837a365eee7bcbe1bbbbaee9129981f0ba087
and vendor_boot_a
8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906
so the handset can boot Android and charge. Full readback matched.
GPT and recovery_a stayed unchanged. userdata, unixnu and UEFI were
not written.

## Follow-up on bdf28e4 with local changes

### R215 service identity and first SpringBoard abort

`package/drivers/Nx769jServicePorts.c` supplies the resident Mach v1
callbacks. Each service owns a distinct reference-counted identity.
Forward connections inherit that identity and only match the issuing
service. The callbacks preserve the default message policy for a labelled
port. This is not a full sandbox implementation. The nonresident build
does not install this provider.

The R215 phone printed the registration marker at 26.032 s. At 117.925 s
the peer check returned a 44-byte response. The server then read class 10
command 39, and lsd received a ReplyContainerSet under mobile/Containers.
It queried classes 12 and 13 and replied to other clients. There were no
lsd aborts. backboardd opened AppleCLCD and submitted a 1116x2480 RGhA
swap. The conversion worker returned two replies. No PRESENT line or
decoded Home Screen was captured.

SpringBoard exited with signal 6 at 146.106, 146.768 and 151.847 s.
launchd began shutdown at 152.939 s. The lsd and backboardd exits were
SIGTERM during shutdown. At root unmount, vnode_rele_internal detected
a negative count on a VT_OTHER directory. The watchdog returned the phone
to 05c6:9008 on 1-2.1. CDC ended on disconnect before 240 s.
The last normal temperature sample peak was 58.7 C across the capture.

R215 files are in `D:\Unixnu-build\out\r215-service`. Both QEMU cases,
the pair test, GPT comparison and boot/recovery readbacks passed.
The 355238-byte CDC log SHA-256 is
`68763fb545e907532829cea6e3a2427378387c1a57a4ee595c3a69ab07a2642d`.
The verification record lacks a finished timestamp due to the reset.

### R212 to R214 XPC check-in

R212 showed seven command 39 attempts from the first lsd. The client
received port-destroyed and send-once notifications without a container
reply. Changing the mobile persona ID to 501 on R213 reproduced the same
sequence. R214 restored ID 1000. Both R212 and R213 recorded 16 lsd exits.

On R214 the server received the XPC check-in (0x77303074) and sent MIG
request 3240 (0xca8). The generated mach_port_server.h maps 3240 to
mach_port_is_connection_for_service. Each reply was 36 bytes and the
connection closed before the server read command 39. With no v1 message
filter provider the source returns KERN_NOT_SUPPORTED at this check.
The trace captured the message size and ID, not the return code.
R214 recorded 15 lsd exits in 165 seconds and zero presents.

Local rounds are r212-reply, r213-mobile and r214-peer under
`D:\Unixnu-build\out`. Each passed both EL1 cases, the split carrier
test and full pair readback. The three local XNU diagnostic translation
units are temporary and are outside the board patch series.

### R210 and R211 container requests

R210 added `/private/var/containers/Data/ProtectedSystem` after three
failed opens on R209. Seven requests from the first lsd carried class 10,
ID 1000 and the primary persona identifier before the abort. R211 confirmed
command 39, flags 3 and explicit 18. The experimental
`-apfs_shared_datavolume` reached launchd but did not stop the aborts.
The build default was restored after this trial. The user manager's
ephemeral-volume skip message is also present on the older R136 UI path.

Both kernels passed the two EL1 tests. Each phone capture showed 16
timestamped lsd exits, no SpringBoard or backboardd exit and no PRESENT
line. See `r210-query` and `r211-shared` under the same output root.

### R209 primary persona query

The RAM mount created 116 directories after adding the user manager
skeleton, up from 108. Both QEMU cases passed. The phone ran the new
kernel `b2506982d38f510f0f1aa8d2dc2726b6eb361457b5941826da59c0317c5ccebb`.
The collector counted 16 lsd exits in 180 seconds. No present was logged.

The first lsd abort returned into the function that looks up a user
container. Its identifier was `com.apple.containermanager.primary-persona`.
The call immediately before abort refers to the string
`Could not get user container URL! Must abort.` in 24A446. Other LSERR
strings in the dump describe adjacent branches. They are not proof that
each individual branch executed. In particular the lsd.iconscache rename
and the missing preference files do not identify the failing user query.
Use `D:\Unixnu-build\out\r209-user\handset\cdc.raw` and the corresponding
`install-record.json` for the pair and rollback hashes.

### R208 path capture

The first lsd abort now includes the full paths. Both openat failures
refer to `/Library/Preferences/Logging/com.apple.diagnosticd.filter.plist`.
The two missing files under the mobile MobileCoreServices preference
directory are `com.apple.launchservices.secure.plist` and
`com.apple.LaunchServices.plist`. The call order was openat, sem_open,
stat64, successful persona calls and then abort. ENOENT alone does not
establish which operation caused the abort.

The container manager opened `systemgroup.com.apple.lsd.iconscache`, failed
to open its metadata plist, created a temporary deletion directory and
renamed the original group. A bare directory at seed import does not
establish a usable container. R208 captured 17 timestamped lsd exits in
205 seconds and no PRESENT marker.

Local files are under `D:\Unixnu-build\out\r208-path`. The live XNU
diagnostic source is saved in `~/unixnu-out/r208-path/systemcalls.c`.
Use `handset/install-record.json` for hashes and `handset/cdc.raw` for
timing. The split carrier passed the pair check and full readback.
The native QEMU entry check matched 64 linked blocks at slide zero.

For the QEMU entry test pass `--resident-inputs <round>/inputs` with
`--adt <round>/inputs/devicetree` and `--kernel <round>/candidate/kernel.macho`.
Use the separate EFI build with `--xnu-entry --qemu-test`. It maps the three
payloads declared by the ADT. The phone FV performs the driver pack handoff.
The entry-only test does not boot iOS.

## Historical R207 baseline

- The handset ran r207. CDC `1209:316e` serial `NX769J24A446` is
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

## R207 hardware state at capture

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

## Original R207 investigation plan (superseded)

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

## R207 host checks

- `scripts.test_nx769j_resident_prereqs` persona and seed cases passed after
  the spawn bank-order patch.
- r207 pack platform bind matched `SecureDTLookupEntry` `0xfffffff007c07360`.
- r207 pair readback matched the candidate hashes.

`scripts/check-repository.py` previously failed on missing historical
evidence files. That failure is older than r207.

## R207 device observation boundary

The r207 capture proves pack bring-up, persona bootstrap, persona adopt,
successful lsd persona syscalls, AppleCLCD 1116x2480, SpringBoard and
backboardd remaining alive, and a continuing lsd abort loop. It does not
prove a visible lock screen, Home Screen, touch unlock or persistent Data.
