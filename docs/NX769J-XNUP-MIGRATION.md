# NX769J XNUP and persistent-loader migration

R127b passed the static trust cache stage on the handset. See the R127
section for the split carrier, recovery requirements and later checkpoints.
The earlier sections describe their original build and observation boundaries.

## Target and rollback

The target remains iOS 27.0.1 build 24A446, Darwin 25.5.0, XNU 12377.121.6,
iPhone17,2/D94AP, SM8650. R93b remains the bootable rollback:

- `boot_a` SHA-256 `2c907cca7f3280ea22015241096ca90567e7557393f2dd037bd9a9ee6f419bff`
- FD SHA-256 `7c32d27d83d5b3d73c7ee6dd8f087767090874f9d0a949a0d3beba27dadab047`
- The R126i passive capture used COM31. The final rollback readback used
  COM10 on USB 1-2.2 in EDL. No reset followed the rollback.

The R127 split trial permits only boot_a and vendor_boot_a writes. Preserve
Slot B, GPT, recovery, userdata, unixnu, all identity partitions and LUN 5.
Do not start `PILDxe` with `StartImage`. The current R104 kernel
work is not a candidate: the camera/rail relink exceeds the D94AP
`__PRELINK_TEXT` hole (`0x20bdd0` available, `0x20c000` required), and the
`-Oz` experiment is only a temporary observation, not the solution.

## Current NX769J architecture

- `scripts/build-power-on-image.py` builds a complete Android v4 boot image
  containing the UEFI FD, a 128 MiB RAM FAT, DarwinBoot, and the XNU payload.
  The 96 MiB `boot_a` partition is the delivery carrier.
- `firmware/charger/Nx769jUfsTransfer.c` records a UFS ownership/idle proof
  (`0x01D84000`, LUN handles, callbacks, DMA and pending-request checks). It is
  not a persistent loader request server and does not own a kernel transfer
  list.
- XNU's `NativeUfs`/`ShengUfs` path owns the storage transport after firmware.
  `package/storage/Nx769jRootMedia.h` and `Nx769jDataWindow.h` carry the
  NX769J root, Data and LUN 4 policies.
- The board has 96 MiB `boot_a` and 96 MiB `vendor_boot_a`; stock HyperOS4
  `vendor_boot.img` is available as a local template and has been checked for
  exact vendor_boot v4 round-trip behavior.

## NX789J architecture to reproduce, not copy

The reference `3rds/nx789j-hakios-ios26` uses a split boot v4 layout:

1. `boot_a` contains a small UEFI launch image.
2. `vendor_boot_a` carries one raw XNUP payload as its vendor ramdisk.
3. `loader.efi` is a resident AArch64 EFI application in XNUP. It parses
   `kernel`, `ramdisk`, and `cmdline`, builds `boot_args`/DTB, and jumps to the
   monolithic arm64e XNU image.
4. The resident loader also exposes a shared UFS page. XNU reads/writes
   through that page; the loader can temporarily place its own transfer list
   in the controller and restores UEFI's list on every return.

The reusable XNUP contract is:

```text
u32 magic = 0x50554E58 ("XNUP")
u32 body_bytes                  # bytes following this 8-byte header

repeated entries:
  char name[16]                 # NUL-padded ASCII
  u32 size
  u32 reserved                  # zero
  byte data[size]
  zero padding to a multiple of 16 bytes (relative to member data)
```

`cmdline` includes a terminating NUL. The directory is bounded by
`body_bytes`; a zero name terminates it. XNUP has no checksum or signature, so
the builder must emit a separate manifest and the carrier must validate the
payload before launch. The NX789J source is
`3rds/nx789j-hakios-ios26/loader/loader.c:23-26,2115-2596` and
`patches/uefi-nx789j/added/.../XnuLoader.c:145-234,407-455`; the t155 packer
is `scripts/pack/pack_t155_full_platform.py` and
`scripts/pack/pack_nx789j_bootimg.py`.

NX789J's `0xA7100000` FD base, `0xA8000000` payload base, `0x10000000`
payload maximum, SM8750 registers, SM8750 firmware, identity, and command line
are reference facts only. NX769J must derive its own memory map and loader
constants from its current UEFI/DTB and 24A446 profile.

## NX769J implementation plan

### Phase 1: host contract

`scripts/build-nx769j-xnup.py` now builds and parses the exact XNUP directory,
writes a deterministic manifest with target/profile/member hashes and sizes,
and can replace the ramdisk of the NX769J stock vendor_boot v4 template only
after a byte-exact stock round-trip. It refuses oversized, duplicate, malformed,
and non-NX769J inputs. `scripts/test_nx769j_xnup.py` covers parser corruption,
manifest fields, vendor_boot round-trip, and QEMU memory loading.

This phase is host-only. A fixture payload is not a boot candidate.

### Phase 2: loader and shared-page host model

Implement NX769J-owned loader structures and a host model before touching a
partition:

- XNUP directory parser with bounded lengths and exact member hashes.
- A shared page containing magic/version/size, LUN/partition table, a single
  read/write request slot, answer slot, buffer address/size, and controller
  handoff metadata.
- A resident-loader state machine that validates UEFI's transfer-list address,
  serves only bounded requests, and restores UEFI's list on every normal,
  error, panic, and timeout return.
- NX769J-specific UFS constants and register validation from the current
  `0x01D84000` controller evidence; no NX789J offsets are accepted by default.
- Write policy: LUN 5 permanently read-only; only the NX769J `unixnu` window
  may be writable after an explicit GPT/range proof; Slot B, GPT, recovery,
  Data, Android, EFS/NV and factory calibration are refused before DMA.

The existing `Nx769jUfsTransfer` proof remains useful as an ownership input,
but is insufficient as a request server. The host model must test stale
generation, duplicate requests, queue-full, malformed CDB, LUN 5, Slot B,
overflow, timeout, controller takeover failure, and UEFI-list restoration.

### Phase 3: carrier validation

The preferred split carrier is a minimal `boot_a` UEFI wrapper plus raw XNUP
in `vendor_boot_a`. Before any write, prove from the NX769J boot path and a
QEMU/static test that:

- ABL exposes the vendor_boot ramdisk through `/chosen/linux,initrd-start` and
  `/chosen/linux,initrd-end`;
- the stock vendor_boot v4 header, DTB, table, bootconfig and AVB footer remain
  intact and the final image is exactly 96 MiB;
- the NX769J reserved payload range is disjoint from XNU, DTB, ramdisk,
  boot_args, UEFI runtime and the kernel slide;
- the minimal `boot_a` remains recoverable and does not depend on the new
  loader to enter the existing recovery/menu path.

If the vendor_boot path cannot be proven, do not flash it. Keep the full
`boot_a` R93b image and use a boot_a-only fallback carrier only after the same
partition and memory-map proofs.

### Phase 4: controlled device trial

After host and QEMU gates, back up and full-read the chosen A-slot carrier,
validate GPT/recovery, write only the approved A-slot carrier, full-read back,
and verify GPT/recovery before boot. Record the exact failure path and restore
R93b if enumeration, EDL or watchdog recovery is wrong. Do not treat a later
9008 or `RAIL cache result=7 count=18` as hardware acceptance.

### Phase 5: bring-up modules

Use the staged `nx769j-bringup` mechanism (profile and optional step) to stop
after the target stage and request CDC-EDL. Start with power, UFS, display,
touch and GPU using existing XNU/CDC foundations, then add WiFi and baseband.
Every stage must distinguish module load, protocol publication, live hardware
validity and functional acceptance.

## Non-goals for this change

No device write, no partition change, no AVB key change, no LUN 5 access, no
`PILDxe` StartImage, no claim that a synthetic XNUP fixture boots XNU, and no
claim that the architecture migration is complete.

## Runtime parser and UFS model audit

The resident-loader directory reader is now implemented in
`firmware/xnup/Nx769jXnup.h`. It parses an actual mapped length without
unaligned structure casts, bounds every member and padding span, rejects
nonzero reserved/name padding and duplicates, and limits the directory to
32 entries. Python and C run the same valid, truncated and mutated inputs.
`ParserProbe.c` executes that reader in QEMU ARM64 for accepted, oversized
and truncated inputs. These QEMU cases exercise the parser only.

Candidate input checks require an AArch64 EFI application, native arm64e
MH_EXECUTE with an LC_UNIXTHREAD entry inside a file-backed executable
segment, and an APFS NXSB matching the ramdisk size. These checks establish
container structure. They do not establish PAC correctness, boot success or
APFS filesystem integrity. Stock vbmeta is preserved by the vendor_boot
round-trip; authentication of the modified ramdisk remains unverified.

The UFS host model now freezes partition metadata before takeover, consumes
one ownership attempt, rejects old sequences, and checks the controller and
active list before each request. It requires an idle controller before
list switching or restoration and preserves restore failures in its result.
The earlier name-based write-window model has been removed. All runtime
write requests are denied under the current migration trial policy. A future
write policy needs an independently verified GPT identity and an explicitly
authorized extent. No shared-page cache coherency or physical controller
backend has been implemented by these host-model changes.

## R107 native segment loader

`firmware/xnup/Nx769jMachO.h` stages native arm64e Mach-O segments into a
caller-owned allocation. It validates all commands, source extents, virtual
range arithmetic, segment overlap, executable entry, destination capacity and
source/destination aliasing before storing bytes. Segment tails are zeroed;
gaps and bytes beyond segment ranges are preserved. Chained-fixup extents are
reported for the later relocation/PAC stage. Staging does not authorize entry.

`MachOProbe.c` runs this code in QEMU ARM64. A synthetic relocation-free
Mach-O is extracted from XNUP, copied, BSS-checked and executed; its diagnostic
entry returns a known value. Three malformed images are rejected before a
store, and a chained-fixup fixture stops at FIXUPS_PENDING. The freestanding
build requires `-mstrict-align` because the MMU-off test otherwise faults on
compiler-combined unaligned loads. These are guest execution results for test
code, with no handset boot claim.

The source-built R104 kernel was also staged under GCC ASan/UBSan on the host.
It has 10 segments, a 26,984,448-byte virtual span and entry
`0xfffffff007584488`. Its chained-fixup metadata is 1,368 bytes. It uses the
kernel arm64e subtype `0xc0000002`, which is selected by the existing
`patch-macho-kernel-subtype.py`. Both host and C readers accept that ABI and
the reference subtype `0x80000002`.

The existing NX769J kernel exports `_native_pac_keys`; it has no NX789J
`__pac_keys` section or loader-return symbols in the inspected symbol set.
The resident loader must integrate the board's key/relocation contract and
return path, plus boot_args, ADT exclusions, cache coherency and controller
ownership, before executing a production kernel. R107 does not implement
those handoff steps or produce a flashable boot image.

## R108 boot_args handoff

`Nx769jBootArgs.h` constructs the 1152-byte XNU 12377 arm64 boot_args object.
An AArch64 compile compares all 13 field offsets and size with the actual
staged pexpert/arm64/boot.h. The device-tree address is translated from its
physical allocation into the kernel virtual mapping, as in DarwinBoot.

The platform supplies physical/virtual bases, usable size, kernel/ramdisk/ADT
and arguments allocations, the available DRAM allocations and reserved spans.
The constructor rejects overflow, collisions, objects spanning high-RAM holes,
invalid command termination/length and invalid framebuffer arithmetic before
changing the destination. These checks do not prove ownership of the supplied
ranges; the resident EFI allocator must provide that evidence.

The host fixture includes NX769J's four high-RAM runs and verifies 18 refusals
with unchanged output. It also passes GCC ASan/UBSan. QEMU executes the path
from XNUP through native segment staging and boot_args to a diagnostic entry
which reads memSize via x0. A colliding layout rejects before the argument
buffer changes. The guest uses synthetic code and an allocation supplied by
the QEMU fixture; it does not start the production XNU kernel.

R108 still requires resident EFI integration, a generated 24A446 ADT with the
correct excluded ranges, the NX769J PAC/relocation contract and loader return
path, plus cache-coherent UFS hardware ownership. No handset image was flashed.
Evidence and build/QEMU command arrays are under
`D:/Unixnu-build/out/r108-boot-args/`.

## R109 resident EFI prototype

`firmware/xnup/ResidentLoader.c` now builds as an AArch64 EFI application using
the installed Mu UEFI headers. It opens NX769J.XNUP on its own loaded-image
volume with read-only file access, closes file handles, validates the directory
and native image and releases allocations on return. Boot services remain live.
The default build returns EFI_UNSUPPORTED before any entry invocation.

An explicit diagnostic build requires a diagnostic member containing the exact
NX769J-UEFI-PROBE-1 tag, a relocation-free Mach-O and a small diagnostic device
tree. It allocates EFI pages, stages the diagnostic, constructs boot_args,
synchronizes data/instruction caches and invokes the entry. The entry reads its
x0 argument and returns. A subsequent GetMemoryMap size query checks that EFI
boot services are still callable. This does not implement real XNU execution.

`StackProbe.S` supplies the Windows AArch64 __chkstk contract expected by the
compiler for large frames. It probes downward in 4096-byte steps using x16/x17,
retains SP and x15 and returns to the compiler's allocation sequence. The EFI
application executes this path under EDK2 QEMU. The build uses strict alignment.

The host builder is `scripts/build-nx769j-resident-loader.py`. Outputs include
loader.efi and loader.json with source hashes and actual compile/link commands.
The default, diagnostic and QEMU shutdown switches are separate. QEMU shutdown
is only enabled in test artifacts. The normal application returns to its caller.

The EFI runner tests valid diagnostic execution, malformed XNUP, missing marker,
pending fixups, invalid command termination, missing payload and default entry
refusal using a read-only FAT disk. A separate run of the normal default binary
shows control returning to EDK2 BdsDxe and the internal EFI shell. These are EFI
runtime tests on QEMU; they do not prove SM8650 hardware behavior. The prototype
uses filesystem delivery and synthetic diagnostic ADT bytes. ABL initrd delivery,
the actual 24A446 ADT, PAC/relocation, secondary-core XNU launch and UFS hardware
service remain incomplete. No NX769J handset image is written by these tools.

Artifacts, EFI logs and command arrays are under
`D:/Unixnu-build/out/r109-resident-efi/`.

## R110 board ADT integration

The resident EFI diagnostic now parses Apple flattened device trees using
`Nx769jAdt.h`. Parsing is bounded by mapped size, depth, node and property
budgets and rejects duplicate properties and CPU affinities. Board admission
requires D94/iPhone17,2/D94AP, nubia,nx769j compatibility, all eight SM8650
Aff1 CPU values and the expected chosen exclusion-table sizes. This establishes
board-template identity and shape; it does not qualify all hardware properties.

`extract-nx769j-xnup-adt.py` extracts the original ADT from the hash-pinned R93b
boot image and records provenance. The template is 17,928 bytes, SHA-256
fd910f20c6fcc0fad825d7bd9149381bfb3477bd5cd3ac1f5ffe9d14791c6977,
with 25 nodes and 156 properties. Its two 64-slot exclusion arrays contain
zeros in the file. Existing DarwinBoot fills those at runtime. The resident
loader still needs an allocator-generated memory map before production XNU can
consume the template. Memory-map and peripheral addresses must be republished
for the current boot; copying the template alone cannot establish them.

The EFI diagnostic allocates enough pages for the actual ADT size and checks it
before invoking the tagged synthetic entry. Eleven EDK2 cases include the real
R93b ADT and malformed/foreign refusals. Seventeen targeted regressions pass.
The C parser additionally passes GCC ASan/UBSan over the real template, all
17,928 truncations and 2,562 single-byte mutations. Logs and provenance are in
`D:/Unixnu-build/out/r110-adt/`. No handset candidate was flashed.

## R111 allocator-derived exclusion tables

`Nx769jMemoryPlan.h` computes the complement of explicitly donated DRAM
allocations inside a kernel-managed window. It rejects unaligned, overflowing,
overlapping and out-of-window input spans and refuses plans beyond the existing
64 slots. It updates only the two chosen memory-table payloads after full input
validation, writes little-endian base/size pairs and reads them back. Outside
memory remains zero for the resident EFI trial. It does not treat a firmware
memory descriptor alone as permission to donate arbitrary DRAM.

The EFI diagnostic obtains GetMemoryMap after its page allocations. It checks
that every byte of its intended donation is covered by EfiLoaderCode with no
runtime attribute. The complement planner validates coverage. A final allocated
4096-byte page is deliberately withheld; its address and size must appear in
exactly one exclusion entry. The diagnostic boot_args memSizeActual is the
donated size, while memSize retains the full allocation window. The guard-page
entry is read back before entry execution. Log admission is explicitly
`stage=memory-map verified=1 excluded=1 kept_bytes=4096 outside=0`.

Host tests exhaust 255 ownership bitmaps, verify the two NX769J high-RAM holes,
reject malformed allocations and prove other ADT bytes remain unchanged. The
same fixture updates the real R93b ADT under GCC ASan/UBSan. Eighteen targeted
regressions pass. EDK2 tests exercise the current map, tagged diagnostic entry
and EFI return. This is a small owned allocation; it does not establish a
production 14 GiB donation or the contiguous bootstrap allocator reserve.

The production path still needs allocation ownership for full SM8650 DRAM,
current memory-map/device publication, PAC/relocation, secondary-core entry and
return coordination, the physical UFS backend and a complete handset candidate.
No partition is written by this work. Evidence is in
`D:/Unixnu-build/out/r111-memory-map/`.

## Final usable-memory requirement

Final acceptance requires all verified usable DRAM on the 16 GiB handset.
The diagnostic allocation and the historical fixed 14 GiB high window are
intermediate layouts. Select the final mapping from actual ownership and memory
geometry, with no arbitrary cap. Include safely donated memory outside the main
span; if the linear page-array layout cannot cover it, finish the existing
outside-memory adoption path. Retain actual physical holes and justified live
firmware, TrustZone, coprocessor, DMA and shared-page reservations.

Report a per-range inventory and the reason for each exclusion. Reconcile
loader donated bytes, boot_args memSizeActual, XNU managed/free/wired/excluded
page counts and hw.memsize. Device memory-pressure and DMA coexistence tests
must demonstrate the final usable amount. Host arithmetic and EFI descriptor
labels alone do not prove that every range is safely usable by XNU.

## R112 standalone dependency findings

The existing nx769j_ios27_native_defconfig selects XNU-owned threaded-start
rebasing/signing instead of LC_DYLD_CHAINED_FIXUPS. A separate skip-prelink
build now compiles its full native XNU sources but fails at final link. The
configuration still force-loads old fileset-dependent ShengUfs and battery
archives. Missing definitions include IOBlockStorageDevice, verified-root
providers, board shot/SPMI/power functions and the unconditional old storage
startup call. A standalone image is not produced. Do not substitute a stubbed
kernel or remove the required security/storage providers to claim migration.

The next integration must replace the old fileset-dependent startup/ownership
surface with real resident-loader storage and the selected native providers,
and link the required source classes with matching ABI. The old RAM/fileset
path remains the R93b rollback. Native builds retain separate output roots.
Network source fetch failures were recovered by using the already pinned local
XNU feed and matching libcc_kext archive, whose hash is recorded in
r112-native/dependency-hashes.txt. Source pins are unchanged.

The Mach-O reader now records a bounds-checked __thread_starts section and the
EFI prototype returns KERNEL_SELF_RELOCATION_PENDING for such inputs. It will
not invoke that kernel as an ordinary diagnostic function. The new standalone
auditor checks native format, threaded metadata and zero-initialized exported
native_pac_keys storage without printing key values. It is host verification
only. Real XNU CPU transition, self-relocation, ADT and resident UFS behavior
remain unqualified.

## R114 native driver organization

`package/drivers/modules.json` now drives the 16-module dependency table and
strong native operations bindings. The lifecycle owns staged initialization
and reverse quiescence. Applicable stages report SKIPPED separately from PASS.
Callbacks must return exactly 1 for success. Failed or overdue shutdown retains
active dependencies, and acquire/release boot states exclude reentrant startup
and shutdown. No missing binding is replaced by a success stub.

`nx769j_ios27_resident_defconfig` selects the native coordinator and ordered
kernel patch. BSD initialization enters the coordinator after vfsinit, and
normal thread-context shutdown quiesces it before host_reboot. The native branch
excludes old fileset probes and late display/GPU hooks. Early CDC remains a
bootstrap observer until the real USB adapter implements ownership transfer.
Panic-time non-sleeping cleanup remains open.

The SecureDT platform adapter validates board identity and eight CPU affinities.
It does not start CPUs or certify hardware functionality. The other 15 adapters
remain pending. Release assembly rejects them before creating its output.
Six framework tests, eight boot scenarios, 21 injected stage failures and
ASan/UBSan pass. Actual XNU startup/shutdown objects compile in both branches;
the isolated arm64e archive includes the real boot object and platform adapter.
The resident defconfig resolves independently with the existing four series.

No complete native kernel or handset candidate is produced. R112's provider
closure and physical resident UFS service remain required. No flash or handset
test is part of this host round, following the user's framework-first request.
R112's 9008 entry was manual. All verified usable DRAM remains a final device
acceptance requirement. Evidence: `D:/Unixnu-build/out/r114-driver-bindings/`.

## R115 implementation order and CDC boundary

The latest user order is CDC/USB, touch, display, memory, UFS, GPU and power.
ADSP, battery, WiFi, Bluetooth, baseband, audio, sensors and camera wait for
fresh implementation; their current code is reference-only for this native
migration. The manifest and resolver enforce the order/provenance policy.
The selected modules still need their own source-evidence audit and actual
runtime dependencies. No target OS, source pin or hardware constant is changed.

Native CDC now builds an observer-only client from the existing early-console
source. Its compiled archive imports kernel primitives instead of DWC3,
display, battery or SPMI providers. A strong USB adapter publishes the mediated
listener. USB uses the existing reserved mailbox and can be host-tested with
platform alone. The observer keeps USB/DMA/EDL ownership through client shutdown.
The legacy CDC worker and R93b branch remain separate.

An opted-in native kernel uses a 0x10180-byte mailbox with a separate status
cache line at 0x10140. The old ABI remains 0x10140 bytes. The observer tests a
request in the legacy prefix before writing any extension. A bounded sequence
reader rejects torn or stale status without invalidating XNU's heartbeat line.
Status distinguishes listener, configuration/DTR, completed IN bytes, processed
console RX and watchdog/thermal observations. Listener READY explicitly prints
acceptance=UNVERIFIED; it is not USB functional acceptance.

The real legacy/native CDC providers and physical observer compile. Native CDC
also compiles with the selected strict warning set, and host tests run the real
generated platform+USB graph. The independent XNU heartbeat/thermal guard, HOT
consumer, complete native image and handset transfer/EDL evidence remain open.
No new candidate, candidate-specific QEMU or handset write is claimed. Evidence
is under `D:/Unixnu-build/out/r115-cdc/`.

## R116 XNU-owned CDC heartbeat

The observer-backed native CDC service now starts an XNU-owned kernel thread
when it reaches service admission. The thread increments the existing mailbox
heartbeat at a 100 ms interval and is stopped by reverse quiescence. It uses
XNU thread/sleep primitives and the mailbox only; it does not start the legacy
display, GPU, ADSP, battery or panel workers. The physical observer remains the
only USB, DMA and EDL owner.

The legacy and native provider builds pass, including the strict native CDC
object compile and old-owner import audit. Seven framework tests pass under
ASan/UBSan. The native archive and strict-object hashes are in
`D:/Unixnu-build/out/r116-cdc-heartbeat/record.json`. Thermal sensing remains a
separate read-only provider task; the old EPSS/TSENS worker is excluded. No
device qualification, candidate image, QEMU run or handset write is claimed.

## R117 GT9916R touch service

Touch is now the next ordered service after CDC. Its generated lifecycle binding
depends on platform and the mediated USB service; it does not require the later
display, memory or power adapter to be admitted. The adapter validates the
NX769J Goodix pin contract and D94AP's 62-byte digitizer report layout. The
Goodix backend retains the measured L14B/command-DB transaction, Berlin
handshake, 9916R version check, 18 by 40 IC descriptor and event buffer
0x10308 checks.

The lifecycle controller starts the backend at controller stage, checks worker
readiness before protocol/service/ready, publishes a structured
`acceptance=UNVERIFIED` result and requests worker stop during quiescence. This
is service integration, not physical contact acceptance. Eight framework tests,
Goodix contact/shared-rail tests and real arm64e object compilation pass.
Evidence is under `D:/Unixnu-build/out/r117-touch/`; no candidate or handset
operation occurred.

## R118 display and parallel preintegration

Display now follows touch in the active order. Its adapter validates the
measured GOP geometry and DPU/SMMU qualification state, publishes a mediated
service and retires only that publication during shutdown. The arm64e provider
objects compile with the exact XNU record. Display qualification and service
ready remain host/object results; they do not prove scanout or visible UI.

In parallel, fresh host contracts were prepared for UFS read-only ownership and
restore poisoning, Adreno750 lifecycle/recovery/fence state, and memory/power
accounting. The memory contract explicitly covers excluded and outside ranges,
page counts and adoption with no arbitrary cap. The power contract requires
rail requested/readback equality and rejects fabricated charging or wrong
owners. These are preintegration contracts; they are not active native bindings
or device qualification. Evidence: `D:/Unixnu-build/out/r118-display/record.json`.

## R124 standalone kernel and EL1 entry experiment

Branch: `asultop/nx789j-resident-handoff`, based on `2ca7066` with the existing
local migration changes retained. The target remains 24A446/D94AP, public
XNU 12377.121.6 and the ordered four patch series. No source pin changes.

The resident and entry defconfigs select `CONFIG_XNU_KERNEL_CHAINED_FIXUPS=n`.
`scripts/build-nx769j-entry-kernel.py` also supplies `--skip-prelink`, then runs
the standalone metadata auditor. Both selections are required: skipping
prelink alone does not select XNU's threaded-start rebasing/signing format.
The wrapper permits incomplete driver bindings only for entry qualification;
it does not produce a boot image or qualify the resident driver set. Normal
resident release assembly retains its binding gate. The separate
`nx769j_ios27_entry_defconfig` does not force-load HID/DPU providers: their
complete IOHIDFamily closure is still missing, and the selected platform-only
entry does not require them. Security, verified-root and the real
IOBlockStorageDevice source provider remain linked. The unselected framework
adapters still refuse missing providers. This is not resident-driver acceptance.

R124 found that the cached display archive mixed GNU long-name entries with
new Darwin members, causing ld-classic to ignore that archive. A successful
link with that warning is not accepted as provider closure. Fresh display and
framework archives now contain only their current object lists. The complete
resident link then exposes the actual unresolved IOHIDDevice methods; that
failure remains open rather than being filled with success stubs.

Example from the Linux build host, using a separate output root:

```sh
python3 scripts/build-nx769j-entry-kernel.py \
  --core /home/alivn/unixnu/UniXNU \
  --out /home/alivn/unixnu-out/r124-handoff \
  --header-fallback /path/to/verified/same-profile/tree
```

Build the experimental loader with `build-nx769j-resident-loader.py --xnu-entry`.
The default loader still refuses XNU entry. The opt-in path requires EL1,
native MH_EXECUTE, threaded-start metadata, an NX769J/D94AP ADT, exactly one
`nx769j-bringup=platform` and exactly one `cpumask=1`. It refuses diagnostic
tags, chained-fixup inputs and root/trust/addon members rather than dropping
boot objects. This stage qualifies a kernel entry, not a rootfs handoff.

The loader allocates a contiguous 256 MiB EFI-owned window for this entry
experiment, stages the kernel and ADT, constructs boot_args, verifies the
current EFI allocation map and excludes its final page. Every allocation page
and the entry trampoline must have identity translation. Other EFI state,
the input payload and trampoline remain outside the donation. This bounded
qualification layout does not satisfy final all-usable-DRAM acceptance.

`Nx769jEnter.S` uses the established DarwinBoot EL1 contract: mask interrupts,
clean/invalidate the owned data range, invalidate instructions, disable EL1
MMU/data/instruction caches, invalidate the EL1 TLB and branch with the physical
boot_args pointer in x0. XNU retains its own PAC initialization and threaded
rebasing/signing. The loader does not rewrite authenticated pointers or keys.

The handoff is one-way. It does not implement NX789J's return-to-EFI stubs,
cross-core request loop, shared UFS backend or root-volume publication, and
does not call ExitBootServices. Do not install this entry-only image on a
handset or interpret resident EFI allocation preservation as a working UFS
server. CPU, interrupts, storage, display, input and GPU device checkpoints
remain unqualified on this path.

`scripts/test_nx769j_xnu_handoff.py` first executes an independent fixture
through the real EFI and assembly path. The fixture checks EL1, disabled MMU
and cache bits, memSize and memSizeActual without returning through EFI's
stack. With `--kernel`, the script audits that exact native kernel and requires
its physical entry address in QEMU's executed-instruction trace. A trace match
proves entry execution only; a later timeout or board MMIO fault does not
establish XNU initialization, desktop boot or a successful resident return.

Evidence and raw logs remain outside Git under
`D:/Unixnu-build/out/r124-handoff/`. Keep R93b as the existing rollback;
this experiment performs no handset or partition operation.

R124 outputs and observed results:

- Entry kernel: 22,529,088 bytes, SHA-256
  `00cb9689b28b01fba9dcbbe2bef6dce5eb8eb2ca9ecb84f28de3f15006336c0e`.
  It is standalone arm64e MH_EXECUTE with a 104-byte threaded-start table
  (26 32-bit words), no chained-fixups command and uninitialized native PAC
  storage for XNU to initialize.
- Final entry loader: SHA-256
  `bc2cbabb94636fdf32adf7a60519659a62d086f7fe9e5cb729310a23e9ef5290`.
- The independent CPU-contract fixture and exact native XNU entry both pass
  `entry-exact-kernel/result.json`. The native run executes its physical entry
  at `0x6b65b488` and reaches high kernel addresses. It then times out; the
  last traced block is in `ExceptionVectorsBase`. No kernel-initialization,
  root-mount, desktop or resident-return acceptance is inferred.
- Seventeen focused host/unit methods pass. The EFI records retain the
  diagnostic regression, entry refusals and final profile-refusal cases
  separately. Both porting-record modes check 14 areas successfully.
- The complete resident link retains 59 unresolved symbols, covering
  IOHIDDevice methods and five display/touch timing callbacks. Its failure is
  recorded in `resident-link-open.json`; it is not the accepted entry artifact.

`record.json` binds these outputs, the branch and dirty-source hashes to the
entry-only scope. Device boot, storage, display, input and GPU checkpoints
remain open on the new path. The next loader milestone needs return/service
integration and board-specific initialization evidence before a handset trial.

## R126g resident EFI and standalone XNU

This build uses the local NX769J changes on `asultop/nx789j-resident-handoff`
at base `2ca7066`. The full artifacts and receipts are in
`D:/Unixnu-build/out/r126-resident/resident-g/`. The package uses the 96 MiB
Android v4 R93b backup as its carrier. The original FD, Android, recovery and
EDL actions remain in that envelope. The default UniXNU entry now loads
`Payloads/loader.efi` from the FAT volume. The application opens
`\NX769J.XNUP` on that same volume. No vendor_boot replacement is needed for
this carrier. The separate EFI file avoids a circular dependency between the
payload and the loader that records its member checksums.

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| boot.img | 100663296 | dd00823d39e8999b1aceed79388e515135608139a797df0fcab8f37e48ed6595 |
| kernel.macho | 23391560 | 9293ecf965075ca6f711ae3cdf1e24ba93d4419b6d902f2b90dda62ae6e75a7a |
| loader.efi | 71168 | 46983f9a1e5e16831c92dd1430a48a1f8a3e5366053fe701110aa20d00995c14 |
| NX769J.XNUP | 55772152 | 7ad1bab05034d1531307756b42e9fd73f1584c9460673e98501d30feb408775e |

### Boot and ownership

The loader binds the writable service page and the early console by symbol
from the actual standalone binary. The R126g offsets from the image base
are 0xd02000 and 0xcf1140. They must be regenerated after any link. The
link base is 0xfffffff007004000. XNU owns the 27-word threaded starts table
and initializes PAC. The loader checks that address translation is identity
mapped and matches the virtual and physical offsets within a 2 MiB block.
The XNU allocation uses a 2 GiB window in the high bank. This is a limited
bring-up allocation. Full DRAM service and outside adoption remain open.

CPU0 keeps EFI and handles read requests. CPU1 owns the existing USB
observer and watchdog. The ADT marks CPU2 running and the command line
selects only that core for XNU. The remaining CPU nodes preserve their board
affinities. The firmware paints early marks and recent console lines in the
upper GOP area. A service stop or panic parks the service loop. There is no
general return to the boot menu after ownership transfer. The old one-way
entry build is a separate compile mode.

The read path requires a unique logical EFI Block I/O partition with a
standard UFS LUN0 device path, GPT name unixnu, start LBA 115613440 and
8388608 blocks of 4096 bytes. The loader uses its own bounce buffer and
serves at most 32 blocks per request. There is no write command. Firmware
that exposes only a vendor device path will fail this lookup. Controller
takeover, direct transfer lists and persistent Data are outside this build.

### Storage and UI dependencies

The archive recipe stages the read-only APFS and RAMFS sources from
`3rds/nx789j-hakios-ios26` revision
`2399474bf91ca7bde0b535b628e609440dfd3cf6`. The board adapts the storage,
volume identity and mount interfaces. The two existing signed 24A446
policies and complete hash tables must authenticate before the read-only
BSD nodes /dev/nxos and /dev/nxsystem are published. Reads use vr_verify_block.
The selected APFS volume UUID must match the signed window. XNU selects
nxos as root and uses the SystemOS device path for the union mount.

RAMFS imports the specific R93b 4 GiB logical Data seed with 13 extents
before publishing the volatile /private/var mount. The seed and GPU addon
are pinned in the kernel. The addon installer runs before launchd. No
seed import, filesystem mount, user process or UI has been observed on
this build. Other seeds require an explicit format and digest review.

The selected graph ends at GPU. It includes platform, observer USB, GT9916R,
display, memory, storage and the synchronous A750 path. The resident branch
uses a root-only 62-byte report queue at /dev/nx769j-touch. The old
IOHIDFamily dependency is absent. A user-space consumer that delivers those
reports to the system UI is still needed. The linked presenter can receive
offers but the standalone desktop compositor producer is still missing.
The paired panel path requests 120 Hz. No FPS result is claimed. Interactive
GPU votes remain disabled. PMIC ownership, GPU shutdown and recovery,
multi-core XNU and end-to-end scanout remain open.

### Rebuild

Use the installed D94AP profile, the same pinned feeds, the signed policy
directory and a separate Linux output root with XNU compile records.
The Linux build used the same-profile header fallback and local cached
toolchain. Run these commands in the UniXNU checkout without an OS override.

```sh
./unixnu defconfig nx769j_ios27_resident_defconfig -D "$device" --out "$out"
./unixnu build kernel -D "$device" --out "$out" --skip-prelink -j 10
```

Prepare the member directory on a host with pyfatfs, compile the matching
EFI application with Mu headers and the staged XNU console font, then use
the existing Android v4 packer. Use new output directories for each step.

```sh
python scripts/build-nx769j-resident-image.py prepare --base "$r93b" --kernel "$kernel" --out "$inputs"
python3 scripts/build-nx769j-resident-loader.py --mu "$mu" --xnu-entry --resident-input "$inputs" --console-source "$tree/.cache/xnu-work/osfmk/console" --out "$efi"
python scripts/build-nx769j-resident-image.py package --base "$r93b" --inputs "$inputs" --loader "$efi/loader.efi" --avbtool "$avbtool" --out "$package"
```

Build evidence covers the link, symbol locations, packed member identities
and the AVB NONE footer and image hash. CRC32 checks inside EFI detect
accidental member mismatches. They do not authenticate boot content.
The linker ignored the arm64 libcc_kext.a on arm64e. The final image has
the source corecrypto and VerifiedRoot symbols and no undefined symbols.
Runtime POST, watchdog behavior and boot remain unverified. R126g used
no stress workload, QEMU, live device access or partition writes during
the offline build. Handset trials followed in a separate session.

## R126g through R126i handset trials

All three trials used 24A446/D94AP on the local experiment branch based on
`2ca7066`. The operator requested physical trials after the offline build.
No stress or QEMU run accompanied these trials. COM10 on USB 1-2.2 exposed
05c6:9008. The active LUN4 boot_a extent was 24576 blocks from LBA 112006.
Each write used a fresh backup and a complete 96 MiB readback. Primary GPT
and recovery_a hashes matched before and after each write.

| Trial | boot_a SHA-256 | Observation |
| --- | --- | --- |
| R126g | dd00823d39e8999b1aceed79388e515135608139a797df0fcab8f37e48ed6595 | The operator saw Access Denied on the separate EFI entry. The exact call was not captured. No CDC bytes arrived. |
| R126h | 9fca4fe761d55dda4d0679f5228a722a87cffab9fd551d76204d77fdcf286751 | Same kernel and XNUP. The embedded UniXNU loader protocol reached stage 12. The operator saw EFI_NOT_FOUND while locating unixnu. No CDC bytes arrived. |
| R126i | 6df8deef2c0e824866b9a61e1e02f689134ed71f3ca5b6712d8bea3b2601affc | Standalone XNU rebased its image, returned from arm_vm_init, passed corecrypto POST and enabled interrupts. It panicked before BSD driver admission. |

The h and i builds replace only the existing loader PE in the boot image's
firmware volume. The 60 other nested records, startup shim, transport DTB
and recovery menu actions are preserved. Build both loader and package
with `--fv-core` pointing at the UniXNU checkout. The menu uses an XNU
entry and supplies the FAT volume to the protocol. The R93b FD has no
physical UFSDxe or PartitionDxe. R126i requires the sole RAM FAT handle
before it can select the XNU-owned storage path. The build selects the
ShengUfs root transport through READ(10), excludes writable and RPMB
interfaces and restricts reads to LUN0 GPT blocks 1 and 2 and the checked
unixnu extent. No physical UFS transfer by this kernel was observed.

The R126i kernel SHA-256 is
`11b76df7f2fbb6792ea2d57adfb648ce4989568fa02968daeca04ef7ad0bd665`.
The first panic was:

```text
panic(cpu 0 caller 0xfffffff0078fee98): image4 interface not available @kern_trustcache.c:592
```

The 17521-byte COM31 capture has SHA-256
`28282b46ea90ceb49c8f4a3523a55294cc10312dda9e4e7a04640243e169c61f`.
The observer banner still includes the historical ExitBootServices text.
The resident code keeps EFI running, so that text is not evidence of an
exit. CPU1 reported WD RESET fault, then COM10 returned on the same USB
path 64.96 seconds after reset. No host FEED or CDC-EDL command was sent.
The new path has no evidence for storage mounts, touch, GPU, desktop or FPS.
Before another trial, resolve the genuine AppleImage4 and AMFI runtime
providers required by kern_trustcache.c. The standalone kernel did not
include the profile's retained kernelcache extensions.

The final boot_a readback matched the R93b backup. The device was left in
9008 without a post-restore boot. See
`D:/Unixnu-build/out/r126-resident/device-results.json` and the sibling
handset-g1, handset-h1 and handset-i1 directories. Keep raw captures outside Git.

## R127 standalone XNU and split dual boot

The board remains SM8650 D94AP on 24A446. The Linux build uses the resident
defconfig, the four ordered patch series and `--skip-prelink`. No Apple
fileset or original kext is embedded in the XNU image. CPU0 owns EFI, CPU1
owns the observer and CPU2 runs XNU. The A750 and storage drivers link into
the arm64e executable. The system and SystemOS windows remain on unixnu.
Data is volatile. This change does not provision or resize any filesystem.

R127b boot_a SHA-256 was
`22765bbaf95875eb898010a82a558245b140aadff1eaa9c65df90448072b9573`.
Its COM31 trace reached corecrypto POST, loaded four modules and sealed
3954 CDHashes. The static-only provider checks the full D94AP cache bundle
against its compiled SHA-256 pin before loading it. Dynamic additions are
unsupported. It uses the process entitlement readers from NX789J revision
`2399474bf91ca7bde0b535b628e609440dfd3cf6`. This limited development
provider does not implement the complete AppleImage4, AMFI or sandbox ABI.
Run `scripts/check-nx769j-static-trust.py --xnu TREE/.cache/xnu-work --bundle INPUTS/trustcache`
on Linux with OpenSSL development headers.

R127b then panicked at 0xfffffff007acc69c in IOService dispatch. The
generated IIG receiver type differed from the handler type. The resident
compile rule emits typed thunks for both portable IIG macro variants.
The target still uses arm64e function pointer type discrimination.

### Dual boot carrier

The NX769J shim uses the stock Tango entry and board memory map. It follows
the NX789J split design with an A-slot-only menu. No Android slot switch is
required. Use `scripts/build-power-on-entry.py` with NDK LLVM and libfdt,
and `firmware/menu/build-selector.sh --power-on` with the pinned UniXNU checkout.
Add `--vendor-xnup` to the resident loader build and `--vendor-boot BACKUP
--dual-entry ENTRY --dual-menu MENU` to the image package command. Both
steps need `--fv-core`. Use a new output directory at every step.

- boot_a contains Tango, the entry shim, UEFI, the resident protocol and a
  64 MiB menu-only FAT. Volume keys change focus and power confirms. The
  development default is iOS after eight seconds. The six entries are iOS,
  Android, TWRP, EDL, Fastboot and power off. Touch is not wired into EFI.
- vendor_boot_a starts its platform ramdisk with the bounded XNUP followed
  immediately by the unmodified 8815839-byte Android vendor ramdisk. The
  entry checks its CRC, advances the live FDT initrd start past XNUP and
  retains the original end. ABL supplies the remaining Android or recovery
  bytes. The driver checks the separate XNUP span, CRC and member bindings.
- The stock v4 DTB and bootconfig are retained. Both hash footers are
  regenerated using the stock NONE algorithm. Hash verification is not a
  signature or a proof of ABL acceptance.

The active LUN4 extents are 24576 blocks each at 112006 and 281670.
Read a fresh GPT and back up both images before installation. Verify both
full readbacks, GPT and recovery_a before reset. Restore the original
vendor_boot_a together with R93b before returning to the legacy loader.
The stock vendor_boot_a SHA-256 is
`8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906`.
The host FDT check used the captured NX769J ABL tree with synthetic
normal and recovery placements. It exercised the C range checks on Linux
with a host CRC implementation and a simulated disabled MMU.

### R127f hardware checkpoint

The experiment branch uses local changes on base 2ca7066. The handset
confirmed the six-entry menu. CPU1 CDC logged successful corecrypto POST,
the static cache seal, platform ready and the USB probe. The IIG dispatch
fault was absent. The next panic was an IOMedia assertion in
`IOService.cpp:5408`. The resident BSD disks do not provide IOStorageFamily.
The watchdog recovered COM10 on path 1-2.2 after 70.16 seconds.

| R127f artifact | SHA-256 |
| --- | --- |
| boot_a | dfe9b259c38b644bc6403c9d4bcfa3269c4867dad3298f6997ec44add01961b2 |
| vendor_boot_a | 774c56708303f0e1f52d8c70d9fb4ced323a53b35d2e8fef1bc092ec98dd58a6 |
| standalone XNU | 0aa63c9d7246b5fa969ece8fd53c7c6107fa7db8b5b72cd72248efee07b05386 |
| COM31, 22092 bytes | bad878d3e7024295515a0e4fbbda69b6dfc6dac94a733165b78247bf4efba881 |

Both 96 MiB readbacks matched. The primary GPT and recovery_a were unchanged.
The other five menu actions and Android startup remain unverified on this pair.
The raw evidence is under `D:/Unixnu-build/out/r127-native/handset-f/`.

### R127g hardware checkpoint

The resident BSD path now tolerates the absence of IOMedia and
IOBlockStorageDriver. The R127g native kernel SHA-256 was
`9166a57172c414647640c70ad10619b930124236ca905a27f65012e54f3e3bd1`.
The boot_a and vendor_boot_a readbacks matched
`83347e20a9d23137286bffb3777981ae1d9c55d79844de6b55dc8b5f020c910b`
and `f870c91552cbdab6e9b3cfd5350c24ec7fcaf43f26b121f53c2c62c2107d3b4d`.
COM31 recorded 28148 bytes. Platform, observer USB, GT9916R, display and
the 2 GiB memory adapter reached ready. The DPU inherited 60 Hz. The
touch probe identified the controller with no contact acceptance test.

UFS read the GPT and accepted the unixnu geometry. Storage protocol
admission failed with `manifest=0` and XNU stopped at bsd_init.c:800.
COM10 returned after 40.39 seconds. The independently read unixnu header
matched the 24A446 manifest pin, but neither of the two 24A446 signed
headers was in the executable. The shared generator's default directory
selected the prior profile. The board recipe now passes the exact 24A446
directory to the shared generator and checks the linked bytes at packaging.

### R127j hardware checkpoint

All 1071 compilation records from the isolated build targeted
`arm64e-apple-ios27.0`. The native kernel was
`efdb6aa2c9708aee46fce8d6b184fb02cba1d7f365160dd32d424c8e497f5bc5`.
The verified boot_a and vendor_boot_a images were
`882568c4bdb27020e95e1927ffd8eb59871a68ece14fa6315400d0c7e1c3e0bd`
and `97eadddf87d0c43d23ffa39e5e3211a4993a1f47258884e38448a03c798a60cc`.
The 45111-byte CDC trace showed manifest acceptance, verified BSD disk
publication, NativeAdrenoMetal accelerator registration and driver admission
in 2265 ms. The D94OS and D94SystemCryptex APFS volumes mounted. The
volatile Data seed stopped at 94 nodes and five pages with error 28.
The watchdog recovered COM10 after 42.07 seconds. R127k uses the upstream
RAMFS waiting slot reservation before importing a file.

### R127k hardware checkpoint

R127k imported 370 nodes and 5730 pages with error 0. The kernel launched
`/sbin/launchd` as PID 1. The initial dyld check_np errno 12 also occurs in
the R93b trace. R127k subsequently mapped the shared cache system-wide.
PID 1 exited at `_container_init(): sandbox_get_container_expected() failed: -1`.
The observer returned the handset to COM10 after 115.60 seconds.
The shared cache and launchd startup are separate from SpringBoard acceptance.

| R127k artifact | SHA-256 |
| --- | --- |
| boot_a | 8147daa0de633b2bee2e2585ac55c42878ba5484651bc816b35aac7da302dfd5 |
| vendor_boot_a | 2aa8033b94eb8a3233378ddebdf8bac00a8c05bb889410e4b522c531f4e0c62d |
| native kernel | 4d19fc94dc8ee9dce42d58b142f8ca2ef0f461b418da20b3e53a01754c623378 |
| COM31, 68845 bytes | 5e0627922bd7606539611ce38bc130e2ea07c277c3ab608bf65558c4dfc78caf |

For this D94AP dyld cache, the libsystem_containermanager call at
0x2070643d8 reaches libsystem_sandbox at 0x2c3416764 through the cache stub.
The Sandbox query number is 67. The request contains two pointers to
64-bit results, converted to booleans in user space. The board exposes
the non-containerized init task's status only. Unsupported requests return
an error. This is a bring-up interface without application sandbox support.

### R127l hardware checkpoint

The container status query succeeded and launchd logged its UUID
CA54230D-4005-3131-8DC3-CCB7E7EF18E6 and the main boot mode. The next
fatal assertion at launchd+0x45a74 follows a failed kern.hostname write.
The captured return was EPERM. R127m checks the CodeDirectory, membership
in a static system cache and the underlying authenticated read-only APFS
device for system identity. It retains the XNU hostname permission check.

| R127l artifact | SHA-256 |
| --- | --- |
| boot_a | 7b9c826c143a0863b6ed68c9aa01944ff980be909f10d00d3ed87aefb321e068 |
| vendor_boot_a | e38453d074497b1c6c5dd25ca0f8e4ae8691320d45e9486cfbe50db9223afde3 |
| native kernel | 0e51dc9111762da01e60d849b2523453ea2bcfec0266b3589c6dc507b0d8b72d |

### R127p16 hardware checkpoint

The split carrier still uses the NX789J-style handoff. `boot_a` contains UEFI,
the resident loader and the menu. `vendor_boot_a` contains XNUP followed by
the stock Android vendor ramdisk. p16 booted the independent 24A446 XNU and
passed corecrypto, the four static trust modules, AppleKeyStore, SweetFramebuffer,
AMFI, DPU paired target 120 and the GPU driver graph. It imported 370 volatile
Data nodes and 5730 pages and completed the launchd cache loader with status 0.

The CDC trace did not contain `SpringBoard` or `NX769J PRESENT`. The missing
step is the legacy display/user-space presentation bridge. It is not an XNUP
capacity limit. The p15 `nx769j-bringup=all` trial returned to 9008 before CDC,
so full-driver admission still needs an ordered startup change before it can
replace the tested `gpu` profile.

| p16 artifact | SHA-256 |
| --- | --- |
| boot_a | 08a6b071faba1fbf348cee476fd32dcc57db4eb90516f3ac5edf85744f06ac46 |
| vendor_boot_a | a31d66ae248d1329b2c4305afc392a39435165cbd520222ef6e4c9d6a9310ea4 |
| recovery_a | cbd81f25fa8b6746e26eb2eaf5deec9a13ab1e08965b18fda867cc601030df6b |
| primary GPT | 29e76dcb0ee2ba8b4735bbc2682148d6c9e2537072ffcf92d9ade89e92636716 |

The XNUP payload is 56055096 bytes against the 95900000-byte limit, leaving
39844904 bytes of payload headroom. The physical write changed only `boot_a`
and `vendor_boot_a`; userdata and the serial-number partition were not touched.

### R128 RAMFS metadata repair

The live boot pair was identified by full readback before this experiment;
its Data arguments were already zero. The shared seed, addon and trust bundle
matched R93b. Cold CDC reported `storage cache ... status=22 step=metadata`
and `InterfaceNamer ... status=22`. The imported RAMFS did not publish
`va_nchildren`, which both metadata admission checks request. The board staging
function now returns the actual `rn_nentries` under the existing mount lock.
It does not relax file identity, mount, ownership or digest checks.

Five resident-storage tests, arm64e compilation and native linking passed.
The split carrier and Android suffix checks passed. QEMU exercised EL1 handoff
and this exact native kernel entry using the diagnostic ADT. An earlier run
using the complete phone ADT without payload members was refused as expected.

Full boot_a/vendor_boot_a readbacks and GPT/recovery checks passed. Handset CDC
then showed both services at stage 6 with status 0, and launchd_cache_loader
completed. SpringBoard and `NX769J PRESENT` were absent from the 175466-byte
capture. GPU stage admission is not rendering evidence. Unsupported system
service queries and user-space crashes still require investigation. The trial
was returned through explicit CDC-EDL for rollback to its exact pretrial pair.
Evidence is under `D:/Unixnu-build/out/r128-ui-gpu/`; see `rollback/record.json`
for final complete readbacks. The user-requested full usable DRAM target remains
open beyond the resident loader's current diagnostic window.

### R135 resident UFS and driver-pack checkpoint

R133 exposed a loader contract failure: the `NX_LOADER_VENDOR_XNUP` build
requires a `driver-pack` member in XNUP. R134 added a valid pack but failed
before CDC because `ResidentLoader` left the pack span relative and did not
copy it into the high-memory allocation. `firmware/xnup/ResidentLoader.c` now
rebases and copies that span before building boot_args.

The UFS path now has an explicit read/write UPIU policy, GPT and manifest
revalidation, APFS checkpoint/UUID/role admission for the existing 4 GiB
OwnerData window, timeout quarantine and shutdown draining. Host tests and a
real DBR APFS open passed. The R135 split pair was written only to `boot_a`
and `vendor_boot_a`, read back exactly, and booted to CDC. CDC recorded the
independent XNU, accepted GPT/manifest, `OwnerData checkpoint=24708 valid=1`,
`/dev/nxdata blocks=1048576 writable=0`, and `/dev/nxos` plus `/dev/nxsystem`.
The loader handed over the `driver-pack` from `vendor_boot_a`.

The same boot reached launchd but then produced repeated user-space corpse
failures and did not produce SpringBoard in the capture. `/private/var` was
still the RAMFS seed. The R135 pair is under `D:/Unixnu-build/out/r135-ufs/`.
The handset was restored to R103-sdi after the trial; the remaining work is
the NativeRamBlock/APFS Data mount path and the Layer 1 driver registration.


### R136 R103-sdi UFS completion-policy checkpoint

The R103-sdi original XNU path was rebuilt with the current NX789J-derived
ShengUfs completion policy. The rebuilt `libShengUfs.a` contains the verified
media policy, NativeUfs, NativeRamBlock, SourceStorage, OwnerData and the
two signed root policies. It was linked into the original Apple kernel with
the existing R93-rail Wi-Fi archive and camera board archive. Strict prelink
reported zero unresolved closure references and zero stubs.

| R136 artifact | SHA-256 |
| --- | --- |
| `libShengUfs.a` | `4e3da1956ab7d7b0cf30fbc58a746aa7023be908f904720b3ccc0f45627fa697` |
| standalone kernel | `162fd269360bd679c401b41deffcc2d18b9bf1a1d7a053c7ceebe42066980ea9` |
| patched R103 FD | `1b8578c467ca28b0ce51ab4db6d3e71569f17e270f1dca157fd1741f132aa386` |
| patched DarwinBoot | `d0c3f91835c7dab8a2500e020a698b0a770d364cbef89cd84b17f22cd115e184` |
| boot_a image | `8eb5ded40d37d784ee94573d3298156c83dd712812c8567cafb1b5bd8a1a4ca4` |

Only `boot_a` was written. The live GPT was checked at LUN4 start sector
112006 with 24576 sectors, the pre-flash backup was not reread, and the full
96 MiB readback matched the candidate. `vendor_boot_a`, userdata, identity
partitions and LUN5 were not written. The R103-sdi recovery copy remains at
`D:/Unixnu-build/out/r133-ufs/handset/backup/boot_a.img`.

The handset boot reached CDC, accepted GPT/manifest, reported OwnerData
`checkpoint=24708 valid=1`, mounted `Rave24A446.D94OS`,
`Rave24A446.D94SystemCryptex` and OwnerData, and published `/private/var`.
UFS reported `failures=0 integrity=0 poison=0` throughout the captures.
`timeouts` increased when the completion path yielded from direct polling to
sleep under concurrency; the original R103-sdi capture showed the same field
and also had zero failures. The kernel reached `SpringBoard[30]`, entered
GPU `mode 11 stage fc`, and accumulated 473 GOP swaps/copies with zero
refused, blank or error increments. The display-rate analysis measured a
best latched rate of 120.95 FPS with a 120.95 Hz counter in the late capture,
7/7 pixel proofs and 216 swaps with zero errors. The early capture measured
113.97 FPS with a 119.91 Hz counter, `paired_panel.verified_120=true`, 10/10
pixel proofs and 4 swaps with zero errors. The same SpringBoard 45001-wake
CPU limit seen in the original R103-sdi UI capture occurred at about 203
seconds; this is a separate user-space wake issue and does not invalidate the
measured GPU/DPU presentation windows.

Raw captures are under `D:/Unixnu-build/out/r136-r103-ufs/handset/`. The early
capture SHA-256 is `9b1515761f2420be0910bc3213f39def5c82db21b1042ac211c8e33d208022e0`;
the late capture SHA-256 is
`ee9237bf68acdd4c8a7537bb40d65353ed5cb3c0ab54f78a687bff79bf9ccb02`.

### R137 Layer 1 driver-pack discovery

R135 proved that `vendor_boot_a` carried and CRC-validated a `driver-pack`
member, but the kernel could not find it: the loader reserved the span in
`boot_args` and did not publish it in the ADT memory map. R137 adds the
`DriverPack` property to `/chosen/memory-map`, extends `nx_payload_map` to an
optional fourth span, and makes `build-nx769j-resident-image.py` insert a
zeroed slot only when a driver pack is supplied. `ResidentLoader` now requires
the property when it carries a pack and logs `map=DriverPack`.

The resident root path now validates the delivered envelope again in the
kernel: range ownership and bounds, header ABI, NUL-free manifest and payload
CRC32. It exposes `nx769j_resident_driver_pack` and logs
`NX769J DRIVERPACK present=1 abi=... manifest=... payload=... crc32=...`.
Host tests cover valid four-span mapping, three-span mapping with the slot left
zero, missing properties, overlap and outside ranges. The resident arm64e
kernel relink resolved both new symbols and produced kernel SHA-256
`e10cbcc851a558d0d2a850ee42425129cce33fea8fb9e725cd94ae8f772dbb29`.
This establishes the Layer 1 handoff contract; registering the pack as live
driver modules remains the next implementation step.


### R138-R140 Layer 1 pack registration checkpoint

R138 carried a binary driver manifest in the `vendor_boot_a` driver-pack
and set `nx769j-bringup=pack`. The loader accepted the pack and the kernel
reached the pack profile, but the first handset trial rejected it with
`NX769J DRIVERPACK profile=pack result=FAIL code=invalid`: the kernel still
applied its legacy text-manifest NUL-free check to the binary manifest.

R139 removed that text-only rejection for structurally valid binary manifests.
The handset then printed `profile=pack mask=0xff` and
`DRIVERPACK present=1 abi=1 manifest=536 payload=626704 crc32=de7d6ed5
modules=16 implemented=8 mask=0xff`. platform, usb, touch, display, memory,
storage and gpu passed; the power adapter failed its probe because no real
rail snapshot backend is bound in the resident kernel. The manager stopped
the pack and `bsd_init.c:800` refused admission as designed.

R140 added the explicit `runtime_bound` plan flag. The power adapter remains
implemented and compiled, but it is excluded from the automatic pack mask
until a physical rail backend is wired. The pack now reports 16 modules and
7 runtime-bound adapters. The handset printed:

```text
NX769J DRIVERPACK profile=pack mask=0x7f
NX769J DRIVERPACK present=1 abi=1 manifest=536 payload=626696 crc32=44bfce1d bytes=627260 modules=16 implemented=7 mask=0x7f
NX769J BRINGUP profile=pack done result=PASS code=0 elapsed_ms=2264
```

The same boot published `OwnerData checkpoint=25294 valid=1`,
`/dev/nxdata blocks=1048576 writable=0`, `/dev/nxos` and `/dev/nxsystem`.
This is the first handset-verified Layer 1 pack selection path. The pack still
selects adapters compiled into the resident kernel; moving the adapter code
itself out of the kernel remains the next migration step.

| R140 artifact | SHA-256 |
| --- | --- |
| driver-pack | `148d5c5b5c3b8a2214beffce1c67d46ab33fa63ffd385c5a9313ca4221925c1d` |
| standalone kernel | `39e54e05a1507fb4ff8d0403bc4c418c79fd749e3f396b585caf88e67e785d61` |
| loader | `815668ecce58577e95198f1ead2fae3cf15c0fe7e7c915459f475ceb2b8aa5b7` |
| boot_a | `c9a6e399a0f31c8104377ec197437f904056fd9ada636dc140500d49c21a5f87` |
| vendor_boot_a | `79e74e86cb8a21465e364ce2932388ebfd29a9282e953849b14fad4bd88c8caf` |
| CDC capture | `ee21ff8c85d0f2de6ecaebf6d8d4a200a8adbb5193a46858871a4d4d2cc53385` |

Only `boot_a` and `vendor_boot_a` were written for R138-R140. The handset was
then restored with full readback to R136: `boot_a`
`8eb5ded40d37d784ee94573d3298156c83dd712812c8567cafb1b5bd8a1a4ca4` and stock
`vendor_boot_a`
`8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906`.


### R141 vendor_boot runtime definition table checkpoint

R141 moves the driver definition table itself out of the compiled kernel path.
The manager keeps the compiled definitions only as the non-pack fallback and
as the adapter index source. When the vendor pack is present, ResidentRoot
validates its binary manifest against the compiled names, dependency masks
and stage masks, materializes a runtime `nx_driver_definition`-compatible
table, and the manager initializes from that table. Module report names also
come from the active manager table.

The handset logged:

```text
NX769J DRIVERPACK profile=pack mask=0x7f
NX769J DRIVERPACK definitions=pack count=16 mask=0x7f
NX769J DRIVERPACK present=1 abi=1 manifest=536 payload=627184 crc32=df70d415 bytes=627748 modules=16 implemented=7 mask=0x7f
NX769J BRINGUP profile=pack done result=PASS code=0 elapsed_ms=2265
```

| R141 artifact | SHA-256 |
| --- | --- |
| driver-pack | `7ba069b099dcab026470d81ebccc70ad3b98dbadeeea82df1fb5feff6dd18f54` |
| standalone kernel | `40385c861536af90c8401e62a9b8ee51a02ae3da1bb2f7630fe1b8b68bc01955` |
| loader | `bcadd3e75ad0b0c7b82cd9bf169d6af8b223ea60fc39d0979af06f29129d74be` |
| boot_a | `75b9ce93a439ea5dd47e062c4fb032762a075d09029d8b7d32ac0b1ef0d4aca6` |
| vendor_boot_a | `344860a3c836f0db1c964fd7de0779bfe78aae444d37c52135e1dfeacf42ba95` |
| CDC capture | `2f9f5f5492f49ccef56dc972ed09101ca010fcb227587b172191c32569deade2` |

Only `boot_a` and `vendor_boot_a` were written. The handset was restored with
full readback to the R136 120 FPS baseline (`boot_a`
`8eb5ded40d37d784ee94573d3298156c83dd712812c8567cafb1b5bd8a1a4ca4`,
stock `vendor_boot_a`
`8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906`).

### R161 seed-marker checkpoint

R161 retained the R151 seven-module pack and added the NX789J-style AMFI
policy syscalls, including 24A446 CMS verification (`0x5f`), dyld policy
(`0x5a`) and launch constraints (`0x66`). The handset accepted both images,
and the full readbacks matched `boot_a`
`e7b609658de36f5abdba1790aa812f709f529007132462dd8bcdca7e32ff8a52` and
`vendor_boot_a`
`c4f8807f0426eec9fd92a379d632c9170c8dcef1af97a9751d5527651cd00a91`.

The capture showed `dyld cache mapped system-wide`, no unsupported Sandbox
queries, and `GPU stage fc`/`IOAcceleratorES`. Adding the three `.migrated`
markers under `db/diagnostics` and `db/uuidtext`, following the NX789J init
path, removed the `logd` SIGTRAP. `terminusd` and `lsd` still restart;
current evidence points to missing system-service/root visibility and an
unresolved LaunchServices userland assertion. No SpringBoard or independent-
kernel 120 FPS qualification is claimed. The handset was restored to R136
with full readback after the experiment.
The remaining Layer 1 gap is the adapter code itself: function pointers are
still compiled into the resident kernel. The next migration must move the
first adapter object set into a relocatable kernel fileset/static archive
carried by the pack and remove that object set from the boot_a kernel.


### R142-R144 external platform adapter checkpoint

R142 is the first layout that removes the platform adapter from the compiled
resident kernel. The kernel reserves a 64 KiB executable slot at
`0xfffffff007cf8000` and a 16 KiB writable slot at `0xfffffff007d94000`.
`modules.json` marks platform externalized, generated bindings point at
`nx769j_pack_data_slot`, and `libNX769JDrivers.a` no longer contains
`nx769j_driver_ops_platform`.

`build-nx769j-pack-image.py` packages the ld64-linked platform module into the
952-byte DXPI image: 56-byte header, 896 bytes of text/cstring, advance offset
0, quiesce offset `0x270`. ResidentLoader copies the text into the kernel slot
before XNU entry. ResidentRoot verifies the image VAs against the fixed slots
and constructs the ops table in the data slot.

R142 and R143 failed on the handset at the same PAC check. The compiler had
inserted an automatic self-test around `ptrauth_sign_unauthenticated`: it
signed with `pacia #0xfee3` and then authenticated with `autiza` modifier 0.
R144 replaced the builtin with two direct `pacia #0xfee3` instructions and
stored the signed values as raw `uint64_t` words, avoiding the compiler's
typed function-pointer reauthentication. Disassembly of R144 confirms there is
no `autiza` self-test in the path.

The handset then logged:

```text
NX769J DRIVERPACK profile=pack mask=0x7f
NX769J DRIVERPACK definitions=pack count=16 mask=0x7f
NX769J BRINGUP profile=pack module=platform stage=probe outcome=PASS
NX769J BRINGUP profile=pack module=platform stage=service outcome=PASS
NX769J BRINGUP profile=pack module=platform stage=ready outcome=PASS
NX769J DRIVERPACK present=1 abi=1 manifest=536 payload=952 crc32=fb7abf8c bytes=1516 modules=16 implemented=7 mask=0x7f
NX769J OwnerData checkpoint=25734 valid=1
NX769J BRINGUP profile=pack done result=PASS code=0 elapsed_ms=2263
```

The R144 kernel symbol table contains `_nx769j_pack_text_slot` and
`_nx769j_pack_data_slot` but no `_nx769j_driver_ops_platform`; the platform
adapter symbols exist only in the pack module. This establishes the first
real adapter-code externalization. The remaining six runtime-bound adapters
still need the same prelink/slot migration.

| R144 artifact | SHA-256 |
| --- | --- |
| platform image | `dea5c10f440b419ee9c3706440ca81b960b94c38f2fd493b8271d8401c65461b` |
| driver-pack | `d974c5a9bb6572c27595d62eb71d46536368649ea254e32c8ddee5044c615c0a` |
| standalone kernel | `c3320aac66f1ad254cb27e70b45eb3dee9a34089c2004ac58d9ae3aa728660ac` |
| loader | `0300f45d334e8ba882e520ecbc5cba544fa087a4c1106c1db7c8a363cc6257fc` |
| boot_a | `699e5406501b48a572d7ae55706c55e3fa0f3e8885ac82d3109c9e3521eb5785` |
| vendor_boot_a | `52cf84218e4a9d5d70b67625291cac483434d6c0b5b6f07eb3b9d3f47cc2c179` |
| CDC capture | `fe1c9902b3d9986e26e2eb81c22be910c2e999f3a0242745b65d8dd8d73864be` |

Only `boot_a` and `vendor_boot_a` were written. The handset was restored with
full readback to R136 (`boot_a`
`8eb5ded40d37d784ee94573d3298156c83dd712812c8567cafb1b5bd8a1a4ca4`,
stock `vendor_boot_a`
`8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906`).

### R145-R146 multi-module vendor_boot pack checkpoint

R145 generalizes the Layer 1 payload from one DXPI image to a DXPB bundle of
named adapter images. Each DXPI version 2 header now records `data_bytes` and
`bss_bytes`; the loader validates every image against the kernel's fixed
64 KiB text slot and 16 KiB data slot, rejects overlap, and copies text and
initialized data into the staged kernel before XNU entry. The kernel checks
each image against the per-module slot table generated from
`package/drivers/modules.json`, signs each module's `advance` and `quiesce`
with the same two direct `pacia #0xfee3` instructions, and writes the ops
table at that module's data-slot offset. The manifest gains a `PACKED` flag so
the kernel can require exactly the externalized modules to be present.

`scripts/build-nx769j-pack-module.py` now compiles one externalized adapter
with the XNU recipe, resolves every undefined symbol from the final linked
kernel symbol table, links it at its fixed text/data slot with ld64, and
emits a DXPI image. `scripts/build-nx769j-driver-pack.py` accepts repeated
`--module NAME=PATH` arguments and builds the DXPB payload. R146 externalizes
the `usb` adapter in addition to `platform`; the kernel archive no longer
contains `nx769j_driver_ops_platform` or `nx769j_driver_ops_usb`.

The first R145 trial reached `DRIVERPACK profile=pack result=FAIL code=invalid`
because the resident APFS/ShengUfs archives still contained the previous
single-image `Nx769jResidentRoot.o`. Rebuilding `libShengUfs.a` with the new
`Nx769jResidentRoot.cpp` (and the same policy environment) fixed the
mismatch. R146 then logged on the handset:

```text
NX769J DRIVERPACK profile=pack mask=0x7f
NX769J DRIVERPACK definitions=pack count=16 mask=0x7f
NX769J BRINGUP profile=pack module=platform stage=probe outcome=PASS
NX769J BRINGUP profile=pack module=usb stage=probe outcome=PASS
NX769J BRINGUP profile=pack module=usb stage=ready outcome=PASS
NX769J DRIVERPACK present=1 abi=1 manifest=536 payload=3019 crc32=00048f92 bytes=3583 modules=16 implemented=7 mask=0x7f
NX769J OwnerData checkpoint=25998 valid=1
NX769J BRINGUP profile=pack done result=PASS code=0 elapsed_ms=2263
```

The GPU reached `stage fc` and registered `IOAcceleratorES/AGXAccelerator`.
The later CDC window still shows the known standalone-kernel userland
blockers (shared-region and corpse storms); R136 remains the separate
prelinked 120 FPS baseline and was restored after the trial.

| R146 artifact | SHA-256 |
| --- | --- |
| platform image | `9714edfdbb78a871ffa3bc4b108576a65fbc3952b3fe44503449d49d5b0c3cf7` |
| usb image | `051e05e1b5c5cad46ec5d1009bd86e2991512c58aeede86be1d6b727bd8582e1` |
| driver-pack | `017b4d6cd95929247aa25ab9b99e96ab8eb37e608e4586979ce2db6b01d6a3a8` |
| standalone kernel | `6ca9875cf1f8141d5705506c012fc47c611b50c2a120c3fddf81f8d4aac404ed` |
| loader | `84ce9b094c3d3df301f12368c335339b6a2a274d2ffab7dece3e5a79aa251953` |
| boot_a | `1e3fcd3cb45f18c48a22f69421b40e6423796ef251d0aab1bb70f5cb74255ce1` |
| vendor_boot_a | `d0f7de909b7ab0679e05a108fe9492be83bd804a584a95ffa776236e1b7775aa` |
| CDC early capture | `19fda80227458097e0fb141416d7e218451bd4675adcadda15c14d34035056f5` |
| CDC late capture | `c9d8fc069f3494b2f679fbe1a1cc51b6b00281cdd7523bb3b94b64f19f3ae423` |

Only `boot_a` and `vendor_boot_a` were written for R146. The handset was
then restored with full readback to R136 (`boot_a`
`8eb5ded40d37d784ee94573d3298156c83dd712812c8567cafb1b5bd8a1a4ca4`, stock
`vendor_boot_a`
`8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906`).

### R147 touch adapter pack checkpoint

R147 externalizes the `touch` adapter as the third DXPB module. Its fixed
text slot starts at `0xfffffff007cfa000` (text offset 0x2000) and its data
slot at `0xfffffff007d94400` (data offset 0x400); the built DXPI is 702 bytes
(text 390, data 256, BSS 16). The kernel archive no longer contains
`nx769j_driver_ops_touch`. The pack now carries platform, usb and touch
images in a 3750-byte payload inside the 4314-byte driver pack.

The handset logged:

```text
NX769J DRIVERPACK profile=pack mask=0x7f
NX769J BRINGUP profile=pack module=touch stage=probe outcome=PASS
NX769J BRINGUP profile=pack module=touch stage=controller outcome=PASS
NX769J BRINGUP profile=pack module=touch stage=protocol outcome=PASS
NX769J BRINGUP profile=pack module=touch stage=service outcome=PASS
NX769J TOUCH adapter=GT9916R gpio=48,49,50,51 irq=162 polls=0 acceptance=UNVERIFIED
NX769J BRINGUP profile=pack module=touch stage=ready outcome=PASS
NX769J DRIVERPACK present=1 abi=1 manifest=536 payload=3750 crc32=60eb60c7 bytes=4314 modules=16 implemented=7 mask=0x7f
NX769J OwnerData checkpoint=26192 valid=1
NX769J GPU stage fc
NX769J BRINGUP profile=pack done result=PASS code=0 elapsed_ms=2264
```

| R147 artifact | SHA-256 |
| --- | --- |
| platform image | `9714edfdbb78a871ffa3bc4b108576a65fbc3952b3fe44503449d49d5b0c3cf7` |
| usb image | `96c85ac5ba854b6320591486b12b0e1f484aecd9895a681550d938517f9403f9` |
| touch image | `25b73670f75bc3eb8ea3dcef002e10d3f3929c953b612a204d3aa3d756f014aa` |
| driver-pack | `98c4ed74139f9efa54a638214c2b6ff01f2783edb2aaacee2b3558ebfc42b7ad` |
| standalone kernel | `f70f86bd51f18f6575d2d005513a37dc8575c52239844ef7bd2c6950b31575e9` |
| loader | `34a00fc79851bbcd8da68376e255f0bcf88e3d2fb3b22e357d0f95f3bc80e2b6` |
| boot_a | `68f67c6f302b62f7082d3b3b4eb6564394abe56360e35d6f3d8dca0ba3d82752` |
| vendor_boot_a | `c260433aa79fce6d11ba55df63dc1a27e0f4e82d135b3e44e2f0400c94f6b8ac` |
| CDC capture | `6a5b3f5e352cf9d14185d84a3261704239cbea6c04da11a711e572127edaf26d` |

Only `boot_a` and `vendor_boot_a` were written for R147. The handset was
restored with full readback to R136 (`boot_a`
`8eb5ded40d37d784ee94573d3298156c83dd712812c8567cafb1b5bd8a1a4ca4`, stock
`vendor_boot_a`
`8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906`).

### R148 display adapter and dedicated ops-table area checkpoint

R148 externalizes the `display` adapter as the fourth DXPB module. Its DXPI
has text at `0xfffffff007cfb000` (offset 0x3000) and data at
`0xfffffff007d94800` (offset 0x800). The display adapter references external
DPU state, so ld64 emits a `__got` section at the start of its `__DATA`
segment before `__pack_reserved`. Writing the kernel-built ops table at the
segment start would have overwritten that GOT entry.

The pack layout therefore moves ops tables out of module data windows: the
first 512 bytes of the 16 KiB data slot now hold one 32-byte ops table per
module (`index * 0x20`), and every module data window starts at or after
offset `0x200`. Generated bindings point each externalized adapter at its
fixed ops slot. Module data windows for platform/usb/touch/display start at
0x200/0x400/0x600/0x800, each 512 bytes. The kernel checks both the module
data VA and the ops-area bound before signing and storing the table.

The R148b handset logged:

```text
NX769J DRIVERPACK profile=pack mask=0x7f
NX769J BRINGUP profile=pack module=display stage=probe outcome=PASS
NX769J BRINGUP profile=pack module=display stage=controller outcome=PASS
NX769J BRINGUP profile=pack module=display stage=protocol outcome=PASS
NX769J BRINGUP profile=pack module=display stage=service outcome=PASS
NX769J BRINGUP profile=pack module=display stage=ready outcome=PASS
NX769J DRIVERPACK present=1 abi=1 manifest=536 payload=4428 crc32=5562084a bytes=4992 modules=16 implemented=7 mask=0x7f
NX769J OwnerData checkpoint=26402 valid=1
NX769J GPU stage fc
NX769J BRINGUP profile=pack done result=PASS code=0 elapsed_ms=2266
```

All four externalized modules (`platform`, `usb`, `touch`, `display`) logged
zero failed stages.

| R148b artifact | SHA-256 |
| --- | --- |
| platform image | `2b4f8602ac2abc67c9b24d8c203c068aa9996b32b890955ed28dc10ffc5b5ccd` |
| usb image | `8fe2b2012fa9e43e55e380652bfbac924e1464c3b1ed670fb375c77bc27efd02` |
| touch image | `b12c85fec2fc9440bf52e977f20a904083cd363a0601607b833fa655970ae811` |
| display image | `be757e3b80f47c3519b966ca60957e2841d8e8fc57845a34c817c84aaf1f2efb` |
| driver-pack | `ed6db3577a92fdd1d0e1147beafb493ffd93b7484907dabcde12e5f14018dd99` |
| standalone kernel | `8681fadbe2be5ee92c46b563bf1d8a394109541255f1d3a4a87b2e2cff960a18` |
| loader | `c07b0c3e3a78ef62bff0e24b02277939b68dbf0b5d46a7a53fd302fa0ef2a857` |
| boot_a | `550a37bb05bd7a4a02c657fa44600b6700d24e979b07d7103c407a449dea0022` |
| vendor_boot_a | `d85ea50e8e8ba902aee3ed3e9f302c4b5ab83daceaf520ff10d8dd16c0ae284f` |
| CDC capture | `810742cc324ee1b413f7a662d045fbc1621a5d6df8eeccf99435effce96873a1` |

Only `boot_a` and `vendor_boot_a` were written for R148b. The handset was
restored with full readback to R136 (`boot_a`
`8eb5ded40d37d784ee94573d3298156c83dd712812c8567cafb1b5bd8a1a4ca4`, stock
`vendor_boot_a`
`8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906`).

### R149 memory adapter pack checkpoint

R149 externalizes the `memory` adapter as the fifth DXPB module. Its DXPI
has text at `0xfffffff007cfc000` (offset 0x4000) and data at
`0xfffffff007d90a00` (data slot offset 0xa00). Removing the adapter from the
kernel shrank the kernel data sections and moved the fixed pack data slot
from `0xfffffff007d94000` to `0xfffffff007d90000`; all five module images and
the loader binding were rebuilt against that kernel.

The resident memory adapter stores two internal function pointers
(`snapshot`, `no_outside`). ld64 strips authenticated pointer relocations for
static images, which would leave raw pointers behind while the module still
used `blraa`. In pack mode the adapter now zero-initializes its state and
fills those fields at runtime, producing matching `pacia`/`blraa` sequences.
The host framework tests cover the shared build and slot checks; the handset
verified the actual runtime path.

The R149 handset logged:

```text
NX769J DRIVERPACK profile=pack mask=0x7f
NX769J BRINGUP profile=pack module=memory stage=probe outcome=PASS
NX769J BRINGUP profile=pack module=memory stage=controller outcome=PASS
NX769J BRINGUP profile=pack module=memory stage=protocol outcome=PASS
NX769J BRINGUP profile=pack module=memory stage=service outcome=PASS
NX769J MEMORY managed=2147483648 usable=2147483648 actual=2147483648 outside_pages=0 excluded=0 acceptance=UNVERIFIED
NX769J BRINGUP profile=pack module=memory stage=ready outcome=PASS
NX769J DRIVERPACK present=1 abi=1 manifest=536 payload=6387 crc32=d445d4ae bytes=6951 modules=16 implemented=7 mask=0x7f
NX769J OwnerData checkpoint=26403 valid=1
NX769J GPU stage fc
NX769J BRINGUP profile=pack done result=PASS code=0 elapsed_ms=2266
```

All five externalized modules (`platform`, `usb`, `touch`, `display`,
`memory`) logged zero failed stages.

| R149 artifact | SHA-256 |
| --- | --- |
| platform image | `a918ad1c68bef4a325c360afd050ba70402143ddb36cdeb882923643b4953e76` |
| usb image | `1845356b381bb6606c9e28c3558b254fb44b3850904693bc0d7f1675a7ce4425` |
| touch image | `607c383d4f3578367a096b8b3edf39b9874dd6b533358c6e56c69f83c2857bf4` |
| display image | `c5fa8f82f0d1839e55e23ede6f31ebfdcbe25d53ef56dd056f13c5751b3c05ea` |
| memory image | `2782059b4fef5ee61727684c1ef3feba5e9f8312d06e4fbbd0c01a0e475659b9` |
| driver-pack | `81a77a39666252ec6a0adc1985a4a1e3ab3ba03c4c213b2e02af37517f440c8a` |
| standalone kernel | `575e8acc860306d516b868f055295fd2de2994b2f99f5736c223b7093889e4a6` |
| loader | `7f24a92ee4796da4e193a11bae08566dbff107d6407b18a66acdbcd3317ce3d1` |
| boot_a | `b87dd7d49dcb84af9c35696bb5af1d3dc12ce05f8f4fa58357fc6a80c2456f1e` |
| vendor_boot_a | `b8da45b5d70c168a475b6643f2e703cd75f1967cecbcccf27fa9450937ddca0e` |
| CDC capture | `c9e0304cba72bd7ec7f145fb9d9e2712a83fda0d8f80de9cf61f56caf39be013` |

Only `boot_a` and `vendor_boot_a` were written for R149. The handset was
restored with full readback to R136 (`boot_a`
`8eb5ded40d37d784ee94573d3298156c83dd712812c8567cafb1b5bd8a1a4ca4`, stock
`vendor_boot_a`
`8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906`).

### R150 storage adapter pack checkpoint

R150 externalizes the `storage` adapter as the sixth DXPB module. Its DXPI
has text at `0xfffffff007cfd000` (offset 0x5000) and data at
`0xfffffff007d91a00` (data slot offset 0x1a00, 0x1800-byte window). The
adapter's 4096-byte manifest buffer lives in BSS (4098 bytes total with the
two booleans) and the data window is large enough for data plus BSS. The
kernel archive no longer defines `nx769j_driver_ops_storage`.

The handset logged:

```text
NX769J BRINGUP profile=pack module=storage stage=probe outcome=PASS
NX769J BRINGUP profile=pack module=storage stage=controller outcome=PASS
NX769J XNU unixnu read-only manifest=1
NX769J BRINGUP profile=pack module=storage stage=protocol outcome=PASS
NX769J OwnerData checkpoint=26581 valid=1
NX769J DRIVERPACK present=1 abi=1 manifest=536 payload=7185 crc32=2517c8e2 bytes=7749 modules=16 implemented=7 mask=0x7f
NX769J BRINGUP profile=pack module=storage stage=service outcome=PASS
NX769J BRINGUP profile=pack module=storage stage=ready outcome=PASS
NX769J GPU stage fc
NX769J BRINGUP profile=pack done result=PASS code=0 elapsed_ms=2267
```

| R150 artifact | SHA-256 |
| --- | --- |
| platform image | `a918ad1c68bef4a325c360afd050ba70402143ddb36cdeb882923643b4953e76` |
| usb image | `06c4a34cdd2d860dd8304dec651fba248cf814243480b7a28f91693592f536bc` |
| touch image | `15b3492aa0a783ac369f7d0dd05ffc49afec1454fd10183e7d63fb39a436116a` |
| display image | `3b20c1a6e27151825e3ba9aab535d5ac2218f55ea85de741667eb0b567100e92` |
| memory image | `65e48dcda667cc0eefa3c9bc7fff033c4adb60de46b99e17c6ea15eb4744febd` |
| storage image | `ccda9c8aefddcf6b1b0e0ee0d42d4114bb33efa7a1e4bdf6110368a515201dee` |
| driver-pack | `9d65e746db69eb1382d6b9da40e0e00f270e8ed2c4f60f17226e5513e4d2def2` |
| standalone kernel | `4aeec6af4317096a0ba3d8b50de58eaf6f08a8e5c4774a46150948b2565f1a1c` |
| loader | `4a2665fa4082a2bf60cb5b56e6d4c942037d92e3ec47e9ff762ff70e71e069a3` |
| boot_a | `6eadf15bce94aba6c6ad22f6cac5b6f98496f4c50b912c15d67e8c904c31b5b6` |
| vendor_boot_a | `198f0adccbc58d7caa5c3a944c675bad321a07218f0b6514f6cbc18085ccb5a8` |
| CDC capture | `805b37b67988f6d87262f3aa555d8ca7ebcc2b2e65eb9d5c907d17f57c06024a` |

### R151 gpu adapter pack checkpoint

R151 externalizes the `gpu` adapter as the seventh and final runtime-bound
module. Its DXPI has text at `0xfffffff007cfe000` (offset 0x6000) and data at
`0xfffffff007d93200` (data slot offset 0x3200, 0x400-byte window). The
resident adapter's 56-byte Adreno contract is in `__TEXT,__const`; the pack
linker now renames that section into module data so the loader copies it with
the rest of the image. All seven modules in the runtime-bound mask (0x7f) now
execute from vendor_boot; the kernel archive defines none of their
`nx769j_driver_ops_*` tables.

The handset logged:

```text
NX769J DRIVERPACK profile=pack mask=0x7f
NX769J OwnerData checkpoint=26581 valid=1
NX769J DRIVERPACK present=1 abi=1 manifest=536 payload=8032 crc32=708f7ec9 bytes=8596 modules=16 implemented=7 mask=0x7f
NX769J BRINGUP profile=pack module=gpu stage=probe outcome=PASS
NX769J BRINGUP profile=pack module=gpu stage=power outcome=PASS
NX769J BRINGUP profile=pack module=gpu stage=controller outcome=PASS
NX769J BRINGUP profile=pack module=gpu stage=firmware outcome=PASS
NX769J BRINGUP profile=pack module=gpu stage=protocol outcome=PASS
NX769J GPU stage fc
NX769J BRINGUP profile=pack module=gpu stage=service outcome=PASS
NX769J BRINGUP profile=pack module=gpu stage=ready outcome=PASS
NX769J BRINGUP profile=pack done result=PASS code=0 elapsed_ms=2263
```

All seven externalized modules logged zero failed stages.

| R151 artifact | SHA-256 |
| --- | --- |
| platform image | `a918ad1c68bef4a325c360afd050ba70402143ddb36cdeb882923643b4953e76` |
| usb image | `301e12062bfdbe4ba117f8e8a767ad59b5b53d2d49c8484668cace2d53a40267` |
| touch image | `f89b84737cdff557f4840682224d9e95e61f81799073613ea02c586a8ddc7103` |
| display image | `04afcc6b90817a37288fef67dc75f468f301e88ac2b1757b9fd760473de2a495` |
| memory image | `94d492a143d07a6fbb15469c1150196d53e4e53ed51ae58e564873334a774176` |
| storage image | `2aff35132afa41bcf5fe776baa19976a729ed0f3d22d4a54138d49b5f023fa8a` |
| gpu image | `9978898dfbe4cc0668e2d5d08831b4df5056a066d4d986ae3ac15be83ed79d54` |
| driver-pack | `8adf4c015bed24fe50ea8c08d1210d897d3b4334d44003aab328d7274f5c6698` |
| standalone kernel | `f72cc21657eb27e0846107a8e8e2eebf0c8de6c9983d161f8de139789159a95c` |
| loader | `2075065d05e0d95cfe513527a66d92a0cbc76bea844a005345a45a943a087868` |
| boot_a | `f9675d94f531da602fdecc71744e2ac19dedcbb43ad2ae8c50c1b6255c76f0d7` |
| vendor_boot_a | `ea3402cfbff297b6e984a1e70912424a564bdbbe96e5fdfce9fe6a4da621fe9b` |
| CDC capture | `b601cbb55d2ad515c5d47b6c0b458619532473f02e296ffa3b288eb42625698a` |

Only `boot_a` and `vendor_boot_a` were written for R150 and R151. After each
trial the handset was restored with full readback to R136 (`boot_a`
`8eb5ded40d37d784ee94573d3298156c83dd712812c8567cafb1b5bd8a1a4ca4`, stock
`vendor_boot_a`
`8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906`).

### R184 NX789J-style symlink resolution checkpoint

NX789J's successful desktop path resolves the sealed OS union before
LaunchServices starts. R184 keeps that ordering and adds
`patches/xnu-12377/nx769j-app-follow.patch`: `nx769j_app_check()` now follows
the OS's system symlinks instead of passing `VNODE_LOOKUP_NOFOLLOW_ANY`.
This targets the R181/R183 diagnostic where Cryptex stage 5 succeeded but the
`/usr/libexec` UI binary checks reported containermanagerd, installd and
iconservicesagent as absent. It does not relax trust or add a user-data write.

R184 was built and packaged offline from the R183 seven-module pack. The split
carrier verifier passed the six-entry menu, Android ramdisk suffix and D94AP
policy checks. It was flashed to `boot_a` and `vendor_boot_a` only, and both
full readbacks matched. The hardware capture confirmed that the three UI
binary checks return zero (success), Cryptex stage 5 is present and the lsd
Sandbox calls are answered, so the no-follow diagnostic was not the remaining
desktop blocker. lsd/terminusd still produced corpse failures and no
SpringBoard. The handset was then restored to the R136 recovery baseline with
full readback.

| R184 artifact | SHA-256 |
| --- | --- |
| standalone kernel | `38ca38766e0c0e1775e8286dabaa75fb44b74446472b2e0ae857f19a0bf5889e` |
| loader | `6730accaaa4fa56c602b26f70562a34c2cb4d27646fc823afaaeacf41f9c37e6` |
| boot_a | `b03d1eb824cc8968c700bd83cf7470269738ebe41e35d808577dc18c6da93fd7` |
| vendor_boot_a | `110f9598d4607ab5fb43ee8e49124ea583babc5844f193b5398881a6f63aa568` |

The next hardware round must collect CDC long enough to distinguish a real
`UI binaries ...=0` from the former no-follow diagnostic. SpringBoard and
120-FPS evidence remain unqualified until observed on this independent kernel.

### R191 fresh 24A446 Resident RAMFS seed

The old 20F66/legacy seed path was retired from the active build. On the
macOS 26.7.3 host, a new 4 GiB APFS OwnerData image was formatted from the
24A446 object layout and packed with DarwinBoot DBRDISK1. The Resident seed
UUID is `61E37492-ABB3-49D7-B941-3ACF1D384784`; the packed seed SHA-256 is
`0320d830eb01b60c10594df91d48b76d0ba4585dcaaef26704095684b61d8ee2`, with
logical size 4 GiB and 229 source objects.

`Nx769jResidentSeed.inc` and `Nx769jResidentRoot.cpp` now bind that UUID and
packed-seed hash. The APFS/RAMFS archive, kernel, all seven DXPB modules and
split carrier were rebuilt. Host verification passed:

| R191 artifact | SHA-256 |
| --- | --- |
| boot_a | `5cb66c44261c6875867c824d709409d4256451c09e599e95f47ca9a1b3c2acde` |
| vendor_boot_a | `4e908ef301abba229addf6ac2885aaa2bb84e22adcd6beffb3c1821f6674440b` |

R191 is host-built and not flashed yet; the handset remains on the restored
HyperOS boot pair until the new seed candidate is explicitly tested.

### R185/R186 privilege-table experiment

NX789J's Sandbox policy grants the scheduler/process core privileges
unconditionally and checks the signed client's entitlement for VFS, Jetsam and
network privileges. NX769J previously returned `EPERM` for every privilege
outside three core entries. The source now contains the same entitlement-based
table in `Nx769jContainerQuery.c`.

The first packaging attempt rebuilt the whole driver framework archive and
panicked immediately after the platform pack module (`data abort` before GPU
bring-up). Replacing only the container object in the old archive reached the
same panic, proving the archive/pack replacement was not a safe integration
method. R185/R186 were fully read back and then discarded; the handset was
restored to R136. No SpringBoard or performance result is credited to these
rounds.
