# GPU

The current [24A446 NativeMetal record](../../docs/NATIVEMETAL-IOS27-USERLAND.md)
contains the active hardware results. The sections below also preserve earlier
bring-up modes. Run 13 executes real backboardd GPU jobs and presents Home Screen
frames. Full application and widget behavior remains in progress.

With `nx769j-gpu-diag=1`, job counters read process names through a 64-byte
buffer. Exact names remain separate, poster-family processes aggregate as
`Poster`, and non-empty unmatched processes aggregate as `unknown`. Empty
names remain unclassified. This keeps `WidgetRenderer_Default` observable and
distinguishes wallpaper work from other unclassified clients.

## 24A446 inherited clocks

`nx769j-gpu-ro=1` selects a single read-only survey after all seven XNU
cores report ready. `observer/GpuPowerObserve.h` and `GpuReadPolicy.h` come
from houji-lonzzi `99beb109d66d24d3a1780901cb8958ec3fb24b06` under
`kernel/overlay/iokit/Kernel/houji-ufs-root`. The board checks the ABL
register ranges at packaging and checks the live CX, MX and GFX ARC tables
against [both AOP images](../../docs/official-power-firmware.md) before MMIO.

The `NX769J GPU gates` stage is 1 for disabled CFG AHB, 2 for unavailable
CX, 3 for stopped clocks, 4 after reading GR0 and 5 for invalid reads.
Use the valid mask, not an unread zero. The 13 allowed reads exclude GX,
GMU and SMMU context banks. No clocks, domains or streams are changed.
Even stage 4 is not a rendering result. GOP still uses the CPU.

Check one complete SQE, GMU, AQE and ZAP set with
`python scripts/nx769j_gpu_firmware.py DIRECTORY`. See the
[stock comparison](../../docs/official-vendor-drivers.md) for release IDs.
Only the separate memory preparation step consumes the shared GMU file.

## 24A446 GMU memory preparation

Set `NX769J_GMU_IMAGE` to the absolute path of `gmu_gen70900.bin` on the
build host. The RAM profile uses `nx769j-gmu-plan=1`, `nx769j-gpu-cx=1` and
`nx769j-bcl=1`. Use `nx769j-gpu-ro=1` instead of the CX flag to keep
memory preparation without clock writes. Omit the plan flag and unset
the variable with the read-only mode to build the clock survey alone. Keep the file and generated header out of Git. The
builder accepts only a regular 78588-byte image matching both manifests.
No SQE, AQE or ZAP binary is included by this path.

The ABL check uses the GMU `reg` window at `0x03d68000` and resolves the
SMMU phandle at packaging. The GPU user, LPAC, secure and GMU streams must
be 0, 1, 2 and 5 with zero masks. See the [stock binding](../../docs/official-gmu-smmu.md).

After an ARC match, the kernel rechecks the file and builds a disposable
CPU image of a fresh GMU address space. The 104 firmware pages precede
18 HFI, 16 log, one VRB and four trace pages. VRB word 2 points to the
trace header. Queue storage starts after the last kernel reservation. All 17 rings must fit. External data goes to its
backing extent. [TCM staging](../../docs/official-gmu-tcm.md) verifies
the three payloads and preserves the seven-word DTCM gap. Expect
`GPU GMU tcm=0 words=119,10,6 dst=1b400,1d3e6,1d3f7 written=0`. A successful CDC record
reads `GPU GMU plan=0 ext=77808 tcm=540 queues=17 first=60002350 last=60012350 mapped=0`.
The values describe an inactive image. No live IOVA, ASID, context bank,
DMA mapping, GMU reset, firmware execution or rendering follows. The
SMP worker keeps the audited allocation throughout a deferred CX request
and the stream survey. It releases the private image after the survey,
on lost topology or after twelve reports without the full prerequisites.

`GmuTables.h` builds a private three-level tree from the physical
addresses of 143 backing pages and six table pages. The [cold binding](../../docs/official-gmu-runtime.md)
checks the descriptors, payloads and headers, translates each CPU page again
and retains the root and five GMU register values in private memory. Expect
`GPU GMU tables=0 pages=143 pt=6 ias=39 oas=36 mapped=0`. The device
never receives a table address. HFI, log, VRB and trace descriptors use Normal NC.
After audit, [GmuCache.h](observer/GmuCache.h) checks the two disjoint,
page-aligned spans. The worker checks `CTR_EL0` for 64-byte lines and
cleans backing then tables to the point of coherency with a `dsb sy`
before, between and after the two loops. Expect `GPU GMU clean=1 line=64
held=1 mapped=0` and a later `GPU GMU released private=1 mapped=0`.
This covers initial CPU writes only. Live DMA still needs explicit ownership,
consistent memory attributes and queue synchronization in both directions.

Run `python -B scripts/test_nx769j_gmu_layout.py` and
`python -B scripts/test_nx769j_gpu_runtime.py` with the local image in
`.cache/gpu-firmware/` for the layout and cold binding fixtures.

## 24A446 supervised CX preparation

`nx769j-gpu-cx=1` replaces `nx769j-gpu-ro=1` in the RAM development
image. Never combine these flags. Restore the latter for no GPU writes.
The worker waits for all seven timer and IPI bits. It requires the complete
ARC tables, a live EPSS governor and five fresh TSENS groups below 70 C.
With BCL enabled, the first report can precede valid measurements.
After the private table walk the worker waits up to 12 eligible reports
for the governor to admit CX. `CX deferred` and `CX skipped` do not issue
a request. It accepts only the [run 25 cold state](../../docs/EARLY-CDC.md#d94ap-ram-run-25).

`CxPrepare.h` uses the 20F66 board sequence without the old driver ABI.
All retention bits are already set. Clear only collapse at GPUCC `0x9108`,
wait up to 2 ms for `0x9168`, then request AHB `0x911c` and the SMMU
vote `0x7000`. Allow 500 us for vote readback. The latter must run. AHB
can read zero as on this handset in 20F66. Never write GCC, SMMU, GX, GMU
or PLL registers. Recheck the live value before each change. A failure
stops the sequence without retrying or dropping a shared vote.

The first `GPU gates` line describes inherited state. `GPU CX status=0`
requires the five GR0 reads, the measured ID triple, and no global fault.
Mask `0x1f7f` omits the unused GMU clock. A mismatch is not permission to
program page tables. This step does not initialize a queue or supply Metal.

### GMU stream and context survey

With CX and GMU staging selected, the [ownership reader](observer/GmuOwnership.h)
requires a successful cold request and the exact run 26 GR0 including
`sCR0=0x2f0406`. It reads only 24 SMR and S2CR pairs and 22 SCTLRs,
twice. Between groups it checks CX, AHB, the vote, the governor and GR0.
No stream, TTBR or context register is written. `SMMU scan=0` means both
passes agreed and the cold paths were idle. Values 1 through 5 indicate
geometry, read, change, busy and lost prerequisites. Slot or CB 255 means
no candidate. A candidate gives no authority to change the live routing.

On a stable inactive scan, `SMMU retained` reports nonzero invalid SMRs
and disabled SCTLRs in CB2 through CB21. Each mask uses hardware indices.
`all` and `any` are the bitwise AND and OR across the respective full set,
including zero entries. A uniform nonzero value still blocks selection.
This uses the same 140 reads and does not change the ownership policy.

A retained snapshot includes five `SMMU controls` rows. Each lists four
SCTLR values starting at `first` in hardware order. The milestone reader
checks all five rows against the scan and summary. Compare by bank across
boots. A change in a disabled control does not identify its owner or give
the GMU permission to map it.

Compare the [stock allocation order](../../docs/official-gmu-smmu.md)
and [UEFI modules](../../docs/official-uefi-comparison.md). Keep CB0 and
CB1 for graphics. A masked match can already include SID 5.

## 20F66 staged driver

Adreno 750 (`qcom,adreno-43051401`, gen7_9_1) bring-up on SM8650. The code runs in the kernel because the minimal UEFI
firmware has none of the vendor clock, RPMh or SCM drivers that houji's handoff path relies on.

- `GpuPower.cpp`: staged and gated, enabled with the boot-arg `nx769j-gpu=<mode>`. The boot-arg is unset by default.

  | Mode | Adds |
  |---|---|
  | 1 | Read the GCC and GPUCC state, the GPU SMMU and RBBM_STATUS |
  | 2 | `gcc_gpu_cfg_ahb_clk` |
  | 3 | CX GDSC plus the AHB and SMMU vote clocks |
  | 4 | The GMU's own 4K SMMU context (stream 5) |
  | 5 | GMU clock tree read; command DB turned into HFI tables |
  | 6 | GPLL0 votes, gpucc PLL0 and PLL1, hub 200 MHz, GMU 260 MHz |
  | 7 | GMU cold start and HFI startup |
  | 8 | HFI perf vote and OOB GPU_SET (GX on) |
  | 9 | `GpuCommand.cpp`: the GPU SMMU context, SQE, hw_init, ring 0, CP_INIT and one CP_MEM_WRITE |
  | 10 | `GpuCommand.cpp`: the zap shader through TrustZone, then CP_SET_SECURE_MODE 0 (`nx769j-gpu-zap=0` skips it) |
  | 11 | `GpuPublish.cpp`: the NativeAdrenoPublish user-client service and the IOAcceleratorES/AGXAccelerator for Metal and Turnip |

  It is a port of UniXNU-sheng `package/GpuPowerProbe.cpp` (2d4b58b7, SM8550 / A740). Linux runs both GPUs through the same
  a740-family GMU and HFI code.
- `GpuPowerBoard.h`: the SM8650 GCC and GPUCC facts. They match SM8550 except for three values:
  - the CX GDSC hw_ctrl register (0x9168);
  - the PLL0/PLL1 L and alpha values;
  - the GMU clock (260 MHz).
- `ShengGmuVotes.c`: sheng's HFI vote builder. Its inputs are generated.
- `GpuCommand.cpp`: mode 9, the command processor. It sets up the GPU's own SMMU context (bank 0, ASID 2, streams 0 and 1),
  copies `gen70900_sqe.fw` without its first dword, runs the A750 branches of Linux v6.16 `hw_init` (global clock gating with
  the P2S handshake, `RB_CMP_DBG_ECO_CNTL` bit 19, `TPL1_DBG_ECO_CNTL1` 0xc0700), starts ring 0 with the power-up list and
  CP_INIT, then has the GPU write 0x05e9a750 into a scratch page. Completion is polled; no interrupt is attached.
- `GpuBridge.h`: the accessors `GpuPower.cpp` hands to `GpuCommand.cpp` after the GMU cold start.

### Guarded indirect transfer

Set `nx769j-gpu=11 nx769j-gpu-ib=1` to run two small jobs before service publication.
The test uses the pinned `NativeAdrenoUserClient` core on the kernel VM. Each pass allocates
a single 4 KiB BO, maps it at `GpuClientVaStart`, and submits a `CP_MEM_WRITE` indirect buffer
through the normal framed ring. It writes a 16 x 16 gradient at byte 2048. The blue channel changes
on the second pass to detect stale data at the reused address.

The CPU publishes the BO before submission and acquires it after a successful 200 ms fence wait.
Each `ib` result must have `correct 256 untouched 0 wrong 0 guard_changed 0`. The test unmaps
and frees each completed BO, then requires `close 0 live 0`. A failed submit or wait leaves the
mapping owned by the kernel client and stops publication. This transfer exercises the command
processor, buffer lifetime and fence handling. Shader execution, user page tables, IOServiceOpen
and Metal presentation each need separate tests.

`scripts/build-nx769j-gpu.py` does the following:

- Generates the GMU registers, the RSC/PDC setup, the OPP and BCM tables and the firmware arrays from
  `.cache/adreno-source` (Linux v6.16) and `.cache/gpu-firmware` (stock vendor/firmware). Both are pinned in
  `scripts/data/nx769j-adreno-inputs.json` and not committed.
- Compiles the needed Adreno740, AdrenoFirmware, ArmSmmu4K, AdrenoPM4 and Sm8650Platform sources from the UniXNU-sm8650-common SoC feed and the UniXNU catalog.
  Adreno740 is copied to `build/nx769j-gpu/adreno740` first and `patches/drivers/Adreno740/*.patch` applied to the copy.
  `gen70900-sqe-size.patch` raises `GpuSqeBytes` to 0x16000: the A750 SQE is 85360 bytes and A740's buffer holds 77824.

- `GpuCommand.cpp` mode 10 loads the signed zap shader through the SCM PAS calls and leaves CP secure mode off.
- `GpuPublish.cpp` mode 11 publishes UniXNU's `NativeAdrenoPublish` service and a self-defined `IOAcceleratorES`/`AGXAccelerator`
  (`MetalPluginName NativeAdrenoMetal`), since this kernelcache has no IOGPUFamily. Turnip and the Metal plugin open it.
- `GpuKernelStubs.cpp` answers the few sheng/driver symbols this board does not have (GOP hand-off, log export, DCVS) with "not available".
- `execReport()` prints the live GPU/ring/SMMU state every heartbeat; `nx769j-gpu-nocgc=1` leaves clock gating at reset (a bring-up switch).

The GPU userland (iOS 16 Turnip, the `NativeAdrenoMetal` plugin, `vktest`, `mtltest`) is built on a Mac by
`scripts/build-nx769j-metal.sh` and packed by `scripts/make-nx769j-gpu-addon.py`; see `third_party/data-a-live`.

## Standalone Vulkan probe for iOS 16.5 (20F66)

The mode 11 kernel uses Adreno740 `c6cb924f630e3ce5e173192e29b132400fe9f828`.
Build Turnip in a separate UniXNU checkout at `b04f131da9151182dbb26ce4e638fa8acc2933ac`.
Its 26 Mesa patches target `85fda3b36405bcaea8bffc64aa4f2651dc90770d`.
Use the kernel build's `tree/build/nx769j-gpu/adreno740/NativeAdrenoABI.h` to verify the user client ABI.

In that checkout, prepare `.cache/mesa-work` at the pinned revision with the ordered `patches` in
`scripts/data/adreno-compiler-inputs.json`. Install `scripts/requirements-adreno-compiler.txt` into
`.cache/mesa-venv`. The build also needs the iPhoneOS SDK, Ninja, glslangValidator and Bison 3.7 or later.
Set `BOARD` to this board checkout, `KERNEL_ABI` to the kernel's header, `SIGNED_DIR` to an output directory,
and `TRUST_IN` to the 20F66 payload trust bundle. Run on macOS from the matched UniXNU checkout.

```sh
cmp "$KERNEL_ABI" drivers/Adreno740/NativeAdrenoABI.h
git apply "$BOARD/patches/unixnu/turnip-ios16-target.patch"
python3 scripts/build-turnip-darwin.py --target ios16 --configure-only
ninja -C build/mesa-tu-ios16 src/freedreno/vulkan/libvulkan_freedreno.dylib
bash "$BOARD/scripts/build-nx769j-vktest.sh" .cache/mesa-work/include "$SIGNED_DIR"
cp build/mesa-tu-ios16/src/freedreno/vulkan/libvulkan_freedreno.dylib "$SIGNED_DIR/"
codesign -f -s - --pagesize 4096 "$SIGNED_DIR/libvulkan_freedreno.dylib"
python3 "$BOARD/scripts/make-nx769j-gpu-addon.py" "$TRUST_IN" kernel.macho.gpuaddon kernel.macho.trustcache --vktest-only "$SIGNED_DIR"
```

The payload uses `sheng-gpu-addon=1`, a `GpuAddon` memory-map entry and `data-persist=0`.
Use `pandora_gpu_metal=1` for Turnip's default `IOAcceleratorES` service. The optional
`--direct` build selects `NativeAdrenoGpuPublished` with type 0 instead. Both load
`/System/Library/Extensions/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib`.
The Vulkan-only addon has no Metal executable. Its plist requests a one-shot job as `mobile`;
file lookup alone does not establish registration or execution. On the diagnostic build,
check `NX769J GPU job:` for fixed-name opens and `VKTEST: start` for client entry.

### Guarded readback

The board client fills its 64 KiB allocation with `0xa5a5a5a5` and flushes the mapping before each
transfer or compute test. It waits for the fence and invalidates the mapping before reading. Part 2 expects
4,096 fill words and four update words at byte offset 32,768. Part 4 expects 4,096 shader outputs.
The remaining words must retain the canary, including the gap between the two transfer regions.

| CDC field | Meaning |
| --- | --- |
| `correct` | Target words with the expected value (4,100 for transfer, 4,096 for compute) |
| `untouched` | Target words still containing the canary |
| `wrong` | Target words containing another value |
| `guard_changed` | Words modified outside the requested output regions |

A clean readback has zero in the last three fields. On failure the client prints the byte offset,
expected value and observed value of the first mismatch. A submit, wait or invalidate error stops the client
before the next stage reuses its resources. See [the Arcturus comparison](../../docs/ARCTURUS-GRAPHICS.md).

### Earlier standalone image (before bundle placement)

The standalone probe booted from slot A with RAM Data on iOS 16.5. The full 96 MiB `boot_a` readback
matched SHA-256 `cc5c1c69d5aecf7fb5dcf5729d75422c5e8ff9e92dc1346390d006ba79104594`.
XNU loaded three external trust modules and APFS logged the OwnerData mount. The final GPU heartbeat
in the 986,919-byte CDC capture reported stage `fc` and zero client opens at 165.37 seconds.
This capture did not establish client launch, `dlopen` or Vulkan submission.
Local artifacts are `out/gpu-turnip-20f66/boot.cdc` and `out/gpu-turnip-20f66/verified.json`.

The diagnostic kernel prints `NX769J GPU addon:` before starting launchd. Data stage 4 indicates that
XNU verified the writable APFS mount. For a fresh seed, the three entries should add up across `written`
and `same`, with `failed 0`. A lookup errno of 0 means the kernel resolved that exact path. Compare the
source plist under `/private/var/ngpu/daemons` with its mounted path in `/System/Library/LaunchDaemons`.
The stage-5 mount check now uses `org.unixnu.nx769j.vktest.plist` instead of the old probe label. `VKTEST: start` is the first client-side checkpoint.

### December 13 guarded A750 transfer and launch trace

The 96 MiB A-slot image at `out/gpu-ib-20261213/` reached the iOS 16.5 lock screen. The complete
`boot_a` readback matched `2e7b340cccedcaad9e90f40b4f99852e9e74d811a66a70690c7f3005d97b1509`.
The GPT, `misc`, `devinfo` and `boot_b` were compared with the saved baseline. No Android data,
userdata, GPT or B-slot partition was written. The payload kept `data-persist=0` and mounted
OwnerData from RAM.

The kernel client submitted two guarded 16 x 16 indirect transfers. Fences 4 and 5 retired;
each pass read back 256 expected pixels with `untouched 0 wrong 0 guard_changed 0`. Reusing
the GPU address with a changed blue channel passed, and the client closed with `live 0`.

The final heartbeat had `RBBM_STATUS 00000001`, `rptr/wptr 9b/9b` and raw SMMU FSR `0x400`.
The pinned Adreno740 `NativeAdrenoGpuContext::endFault()` masks `0x600` as context-format
fields before testing fault bits. Therefore `0x400` is the AArch64 context format, not a bus
fault. `scripts/nx769j-cp-fault.py` now follows this rule, decodes full Type-7 PM4 headers,
and self-tests the observed heartbeat plus real fault cases.

The kernel's built-in `checkCpSwitch()` already creates a process VM, maps its NOP buffer,
submits through that table, reads TTBR0 back, restores the kernel table and destroys the VM.
`GpuPublish.cpp` now reports the existing aperture, five step statuses, fence and ASID
lifecycle counters. Boot with `sheng-gpu-ttbr=2` to force the CP table-switch path and require
all five steps to return zero, a retired fence, and zero live VMs. This kernel-side proof is
not an `IOServiceOpen` or user-process Vulkan submission.

On this earlier image the addon did not start `vktest`: launchd opened its `launchd.plist`, but the trace saw
no open of `org.unixnu.nx769j.vktest.plist`, no executable entry and no GPU client open. File
lookup in the mounted addon only proves the files exist. Later diagnostic launches are not evidence that
the iOS 16.5 registry discovered this plist.
The CDC capture is `out/gpu-ib-20261213/device/boot.cdc`; the verified lock-screen image is
`out/gpu-ib-20261213/device/panel.png`.

### December 13 addon diagnostics

Revision `9aeac21` booted the guarded client package on slot A. The 96 MiB readback matched
`65fd719a98233d152bc1edabd348db068c2e4d7629d7e0307b50e8c6241a4e71`.
The local capture directory is `out/gpu-hardware-20261213/`. `boot.cdc` contains 930,333 bytes.
`late.cdc` adds 155,233 bytes. The verified `panel.png` shows the 1116 x 2480 iOS lock screen.

- APFS mounted the OS, SystemCryptex and RAM OwnerData. All three files were written. Both plist
  paths, the executable and the dylib resolved with errno 0 before launchd started.
- The CP wrote `05e9a750`. The idle ring reached fence 3 with FSR `0x400`. The client counters
  were still zero at 498.80 seconds. Neither capture contained `VKTEST:`. Path lookup leaves
  job discovery, execution and library loading unconfirmed.
- Both HID services opened. The Goodix 9916R recorded no contacts or resets in the boot capture.
  Two injected key edges preceded the HID open. Three key sampling faults and a 1,172 ms worst
  interval need investigation. The battery scan found no consistent voltage pair in 180 peripherals.

## NX769J Vulkan readback on 20F66 (2026-12-13)

`GpuPublish.cpp` disables write combining for native system BOs before attaching the submitter.
Only `nx769j-gpu-wc=1` opts in. `nx769j-gpu-diag=1` reports cache operations and the first
stalled fence. `nx769j-gpu-ccu=0` omits both CCU invalidations for comparison only.

The WC comparison held the kernel (`f3fdff1838d9d729f2cd16b8e774f84b0fdb4512ebc6befded745b375ec77082`),
CCU=1, PMGR=4, TTBR=2, Turnip, client and RAM OwnerData fixed. Run
`python scripts/nx769j-capture-report.py out/cdc-wd-20261213/<run>/boot.cdc` on each local capture.

| Run | Transfer (4,100 words) | Image clear / compute | Triangle | RPTR/WPTR | VM created/closed |
| --- | --- | --- | --- | --- | --- |
| `vk-wc/wc0-repeat` | correct, guards intact | 4,096 / 4,096 correct | 2,016 green, 2,080 black | `1c3/1c3` | 3/3 |
| `vk-wc/wc1` | correct, 144 guard words changed | 4,096 / 4,096 correct | fence 10 timeout | `1a4/1c3` | 3/2 |

WC=1 first changed byte 21,952 from `a5a5a5a5` to zero. Both IB remaining counts were zero.
The `0x584`-byte IB head was unavailable (`e00002c7`). The ring pointer does not identify a
failing instruction. Earlier CCU comparisons both failed at fence 7. These runs establish a
working BO policy for the probe, not the cache attributes of every mapping.

`vk-default/auto` repeated all five stages without a WC argument. The driver reported
`wc-enabled 0 system-wc 0`, 7 waits, 0 timeouts, 2/2 clients, 3/3 VMs and 110 maintenance calls
covering 60,992 KiB. The old diagnostic library lookup failed with errno 2; the real client
opened the bundle library successfully. No Metal client or display-compositor test ran.

| Local artifact | SHA-256 |
| --- | --- |
| `vk-default/kernel.macho` | `cd570dc103f6a302a8a11d2561f07646c614200aadae04ee1de91e574b4d673e` |
| `vk-default/auto/boot.img` and full `boot_a` readback | `0d10086cf288101b221e92e91f9aadffadc3ca40ba3d116d8ea4ffda37e47866` |
| `vk-default/auto/boot.cdc` | `6b6f6e97f99af4d93917a955daa3f412199a2dffbac7ed96ff6edaaef051b8a6` |

Following [UniXNU's GPU guide](https://github.com/UniXNU/LLM-Docs/blob/f4385a3a222e8a4018b65b0d0b40a9aeddc87959/en/m2v/GPU_DEVELOPMENT_GUIDE.md),
measure client readback, IOSurface output and panel delivery separately. Do not transfer sheng
clock or frame-rate targets to this board.

## Standalone Metal blit on 20F66 (2026-12-13)

Use the pinned inputs listed in `scripts/build-nx769j-metal.sh` on macOS. The default `full`
test requires Apple MetalToolchain. To test the public Metal buffer API without compiling MSL:

```sh
NX769J_METAL_PROBE=blit bash scripts/build-nx769j-metal.sh "$UNIXNU"
python3 scripts/nx769j-metal-output-chain.py --out .cache/gpu-user/out
python3 scripts/make-nx769j-gpu-addon.py "$OWNER_TRUST" test.addon test.trustcache
python3 scripts/nx769j-metal-addon-manifest.py --addon test.addon
```

Use a clean metal2vulkan checkout. LLVM 19 needs `nocapture` for the two AIR fixtures. The
recipe translates the attribute on stdin and checks the smoke shaders with `spirv-val`.
The plugin hides internal Rust v0 symbols. The packer checks all product hashes, includes the
resource seal and verifies the reconstructed bundle after signing Turnip. Use the paired addon
and trust cache. The measured 64 MiB FAT had 2,471,936 bytes free after removing debug symbols
with `xcrun strip -S` on a copy of the linked kernel **before** the 20F66 prelink. Preserve
local PMGR symbols and check the prelinked method table. Do not strip the prelinked image.

The default client list is `vktest,mtltest`. The diagnostic launch runs `vktest` in place of
bluetoothd for this boot. It starts `bin/mtltest` after Vulkan. This package has no launchd
plist. The daemon lookup returned errno 2 as expected. All eight addon files were written.
`MTLCreateSystemDefaultDevice()` returned `NativeBridgeMetalDevice` on Turnip Adreno 750.
The client filled 16 KiB at offset 4096, copied it to offset 32768 in a second 64 KiB shared
buffer and checked every byte of both buffers after command completion.

| Check | Device result |
| --- | --- |
| Vulkan | Five stages passed, 2016 green and 2080 black pixels |
| Metal blit | 16384 bytes, zero fill, copy or guard errors, spawn and exit 0 |
| GPU heartbeat | 4/4 clients closed, 5/5 VMs destroyed, 25 waits, 0 timeouts, 16 unowned waits, fence 0xc |
| Boot | OS, SystemCryptex and RAM OwnerData mounted, 8 CPUs available, 4 DVFS domains reported |
| Input and display | No physical key or touch events. Two synthetic edges delivered. backboardd created 1125 x 2436 surfaces. No panel capture. |
| CDC | 792779 bytes, 21 watchdog acknowledgements, no observed panic, returned to 9008 by request |

Local evidence: `out/cdc-wd-20261213/metal/final/auto/`. Eight QEMU entry checks and the full
96 MiB boot_a readback matched `061f84cd1fdbd5efed32b7dec7320a03c270b4c16b5b7f7a42b689e2a9a60b2f`.
`boot.cdc` SHA-256: `a2e772e776311c6a4cb31aab907f941df88e44ee0c16444029817394a2c9b650`.
The device logged six unanswered capability queries, including `gpuCoreCount` and
`maxComputeThreadgroupMemory`. Blit does not validate those answers, Metal shader dispatch,
IOSurface rendering, compositor use or presentation. Keep the compositor off the client list.

## Metal AIR and IOSurface on 20F66 (2026-12-13)

Set `NX769J_METAL_PROBE=air` in the blit recipe. This mode uses the already loaded AdrenoMetal
bridge and its embedded `runtime_examples` fixture. It does not require the Apple MSL compiler.
The blit runs first. The client then translates `scale_and_offset`, `colored_vertex` and
`colored_fragment` through metal2vulkan. It checks the following results after completion:

| Stage | Device result |
| --- | --- |
| Compute | All 4096 floats matched `3*i+2`. Both 256-byte guards stayed intact. |
| Private BGRA8 | 64 x 64, 256-byte rows. 2016 green, 2080 black, 0 wrong. |
| Shared BGRA8 IOSurface | 1125 x 2436, 4608-byte rows. 2016 green, 2738484 black, 0 wrong. All 108 padding bytes per row stayed intact. |

The large surface matches the observed backboardd layout. The pass clears the full target and
uses a 64 x 64 viewport. The CPU checks every pixel and padding byte under a read lock. This is
one process reading its own work, not a panel capture or a full-screen triangle benchmark.

The first run completed compute and the private draw. System Policy denied `mtltest` an open of
`IOSurfaceRootUserClient`, before surface submission. The child exited with wait status `0x100`.
The next run changed only the signed `mtltest` among the seven build products and regenerated the
addon and trust cache. `air`, `xproc`, `stream` and `full` sign for the surface user client. `vktest` and
`blit` still use only `AGXDeviceUserClient`. No system policy or kernel change was needed.

On retry, SweetSurface created surface 3, `MTLAIR: PASS compute private surface` preceded child
status 0, and Vulkan also passed. The next GPU sample showed 12 submits, 26 IBs, fence 0xf,
4/4 clients closed and 5/5 VMs destroyed. Of 29 waits, 17 used `observeFence` with no live job.
The timeout count and last refused fence were zero. The issued/completed fields are timeout
snapshots in `NativeAdrenoSubmit.cpp`, not totals. CDC recorded 22 watchdog acknowledgements,
no panic and a requested return to 9008. OS, SystemCryptex and RAM OwnerData mounted. Eight CPUs
and four DVFS domains reported. There were no physical key edges or contacts in this capture.

Both images passed the eight QEMU entry tests and full boot_a readback. Local evidence under
`out/cdc-wd-20261213/` includes `auto/verified.json`, `auto/boot.cdc`, `auto/trial.log` and `qemu.log`:

| Directory | boot_a SHA-256 | CDC SHA-256 |
| --- | --- | --- |
| `metal-air` (denied) | `c2deef17808095f4ea959e7e378e0dc8cf07350869e1933679a48f12af9a9100` | `a649f77c015d16a7f553d7a6da326c184f3e046e84b22ad2e1ac74421fddb207` |
| `metal-air-surface` (passed) | `7956e782b6862251d4e053e82f1cccd1285938d1c5b2359c43740b8b6e50fcd9` | `e1d351fe78b934f9e2a0fb3f1d596ef99d30361d277e0e5fa9c13350ee6dd650` |

The [upstream review](https://github.com/UniXNU/LLM-Docs/blob/f4385a3a222e8a4018b65b0d0b40a9aeddc87959/en/m2v/GPU_DEVELOPMENT_GUIDE.md#3-second-pass-source-review-focus-areas)
distinguishes surface seed changes from GPU writes. The following test covers cross-process reuse. AIR loading does not exercise Apple metallib containers. The client
list still excludes backboardd and SpringBoard. Test actual panel delivery separately.

Replay a single raw capture with `python3 scripts/nx769j-milestone.py PATH/boot.cdc` or
`python3 scripts/nx769j-capture-report.py PATH/boot.cdc`. The blit and AIR verdicts both require
a clean `mtltest` exit. The failed control reports a matched blit readback but a nonzero child
status and a separate AIR surface failure. An earlier blit-only image cannot pass AIR. The
report joins the observed same-PID memory-status pair and inline container-cache text, then
checks the exact A750 class and all counters. Keep the original capture for review.

## Cross-process Metal reads on 20F66 (2026-12-13)

Set `NX769J_METAL_PROBE=xproc` in the blit recipe. Keep the two default clients. The signed
`mtltest` runs blit and AIR first. It retains the green BGRA surface and spawns the same
executable as a reader with the surface ID. SweetSurface selector 4 serves `IOSurfaceLookup`.
The reader creates one shader-read texture and its own queue. Each side waits for GPU
completion before signalling the other over a socket pair. Each signal has a 12 second limit.

The writer clears to black and draws a blue, red and then green triangle. The reader runs
`invert_texels` on the top-left 64 x 64 pixels and copies the private RGBA result back.
It also blits the entire BGRA source and checks its CPU mapping under a read-only lock
after GPU completion. Both 4608-byte row layouts must keep all 108 padding bytes intact.
No CPU writes follow the AIR initialization. This test covers serialized ID lookup and
one persistent Metal texture. It does not identify which internal image layout the bridge
selected or test concurrent presentation, Mach port transfer or GPU generation tracking.

On NX769J, writer 157 and reader 176 shared surface 3. The initial and all three observed
seeds were 1. Every shader, blit, CPU and padding mismatch count was zero. Both processes
exited successfully. The next heartbeat reported 6/6 clients closed, 7/7 VMs destroyed,
63 fence waits and zero timeouts. The first Vulkan run passed. Another Vulkan launch began
before capture ended, so the aggregate Vulkan verdict is partial. No panel or input test ran.

The OS, SystemCryptex and RAM OwnerData mounted. Eight CPUs and four DVFS domains reported.
The capture contains 19 watchdog ACKs and no observed panic. CDC requested EDL and the
host confirmed 9008 at the same USB location. All eight QEMU entry tests passed. Only the
GPU addon and trust cache changed inside the FAT. The full 96 MiB readback matched.

Local evidence under `out/cdc-wd-20261213/metal-xproc/` includes `qemu.log`, `auto/verified.json`,
`auto/trial.log` and `auto/boot.cdc`.

| Artifact | SHA-256 |
| --- | --- |
| boot_a | `99773f43face33979ae48c73c6a5e3b7bd25e90229afa68398b4982de6442003` |
| CDC | `9a31be3cd47dbe751085628028b022ecd4a71d5e71b097a9978387c6ef15b42f` |

## Sustained shader reads and Mach import on 20F66

Set `NX769J_METAL_PROBE=stream` in the same recipe. Keep the existing kernel, RAM Data
and `vktest,mtltest` clients. Check the signed addon and run the QEMU entry tests before
collecting a complete CDC run. The three-frame `xproc` control runs first. Two new readers
then use the same surface, first by ID and then by Mach send right. Each reader imports one
shader-read texture. The Mach path uses `IOSurfaceCreateMachPort`, preserves the other
registered task ports and requires an empty third slot. The writer restores its ports
after spawn. The reader clears its inherited slot, calls `IOSurfaceLookupFromMachPort`
and drops the send right before use. The numeric ID only checks identity on this path.

Each exchange waits for GPU completion on both sides. A ten second alarm bounds the
commit and wait in each process. The writer draws 32 different triangles with red values
1 through 32, green 90 and blue 165. The reader runs `invert_texels` and copies only its
private 64 x 64 output to a shared buffer. There is no CPU lock or direct blit of the
source in either stream. Every output pixel is checked against an independent reference.
The inverted red sample at the origin must step from `fe` to `df` without repeats.
The earlier control caught a 1/255 intensity mistake in the first build because both
its full blit and its CPU comparison disagreed at all 2016 triangle pixels. The second
build exposed a typo in the stream reference: green 90 inverts to 165, not 170. The
third build computes each expected channel separately. The host checked all 35 colors
before the device run.

[UniXNU LLM-Docs](https://github.com/UniXNU/LLM-Docs/blob/f4385a3a222e8a4018b65b0d0b40a9aeddc87959/m2v/GPU_DEVELOPMENT_GUIDE.md)
explains why an unchanged CPU seed alone cannot establish a valid cached GPU copy.
`MTLWORK` samples changed bridge counters before and after import and at the first and
last reads. These deltas are process-wide. No delta does not prove a direct alias.
This probe tests serialized visibility, not concurrent access, the newer generation ABI,
Apple metallib loading, system composition or panel scanout.

### Stream hardware result (20F66, d1964d4)

Replay `out/cdc-wd-20261213/metal-stream-v3/auto/boot.cdc` with
`scripts/nx769j-milestone.py`. Writer 92 and control reader 175 used surface 3.
Readers 179 (ID) and 190 (Mach) each imported once, kept seed 1 and matched
131072 pixels over 32 frames. Both returned the exact red sequence `fe` through
`df`. All three readers and the launcher reported zero status. The previous two
runs fail replay. A standalone `xproc` capture remains partial for streams.

The four packaging reports passed 15, 10, 5 and 7 checks. Eight QEMU entry cases
passed. FAT had 2455552 bytes free. The full 96 MiB readback matched the candidate.
The capture contained 21 watchdog ACKs. Requested EDL returned to the same USB
location. The run did not test watchdog expiry, screenshots, the two gauge scan
checkpoints or key presses. The console still reported a denied `AGXDeviceUserClient`
open for `backboardd`.

| Artifact | SHA-256 |
| --- | --- |
| Previous boot_a backup | `232c5287256f032a78d305c76bdc4ecafb067146712e099d9e517a5570b41d96` |
| boot_a and readback | `5f10d78c24f75cb82afb16d5f0149f16954e2e487851adb04fb534d1d8753cdd` |
| GPU addon | `11dbae7ba306e74606daa772eed0504c1b9da3f1df9c32898c031bf5b9a76431` |
| Trust cache | `5dbe93dfa31a5c1690007cc151aa920caed118724c30d40541cd0b27837b8546` |
| CDC (798485 bytes) | `7ada60ed136078004b7838785d247aacfd695ae1bb3fd8cca631c37f6854028d` |

### System QuartzCore shader replay

Build with `NX769J_METAL_PROBE=quartz` using the stream inputs and the default
`vktest,mtltest` clients. After the stream controls, the client calls the same
part 9 replay as the full data-a-live test. The device loads
`/System/Library/Frameworks/QuartzCore.framework/default.metallib` at runtime.
No MetalToolchain or copy of this file is needed on the build host.

Collect the `MTLQC` records through the launcher status. The replay requires both
`fixed_vert_lph_spc` and `fixed_frag_lph_cph`. It uses 4 vertex and 58 fragment
constants from the captured fixtures. Each indexed quad targets two BGRA8 attachments
with writes disabled on the second. The first is cleared blue. Red fill, captured
black fill and white over red ASTC must each match all 4096 pixels within three
levels per channel. The readback buffer is poisoned before every submission.
The lightweight client bounds the replay with a 30 second alarm. These offscreen
checks leave the system compositor and display policy unchanged.

Replay each `auto/boot.cdc` under `out/cdc-wd-20261213` with
`python -X utf8 scripts/nx769j-milestone.py PATH`. Check `gpu QuartzCore`:

| Run | Result | Observation |
| --- | --- | --- |
| `metal-stream-v3` | PARTIAL | No system shader replay in this build. |
| `metal-quartz` | FAIL | Red covered 3104 pixels. The other 992 stayed blue. |
| `metal-quartz-v2` | PASS | Red, black and ASTC each matched 4096 pixels. Both stream readers passed and the launcher exited zero. |

The captured vertices follow the perimeter. The first index list shared edge
1-2 instead of diagonal 0-2. `scripts/test_nx769j_metal_quartz.py` reproduces
992 holes and 1056 double hits. With indices `0,1,2,2,3,0` each pixel centre
is covered exactly once. The library (1014208 bytes, 141 functions), shader
constants and colour tolerances did not change.

The second run passed 37 product checks and eight QEMU entry tests. Its full
96 MiB `boot_a` readback matched the candidate. The separate CRC-checked
1116 x 2480 frame showed boot logs. The console had not recorded a swap when
capture stopped. Neither this image nor a successful offscreen test establishes
that backboardd used the GPU. The host requested EDL and saw 9008 at USB 1-2.2.

| Local artifact (`metal-quartz-v2/`) | SHA-256 |
| --- | --- |
| `auto/before/boot_a.img` | `bd5808744af834ebc8c84a63a089bf68ead24b81b9f4152ed1b60d407d6fac1e` |
| `auto/after/boot_a.img` | `bb456ad5fee8bdb85a6fa8a58b62b68e2b25b0f77fec128fe4eb95019b1b6890` |
| `auto/boot.cdc` | `caaefade047cae326cd5ba717c5df95fc0621e9074d36e0240314a0ca45b5220` |
| `auto/screen.png` | `c336f4440a32f3cd129ab5264249fe287d53ea69bfd706e4e3f9e1acfc04f996` |

## System client control (20F66)

`metal-backboard-control` added `backboardd` to the addon client list. It
kept the same kernel, signed executables and trust cache. Eleven standalone
rounds passed, including the three QuartzCore draws. CDC also recorded
`IOUC AGXDeviceUserClient failed MACF in process pid 55, backboardd`.
The CRC-checked frame showed the lock screen after 16 distinct swaps. The
framebuffer still copies on the CPU. A client list, an accelerator service
and aggregate job counts do not prove compositor access or GPU presentation.

Follow the evidence split in [UniXNU LLM-Docs](https://github.com/UniXNU/LLM-Docs/tree/f4385a3a222e8a4018b65b0d0b40a9aeddc87959):
check discovery, client open, process-owned submission and retirement, then
surface presentation and visible output separately. The sheng A740 and
macOS bundle contracts are not 20F66 ABI definitions.

With `nx769j-gpu-diag=1`, `NX769J GPU jobs` reports accepted submissions,
completed retirements and recovery drops for `backboardd`, `SpringBoard`,
`vktest` and `mtltest`. Each stage includes its last PID and fence. Recovery
that drops a guilty job or runs a NOP does not count as successful work.
These counters cover the native submitter only. Zero jobs do not establish
whether a process discovered the plugin, and positive jobs still need a
separate link to the surface presented on the panel.

| Local artifact (`metal-backboard-control/auto/`) | SHA-256 |
| --- | --- |
| `after/boot_a.img` | `64179f2615424a5a41090bcb2283bca00d5bc0cfbe264826901bbf73b466aa26` |
| `boot.cdc` | `650885e37c38872a78ad8cb381d49829e5c2ea84793c86eb4f0aa23925aa3f0f` |
| `screen.png` | `21bec93bb8dc22d6517384131bdf731a34086df49179da3d0120aa64f1f2d7f5` |

## Panel-owner control (20F66)

Replay `out/cdc-wd-20261213/panel-owner/auto/boot.cdc` with the adjacent
`screen.cdcshot` via `scripts/nx769j-milestone.py --sidecar`. The console
alone ends at 40 Vulkan and 1450 Metal retirements. The last counters between
validated RGB records are 44/44 and 1595/1595, with no drops. Neither
backboardd nor SpringBoard submitted a native job. The backboardd MACF denial
persists despite eleven successful probe rounds and a visible home screen.
A job owner is not a presented surface. No system GPU acceleration is claimed.

## Four-client Quartz trial on 20F66

On macOS, use the signed products from `scripts/build-nx769j-metal.sh` and
an owner trust bundle without a previous GPU module. Run from the board root.

```sh
python3 scripts/make-nx769j-gpu-addon.py "$TRUST_IN" system.addon system.trustcache --system-clients
python3 scripts/nx769j-metal-addon-manifest.py --addon system.addon --require-compositor
```

`--system-clients` selects the Sheng service-scoped `*` policy for NativeMetal V2 clients.
It is mutually exclusive with `--clients` and `--vktest-only`. The default
remains `vktest,mtltest`. The checker exits nonzero for a missing file,
malformed archive or inconsistent manifest. `--require-compositor` also
requires both system names. This checks the plugin list only. Verify
IOKit open results, completed GPU jobs and displayed surfaces separately.

The [two matched boots](../../docs/SM8650-BRINGUP.md) each had one completed
SpringBoard job. IOKit denied the backboardd open on both boots. Repacking
the original signed Quartz products with `--system-clients` on macOS
reproduced the tested addon and trust cache byte for byte.

## Reference port results (not this build)

The following tests were reported by `UniXNU-NX769J` at `841a86ace1caa36c0528fbf6133df36acc41b516`.


On the device Turnip enumerates the Adreno 750 and client connections work. **Image clear and compute dispatch render
correctly** (`vktest` part 3 and part 4, 0 of 4096 words wrong). Two failures were reported at that revision:

- **Graphics draw hangs** (`vktest` part 5). The submit succeeds but the fence never signals: the CP runs the draw and
  wedges at the colour-cache (CCU) flush in the submit epilogue (`execReport`: `RBBM_STATUS 00800005`, GPU busy, `cp-int` bit 0).
  Compute does not touch the CCU and completes. This is the blocker for GPU desktop composition, which is Metal render passes.
  The `hwInit` here matches the sheng A740 reference, so the difference is the A750 (gen7_9_1) CCU/cache behaviour.
- **Buffer fill/update returns wrong data** (`vktest` part 2): the fence signals but the CPU reads a wrong pattern, a data or
  cache-coherency problem distinct from the part 5 hang.

### Accelerator discovery on 20F66

The houji accelerator records `MetalPluginName` lookups before client
creation (lonzzi/UniXNU-houji, 99beb10). The pinned Adreno740 accelerator
uses all three string overloads of `copyProperty`. NX769J keeps the board's
existing IOAcceleratorES provider and records both plugin property names for
the same four owners as the job counters when `nx769j-gpu-diag=1`.

Read `NX769J GPU discovery` together with `NX769J GPU jobs` and the IOKit
open result. `name` and `class` count direct property queries. Bulk registry
reads can miss both counters. `plugin` counts driver returns for type 0x4147.
`created` counts successful returns with a client. IOKit still checks that
client before giving the caller a connection. `status` is the most recent
plugin driver result. `other` and `type` show the count and last type of
other requests. A zero status without a request has no meaning. Counts are
sampled independently. Require a completed job from the system process and
a matching presented surface before crediting GPU composition.

### Graphics hang: ruled out

Narrowed by elimination against houji (same SM8650 / Adreno 750, which reaches GPU composition through a vendor UEFI handoff). None of these is the cause:

| Lead | Test | Result |
| --- | --- | --- |
| Clock gating | `nx769j-gpu-nocgc=1` (clocks always on) | every submit hangs, even the clear/compute that pass; CGC must stay on |
| GBIF bus interface | write `GBIF_QSB_SIDE`/`GBIF_CX_CONFIG` from the kernel | wedges the bus; GBIF is firmware/GMU owned |
| Missing hwInit registers | compare with houji `GpuGen7Table.h` | every shared register matches |
| Ring submit epilogue | diff `NativeAdrenoRing` | `CCU_INVALIDATE_DEPTH`/`COLOR` fence sequence is byte-identical to houji |
| Memory-path clocks | read the GCC branches | `gcc_gpu_memnoc_gfx` and `gcc_ddrss_gpu_axi` are both voted on |
| GPU voltage/frequency | vote the highest OPP (`nx769j-gpu-perf`) | part 5 still hangs |

The reference identified GMU-managed HFI startup state as a possible difference from houji.
The register comparison does not establish a cause.

Clock gating must stay on: `nx769j-gpu-nocgc=1` makes even the image clear and compute hang. The reference results are in that repository's
`docs/DEVICE-EVIDENCE.md` (`gpu1`..`gpu3`, and the `gpu11`..`gpu16` user-path runs). That test did not show GPU composition.
