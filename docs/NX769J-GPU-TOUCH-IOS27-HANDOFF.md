# NX769J iOS 27 GPU and Touch Handoff

This is a historical handoff. The [later hardware record](NATIVEMETAL-IOS27-HARDWARE.md)
and [user-space follow-up](NATIVEMETAL-IOS27-USERLAND.md) supersede its current-state
and rollback instructions. The static-initialization panic has been repaired.

Date: 2026-12-16 UTC
Status: stopped at operator request. This document records the state of the
NativeMetal GPU experiment and the touch return-gesture fix. Do not continue
the failed hardware experiment from this session without a new decision.

## Bottom line

- The touch edge-bit wrapper is implemented in source and was linked into the
  latest kernel, but it has not been observed on hardware because boot panics
  before HID input registration.
- The NativeMetal V2 addon, trust bundle, payload and kernel were built and
  packed successfully. The candidate was flashed to active boot_a and read
  back byte-for-byte. It panics at early kernel static initialization after
  PE_init_iokit, before XNU interrupts, IOKit input, SpringBoard or the
  NativeMetal probe.
- The last bootable iOS 27 candidate is the previous boot_a image with SHA-256
  6030b04b8d1bc867a6d1b082cb9b316d7816ea3ebf115247c7f31a3e21ebf818.
  Its full backup is under out/sm8650-loop/hw-nmv2-2/final/backup/.
- Do not flash the current candidate again while treating it as a working
  kernel. Start from the rollback image, or rebuild after changing the GPU
  layout workaround described below.
- No commit or push was performed. Branch codex/verified-shims is dirty with
  both this work and many earlier changes.

## Current hardware state

Local workspace: C:\AsulTop\UniXNU-NX769J-DPSK

- Last verified write: active boot_a, image
  out/sm8650-loop/hw-nmv2-2/boot-24A446.img, SHA-256
  19a629175fc70cfb96a3d198a1ee5e35a838a18d61becb98d0c4501e3b9a96bb,
  size 100663296 bytes.
- Backup before that write:
  out/sm8650-loop/hw-nmv2-2/final/backup/boot-before.img, SHA-256
  6030b04b8d1bc867a6d1b082cb9b316d7816ea3ebf115247c7f31a3e21ebf818.
- Older original-device backup:
  out/sm8650-loop/hw-nmv2-1/final/backup/boot-before.img, SHA-256
  d59615b105997452999b3195095d9b038efc6c1a89b0c7a4b7a54f0ea3c969e1.
- Last observed boot sequence stopped at the panic described below. The CDC
  capture ends at the panic dump. There is no proof that the handset rebooted,
  entered EDL, or returned to a normal console after that point.
- The probe process started by the failed run was PID 261716. It is no longer
  running at handoff time. Check the USB and COM state before any further
  operation.
- Launch arguments include nx769j-panic-edl=1 and nx769j-edl-request=1, but
  do not assume the panic path completed the EDL transition. Enumerate USB
  first and use request-nx769j-edl.py only if a booted CDC console exists.
- Flash evidence: out/sm8650-loop/hw-nmv2-2/final/final.json records
  partition boot_a, candidate_sha256 and readback_sha256 both equal to
  19a629..., xnu_irq false, springboard false, handoff true, and the fault
  string. Raw capture: out/sm8650-loop/hw-nmv2-2/final/cdc.raw.

## Rollback

Run from the Windows workspace. Stop any process holding the CDC COM port
first. If the handset is booted and exposes the NX769J CDC console, request
EDL; if it already enumerates 05c6:9008, skip the request step.

~~~sh
python scripts/request-nx769j-edl.py
python scripts/nx769j-9008-loop.py --image out/sm8650-loop/hw-nmv2-2/final/backup/boot-before.img --out out/sm8650-loop/rollback-24A446 --final-boot
~~~

The loop script resolves the active slot from the live GPT, saves a full
backup, writes only that boot slot, verifies the full readback, and resets.
Use a fresh --out directory for a new run.

Hardware safety remains mandatory: write only the active boot_a or boot_b
slot, keep the full 96 MiB backup, verify readback, and never write userdata,
unixnu, UEFI, or any partition other than the active boot slot. Never
repartition.

## Artifact inventory

All paths below were copied to local staging unless marked container-only.

| Path | SHA-256 | Notes |
| --- | --- | --- |
| out/sm8650-loop/hw-nmv2-2/boot-24A446.img | 19a629175fc70cfb96a3d198a1ee5e35a838a18d61becb98d0c4501e3b9a96bb | Failed candidate; 96 MiB Android v4 image |
| out/sm8650-loop/hw-nmv2-2/payload.img | c868a6444d21377af97839d9ac79fc320e52739570638e58e9410725607eb48d | 128 MiB payload |
| out/sm8650-loop/hw-nmv2-2/payload.json | 504e14c9ad58d37824b6398b565f4a31cdc39f95f5593abf832b0967a3f3b6c4 | Records kernel, addon, trust and seed hashes |
| out/sm8650-loop/hw-nmv2-2/kernel.macho | 3a2efb465672412b1bcdf15b38b860311837986b3bb0a25ec4473712d9bb7b80 | 94044160-byte linked/prelinked kernel |
| out/sm8650-loop/hw-nmv2-2/kernel.json | 98bf371ba935f2ffc7aa47f3845501f6206069961409c6917e50175d39de64dc | mapping_complete true |
| out/sm8650-loop/hw-nmv2-2/final/final.json | aa94cb6b90fbd895a6f3e7eae89c0223725d9fe4fa5b0b7aa8ad08ff941f8383 | Failed boot result |
| out/sm8650-loop/hw-nmv2-2/final/cdc.raw | d33f1d3a935eebd9e465854af7530e9190d39233d0ae238d147eb516b497ab47 | 16191 bytes; ends at panic |
| out/sm8650-loop/hw-nmv2-2/final/probe.log | 4c4b5b9b14bca825ce8064bd2382399d5c222b2f1ebc0e5ec26018c231954898 | Probe timeline |
| out/sm8650-loop/hw-nmv2-2/final/backup/boot-before.img | 6030b04b8d1bc867a6d1b082cb9b316d7816ea3ebf115247c7f31a3e21ebf818 | Last bootable candidate backup |
| out/sm8650-loop/hw-nmv2-1/final/backup/boot-before.img | d59615b105997452999b3195095d9b038efc6c1a89b0c7a4b7a54f0ea3c969e1 | Older original backup |
| out/sm8650-loop/hw-nmv2-1/final/cdc.raw | n/a | Last bootable run; reached SpringBoard and HID baseline |

Payload report hashes for the failed candidate:

- kernel_sha256 and payload_kernel_sha256: 3a2efb46...
- gpu_addon_sha256: 108e869f011ff9fa07bd86776f4214262243d5ea2360bc5bd412affad1d72e0a
- trust_cache_sha256: 2866da65cbc45de20ceb6e6b1a0149609828cf0f44fe5a364f0780751343fe8f
- data_ramdisk_sha256: ac37c25070fda5c3ae24776a28de61cefe6c93beee10c994b12d0dc02348dbf2

Container build paths:

~~~sh
G=/Users/asultop/unixnu/nx769j-ios27.DVPjad
T=$G/out/nx769j/ios-27.0.1-24A446/nx769j_ios27_ram
W=$G/nmv2
# Successful final link log:
$G/build-kernel-gpu27i.log
# Payload build log:
$W/payload-build.log
# Raw GPU object archive and combined member:
$T/build/nx769j-gpu/libNX769JGpu.parts.a
$T/build/nx769j-gpu/NX769JGpu.combined.o
$T/build/nx769j-gpu/libNX769JGpu.a
~~~

## Panic evidence and symbolization

Panic from out/sm8650-loop/hw-nmv2-2/final/cdc.raw:

~~~text
panic(cpu 0 caller 0xfffffff00b4d2330): Unexpected fault in kernel static region at pc 0xfffffff00b2433b0, lr 0xb1de7cf00b47d61c (saved state: 0xfffffff8c11ac9a0)
~~~

Symbolized against the new kernel.macho:

~~~text
0xfffffff00b2433b0 = OSMetaClass::OSMetaClass(char const*, OSMetaClass const*, unsigned int) + 0x44
                      symbol start 0xfffffff00b24336c, OSMetaClass.cpp:582
0xfffffff00b47d61c = __GLOBAL__sub_I_NativeAdrenoPublish.cpp + 0x2c
                      symbol start 0xfffffff00b47d5f0
0xfffffff00b4d2330 = _sleh_synchronous_sp1 (panic reporting path)
~~~

The last successful milestone in final.json is corecrypto POST passed.
PE_init_iokit printed, iBoot version lines printed, then the panic occurred.
There are no NX769J GPU, NativeAdrenoPublish, NativeAdrenoMetal, AGXAccelerator,
NX769J HID edge wrapper, XNU IRQ, SpringBoard or backboardd lines in the capture.

Most likely connection: the final layout workaround in
scripts/build-nx769j-gpu.py moves GPU __DATA,__const, __DATA,__bss and
__DATA,__common into the dynamically allocated __KLDDATA segment. The panic
happens from the GPU library's static initializer into the OSMetaClass
constructor. This has not been isolated to a single section or relocation.

Symbolize again with:

~~~sh
xcrun atos -arch arm64e -o $T/kernel/kernel.macho 0xfffffff00b2433b0
xcrun atos -arch arm64e -o $T/kernel/kernel.macho 0xfffffff00b47d61c
~~~

## Why the GPU layout workaround exists

The 24A446 D94AP prelinked kernel has small free holes before the first
retained kext segments:

- Root __DATA_CONST hole: 0x123578 bytes.
- Root __DATA hole: 0x1d4000 bytes.

After adding libNX769JGpu.a, the native kernel segment sizes were:

- __DATA_CONST used 0x120d88, segment 0x124000; the old 0x120000 hole could
  hold only the prior size.
- __DATA used 0x1d7f00, segment 0x1d8000; the hole is 0x1d4000.

The initial attempt to rename GPU __DATA,__const to __TEXT,__const failed at
final link with illegal text-relocations in vtable and timer-io entries.
The archived workaround therefore uses a relocatable link of all GPU objects:

~~~sh
xcrun ld -r -arch arm64e -platform_version ios 27.0 27.0 -all_load \
  -rename_section __DATA __const __KLDDATA __gpu_const \
  -rename_section __DATA __bss __KLDDATA __gpu_bss \
  -rename_section __DATA __common __KLDDATA __gpu_common \
  -o NX769JGpu.combined.o libNX769JGpu.parts.a
ar rcs libNX769JGpu.a NX769JGpu.combined.o
~~~

The resulting object leaves __DATA,__data (10592 bytes), __DATA,__auth_ptr
(32) and __DATA,__mod_init_func (16) in normal __DATA. The renamed sections
are __KLDDATA,__gpu_const (6816 bytes), __KLDDATA,__gpu_bss (15856) and
__KLDDATA,__gpu_common (17564). This made prelink pass, but produced the
static-initializer panic on hardware.

Build history to avoid repeating:

- Undefined _nx769j_gpu_start: the existing container build tree .config was
  stale and lacked the GPU force-load. The container line 47 was updated to
  include the GPU archive. A clean build tree must be checked.
- Duplicate weak/strong GPU stubs: package/display/LegacyDisplayProbe.cpp now
  defines native_gpu_trace_enabled, native_gpu_trace_record,
  native_adreno_fences and native_adreno_fences_detail as weak symbols.
- Prelink rejected a chained-fixup weak import for _native_pmap_user_mappings.
  package/gpu/GpuKernelStubs.cpp now defines native_pmap_user_mappings
  strongly.
- __TEXT const relocation attempt failed with illegal text-relocations.
- The KLDDATA relocation passed kernel link and prelink, then panicked at
  early static initialization as described above.

## Source and configuration changes for this task

- package/keys/NativeHidInput.cpp: ported Houji-style arm64e vtable wrapper
  for IOHIDEventDriver (IOHIDEventService slot 198). It adds
  kIOHIDDigitizerEventFromEdgeTip (0x800) when a contact begins within 48
  panel pixels of a panel edge. It uses a 220-slot diversity table, validates
  207 IOHIDDevice slots, and logs:
  - NX769J HID edge wrapper installed
  - NX769J HID edge begun=... at_edge=... skipped=...
  Panel geometry is 1116x2480.
- package/display/LegacyDisplayProbe.cpp: the four GPU-related stubs above
  are weak so the strong GPU archive definitions win.
- package/gpu/GpuKernelStubs.cpp: strong native_pmap_user_mappings.
- scripts/build-nx769j-gpu.py: skips ios16-no-gpu-role.patch for iOS 27.0;
  runs the ld -r section renames and produces a one-member GPU archive.
- configs/nx769j_ios27_ram_defconfig: CONFIG_XNU_EXTRA_LD_ARCHIVES force-loads
  libNX769JCdc.a, libShengUfs.a, libNX769JKeys.a and libNX769JGpu.a.
- board.toml: experimental kernel_args include nx769j-gpu=11,
  sheng-gpu-addon=1, nx769j-gpu-diag=1,
  nx769j-execswap=/usr/sbin/bluetoothd=/private/var/ngpu/bin/vktest,
  owner-staged-apps=1 and offline-legacy-cpu-present=1. It does not include
  gpu-addon.
- os-profiles/ios-27.0.1-24A446/profile.toml: trust allow-list includes
  2866da65cbc45de20ceb6e6b1a0149609828cf0f44fe5a364f0780751343fe8f.
- NativeMetal/Mesa pins and build inputs:
  - NativeMetal V2: aaaa1f9b3eea57bfb38d30433fcd37c8b524a5e9,
    https://github.com/UniXNU/NativeMetal.git
  - Mesa: 85fda3b36405bcaea8bffc64aa4f2651dc90770d,
    https://gitlab.freedesktop.org/mesa/mesa.git
  - scripts/data/nx769j-nativemetal.json, scripts/fetch-nx769j-nativemetal.py,
    scripts/build-nx769j-nativemetal-ios27.py, scripts/test_nx769j_nativemetal.py
    and patches/nativemetal/ios27/.
- Existing signed addon used by the payload:
  $W/out/gpu27g.bin (SHA-256 108e869f...)
  $W/out/trust27g.bundle (SHA-256 2866da65...)

The prelinked kernel's com.apple.kernel segment layout was adjusted only by the
GPU archive linker renames above. Fileset layout code itself was not changed.

## Build and pack commands used

Container shell setup:

~~~sh
ssh -o BatchMode=yes -o IdentitiesOnly=yes -i ~/.ssh/id_ed25519 -p 2222 asultop@127.0.0.1
G=/Users/asultop/unixnu/nx769j-ios27.DVPjad
T=$G/out/nx769j/ios-27.0.1-24A446/nx769j_ios27_ram
W=$G/nmv2
export PATH=/usr/local/bin:/usr/local/opt/llvm/bin:$PATH
export NX769J_GMU_IMAGE=$G/device/.cache/gpu-firmware/gmu_gen70900.bin
~~~

Kernel:

~~~sh
cd /Users/asultop/unixnu/UniXNU
./unixnu build kernel --device "$G/device" --out "$G/out"
~~~

Payload:

~~~sh
./unixnu payload --device "$G/device" --out "$W/out-root" \
  --kernel "$T/kernel/kernel.macho" \
  --owner-trust-cache "$W/out/trust27g.bundle" \
  --gpu-addon "$W/out/gpu27g.bin" \
  --data-ramdisk "$G/desktop.1c9YQpAa/data.dbr" \
  --unique-chip-id 000000008abc5430
~~~

Local boot image packing:

~~~sh
python scripts/build-power-on-image.py \
  --boot out/android-restore-20261211-080401/after/boot_a.img \
  --entry out/sm8650-loop/entry.bin \
  --shim out/a-probe-20261211-002813/BootShim.bin \
  --dtb out/a-probe-20261211-002813/transport.dtb \
  --abl-fdt out/menu-hardware-20261211-175320/android-abl.dtb \
  --fd out/sm8650-loop/uefi-24A446.fd \
  --fat out/sm8650-loop/hw-nmv2-2/payload.img \
  --avbtool out/a-probe-20261211-002813/tools/avbtool.py \
  --out out/sm8650-loop/hw-nmv2-2/boot-24A446.img \
  --fdt-address 0xb7390000 \
  --data-seed out/ios27/ram66/data.dbr \
  --payload-report out/sm8650-loop/hw-nmv2-2/payload.json \
  --kernel-report out/sm8650-loop/hw-nmv2-2/kernel.json
~~~

The build logs show the GPU archive audit passed with 37 arm64e objects and
the kernel prelink completed with mapping_complete true. The payload packer
reported AVB verification success, a 100663296-byte boot image and the SHA-256
19a62917...

## Touch validation still required

The wrapper is compiled into the latest kernel but has never run on hardware.
When a bootable kernel is available, verify:

1. Boot log contains NX769J HID edge wrapper installed.
2. A slow bottom-edge upward swipe in an app logs NX769J HID edge begun=...
   with at_edge=1 for touches starting near y=2480.
3. The home indicator / app switcher responds to the bottom-edge swipe.
4. The prior baseline run out/sm8650-loop/hw-nmv2-1/final/cdc.raw should be
   used only as the pre-fix behavior reference; it reached SpringBoard with
   accepted swipes but did not have this wrapper.

The design and diagnosis are in docs/NX769J-TOUCH-EDGE-IOS27.md. Its Hardware
check section is still marked pending and must be replaced with actual device
evidence if hardware validation is resumed.

## NativeMetal/GPU validation still required

The experiment is staged through kernel arguments nx769j-gpu=11,
sheng-gpu-addon=1 and nx769j-gpu-diag=1, with the addon mounted through the
NGPUADD2 path and /usr/sbin/bluetoothd exchanged for /private/var/ngpu/bin/vktest.
No GPU probe output was produced because boot panicked before that stage.
When a bootable candidate exists, check:

- NX769J GPU ladder, NativeAdrenoPublish, IOAcceleratorES / AGXAccelerator
  publication, MetalPluginName=NativeAdrenoMetal and NativeAdrenoMetalDevice.
- GPU client/discovery/job/submit counters enabled by nx769j-gpu-diag=1.
- nm-gpubench --iters 5 --warmup 1 --only pass_fusion_plain_1k with
  NM_GPU_TIMESTAMPS=1, using the renamed vktest path.
- Any negative result as a recorded outcome; do not silently fall back to
  metal2adreno or Turnip.

The GPU experiment background is in docs/NATIVEMETAL-IOS27.md. Its Hardware
result section is still marked pending and must receive the actual outcome.

## Suggested next steps for the receiving owner

1. Stabilize the device state first. Do not retry the failed candidate without
   changing the layout code. Roll back to the bootable backup when ready.
2. Isolate the panic from the GPU layout workaround. Check whether static
   initialization is touching a relocated object, vtable or __KLDDATA address,
   and inspect how the relocated GPU data is mapped and initialized relative to
   PE_init_iokit. Keep the GPU class metadata and constructors in normal data
   until proven otherwise.
3. Prefer a layout fix that does not move constructor-dependent class metadata
   into __KLDDATA. Options to investigate include reducing or relocating only
   non-constructor GPU data, moving the small GPU read-only tables out of
   __DATA_CONST without creating text relocations, or extending the prelink
   layout to give native __DATA_CONST a larger hole. The current rename of all
   __DATA,__const, __bss and __common is not a safe foundation until the panic
   is explained.
4. Consider a boot test without the GPU archive to validate the HID edge
   wrapper independently. That separates input/driver work from the GPU layout
   problem and gives a known-good touch baseline.
5. Only after a bootable kernel is available, capture the GPU counters and the
   NativeMetal probe, then perform the bottom-edge swipe tests.

## Pending repository bookkeeping

- docs/NATIVEMETAL-IOS27.md: Hardware result section pending.
- docs/NX769J-TOUCH-EDGE-IOS27.md: Hardware check section pending.
- porting.toml: path lists were updated for this work, but findings/evidence
  for the latest GPU/touch changes have not been appended. Run after updating:
  python3 scripts/porting-record.py check --device "C:/AsulTop/UniXNU-NX769J-DPSK"
- Last recorded host test before the final ld -r change:
  scripts/test_nx769j_nativemetal.py passed 6 tests.
- No host test was run after the final ld -r section rename. No device test
  passed for this candidate.
- Worktree is dirty with many pre-existing changes. Do not commit or push
  unless explicitly requested, and do not assume every git status entry belongs
  to this GPU/touch effort.
