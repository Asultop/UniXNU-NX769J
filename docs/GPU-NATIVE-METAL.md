# NX769J: the native Metal path on Adreno 750

Scope: what `package/gpu` does today on this board, what the Metal chain needs from this kernel, the
graphics-draw hang and how to measure it, the `NativeMetal` adaptation for a kernelcache without
`IOGPUFamily`, and the order in which evidence has to arrive. Facts come from this checkout. Every
number quoted is one this repository records; anything not yet read from hardware is marked "to
measure", and no register value is invented.

Reference-port note: the eight sources under `package/gpu` are byte-identical to
`3rd/UniXNU-NX769J/package/gpu`; only that copy's README preamble differs. Hardware observations
below are therefore reference-port findings, not evidence produced by this branch. This checkout has
no `docs/DEVICE-EVIDENCE.md`; the GPU rows live in `3rd/UniXNU-NX769J/docs/DEVICE-EVIDENCE.md`.

## A750 command processor on the handset, December 12, 2026

The mode 11 kernel from `37bfa6b` published 17 power-up registers (152 bytes) to the uncached GPU buffer. It packs the register list in normal RAM before transferring the words. The previous image faulted while `_bzero` cleared this GPU mapping. The active slot A readback matched the new image, `4894bccd7efced6f31f24e69d642a6e037f48279e3d8a1b99ae7c267874ca068`. The boot menu and RAM Data settings were the same for both images.

| Handset observation | Result |
| --- | --- |
| CP initialization | `rptr/wptr 11/11`, shadow `11`, fence `1`, `HW_FAULT 0` |
| GPU writes the scratch page | Read back `05e9a750`, fence `2` seen, `rptr/wptr 1c/1c` |
| Zap and service publication | `auth 0/0`, `secure-mode-off 0`, `IOAcceleratorES/AGXAccelerator registered`, stage `fc` |
| Idle heartbeat | `rptr/wptr 25/25`, shadow `25`, fence `3`, `smmu-fsr 400`, zero opened clients |
| Display | CDC returned the Apple logo and later an iOS lock screen, both 1116 x 2480 |

User-space submission and Metal rendering still need a client that opens the service and produces a checked result. The SMMU status read `0x400` both at CP init and after the successful scratch write.

The local artifacts are under `out/gpu-pwrup-20261212/`. The `boot.cdc` SHA-256 is `85626189551ca1ed152bdeab73b692d244f10ee8ec412adc57d54339f7c0d692` and the lock screen `panel-followup.png` SHA-256 is `3204109806c43ce8a0ddffcdeecfc163dcada97775c24ada8df032f9cbad4e3e`. `verified.json` contains the before and after hashes for the full `boot_a` partition.

## 1. Current state

### 1.1 What `package/gpu` implements

One archive, `build/nx769j-gpu/libNX769JGpu.a`, is built by
[build-nx769j-gpu.py](scripts/build-nx769j-gpu.py#L290-L347) and force-loaded into the kernel by
[CONFIG_XNU_EXTRA_LD_ARCHIVES in the defconfig](configs/nx769j_defconfig#L42). It contains four board
translation units ([GpuPower.cpp](package/gpu/GpuPower.cpp#L1-L21),
[GpuCommand.cpp](package/gpu/GpuCommand.cpp#L1-L12), [GpuPublish.cpp](package/gpu/GpuPublish.cpp#L1-L14),
[GpuKernelStubs.cpp](package/gpu/GpuKernelStubs.cpp)), the generated firmware array, the generated
OPP/BCM tables, sheng's HFI vote builder ([ShengGmuVotes.c](package/gpu/ShengGmuVotes.c)), and the
catalog sources compiled by path: Adreno740's sixteen files listed in
[nx769j-adreno-inputs.json](scripts/data/nx769j-adreno-inputs.json#L46-L63), AdrenoFirmware,
ArmSmmu4K, AdrenoPM4 and Sm8550Platform (`ShengGmu.c`, `ShengGmuCommandDb.c`). The recorded build
audited 37 arm64 objects against the iOS 16.5 target and produced a 2 630 024-byte archive.

`nx769j-gpu=<mode>` selects the last stage that runs; the table is in
[README.md](package/gpu/README.md#L8-L27) and in the header comment of
[GpuPower.cpp](package/gpu/GpuPower.cpp#L2-L21):

| Mode | Adds | Where |
| --- | --- | --- |
| 1 | read GCC GPU branches, GPUCC GDSCs/branches, GPU SMMU global space 0, `RBBM_STATUS` when GX is on | `GpuPower.cpp` power stages |
| 2 | `gcc_gpu_cfg_ahb_clk` enable, the one write Linux's gcc-sm8650 probe makes | `gpb_run` |
| 3 | CX GDSC on with the 0x9168 hw_ctrl poll, `gpu_cc_ahb_clk`, `gpu_cc_hlos1_vote_gpu_smmu_clk` | `gpb_run` |
| 4 | the GMU's own SMMU context: bank 1, ASID 1, slot 2, stream 5 | `gmuContext` |
| 5 | GMU clock-tree read; AOP command DB parsed into HFI tables (ACD and IFPC off) | `gmuPrerequisites` |
| 6 | GPLL0 GPU votes, gpucc PLL0/PLL1, hub 200 MHz, GMU 260 MHz, the GMU branches | `gpb_gmu_clocks_on` |
| 7 | GMU cold start: RSC/PDC, `gmu_gen70900.bin` load and readback, CM3 release, HFI startup | `gmuColdStart` |
| 8 | HFI perf vote plus OOB GPU_SET, which makes the GMU power GX | `gpuOn` |
| 9 | GPU SMMU bank 0/ASID 2 (streams 0 and 1), SQE copy, `hw_init`, ring 0, CP_INIT, one CP_MEM_WRITE | `GpuCommand.cpp` |
| 10 | zap shader through TrustZone SCM PAS, then CP_SET_SECURE_MODE 0 (`nx769j-gpu-zap=0` skips) | `zapAndSecure` |
| 11 | `NativeAdrenoPublish` service plus `IOAcceleratorES`/`AGXAccelerator` | `GpuPublish.cpp` |

Stage codes print as `NX769J GPU stage <hex>` before each step that can hang: 0x10/0x11 power,
0x40+n GMU context, 0x51/0x52 clocks and cmd-db, 0x61 clock bring-up, 0x71/0x72 cold start,
0x81..0x83 GX, 0x90..0xb7 command processor, 0xa0..0xa4 zap, 0xc0..0xc2 publish, and 0xf4..0xfc for a
clean stop or failure at each gate.

### 1.2 What compiles and runs on every boot

Compiling is unconditional: the archive is a link input of every kernel build, so all 37 objects and
the generated firmware arrays are in the image whether or not the GPU is touched. Running is not.
[nx769j-probes.patch](patches/xnu/nx769j-probes.patch#L18-L31) calls `nx769j_gpu_start()` once from
`bsd_init`; it parses the boot argument, returns immediately when the argument is 0 or absent, and
otherwise starts a kernel thread that sleeps 8 s and walks the ladder
([GpuPower.cpp](package/gpu/GpuPower.cpp#L522-L537)). With no boot argument the default boot pays one
call and one `PE_parse_boot_argn`: no MMIO, no thread. The 15 s heartbeat calls
`nx769j_gpu_report()`, which is likewise a no-op without a mode, and only from stage 0xfc adds
`publishReport()` and `execReport()` ([GpuPower.cpp](package/gpu/GpuPower.cpp#L539-L559)).

### 1.3 What is gated off

- [nx769j_defconfig](configs/nx769j_defconfig#L50-L54) sets `CONFIG_XNU_NATIVE_ADRENO=n`, overriding
  the y that `soc:configs/sm8550.config` sets, so the catalog GPU driver does not probe.
- `&gpu`, `&gmu` and `&gpu_smmu` stay disabled in `dts/nx769j.dts`; `package/gpu` maps the windows
  itself ([GpuPowerBoard.h](package/gpu/GpuPowerBoard.h#L16-L27)).
- No `Adreno740`, `AdrenoFirmware`, `ArmSmmu4K`, `AdrenoPM4` or `Sm8550Platform` component is
  selected ([board.toml](board.toml#L34-L60)); those sources are compiled by path from a private copy of
  Adreno740 at `c6cb924f` with [patches/drivers/Adreno740](patches/drivers/Adreno740) applied to the copy.
- `AdrenoMetal` is not selected: the catalog frontend targets the iPadOS 17 GPU ABI and this profile is
  iOS 16.5 ([board.toml](board.toml#L41-L42)).
- Inputs that are not committed: `.cache/adreno-source` (Linux v6.16 files by hash),
  `.cache/gpu-firmware` (`gmu_gen70900.bin`, `gen70900_sqe.fw`, `gen70900_zap.mbn` from the stock
  `vendor_a` partition; the ZAP is signed by ZTE Signing CA) and `.cache/gpu-user` (the iOS 16
  userland built on a Mac). See
  [nx769j-adreno-inputs.json](scripts/data/nx769j-adreno-inputs.json#L19-L44); the ZAP/GMU firmware is
  still listed as not collected in [proprietary-files.txt](proprietary-files.txt#L35-L37).

The user path is built outside this repository: [build-nx769j-metal.sh](scripts/build-nx769j-metal.sh)
produces `NativeAdrenoMetal.bundle` (NativeMetal `c6d29ca` with data-a-live's iOS 16 adaptation plus
the metal2vulkan `720ef1ce` static library), `libvulkan_freedreno.dylib` (Turnip), `vktest` and
`mtltest`; [make-nx769j-gpu-addon.py](scripts/make-nx769j-gpu-addon.py) packs them into the NGPUADD2
addon and appends their CDHashes to the owner trust bundle.

## 2. What the target needs

The chain the documentation site names is Metal, AdrenoMetal, metal2vulkan, Turnip, the Darwin KMD,
Adreno740, then the GPU; on this board the last link is A750 (gen7_9_1, chip 0x43051401). Each link
needs something the kernel side must supply:

| Link | What it is here | What this board's kernel must supply |
| --- | --- | --- |
| Metal (iOS 16.5 frontend) | shipped userland; discovery does `IOServiceMatching("IOAcceleratorES")`, then `MetalPluginName` to `/System/Library/Extensions/<name>.bundle`, then `MetalPluginClassName` | a registered service whose class is `IOAcceleratorES`; the two plugin properties; the bundle visible under `/System/Library/Extensions`; MACF permission for the render server's open; AMFI trust for the bundle |
| AdrenoMetal | `NativeAdrenoMetal.bundle`, `NSPrincipalClass NativeAdrenoMetalDevice` | a user client serving the version-2 `NativeAdrenoABI` device client (type 0x4147), one GPU address space per connection, submit/fence/BO-map verbs |
| metal2vulkan | AIR to SPIR-V bridge inside the plugin | nothing at run time beyond a writable cache directory; it rides the plugin's device |
| Turnip | `libvulkan_freedreno.dylib` next to the plugin | the Darwin KMD user client plus device info: chip 0x43051401, 3 MiB GMEM at 16 MiB, UCHE trap base, UBWC 4.0 with highest bank bit 16, swizzle 2/3, eight-channel macrotiles; a CP timestamp counter for calibration |
| Darwin KMD (NativeAdreno*) | Adreno740's kernel classes: SMMU contexts, ring, submit, timer, memory, VM | SMMU bank 0/ASID 2 with streams 0 and 1, plus the GMU's bank 1/ASID 1 stream 5; a 32 KiB ring with memptrs and the BV rptr shadow; the 85360-byte A750 SQE (`GpuSqeBytes 0x16000` via the patch); the 4192 KiB preempt record; MMU-500 ACTLR and TLB handling; a live GMU/GPU power state |
| Adreno740 | the A740 hardware interface, compiled from the catalog into this archive | the A750 branches already in `hw_init`: global clock gating with the P2S handshake, `RB_CMP_DBG_ECO_CNTL` bit 19, `TPL1_DBG_ECO_CNTL1` 0xc0700, 3 MiB GMEM |
| A750 (gen7_9_1) | the SoC's own GPU | a correct CCU/cache configuration and the GMU HFI startup state the vendor firmware would have set; section 3 is about this |

Two board facts constrain the chain. The OS profile lists `IOGPUFamily` only as an ABI tag
([profile.toml](os-profiles/ios-16.5-20F66/profile.toml#L29)), and the 16.5 kernelcache has no
`IOGPUFamily` class, so the accelerator half of the boundary must be defined by this kernel
(section 4). And the GPU is reached from a kernel thread rather than a driver probe, because this
board's UEFI carries none of the vendor clock, RPMh or SCM drivers the handoff path depends on: of the
47 DXE entries this port pins, only `DisplayDxe` is display related and none brings the GPU up
([proprietary-files.txt](proprietary-files.txt#L60-L74)). The same absence is why there is no local
vendor reference for the GPU register state, and why section 3 compares against houji instead.

## 3. The A750 graphics-draw hang

### 3.1 Recorded symptom

`vktest` part 5, a 64x64 triangle render target copied back, submits successfully; the ring accepts
the work and `vkWaitForFences` times out. At the wedge `execReport` printed
`RBBM_STATUS 00800005` with the GPU reported busy, and the ring at `CP_RB_RPTR` holds the submit
epilogue: a Type-4 register write, `CP_THREAD_CONTROL`, and `CP_EVENT_WRITE7` event 0x18, the colour
cache (CCU) flush. Image clear (part 3) and compute (part 4) complete with 0 of 4096 words wrong. Part
2, buffer fill and update, fences correctly but reads back the wrong pattern; that is a separate data
or coherence problem, not the hang.

Two records of the same run disagree on one word, and settling it is the first measurement.
[README.md](package/gpu/README.md#L63-L68) calls out "cp-int bit 0". The `execReport` line prints
`cp-int %05x` and its own comment defines bit 0 of `CP_INTERRUPT_STATUS` as the opcode-error bit,
with bit 1 ucode error, bit 2 hardware fault and bit 3 register protection
([GpuCommand.cpp](package/gpu/GpuCommand.cpp#L364-L385)); the reference evidence row for the same run
prints `cp-int 1`. Either the CP reported an opcode error at the flush packet, or a sticky bit from an
earlier submit is still latched. To measure: print the full 32-bit word and `CP_SQE_STAT_DATA` before
and after the failing submit.

### 3.2 What the README already ruled out

The elimination ran against houji (same SM8650, same Adreno 750, which reaches GPU composition through
a vendor UEFI handoff):

| Lead | Test | Result |
| --- | --- | --- |
| Clock gating | `nx769j-gpu-nocgc=1` | every submit hangs, including the clear and compute that otherwise pass; the A750 global clock-gating path is required, not the cause |
| GBIF bus interface | write `GBIF_QSB_SIDE` or `GBIF_CX_CONFIG` from the kernel | wedges the bus; GBIF belongs to the firmware and GMU |
| Missing `hw_init` registers | compare with houji `GpuGen7Table.h` | every shared register matches |
| Ring submit epilogue | diff `NativeAdrenoRing` | `CCU_INVALIDATE_DEPTH`/`COLOR` fence sequence byte-identical to houji's |
| Memory-path clocks | read the GCC branches | `gcc_gpu_memnoc_gfx` and `gcc_ddrss_gpu_axi` both voted on |
| GPU voltage and frequency | vote the highest OPP | part 5 still hangs |

The last row cannot be reproduced from this checkout. `nx769j-gpu-perf` appears only in that table.
The sources parse exactly four boot arguments, `nx769j-gpu`, `nx769j-gpu-zap`, `nx769j-quiet` and
`nx769j-gpu-nocgc`, and `gpuOn()` hardcodes `ShengGmuPerfVote(1, &bw)`, the lowest OPP
([GpuPower.cpp](package/gpu/GpuPower.cpp#L402-L447)). Either the argument lived in an uncommitted build
or the row is a note rather than a measurement; either way the row is to measure.

What the elimination does not cover: the CP-side opcode stream is inspected only as eight dwords around
`rptr`; no CCU or cache configuration register is compared, only the fence epilogue packets; and the
GMU HFI startup votes (ACD, IFPC, OPP and bandwidth) have never been diffed, which is the hypothesis the
README closes on.

### 3.3 Measurement plan

Order matters. Each step is read-only or one small userland change, and either kills a hypothesis or
produces the input of the next. Register offsets resolve from the pinned `a6xx.xml`
([hash](scripts/data/nx769j-adreno-inputs.json#L14)), never from memory; `gpuRead`, `gpuWrite` and
`gmuWrite` already take dword offsets of that file. Values are recorded, not assumed.

**M1, freeze the failing packet stream.** Dump the whole submitted IB rather than eight dwords: the ring
range covering one client submit, every `CP_INDIRECT_BUFFER` target it references, and the epilogue.
Produce a packet listing of opcode, dword count and payload address for one hang. Evidence: the exact
sequence that wedges, without which every later reading is ambiguous. Pass when the listing is byte
identical across two boots.

The heartbeat's ring line carries sixteen words around the read pointer
(`NX769J GPU ring@rrrr window 16: …`), and
`scripts/nx769j-capture-report.py` decodes every type 7 header in that window
against the opcode `CP_SQE_STAT_DATA` reported. An opcode error stops the CP at
the packet it could not decode, so the packet is in the capture once the window
covers it: the header names the opcode and its payload count says how much of the
stream the next run has to keep. A capture without a type 7 header in the window
is reported as such rather than as an absent packet.

The exec line also records the mask pair that turns those words into an
attribution: `intmask` is `RBBM_INT_0_MASK` (0x00038) as the hardware holds it
and `ifh` is `RBBM_INTERFACE_HANG_INT_CNTL` (0x0001f).
`scripts/nx769j-gpu-regs.py` names every asserted bit from the pinned a6xx
register description, intersects the status with the mask, and separates "the
command processor objected" from "the hang detector fired" - two failures that
the raw words otherwise look alike.

The window around the stop point is printed as `NX769J GPU ring base <addr>
words 32:`, four words before the read pointer and twenty-seven after it, and
the base is printed because a decoder that has to assume an offset aligns the
stream wrongly. The port also prints the one header it builds itself,
`NX769J GPU pm4 header <header> word <payload>` (CP_SET_SECURE_MODE with a
one-word payload), and `scripts/nx769j-capture-report.py` takes the opcode and
count field positions from that line instead of from memory, marks the word at
the read pointer, and names the packet the CP refused.

The capture report walks the window the way the CP does, one header and its
declared payload at a time, so the reading separates three outcomes that look
alike in a register dump: a packet whose count runs past the window (truncated),
a payload word where the next header was due (the stream lost alignment earlier),
and a window whose leading and trailing zeros are simply unused ring space. Only
the second is a decode fault, and it names the word that broke the walk.

**Packing the image: --root-kernel-sha256 is the Data kernel's own hash.** The
builder compares it with sha256 of the file passed as --lockscreen-kernel and
rejects the pair with 'Unexpected Data kernel' when they differ. Taking the value
from the kernel build log instead of from the file is the mistake worth recording:
it packs nothing and the error names the wrong side.

```
kernel   d5d2205a6bcc37b4d2a04457c9706349186637e58296cf7e32a444a8d9e1aa57
trace    2d33bd1fdfb23b828b744ddabe325cd7f71ceb964eddb784d5681a631b855cd4
image    a89ead38cc75521b16e356841cd41b45803957e1fa195909bc6059de66a7cde1
```

The image carries the seventeenth power-up register, the four GBIF QSB sides and the
ring window, so one capture answers all three: 'pwrup list: 17 registers', a
non-zero 'cp ring: base', and where the CP stopped.

**The interrupt decoder had the wrong protection bit.** CP_INTERRUPT_STATUS 0x823
names bit 4 as CP_REGISTER_PROTECTION_ERROR; the report decoded bit 3, which the
pinned bitset leaves unassigned, so a real protection error would have been reported
as nothing and an unused bit would have been reported as one. The table now follows
the bitset and covers 0, 1, 2, 4, 5, 6 and 7.

The recorded stop decodes as

```
RBBM_STATUS 00000003 INT 00000001 cp-int 00005 -> opcode error, hardware fault
  offending opcode 00000067 (CP_SQE_STAT_DATA)
  CP_PROTECT_STATUS 00000824 is not this stop: the protection bit is clear
  ring rptr 120 wptr 140 (32 words pending) shadow 00000000 fence 00000001 smmu-fsr 00000000
```

The third line matters: CP_PROTECT_STATUS reads 00000824 and bit 4 is clear, so that
value is stale and does not describe this stop. Two bits are set at once, opcode and
hardware fault, and the offending opcode is 0x67, the same 0x67 the ring walk names
at the read pointer, so the two readings corroborate each other.

**The power-up list was one register short.** The CP restores the list handed to
`CP_ME_INIT` across every context switch. The pinned catalog lists seventeen
registers for a7xx; the port shipped sixteen, because the derivation keeps
A6XX-prefixed entries and `REG_A7XX_GRAS_NC_MODE_CNTL` carries the other prefix.
The port now appends it and prints `pwrup list: 17 registers`, and
`scripts/nx769j-pwrup-list.py` prints both counts plus the a7xx-only name, so the
next capture shows whether the seventeenth entry survives `CP_ME_INIT`.

**Seven constants, one authority each.** A wrong value in `hw_init` is silent: the
GPU accepts it and misbehaves later. Each of these has an authority in the pinned
tree, and `scripts/nx769j-gpu-const.py` compares them:

```
cache_ways  0x0000800000 0x0000800000 agree    UCHE_CACHE_WAYS BIT(23)
gbif_gx     0x00010240e0 0x00010240e0 agree    UCHE_GBIF_GX_CONFIG, a7xx
gbif_qos    0x0002120212 0x0002120212 agree    RBBM_GBIF_CLIENT_QOS_CNTL, a7xx
gbif_side   0x0000071620 0x0000071620 agree    GBIF_QSB_SIDE0..3
range_min   0x0001000000 0x0001000000 agree    gmem_range_min, a740 family SZ_16M
trap        0x1fffffffff000 0x1fffffffff000 agree  adreno_gpu->uche_trap_base
range_max   0x00012fffff 0x00012fffff agree     16 MiB + 3 MiB - 1
constants compared: 7, differ: 0
```

The last row is derived rather than literal on both sides: the catalog entry whose
chip id the board reports (`0x43051401`) has `.gmem = 3 * SZ_1M`, so the range max
is that min plus 3 MiB minus one. The check exits non-zero when a kernel pin moves
any of the seven, which is the failure mode worth catching before a boot.

**The 736 is self-declared, and the cache cannot settle it by scanning.** The
number comes from the component's own reconstruction: its header declares
class IOGPU slot by slot and then asserts sizeof(IOGPU) == 736 against that
declaration. Measuring Apple's class instead needs the metaclass, and three facts
bound that route: the kernelcache is 50888704 bytes of thin arm64e Mach-O with 25
load commands; the only NUL-terminated "IOGPU" strings are tails of
com.apple.iokit.IOGPUFamily; and absolute 8-byte pointers to them number zero.

A byte scan cannot follow an arm64e reference: prelinked text reaches a string
through an adrp/add pair, so there is no pointer to find. The metaclass is reachable
at runtime (getMetaClassWithName is public at OSMetaClass.h line 1105), but reading
classSize needs an accessor and XNU has none: it is a plain member at line 1057.

**The accessor attempt, and why it is not in the series.** A one-line
getClassSize() patch dry-ran clean against the feed tree at
libkern/libkern/c++/OSMetaClass.h, the port logged "iogpu extent <n> expect 736",
and the build failed twice: first because OSSymbol::withCString returns a const
pointer, then because the same patch reached both the XNU work copy and the exported
headers, so the accessor was defined twice. Patch and series entry are reverted; the
port keeps a comment naming the question. The next attempt should make the accessor
idempotent with an ifndef and apply it through the series alone.

**The GBIF QSB sides were never started.** The a7xx `hw_init` writes
`GBIF_QSB_SIDE0..3` to `0x00071620` before the GBIF client QOS value; the port
wrote the QOS alone. Both are now written in that order, so the four sides reach
the state the firmware-side handshake expects.

The method is worth keeping, so it is now a check:
`scripts/nx769j-hwinit-audit.py` parses the pinned `hw_init` — 86 register
writes — and compares the names with `package/gpu`. It understands two things a
plain name diff gets wrong: a negated generation test selects the generations that
are *not* a7xx, and the function ends at the first brace in column 0. Every write
that is absent still has a reason recorded in the script, and the run ends with

```
hw_init writes parsed: 86
absent from package/gpu: 44, reviewed: 44, unexplained: 0
```

so a kernel pin that introduces a new a7xx write fails the check instead of
waiting to be noticed.

Three of those absences are ring registers, and the disposition "written by the ring
attach" was a claim until now. The component source settles it:
`NativeAdrenoRing::program()` writes `RingBase`, `RingControl`, `RingRptrAddress`,
`RingWptr` and `RingScratch` — `0x0800`, `0x0802`, `0x0804`, `0x0803` and the
scratch pair — then reads back the read pointer the CP reports and starts from it.
`RingControl` is `ilog2(ring_bytes/8)` in BUFSZ with `ilog2(RingBlockBytes/8)` in
BLKSZ, and `RingRptrAddress` points at the cache page the board passes in.

That also retires a hypothesis from an earlier round: the board does not leave
`CP_RB_BASE` at zero. The open question is not whether the code writes it but
whether the attach ran, and the capture answers that with one line.

The one register the board writes itself is `CP_BV_RB_RPTR_ADDR`, at `+8` of the
same page the component gives `CP_RB_RPTR_ADDR`. Linux keeps both in ring 0's
memstore instead, so the layout is the same idea with a different page owner, and
`+8` is the only slot left after the read pointer. Passing `--also` scans another tree, which is how the
component's own writes are accounted for:

```
absent with out/adreno740-full: 39
written by their implementation: 4, only named in their headers: 1
```

Those four are `CP_RB_BASE`, `CP_RB_CNTL` (written twice in the kernel list) and
`CP_RB_RPTR_ADDR`, all programmed by the component's ring attach through its
`RingBase`/`RingControl` offsets. The single header-only name is
`RBBM_SECVID_TRUST_CNTL`: a constant definition is not a write, so that one stays
dispositioned to the zap path rather than counted as covered. The reviewed absences are the ones a hand pass already
dispositioned: `CP_RB_BASE`/`CP_RB_CNTL`/`CP_RB_RPTR_ADDR` are written by the ring
attach, `RBBM_SECVID_TRUST_CNTL` belongs to the zap path the port replaces with
APRIV, and `CP_ROQ_THRESHOLDS_*` and `CP_MEM_POOL_SIZE` are skipped for a7xx by
their own branch.

**The UBWC values are recomputed, not remembered.** Six registers are written from
`a6xx_set_ubwc_config()`, and every field in them comes from the a740 branch of
`a6xx_calc_ubwc_config()`: highest bank bit 16, `amsbc` 1, `rgb565_predicator`
1, `uavflagprd_inv` 2, `macrotile_mode` 1, with `min_acc_len` 0 and `ubwc_swizzle`
0x6 left at their defaults. That gives

```
RB_NC_MODE_CNTL   0x816      SP_NC_MODE_CNTL   0x26     TPL1_NC_MODE_CNTL 0x6
GRAS_NC_MODE_CNTL 0x60       UCHE_MODE_CNTL    0x600000 RBBM_NC_MODE_CNTL  0x1
```

and `scripts/nx769j-ubwc-check.py` derives those six values from the fields and
evaluates the shift expressions the port actually contains, so a transposed field
fails the gate instead of surfacing as a tiled-texture fault on hardware. All six
match; the check is part of the gate now (8 checks).

**The map's variants attribute is not a removal list.** Chasing the BV ring I read
`variants="A7XX-"` on `CP_BV_RB_RPTR_ADDR` as "not on A7xx" and started replacing
the two `CP_BV_*` writes. That reading is wrong: the dash means *A7XX and later*,
and the map records no removals at all — `CP_ROQ_THRESHOLDS_1` and
`UCHE_FILTER_CNTL` carry no attribute even though the driver skips both for a7xx.
So the six A7XX-suffixed constants the port uses, `GRAS_NC_MODE_CNTL`,
`CP_BV_RB_RPTR_ADDR`, `CP_BV_APRIV_CNTL`, `CP_APERTURE_CNTL_HOST`,
`CP_LPAC_APRIV_CNTL` and `RBBM_GBIF_HALT`, are the a7xx-and-later offsets and are
what Linux writes under its `REG_A7XX_*` names. The authority on which register a
generation has stays the driver's branches, not the map.

What the map can prove is that a name exists at all, so
`scripts/nx769j-reg-map-check.py` does that: every `A740_*` constant the port uses
has to appear in the pinned `a6xx.xml` or `a6xx_gmu.xml`. It reads 51 constants,
51 mapped, 0 unmapped — after teaching it that `<array>` defines registers too
(`CP_PROTECT`) and that the GMU clock-gating registers live in the second map.

**The next capture answers all three questions.** One boot costs a power cycle, so
the questions the last three rounds raised are answered from the same capture
instead of one per round:
`scripts/nx769j-milestone.py` now also reads `pwrup list: N registers` (PASS at
17, FAIL at the old 16) and `cp ring: base …` (FAIL when the base reads zero,
which would mean the commands go to a ring the CP never attached). The ring line
needs a readback, because the base and control registers are written by the ring
attach and the port cannot see that write from its own code; `hw_init` now reads
`CP_RB_BASE`/`CP_RB_CNTL` (map offsets `0x0800`/`0x0802`) right after `CP_SQE_CNTL`
and prints both.

Packing caveat: the packer's `--root-kernel-sha256` has to match the kernel it is
handing to `--lockscreen-kernel`, otherwise it refuses with `Unexpected Data
kernel`. Two packs were lost to a stale hash before that was written down.

**Why the Metal frontend is not selected yet, in numbers.** `board.toml` omits
`AdrenoMetal` because the catalog entry declares two ABIs,
`ipados-17.7.11-21H461` and `macos-27.3-26C5035r`, and this board runs
`ios-16.5-20F66`. That claim is now checkable rather than remembered: the 16.5
kernelcache carries 79 `IOGPU*` class names, `scripts/data/nx769j-iogpu-abi.json`
records them with the cache hash, and `scripts/nx769j-iogpu-abi.py` prints the
surface next to the declared ABIs and the profile's own `IOGPUFamily` claim. The
frontend therefore needs a 16.5 binding before this board can select it.

The binding is narrower than a class list, because the frontend does not open a
user client by name at all. `NativeIOGPUProviderProbe` subclasses the kernel's own
`IOGPU` class and re-declares its vtable, so what it requires of the running kernel
is three numbers and a set of slots:

```
IOGPU extent 736 = base 136 + private state 600
slots 168..214 (47 declared), required: 170, 174, 189, 192, 195, 196, 197, 200, 202, 205
kernel names the path needs, present in the 16.5 cache: IOGPU, IOGPUFamily,
  IOGPUDevice, IOGPUDeviceUserClient, IOGPUDeviceUserClientPrivate
```

The ten required slots are the pure-virtual ones: those are the calls the probe
captures with their register frame rather than implementing. Everything else in
168..214 is bound to the original entry address. `scripts/nx769j-adrenometal-abi.py`
prints these numbers and, given the component sources, re-derives them from the
headers — the first run of that re-derivation disagreed with the record on the
slot count and on `abiSlot170`, because the return type of that slot is
`IOMemoryDescriptor *` and the pattern assumed one token. The record was right and
the parser was fixed, which is why the record is worth keeping as data.

So the 16.5 question is not "does the cache have the class" — it does — but "is the
16.5 `IOGPU` extent 736, and do those tail slots carry the same meaning".

`scripts/nx769j-iogpu-measure.py --kernelcache …` answers how far the cache goes:

```
image 50888704 bytes, 16 segment(s)
  __PRELINK_TEXT   vm 0xfffffff004dd0000 size 0x7c4000 file 0x978000
  __PRELINK_DATA   vm 0xfffffff007a04000 size 0x1b4000 file 0x2bac000
  __PLK_TEXT_EXEC  vm 0xfffffff005594000 size 0x16cc000 file 0x113c000
  __PLK_DATA_CONST vm 0xfffffff006c60000 size 0x3a4000 file 0x2808000
standalone b'IOGPU\x00' strings: 1
  file 0x10f5eeb vm 0xfffffff00554deeb refs 0
no absolute reference: prelinked arm64e reaches strings through adrp/add, so the
  metaclass is not reachable by a byte scan
```

One standalone class name, zero absolute pointers to it. That zero is the finding:
the string reference is an `adrp`/`add` pair, so following the name to the metaclass
needs a disassembler, and the port does not carry one. The prelinked kext that owns
the class is `com.apple.iokit.IOGPUFamily`, and its data lives in
`__PLK_DATA_CONST`, which is the region a disassembler would have to walk. Until
then the extent stays a runtime question, and the runtime answer is one capture
away: `sizeof` is compiled in, so a mismatched kernel shows up as a fault on the
first vtable call rather than as a silent wrong number. Until then SpringBoard composites through the framebuffer, and the Adreno 750
bring-up ladder in this document is what has to work first anyway.

**A refused CP_INIT is its own verdict.** `cp init: refused <status>` means no
command stream started, which is a different failure from a stream that started
and stopped. The verdict table checks that line before it reads the ring, so a
future capture names the refusal instead of reporting an empty window.

**Rehearsing the capture.** With the phone unreachable, the reading side still has
to be trustworthy, so `scripts/nx769j-rehearse.py` builds a full console transcript
and requires every milestone to pass, then mutates it three ways and requires each
failure to land on its own milestone and nowhere else:

```
cp init: refused e00002bc   -> gpu stream FAIL, everything else unaffected
pwrup list: 16 registers    -> gpu power-up list FAIL, gpu stream still PASS
cp ring: base 00000000      -> gpu ring base FAIL, stream still PASS
```

`--kernel` checks the other direction: the six format strings the analysis depends
on have to exist in the built binary, so renaming a log line in `package/` fails a
check instead of quietly emptying a verdict on the next power-on.

```
contract pairs: 6, present: 6
```

**"Offending opcode" needed a selector, and the decoder invented one.** The
capture line carries `CP_SQE_STAT_DATA`, and that register only holds the offending
opcode while `CP_SQE_STAT_ADDR` is 1. The port wrote the selector but never read it
back, and the decoder printed the word as "offending opcode 00000067
(CP_SQE_STAT_DATA)" no matter what — a label that would have confirmed itself on any
capture, including one taken with the selector at 0. The line now carries `stat %x`
next to `opcode %08x`, and the decoder says one of three things:

  stat 1          offending opcode 00000067 (CP_SQE_STAT_DATA with selector 1)
  stat 0 or other SQE stat word 00000067 with selector 0, not 1: the word is not
                  the offending opcode
  no stat field   SQE stat word 00000067: the capture carries no selector, so the
                  word is not proven to be the offending opcode

The third case is what every capture taken before this change says, which is the
honest reading of those boots: the number was never confirmed.

**What a stop is called.** `CP_INTERRUPT_STATUS` names the failure, so the names are
checked against the pinned `a6xx.xml` instead of remembered: 17 bits, all agreed,
0 missing, 0 extra, and bit 3 unnamed because the XML assigns nothing there.
Two of the corrections matter for this board. Bits 8..12 repeat the five classes
for LPAC and 13..17 for BV, and BV is the ring the port submits through, so a BV
stop used to fall through to the fallback text. That fallback said `no bit set`,
which asserts the status word was zero when it was not; it now prints
`unnamed bit(s) 00008` style masks, and the case has its own selftest fixture.

**The ring readback had never been looked at.** `GpuCommand.cpp` prints
`cp ring: base %08x cntl %08x` from real reads of 0x0800/0x0802, so the line is
evidence rather than assumption. The decoder that consumed it was not: the milestone
fixture carried `cntl 00140000`, and under the component's own formula
(`ilog2(bytes/8) | ilog2(32/8) << 8`, ring 8 KiB..1 MiB) that reads as an
8-byte ring with an 8-byte block. No capture ever produced that value; it was a
placeholder that no run could contradict.

The report now decodes the line into bytes and block size and says when the size
cannot be read at face value, and the fixture is the value the formula gives for an
8 KiB ring: `0000020a` (8192 B, block 32 B).

The encoding is settled by two sibling ports rather than by the macro this checkout
does not pin. `3rds/nx789j-hakios-ios26` writes `G8_CP_RB_CNTL = 12 | 2 << 8`
with the comment `MSM_GPU_RB_CNTL_DEFAULT: 2^12 quad words, blocks of 32 bytes`, and
`redwood_adreno.c` writes `12 | 2 << 8 | 1 << 27` for a larger ring, so the
low six bits are `ilog2(bytes/8)` and bits 8..13 are `ilog2(block/8)`. That makes
`0000020c` a 32 KiB ring with 32-byte blocks and confirms the component, which
computes the same thing for whatever size this board allocates.

The sibling difference worth keeping is bit 27, `do not copy the read position to
memory`: redwood sets it, the nx789j port and the component do not. Linux clears
it only where APRIV is available, and this port writes `CP_BV_APRIV_CNTL`, so a clear
bit 27 is the consistent choice. It also gives `shadow 00000000` a meaning: with the
bit clear the CP maintains the read pointer shadow, so a zero shadow says it never
consumed a packet, which is what a stop on the first submission looks like.

**The other half of the stop.** `RBBM_STATUS` says what the blocks were doing when
the CP stopped, and every capture carries it twice over: once at each step boundary
and once in the exec line. It was never decoded. Bits 0 and 1 are the two AHB
masters and bit 2 is the CP core, so the `00000003` this board reports reads as
both AHB masters waiting with the CP core idle - a transaction in flight, not the CP
computing. That is a different failure from an opcode the CP rejected, and the report
now says which of the two it is looking at instead of printing the bare word.

Still a step behind, deliberately: the assertion is about what the bits mean, not
about why a transaction is stuck. Naming that needs the address the CP was reaching
for, which no register in the capture carries.

**Where the microcode goes.** If the CP core is idle while its AHB masters wait, the
first question is whether it was ever pointed at microcode. `hw_init` writes
`CP_SQE_INSTR_BASE` and the buffer under it is filled from `gen70900_sqe.fw` with
the first dword skipped, word by word verified on the copy - but no capture carried
either the base or the content, so neither could be checked after the fact.

Both are printed now: `sqe` in the exec line and a `sqe image:` line with the
buffer's first word. The report separates the three cases - a zero base, a zero first
word, and a base with content - because they fail differently: a zero base means the
CP was never pointed anywhere, a zero word means the copy did not land, and a base
with content leaves the fault elsewhere.

**The power-up list is complete, and the check was not.** buildPwrupA750() writes sixteen offsets from the component and appends REG_A7XX_GRAS_NC_MODE_CNTL seventeenth; the count comparison saw the header and not the builder, so it reported a one-entry difference for as long as the append existed. Resolved through the register XML the two sides hold the same seventeen offsets. The constant that supplies the seventeenth is defined only in the component headers, #define A740_GRAS_NC_MODE_CNTL 0x08602, which is the pinned offset at position thirteen; the builder writes it last instead. A sequence of independent register restores does not depend on their order, so the difference is a reading aid, not a defect, and it is now printed as such rather than as a gap.

**One protect entry too many.** `a730_protect_regs[]` has 48 entries and
`a6xx_set_cp_protect` writes only the first 47: the last one is the span that
CP_PROTECT_CNTL bit 3 stretches to the end of the register space, so writing it as a
bounded range moves the infinite span. Positions 45 and 46 are zero on purpose -
the catalog says so - and the shipped table carries neither, correctly.

It also carried position 47. Writing that makes 0x1f8c0 the start of the infinite
span instead of 0x1f8a3, and leaves everything between them unprotected where the
catalog protects it. The kernel now skips any entry at or past the span, with the
count pinned as 48 and the reason written beside it.

This does not explain a stalled CP: protection that is too weak does not stop
anything. It is recorded because it is a difference from the catalog that a
comparison can prove, and because the next reader of that table deserves to know
which entry is the span.

**What the aperture actually selects.** CP_APERTURE_CNTL_HOST is a bitset in the pinned
XML, so the sequence can be read instead of guessed. Its PIPE field sits at bits 12..13 and
the port writes pipe << 12, which is that field; the enum names 0 A7XX_PIPE_NONE, 1 BR, 2 BV
and 3 LPAC. Decoding the loop bound rather than the write itself gives the coverage: the port
selects NONE, BR and BV, and never LPAC.

Two of those facts settle something and one does not. The encoding is right, which retires
the suspicion that the write targets a wrong field. LPAC is not selected, which is a note
rather than a defect while nothing queues work on that pipe. And the XML marks no register as
apertured at all, so it cannot say whether the GRAS_NC_MODE_CNTL written after each selection
lands per pipe - that needs a boot, and a check that guessed either way would be inventing a
result.

**Numbers in prose get checked too.** A round asserted that the ring was handed a null
fence hook, from the shape of the constructor rather than from the line, and wrote it into
this file. The line passes nubFenceStatus. Prose that states an address is now checked
against the pinned register files, which is where the claim can be settled without a boot.

It is narrow on purpose: it reads name-and-address pairs, because that is the kind of claim
that was wrong. Two survive in these documents and both agree.

Getting there took three corrections, all of them the check reading its own subject wrong: it
read a table of register *values* as a table of addresses, it searched one XML file for a GMU
register that lives in another, and it compared a GPU-numbered offset (0x23b13) against the
GMU-local one (0x9313) without knowing the 0x6a000 / 4 delta between them. Each of the first
two would have produced a documentation edit that made a correct number wrong.

**## What the missing bundle is made of

The sibling port patches the bundle into existence, so its patch headers name every file
the bundle is built from: an entry object, four frontend headers, thirteen files of the
Rust bridge, a worker scheduling pair and a shader. Against that list this repository has
none of the twenty-two:

```
0 of 22 file(s) present
Info.plist: absent, and a bundle needs one
```

So the fifth item is not a matter of starting the command processor and watching Metal
appear. The plugin is a port of its own, and until some of it exists a capture can only
show the kernel publishing a name that nothing loads.

The first count said one of twenty-two, because our own package/gpu/README.md has the
same name as the sibling README and matched by name alone. The search root is now the one
directory a bundle would live in, and the count is zero.

## The chain to a GPU plugin breaks in the payload

Metal discovery asks the accelerator service for a plugin name and loads the bundle
that name. The kernel side is complete: the source sets MetalPluginName to
NativeAdrenoMetal and MetalPluginClassName to NativeAdrenoMetalDevice, and the packed
kernel carries both strings. The installed payload carries no bundle whose name holds
either.

```
source names a plugin            PASS  NativeAdrenoMetal
source names a class             PASS  NativeAdrenoMetalDevice
kernel carries both strings      PASS  both present
payload carries the plugin       FAIL  no bundle whose name carries NativeAdrenoMetal
```

So the fifth item needs the plugin installed as well as the command processor started,
and the console cannot report the difference: a kernel that publishes a name for a bundle
that is not there looks exactly like one whose bundle failed to load.

The first reading of this audit was wrong in a way worth keeping: it paired the property
key with the bytes that followed it in the kernel binary and reported the plugin name as
NativeAdrenoGpu, which is the neighbouring symbol. A string table stores strings in
whatever order the linker liked, so the names are read from the source and the binary is
only asked whether both strings are present.

## A capture cannot tell a missing component from a quiet one

No stored capture carries a keys, gauge or GPU line, and that says nothing about the
phone: an image built before those components existed produces the same silence as one
whose components ran and found nothing to report.

Scripts/nx769j-image-markers.py reads the kernel the image was packed with and prints how
often each component marker appears. The packed trace.macho carries all three: keys once,
the gauge six times because it logs from more than one path, and the GPU ring once.

The check stops at the kernel. An image is compressed, so the same strings are not
searchable inside the packed file, and a miss there would mean the packer rather than a
missing component.

## What the stream row is allowed to call progress

The row used to pass when the capture named the packet the CP refused. That is a good
diagnosis and a bad verdict: the ring had been published and the CP had read none of it.

It now reads the ring pointers first and asks whether the CP ever consumed anything. The
read pointer is taken from the raw capture, not from the decoded section, and the furthest
sample wins, because a later period can read zero once the ring goes quiet after the first
burst.

| capture | verdict |
| --- | --- |
| CP_INIT refused | FAIL, no stream started |
| ring lost alignment | FAIL |
| window too short | PARTIAL |
| rptr or shadow moved | PASS, naming how many of the published words were read |
| rptr zero and a refused packet named | PARTIAL, saying it read none of them |
| rptr zero, no diagnosis | FAIL |

The last capture still says the third line from the bottom, and now says it about the
whole ring rather than about one packet.

A check that cannot fail.** Several defects in the checks themselves looked exactly
like the thing they were checking: a label compared against the wrong spelling, a path
that resolved elsewhere, a set cleared once per file. None of them could be caught by the
check passing, so scripts/nx769j-gate-mutations.py breaks what a check reads and requires
the check to say so.

Seven cases now. Four break a copy of an artefact: a mask bit moved in the
CP init builder, a pipe loop stopped one early, one offset removed from the power-up list,
and a documentation offset made wrong by one. Three write a capture and flip one field,
because the report and the milestone read text rather than files: the fence poll dropped
from a checked write, the microcode buffer made zero under a live base, and a relaxed key
baseline turned into a phantom press. Each capture case asserts the clean reading first,
so the pair pins both directions and a consumer that says the same thing either way is
caught.

All seven are noticed. The harness rejects a mutation whose anchor is missing, because a
swap that silently does nothing would report a check as toothless when the fault was the
mutation.

**A frame is a file, not a log line.** The previous reading said cdc frames had no
evidence because no console carried a NX769J SHOT1 line. The frames are on disk: 35 PNGs
under the capture directories, and their own headers carry the panel size, 1116x2480. A
frame pull is therefore checkable without the log that announced it - the header either
matches the panel or it does not, and frame-001.png holds three distinct colours, which is
what a logo on a flat background looks like rather than a blank fill.

The check now grades two kinds of evidence and prefers the console: a graded console wins,
and only cdc frames falls back to a file because a frame is the deliverable there. That
ordering is deliberate - a console line says a frame was sent, and the file says one arrived.

**Which of the five items a capture actually supports.** The order being brought up has
five items and the record claims two are done, so scripts/nx769j-objective-evidence.py finds
every stored console log, grades each through the milestone verdicts and reports the best
capture per item. Over 40 captures:

| item | standing |
| --- | --- |
| first light | supported by shot/capture/amfi-off/series.console.bin |
| cdc frames | supported by 35 frames at 1116x2480, the panel size |
| side keys | unsupported |
| power gauge | unsupported |
| gpu stream | unsupported |

The first two readings of this check were its own fault and both are worth keeping. It
graded nothing at first because it looked for one marker and these consoles carry several;
then it graded 241 files, because a script that prints a console line and a fixture written
to exercise the report both count when the test is a substring. It now takes a console suffix,
a timestamped line and a marker, and rejects a file named as a fixture.

That leaves cdc frames in the position the project rules already describe: the claim that CDC
pulls frames is plausible and the code is there, but no kept capture shows a frame, so a
capture carrying one is what would support it.

**Every claim points at a file.** porting.toml asks each area for the evidence its level
requires, and an entry whose reference no longer exists is a claim with nothing behind it.
scripts/nx769j-evidence-ledger.py resolves every reference and every capture path named in a
command or a result: 13 areas, 148 entries, 0 unresolved.

It separates two kinds of path on purpose. A capture is kept, so its absence means the claim
lost its evidence; a build output is regenerated per build, and the first run flagged
out/nx769j/ios-16.5-20F66/nx769j/boot/boot.img for being gone, which says nothing about whether
that build ever ran. Only captures are held to existing.

**The audit only ran one way.** Walking the pinned hw_init asks what the port does about
each write the driver makes; it cannot see a register the port writes and the driver never
touches. That direction is a check now, and it reports one register: CP_APERTURE_CNTL_HOST.

The check read the pinned side three ways - plain writes, the wider and read-modify-write
helpers, and the catalog tables - plus a fallback that only asks whether a name appears at
all. It first reported twelve, then four, then three, and every earlier number was the check
reading the wrong shape of write. The last correction was its own: the fallback set was
cleared once per file, so a name found in the first file was forgotten by the last, and two
table-driven clock-gating registers kept appearing as if the driver ignored them.

The remaining register is not the same kind of open question. The port sets it to pipe << 12,
writes that pipe's GRAS_NC_MODE_CNTL, and sets it back to zero, so the register selects which
pipe the following write lands in. The pinned driver never writes it because it programs the
register list from the CP side instead. An absent write in the driver is therefore not
evidence that the port's write is unnecessary - the two reach the same register by different
paths, and only a boot can say whether the per-pipe selection works. Recording it as
"probably does nothing" would have been a conclusion the comparison cannot support.

**A word that was never a verdict.** The report used to print "offending opcode 48" when
CP_SQE_STAT_DATA happened to read 0x48 with selector 1. Linux has the same pair of reads and
calls the result a *possible* opcode, which is the whole difference: 0x48 is also the opcode of
the CP_ME_INIT packet this port submits, so the same word can mean "the CP rejected the packet
that starts it" or nothing at all, and the register cannot tell them apart on its own.

It reads as a hedge and a coincidence now, with both facts printed. That matters more than
the wording: an unhedged label here would have sent the next round hunting a fault in a packet
that had just been compared word for word against the pinned source and found identical.

**The preemption slot is not a mistake.** The power-up page puts all seventeen registers in
preemption_list_len and leaves ifpc_list_len at zero, which looks like the wrong list until
a7xx_patch_pwrup_reglist is read: that is exactly what it writes before a7xx_cp_init.

**Three fields, one reading.** A zero write pointer is a write that did not land or one that
was never made; a zero read pointer is an idle CP or one that was never told. Read apart,
each is half an answer. The report now combines the register pair, the shadow word and the
doorbell counters into one line, and the fixture that exercises every branch prints:

    land: the register holds wptr 40 and the read pointer is still zero - the CP was told and has not read

That sentence is the case the whole investigation had been unable to state: the write landed,
the microcode address is set, and the CP has not moved. The other four branches say a write was
never made, that every write was dropped after the last try, that a write left the register at
zero, or how many words the CP consumed.

**Wiring the hook.** The ring asks for GMU_AHB_FENCE_STATUS through a callback, and the port
now supplies one: the register is 0x23b13 in the window gmuRead already reaches, its clear
is 0x23b14 and taking the clear means writing 7, and bit 0 is the drop flag the retry loop
waits on. The window is the same one the CGC writes use before the ring is attached, so it is
live by the time a doorbell rings.

What this changes is what a capture can say. Before, three of the four counters were zero
because nothing asked them; now a zero means the ring rang the doorbell and the GMU took it on
the first try, and a non-zero repeat count means the domain was not ready and the write had to
be given again. The give-up counter is the one to watch: it returns success after two hundred
dropped writes, so a positive value there is a ring that reports success and tells the CP
nothing.

**The doorbell and who checks it.** A ring publishes work by writing CP_RB_WPTR, and the
component fences that write because the GMU drops it while the GPU domain is not ready: it
retries up to 200 times and counts writes, writes dropped at least once, repeats and writes
still dropped after the last try in native_adreno_wptr_fence[4]. The loop only runs when the
ring is handed a fence_status hook.

This port hands it nubFenceStatus, which reads GMU_AHB_FENCE_STATUS (0x23b13) and clears it
through 0x23b14, so all four counters mean what the component says they mean. A previous
round recorded the opposite - that the hook was null and three counters were zero by
construction - from the shape of the constructor rather than from the line, and the line
passes the function. The counters and the doc were corrected.

The report still had a reading it could not separate: no drops with no repeats looks the same
whether the hook answered or never ran. The hook now counts its own polls and the exec line
prints them, so a capture says which it was instead of inviting the reader to assume.

**The packet that starts the CP.** Nothing runs until the CP consumes CP_ME_INIT, so the two
streams are compared word for word instead of by reading. Reduced to the same symbols both
sides are identical:

```
port   0x17/1  BIT27
port   0x48/7  331 3 536870912 2 PWRUP_LO PWRUP_HI BIT31
linux  0x17/1  BIT27
linux  0x48/7  331 3 536870912 2 PWRUP_LO PWRUP_HI BIT31
```

331 is BIT(0)|BIT(1)|BIT(3)|BIT(6)|BIT(8), the a7xx mask, and the trailing BIT(31) tells the CP
to read the power-up list. So the stall is not in this packet, not in CP_THREAD_CONTROL and
not in the list address: whatever stops the CP sits before the ring is consumed or after this
command was rejected.

The comparison also caught its own two mistakes. The port first looked one bit ahead of the
source because the parser read only the or-ed mask bits and missed the assigned first one, and
the port side wrote BIT31 as 1u<<31, which the comparer had to learn to read. A difference
that a parser invents is worth as much attention as one the code invents.

**M2, where the CP stopped.** Read `CP_INTERRUPT_STATUS` as a full word, `CP_HW_FAULT`, the
protection register at 0x824, `CP_SQE_STAT_ADDR` set to 1 followed by `CP_SQE_STAT_DATA` (the
offending opcode), `CP_RB_RPTR` and `CP_RB_WPTR`, and the memptr pair. Evidence: whether the CP
consumed the draw and waits on a cache event or never retired a packet; which opcode is named, if any;
and whether a protected-register write was refused, since the wedge sits on a Type-4 write and
`hwInit` arms `CP_PROTECT_CNTL` together with the A740 protect range table, so a write outside that
table can stop the CP exactly here. This is the measurement that settles 3.1.

**M3, attribute the hang to a block.** Read `RBBM_STATUS` and decode its fields by `a6xx.xml` field
names, then `RBBM_INT_0_STATUS` against the mask `hwInit` writes (0x33d283c2) and
`RBBM_INTERFACE_HANG_INT_CNTL`. Evidence: which unit reports the interface hang. With M2 this turns
"GPU busy" into "unit X stopped".

**M4, CCU and cache configuration, written against read back.** Snapshot every register the init writes
or deliberately leaves at reset in the cache path: `UCHE_MODE_CNTL`, `UCHE_CACHE_WAYS`,
`UCHE_CMDQ_CONFIG`, `UCHE_CLIENT_PF`, `UCHE_GBIF_GX_CONFIG`, `UCHE_TRAP_BASE`,
`UCHE_WRITE_THRU_BASE`, `UCHE_GMEM_RANGE_MIN` and `_MAX`, `RB_CMP_DBG_ECO_CNTL`,
`TPL1_DBG_ECO_CNTL1`, `RB_NC_MODE_CNTL`, `TPL1_NC_MODE_CNTL`, `SP_NC_MODE_CNTL` and
`GRAS_NC_MODE_CNTL`, plus the CCU block's own invalidate, event and cache-mode control words, whose
offsets come from `a6xx.xml`. The point is not the values but the readback: a register whose readback
differs from the write was masked or re-routed by this generation, and that is a candidate. `hw_init`
here is written against A740 numbers ([GpuCommand.cpp](package/gpu/GpuCommand.cpp#L126-L180)); nothing
yet proves the A750 accepts the same fields. Evidence: a per-register write and readback table with a
one-line difference list.

**M5, the vendor reference for the same SoC.** This board's firmware package yields no GPU DXE, only
`DisplayDxe` among the 47 pinned entries, so the available same-SoC vendor artifact is houji's UEFI GPU register
table (the `GpuGen7Table.h` family), the same source the README used for `hw_init`. Diff that table
against M4 in one pass, restricted to the CCU, UCHE, RB, TPL1, GRAS, GBIF and GMU clock-gating domains.
Evidence: two lists, the registers the vendor path writes that `hw_init` does not, and the reverse.
Each entry is a hypothesis with a register write attached, not a guess.

**M6, the GMU HFI startup state.** Diff the startup configuration `ShengGmuBuildStartup` builds (OPP
levels, ACD mask, IFPC, bandwidth and BCM policies, from the command DB and `sm8650.dtsi`) against what
the vendor handoff leaves, and record the GX and ACD status registers before and after the first draw.
The README closes on this state. Evidence: whether ACD or IFPC is enabled on the vendor path, and
whether the level-1 perf and bandwidth vote this port sends is below what a draw needs. The vote is
hardcoded to the lowest OPP (`perf 1 bw 1`), so any draw against vendor comparison must state that
difference.

**M7, separate the draw from the flush.** Three submissions from the same client path: draw plus
`CP_EVENT_WRITE` without the CCU invalidate, draw alone, and an empty IB carrying only the epilogue.
Evidence: which of the three wedges. If the empty IB wedges, the packet is innocent and the difference is
hardware state, consistent with the byte-identical epilogue finding. If only the draw-plus-flush case
wedges, the CCU flush after real colour traffic is the trigger and M4 with M5 becomes the working set.

**M8, cache-path isolation on the draw.** Repeat part 5 with the tiled path off and on. `TU_DEBUG`
already defaults to `sysmem,nocb` here
([build-nx769j-metal.sh](scripts/build-nx769j-metal.sh#L131-L146)), and `nx769j-tudebug=<csv>` appends
flags without rebuilding the userland. A draw that stays correct in system memory and wedges in tile
memory localizes the fault to the CCU and GMEM side rather than to the ring. Evidence: one line per flag
combination with the fence result and the pixel comparison.

M1 to M3 are read-only and can ride the existing `execReport` line. M4 and M5 are static once the
snapshots exist. M6 is configuration rather than packets. M7 and M8 are userland flags plus one small IB
builder. None of them needs the macOS guest or a plugin rebuild.

## 4. NativeMetal adaptation

### 4.1 What this kernelcache needs

The 16.5 kernelcache has no `IOGPUFamily`, so the classes and properties Metal's discovery expects do
not exist unless this kernel defines them. [GpuPublish.cpp](package/gpu/GpuPublish.cpp#L39-L57) supplies:

- a class **named** `IOAcceleratorES`, an empty `IOService` subclass, because discovery matches on the
  class name;
- a subclass **named** `AGXAccelerator`, the name Apple's sandbox profiles accept, whose
  `newUserClient` forwards to `native_adreno_new_user_client()` for every type;
- the properties `MetalPluginName = NativeAdrenoMetal`, `MetalPluginClassName = NativeAdrenoMetalDevice`
  and `NativeSandboxGrantProcess = "*"`;
- attachment to `IOService::getPlatform()` followed by `registerService()`.

Three things outside that file complete the surface.
[zzw-native-adreno-sandbox-grant.patch](patches/xnu/zzw-native-adreno-sandbox-grant.patch) turns the
`NativeSandboxGrantProcess` list into a substitute for `mac_iokit_check_open_service` and
`mac_iokit_check_open`, because no stock profile names this driver's client class.
[zzy-native-gpu-addon-mount.patch](patches/xnu/zzy-native-gpu-addon-mount.patch) mounts the addon
read-only over `/System/Library/Extensions` with boot argument `sheng-gpu-addon=1`, so
`/System/Library/Extensions/NativeAdrenoMetal.bundle` exists where discovery looks, and
[make-nx769j-gpu-addon.py](scripts/make-nx769j-gpu-addon.py#L74-L88) appends the four executables'
CDHashes to the owner trust bundle so AMFI runs the bundle.
[nx769j-exec-swap.patch](patches/xnu/nx769j-exec-swap.patch) runs a test binary in place of a
`RunAtLoad` job, so the tests execute without a sandbox profile.

### 4.2 How GpuPublish builds it today

`publish()` ([GpuPublish.cpp](package/gpu/GpuPublish.cpp#L82-L124)) takes the GPU VM and ring left by
`commandStart()`, attaches `NativeAdrenoSubmit` to them, attaches `NativeAdrenoTimer` to the CP
timestamp register, sizes the client address window from the GPU context's input-address width, and
calls `native_adreno_publish(vm, submit, ring, clock, timer, &info, ias, 40)`. The device info is a
fixed record for this part: chip 0x43051401, 3 MiB GMEM at 16 MiB, the UCHE trap base, highest bank bit
16 and the A750 UBWC 4.0 swizzle and macrotile numbers. Only when that returns success does it allocate
an `AGXAccelerator`, set the three properties, attach it to the platform expert and register it. Every
open of the accelerator, whatever its type, reaches `native_adreno_new_user_client()`, and each
connection gets its own GPU address space on the single ring 0.

### 4.3 What Metal and Turnip open

Turnip's Darwin backend takes a service name and an open type from the environment; the default is
`IOAcceleratorES` with type 0x4147, and the plugin inherits that default. It is the same default
`vktest` leaves in place when `pandora_gpu_metal=1` is set
([vktest.c](third_party/data-a-live/vktest/vktest.c#L90-L102)); without the flag the test asks for
`PandoraAdrenoGpu`, a service this kernel does not register. The tests carry
`com.apple.security.iokit-user-client-class = AGXDeviceUserClient`
([build-nx769j-metal.sh](scripts/build-nx769j-metal.sh#L151-L161)), which is why the accelerator class
name matters and why the sandbox grant has to be in place.

### 4.4 What changes for the A750 generation

- The device info is already A750-specific; what is missing is a draw that completes.
- The accelerator is a bare `IOService`. Anything iOS 16.5's Metal reads from the service beyond the
  three properties is absent, where an iPadOS 17 host gets it from `IOGPUFamily`. To measure: which
  properties and functions Metal and the plugin query, from the plugin's own log, before adding any.
- Presentation has no Apple GPU arbitration layer. `native_gop_handoff_memory()` returns `nullptr` and
  `native_gop_handoff_call()` returns `kIOReturnUnsupported`
  ([GpuKernelStubs.cpp](package/gpu/GpuKernelStubs.cpp#L16-L28)), so scanout stays with
  `package/display` and the plugin must present through its own path. Whether 16.5's backboardd
  accepts that path is to measure.
- Role: the iOS 16 patch maps every process to role 0, foreground, because `task_get_gpu_role` does not
  exist on xnu-8796 ([ios16-no-gpu-role.patch](patches/drivers/Adreno740/ios16-no-gpu-role.patch)).
  Background Metal clients therefore contend at foreground priority on ring 0: acceptable for bring-up,
  wrong for composition.
- Render passes are the goal. Compute and clear already pass, and neither is enough for composition,
  which is why the hang of section 3 gates this section.

## 5. On-device verification ladder

Boot arguments in the order they are added, with the line each step must produce. `nx769j-quiet=1`
suppresses the lines up to mode 9 once mode 9 has been verified; `nx769j-gpu-zap=0` skips mode 10.

| # | Boot args | Expected console | Pass | Wedge or failure signal |
| --- | --- | --- | --- | --- |
| 1 | `nx769j-gpu=1` | `m1 map 1f gcc=ok cc=ok smmu=ok gpu=ok io=0` plus the `gcc ahb` and `smmu scr0` rows | every stage `ok` and `io=0`; `rbbm` only if GX is already on | `nomap`, `skip`, nonzero `io`; a bus hang shows as no further line |
| 2 | `nx769j-gpu=2` | the `gcc ahb ...>...` row with enable bit 0 set | the enable bit reads back | the stage stops and no next line appears |
| 3 | `nx769j-gpu=3` | `cc cx ...` carrying the GDSCR power-on bit, `powered cx 1` | CX domain on, both clocks on | `powered cx 0` |
| 4 | `nx769j-gpu=4` | `gmu context: step 7 status 0 ...` and the `ttbr0` row | status 0 and step Ready | a step below 7, or `skipped (smmu ... smr-valid 1)` |
| 5 | `nx769j-gpu=5` | the `clocks:` row and `cmd-db: version ... parse 0 build 0` | PLL1 and both RCGs on a real parent, parse and build 0 | nonzero parse or build |
| 6 | `nx769j-gpu=6` | `clocks on: step 7 failed 0 ...` | step 7, no failure | `failed 1` for a timeout or `2` for an I/O error, with the step named |
| 7 | `nx769j-gpu=7` | `cold start: status 0 phase 7 hash 1 fw-init 100 ready fw1 hfi1` and the `hfi:` row | status 0, hash verified, both ready flags | `status 4 phase 1` is the historical register-numbering failure; `GMU not in reset and idle` means a previous run left it running |
| 8 | `nx769j-gpu=8` | `GX ON: vote ... gx 3>0 ... RBBM_STATUS 00000001` | `gx 3>0` and the idle RBBM pattern | `GX off:` with `oob-polls 101` |
| 9 | `nx769j-gpu=9` | `hw init: cgc txdone`, `cp 6 CP_INIT done: ... HW_FAULT 0`, `mem write: scratch 05e9a750`, stage `fa` | the scratch word equals 0x05e9a750 | `cp init: refused`, `CP_INIT fence timeout`, stage `f9` |
| 10 | `nx769j-gpu=10` | `zap: init 0/0 mem-setup 0/0 ... auth 0/0 secure-mode-off 0` | every SCM call returns 0 and secure mode is off | a nonzero SCM return, or `not an ELF32 image` |
| 11 | `nx769j-gpu=11` | `publish: submit 0 timer 0 ... -> 0`, `accelerator: IOAcceleratorES/AGXAccelerator registered`, stage `fc`, heartbeat `clients opened N closed M`, and the `exec:` line | a client connects, `N` above zero | `publish: no GPU VM or ring`, `accelerator: attach failed`, stage `fb` |
| 12 | the above plus `sheng-gpu-addon=1 pandora_gpu_metal=1 nx769j-execswap=...` | `VKTEST: start (service IOAcceleratorES ...)`, the device line naming Turnip Adreno (TM) 750, parts 1 to 5 | parts 3 and 4 report 0 of 4096 wrong, part 5 fences | part 5 times out with `RBBM_STATUS 00800005` and the epilogue at `rptr`, the section 3 wedge; part 2 reports wrong words |

Pass against wedge: a stage number that stops advancing (the heartbeat reprints
`NX769J GPU mode <m> stage <s>` plus the stored lines, so a photo shows the last stage reached) means
the step hung. A printed `failed`, `refused` or `status` word means it returned. After stage `fc`
`execReport` is the only live view: `RBBM_STATUS`, `INT_0_STATUS`, the CP interrupt word, the
protection register, the SQE status opcode, `rptr` and `wptr`, the memptr shadow, the fence and the
GPU-bank SMMU `FSR`, followed by eight dwords of the ring at `rptr`.

## 6. Files that would change, in order

1. [docs/GPU-NATIVE-METAL.md](docs/GPU-NATIVE-METAL.md), this document, owned by the `packaging` area's
   `docs/**` path.
2. [package/gpu/GpuCommand.cpp](package/gpu/GpuCommand.cpp), for the instrumentation of M1 to M4: a full
   ring and IB dump, the `CP_SQE_STAT` decode, and the CCU, UCHE, RB and TPL1 write against readback
   table, all behind the existing mode gate so the default boot is unchanged.
3. [package/gpu/GpuPower.cpp](package/gpu/GpuPower.cpp), only what M6 needs: the HFI startup
   configuration and the perf and bandwidth vote are built and sent from here, and the `perf 1 bw 1`
   default is stated in `gpuOn()`.
4. The fix, once M2, M4, M5 or M6 names it: either a register write in `hwInit` that the vendor path
   makes and this one does not, or a change in [patches/drivers/Adreno740](patches/drivers/Adreno740) if
   it belongs in the catalog driver's ring epilogue or CCU handling. The build copies Adreno740 and
   patches the copy, so a board patch is the lower-risk form and keeps the catalog checkout clean.
5. [scripts/build-nx769j-gpu.py](scripts/build-nx769j-gpu.py), only if a source, pin or patch is added;
   the archive stays a single force-loaded link input and the archive order in
   [board.toml](board.toml#L81-L107) does not change.
6. [package/gpu/GpuPublish.cpp](package/gpu/GpuPublish.cpp), after section 3 clears: the property surface
   Metal actually reads, and per-type user-client handling instead of one forward for every type.
7. [package/gpu/README.md](package/gpu/README.md): the ruled-out table must lose or qualify the
   `nx769j-gpu-perf` row, which no source implements, and gain whatever M1 to M8 settle.
8. [porting.toml](porting.toml#L502-L535): a `findings` entry plus one `evidence` entry per measured
   run for the `gpu` area, and the `packaging` area for this document.
   `docs/DEVICE-EVIDENCE.md` does not exist in this checkout, so a `device` evidence row has to land in
   the reference repository (`3rd/UniXNU-NX769J/docs/DEVICE-EVIDENCE.md`) or the file has to be
   brought in with the row; until then no GPU claim here can cite device evidence.

What must be measured before anything is claimed done:

- the complete failing packet stream and the CP's stop point (M1, M2), including the `cp-int` question
  of 3.1;
- a write and readback snapshot of the CCU, UCHE, RB and TPL1 configuration, and its difference list
  against the vendor table for the same SoC (M4, M5);
- the GMU HFI startup, ACD and IFPC state, and the perf and bandwidth vote actually in effect (M6);
- the draw against flush attribution (M7) and the tiled against system-memory result (M8);
- part 2's wrong-read pattern as its own coherence question, separate from the hang;
- for section 4, which properties and functions Metal and the plugin query, and whether 16.5's
  backboardd accepts the plugin's present path. No render-pass claim before a draw completes and the
  display shows its output.

## 7. Sources

Documentation site:

- [GPU and Metal adaptation](https://unixnu.com/porting/gpu): the runtime chain, power and firmware
  inputs, memory and submission rules, the `TU_DEBUG=gmem,nocb` render-mode default, plugin staging and
  the primer and pipeline-pack workflow.
- [Component catalog](https://unixnu.com/reference/components): selection fields and build stages, and
  the components this board compiles by path instead of selecting, `Adreno740`, `AdrenoFirmware`,
  `ArmSmmu4K`, `AdrenoPM4`, plus the `AdrenoMetal` frontend with `NativeOfflineAccelerator.cpp`
  and `OfflineMetalWire.h` as its OS and frontend interface.

In this repository:

- [package/gpu/README.md](package/gpu/README.md), the mode table, known issues and ruled-out table.
- [package/gpu/GpuPower.cpp](package/gpu/GpuPower.cpp),
  [GpuPowerBoard.h](package/gpu/GpuPowerBoard.h), [GpuCommand.cpp](package/gpu/GpuCommand.cpp),
  [GpuPublish.cpp](package/gpu/GpuPublish.cpp), [GpuBridge.h](package/gpu/GpuBridge.h),
  [GpuKernelStubs.cpp](package/gpu/GpuKernelStubs.cpp), [ShengGmuVotes.c](package/gpu/ShengGmuVotes.c).
- [3rd/UniXNU-NX769J/package/gpu](3rd/UniXNU-NX769J/package/gpu) and
  [3rd/UniXNU-NX769J/docs/DEVICE-EVIDENCE.md](3rd/UniXNU-NX769J/docs/DEVICE-EVIDENCE.md#L164-L168),
  the reference port and the `gpu1` to `gpu3` and `gpu11` to `gpu16` rows.
- [scripts/build-nx769j-gpu.py](scripts/build-nx769j-gpu.py),
  [scripts/build-nx769j-metal.sh](scripts/build-nx769j-metal.sh),
  [scripts/make-nx769j-gpu-addon.py](scripts/make-nx769j-gpu-addon.py),
  [scripts/data/nx769j-adreno-inputs.json](scripts/data/nx769j-adreno-inputs.json).
- [patches/drivers/Adreno740](patches/drivers/Adreno740), the SQE size, iOS 16 GPU role and submit
  trace patches.
- [board.toml](board.toml#L34-L107), [configs/nx769j_defconfig](configs/nx769j_defconfig),
  [porting.toml](porting.toml#L502-L535),
  [os-profiles/ios-16.5-20F66/profile.toml](os-profiles/ios-16.5-20F66/profile.toml#L21-L29).

### Why that capture stopped

The panic line carries two things and only one of them is the reason. `cdc=0x906` is the
console breadcrumb: `Nx769jCdc.c:293` builds it as `0x900 | ((a >> 16) & 0xff)` from the
last USB SETUP word, so sub-stage 6 means bRequest 6, a GET_DESCRIPTOR. USB was enumerating,
not failing.

The reason is the line after it:

```
"AMFI: No PMGR?\n" @ConfigurationSettings.cpp:152
```

That is the latch this port has a patch for: the kernel waits for an ApplePMGRNub service
this platform never publishes. So the capture is a pre-patch boot, and the milestone now says
so instead of reporting a bare code.

Whether the emitted kernel carries the fix is checkable without a handset. The lookup site is
one instruction, and when it has already been turned into a branch past the lookup the patch
script used to report "found 0" as a failed expectation, which reads like a broken patch and
sent this round looking for a problem that was not there. It now says the lookup is already
skipped and exits zero, and the gate runs that check against trace.macho.

## What the oldest capture in the tree says

`out/power-on/xnu-first/lockscreen/live-20261212-015051/cdc.bin` is raw console, 139,356
bytes and 1,588 lines once the binary framing is dropped. It is the only real boot capture in
the tree, and it shows more than a banner: launchd, XPC services and memorystatus run for
1,277 seconds, and SweetHID reports 38 edges, so the kernel handed over and the UI was up.

It also ends in `NX769J panic: cdc=0x0000000000000906`. `Nx769jCdc.c:293` builds that value as
`0x900 | ((a >> 16) & 0xff)`, so the code names the sixth label on the panic panel. A boot
that ran twenty-one minutes and then panicked in the console path is what the first milestone
has to survive, and every later row in the milestone list assumes it did.

The milestone had no row for it, so this capture read as a list of unrelated failures. It has
one now: a panic anywhere outranks a UI that appeared before it, the row reports the code,
and userland lines are what make it a pass rather than a banner.

## The aperture question is closed: a plain GRAS write lands

Two questions turned out to be one. The port writes GRAS_NC_MODE_CNTL once inside a loop
that selects a pipe through CP_APERTURE_CNTL_HOST, and once more as an ordinary entry in
the power-up register list; and CP_APERTURE_CNTL_HOST is the one write the pinned driver
never makes.

The driver answers both. Its only aperture encoding is the triplet form of the third list
in the preemption save buffer, built by a7xx_patch_pwrup_reglist, where the CP has to
restore virtualised perfcounter registers for a pipe. The driver mentions the aperture
control register zero times and writes registers plainly in 104 places.

```
triplet sites              1
inside                     ['a7xx_patch_pwrup_reglist']
aperture register mentions 0
plain write sites          104
```

So a plain write to a GRAS register lands, and the appended power-up entry is the write
that matters. The gated loop is a second, redundant write of the same register and is not
the reason the command processor stalls.

## The engine is enabled, so the stall is not a missing start

Reading the driver suggests an obvious fault: the comment next to one write says it enables
the SQE to start the CP engine, and a port that omits it would look complete in a capture -
the microcode base reads back, the ring base reads back - while nothing ever executes.

The port writes it. The order in the port is microcode base, ring attach, then the enable,
and then the initialisation packet:

```
order: sqe base in hw init -> ring attached -> sqe enabled -> init packet queued
the init component rewrites the microcode base: yes
the init component queues its packet: yes
driver order: sqe base -> ring base -> sqe enabled
```

The initialisation packet travels through the ring, so it can only be executed after the
engine is enabled. That is why the port enables first and queues second while the driver
queues into a ring it has already attached; both reach the same state, and the difference
is not a fault.

Two consequences. The stall is not a missing start, so the next place to look is what the
engine does with the first packet it executes. And the microcode base is written twice, in
the port and again by the initialisation component; the second write is redundant but
harmless, and a capture that shows one base cannot say which write produced it.

## The packet the CP stops on is the initialisation packet

The recorded exec line reads:

```
RBBM_STATUS 00000003 cp-int 00005 opcode 00000048 rptr/wptr 00000000/00000040
shadow 0 smmu-fsr 0 rptraddr 00000008ff000010 sqe 08ff00c000
```

Three of those numbers settle the reading. The bus reported no fault, so the addresses
are translatable. The write pointer holds 0x40 words and the read pointer never left zero,
so the engine consumed nothing. And the status register names opcode 0x48, which is
CP_ME_INIT itself:

```
stopped on the packet
the read pointer never left zero and the status register names CP_ME_INIT, so the CP began
that packet and did not finish it
```

So the engine starts, fetches the first packet and stops inside it. That rules out the
three faults worth ruling out: a ring the CP never attached, a microcode base of zero, and
a bus translation fault. What remains is the packet contents or the memory it points at.

The packet points at exactly one thing. Its last payload word is BIT(31), which tells the CP
to read the power-up register list, and the driver shows that list is not a bare run of
offset and value pairs. Its first six words are a lock header: gpu_req, cpu_req, turn,
ifpc_list_len, preemption_list_len and dynamic_list_len, and only then the pairs, with the
counts written as the number of pairs and of triplets.

If the packer omits that header, the lengths the CP reads are the first registers and their
values, and the fault lands inside CP_ME_INIT with the read pointer still at zero - the
signature in the capture. The packer lives in the guest component tree, not in this
repository, so the next check is to read NativeAdrenoPwrupList::pack and confirm it writes
those six words before the first pair.

## The command buffers were mapped write-combining

The CP reads the ring, the microcode and the power-up list straight out of memory, so
whatever the CPU wrote has to be visible to a device that never runs the CPU cache
protocol. Every barrier in this path is a dsb, which orders accesses and does not drain
write-combine buffers.

```
package/gpu/GpuCommand.cpp     387  write-combining   <- command buffers
package/gpu/GpuCommand.cpp     513  write-combining   <- command buffers
package/gpu/GpuPower.cpp       137  uncached
package/gpu/GpuPower.cpp       174  uncached
package/gpu/GpuPower.cpp       341  write-combining   <- payload, where it is intended
```

Two mappings held every buffer the CP reads and wrote them write-combining, while the same
package maps its other device memory uncached. Both are now uncached, and only the payload
mapping keeps the combining mode.

This is a test, not a conclusion. The CP did decode the first packet header, which means
the ring at least partially drained, so the change cannot be credited with fixing anything
until a boot shows the CP reaching a later packet than CP_ME_INIT. The image currently
packed predates the change, so the next step is a rebuild, a fresh hash and a new capture.

## The rebuilt image carries the change and waits for a boot

The build host answered, so the mapping change is no longer a source edit waiting for a
reason. The chain, with what each step proves:

```
src.tar carries the change        2 inhibit-cache flags, 0 combining in GpuCommand.cpp
kernel.macho built                sha256 8a1447f7362ea6a4e99dad63c1f22b8e572e10ee78ad4a1ffd0a4c303a521d32
trace.macho (the Data kernel)     sha256 ea341f0a0c9c2d6f8858be9b004d616050f6483b5489960a70f75c3508fb9afb
its markers                       keys 1, gauge 6, gpu 1, none absent
boot-shot.img                     sha256 c0b158e7885872587c7ef11f09878592f81c6b4b9d3a1103542a65142d9a968d
avb                               footer and vbmeta verified, sha256 of 25903104 bytes
```

The packer refuses a Data kernel it was not told to expect, so the new hash had to be
passed explicitly; that refusal is the only reason the image cannot silently keep the
previous kernel. On Windows the packer then cannot link over an existing output file, so
the old image has to be removed first - a build error rather than a verification failure,
and worth knowing before the next rebuild.

Nothing here is a hardware result. The image is new and the phone has not run it, so the
CP still stands where the last capture left it: stopped inside CP_ME_INIT with the read
pointer at zero.

## One reading answers whether the CP moved

The stall has a shape that makes the next capture cheap to judge. The engine is enabled, the
ring is attached, and the packet at the stop point is the initialisation packet, so two
readings from one line decide it: a read pointer that is no longer zero, or a stop opcode
that is no longer 48.

Scripts/nx769j-cp-crossing.py prints one of three verdicts. Crossed, when either reading
shows movement; stopped at CP_ME_INIT, when the opcode is 48 and the read pointer is zero;
and no evidence, when the capture carries no execution line at all.

The third verdict is the one that matters for the stored captures. The only capture kept in
the tree reports no evidence, which is true and says nothing about the phone: a session that
never reached the GPU path cannot answer a GPU question.

## The sibling series cannot be applied on its own

scripts/nx769j-metal-import.py rebuilds the bundle file set in memory by applying the sibling
patches in order, and reports per file how many hunks found their context. The series is not
standalone: several hunks expect lines added by a base tree this repository does not have, so
the plan is a measurement rather than an import.

```
22 file(s) rebuildable, 0 already present
bridge/NativeMetalRotation.rs       1293 line(s) 1 create 2 amend  absent
bridge/NativeMetalObjects.rs         498 line(s) 1 create 4 amend  conflict 422
bridge/NativeMetalResources.rs        96 line(s) 3 create 0 amend  conflict 201
```

Rotation and the worker scheduling host rebuild cleanly; the object and texture bridges do
not, because their hunks name context only the base tree has. Writing a conflicted file would
produce a bundle that looks complete and is wrong, so the tool reports and never patches: the
count is the work a port does by hand.
## Five of the twenty-two files land cleanly

The importer can write only the files whose hunks all found their context.

```
python scripts/nx769j-metal-import.py --write --only-clean
5 already present
```

What landed, 1849 lines in total: bridge/NativeMetalRotation.rs 1293, shaders/rotate_surface.ll 348, bridge/patches/0096-consumer-worker-start.patch 133, bridge/scheduled_host.mm 44, bridge/render_worker_scheduling_host.cpp 27, RenderWorkerScheduling.h 4.

The rotation bridge is the file composition depends on, and it arrived whole rather than edited. The other seventeen name context this repository does not have, so writing them would produce a bundle that looks complete and is wrong.

None of this is device verified. The bundle still has no Info.plist, so even a complete file set would not load; that is the next item and it is not blocked on hardware.
## The bundle has a plist, and a judge that reads the kernel

A bundle whose name disagrees with MetalPluginName is never loaded and the failure is silent: discovery simply finds nothing. So the plist is compared against the property strings in GpuPublish.cpp rather than against a copy.

```
plist parses                             ok     10 key(s)
CFBundleName matches MetalPluginName     ok     NativeAdrenoMetal vs NativeAdrenoMetal
MetalPluginClassName matches the kernel  ok     NativeAdrenoMetalDevice vs NativeAdrenoMetalDevice
package type is a bundle                 ok     BNDL
identifier names the bundle              ok     com.unixnu.NativeAdrenoMetal
entry source exists                      failed NativeAdrenoMetalPlugin.mm absent
6 check(s), 1 failed
```

The one failure is the honest part: the plist names an executable that the import could not rebuild, because that file is one of the seventeen whose hunks need the base tree. A plist naming a binary that does not exist is the same silence one step later.

The selftest pins three failure modes rather than one: a bundle named after a different plugin, a missing plist, and a plist whose entry source is gone must each be reported by name and only by name.
## The gap has a size, and it is uneven

For each file the split report separates the body the creating patch still carries from the amendments that expect a base tree:

```
file                                          creation    final conflicts
bridge/NativeMetalBufferArena.rs                    32       32        20
bridge/scheduled_host.mm                            44       44        18
NativeBridgeMetalFrontend.h                          3       15        24
bridge/NativeMetalRotation.rs                      431     1293         0
shaders/rotate_surface.ll                          116      348         0
22 file(s): 1680 line(s) recoverable from the creating patches, 7028 line(s) after amendments
5 file(s) need no hand work, 3919 conflict(s) remain
```

Two numbers matter. Rotation recovers 431 lines from its creating patch and reaches 1293 after amendments with no conflict at all, so the biggest file is also the cleanest. The frontend header is the opposite shape: three lines of body and twenty-four conflicts, which means almost everything it needs lives in lines this repository does not have.

So the hand work is concentrated in the frontend and the bridge arena rather than spread evenly across twenty-two files, which is a different plan from the one a file count suggested.
## The frontend surface is four declarations and seven names

The frontend header cannot be recovered whole, because its base lives outside this repository. What is recoverable is its symbol list: every native_bridge_metal_ name in the sibling patches, and whether a declaration exists here.

```
native_bridge_metal_open                  14 use(s)  NativeBridgeMetalFrontend.h
native_bridge_metal_set_lost_reason       11 use(s)  NativeBridgeMetalFrontend.h
native_bridge_metal_set_surface_note      11 use(s)  NativeBridgeMetalFrontend.h
native_bridge_metal_set_host_touch         8 use(s)  NativeBridgeMetalFrontend.h
native_bridge_metal_system_cache           3 use(s)  undeclared
native_bridge_metal_recent_commits         2 use(s)  undeclared
11 symbol(s), 7 undeclared
```

The four declared ones were copied from patch lines rather than guessed: open takes a loader path, a cache directory, a registry id and a missing-call hook; the three setters install a surface note, a lost reason and a host touch callback. The header says that in a comment so the next reader knows which lines are evidence and which are still absent.

The seven undeclared ones are left undeclared on purpose. A guessed signature compiles and then fails at the ABI, which is the same silence the bundle already produces when its name does not match MetalPluginName.
## The arena fragment proves itself

bridge/NativeMetalBufferArena.rs cannot be rebuilt: twenty of its hunks name lines the base tree had. But the fragment that survives contains the test which pins its invalidation order, and that test needs nothing from the rest of the module:

```
for idx in (0..chunks.len()).rev() {
    let last = chunks.len() - 1;
    if idx != last {
        chunks.swap(idx, last);
    }
}
```

Compiled and run on its own:

```
recovered arena test passes: 9 statement(s) compiled from the series
```

The test asserts that after a reverse scan hits index one, the promoted chunk sits at the back and a reverse iteration reaches it first. That is the invariant a newest-first scan needs, and it now has a result here instead of a claim.

The tool only extracts the body of the first #[test] function and compiles it: if the assertion were wrong the run would say so, which the selftest pins by compiling a deliberately failing assertion and requiring the tool to report failure.
## Correction: a clean plan is not a compiling file

The rotation bridge was written because its hunks reported no conflict. Compiling it says something else:

```
NativeMetalRotation.rs        fails  error[E0753]: expected outer doc comment
   --> package/gpu/metal/bridge/NativeMetalRotation.rs:433:1
   433 | //! Consumer-side rotated framebuffer IOSurface support for runtime v2
```

An inner doc comment cannot follow items. Two module headers ended up in one file, so what landed is material, not a source that builds.

The importer counted no conflict because its rule asked only whether a hunk found its context. A hunk made purely of added lines always finds it, and a second creation of a path that already had text was appended without complaint. Both are fragments, not edits, and neither is a faithful file. They are now counted separately:

```
bridge/NativeMetalRotation.rs                1293 line(s) 1 create 2 amend  present
shaders/rotate_surface.ll                     348 line(s) 3 create 0 amend  glued 2
```

So the honest reading of the earlier table changes: rotation is 1293 lines of the right material in an order that does not compile, and the shader is three creations spliced together, which is why it is flagged. Both stay in the tree because they are the best material there is, and neither counts as a bundle file until it builds.

The compile step is now part of the report: --present builds every Rust file the repository has and says which do not.
## The rotation file was three copies, and now it parses

The compile error said the header appeared twice. Counting the copies said three:

```
copies start at [22, 444, 866]
copy 1 lines 422 sha f7a07a466b7b
copy 2 lines 422 sha f7a07a466b7b
copy 3 lines 412 sha 01a7e5a32aea
a==b True b==c False
```

The first two are identical and the third is the same module with its import block missing, so the longest copy is the whole file. scripts/nx769j-metal-repair.py does both repairs: it drops the repeated header blocks, then keeps the longest copy of a module and says how many it found.

```
copies found 3 kept lines 422
rustc ... NativeMetalRotation.rs
error: environment variable NMB_ROTATE_AIR not defined at compile time
error[E0432]: unresolved import crate::library
```

Both remaining errors are about what the file needs, not what it says. Parsing succeeds, which is the first time that can be said about a file from this import: the header and the copies were the syntax problem, and what is left is the AIR blob path and the metal2vulkan module tree.

So the honest level moves from material to parses: 422 lines, one copy, no duplicate items, two dependencies unresolved.
## The rotation file needs six paths that resolve nowhere

A file that fails on a missing crate is not a file with a typo. scripts/nx769j-metal-needs.py counts which paths are missing and how many symbols the file uses from each, which turns one compile error into a list:

```
crate            library::Library                     absent   2 use(s)
crate            pipelines::ComputePipelineState      absent   2 use(s)
crate            resources::{Buffer, ResourceOptions} absent   6 use(s)
crate            texture::TextureDescriptor           absent   3 use(s)
metal2vulkan     metal::{PixelFormat, TextureType}    absent  15 use(s)
metal2vulkan     pipeline::{ComputePipelineDescriptor, StageSource} absent 4 use(s)
std              sync::{Arc, Mutex}                    stdlib   3 use(s)
6 import(s) that resolve nowhere
```

The weight is in metal2vulkan::metal at fifteen uses: PixelFormat and TextureType are the two types the rotation worker cannot do without, because a rotated surface is defined by its format and its type. The crate:: paths are the runtime the plugin links against, and that runtime is not in this repository either.

So the dependency is not a header that can be stubbed. It is the Vulkan-backed Metal implementation, and the honest next step is to decide whether to vendor it or to define the interface the rotation worker needs.
## The contract is twelve pixel formats

A missing module is only a name until the consumer says what it uses. Qualified paths are exact, so they are read out of the source rather than guessed:

```
Library                   from_air
Buffer                    allocate
ResourceOptions           private
TextureDescriptor         texture_2d
ComputePipelineDescriptor new
StageSource               Function
TextureType               Type2D
PixelFormat               BGR10A2Unorm BGR10XR BGR10XRSRGB BGRA10XR BGRA10XRSRGB BGRA8Unorm
                          BGRA8UnormSRGB RGB10A2Unorm RGBA16Float RGBA16Unorm
                          RGBA8Unorm RGBA8UnormSRGB
```

Twelve formats is the real size of the contract: the rotation worker converts a surface between them, so whichever implementation arrives has to blit every one of those pairs on Adreno 750. That is a format-conversion table, not a stub.

Method names are kept apart from this table and labelled candidates, because a call on a receiver does not name the receiver type. Reporting them together would have invented a contract the source does not state.
## Four of the twelve formats have no Vulkan counterpart

The format set is read from the worker, so adding one there fails the check until it is mapped:

```
BGRA8Unorm       32 bit  VK_FORMAT_B8G8R8A8_UNORM
BGRA8UnormSRGB   32 bit  VK_FORMAT_B8G8R8A8_SRGB
RGBA8Unorm       32 bit  VK_FORMAT_R8G8B8A8_UNORM
RGBA8UnormSRGB   32 bit  VK_FORMAT_R8G8B8A8_SRGB
RGB10A2Unorm     32 bit  VK_FORMAT_A2B10G10R10_UNORM_PACK32
BGR10A2Unorm     32 bit  VK_FORMAT_A2R10G10B10_UNORM_PACK32
RGBA16Unorm      64 bit  VK_FORMAT_R16G16B16A16_UNORM
RGBA16Float      64 bit  VK_FORMAT_R16G16B16A16_SFLOAT
12 format(s) used, 12 mapped, 0 unmapped
```

The four extended-range variants are the interesting part: BGR10XR, BGR10XRSRGB, BGRA10XR and BGRA10XRSRGB have no 10-bit extended-range Vulkan format at all. The nearest is the UNORM pack, so the range and gamma have to be handled in the shader rather than by the format. Naming the nearest format and stopping there is how a conversion layer gets a colour bug nobody can find later.

The selftest fails an unmapped format and requires the extended-range entries to carry a note, so the table cannot quietly round them.
## The conversion table now exists twice and agrees with itself

package/gpu/metal/bridge/pixel_format.rs holds the twelve formats with a Vulkan name, a width, an sRGB flag and one method that matters: needs_shader_range, true for exactly the four extended-range variants. That is the flag a caller would otherwise forget, so it is a method with a test rather than a comment.

Its five tests run with rustc alone, no crate dependency and no toolchain of the project:

```
rustc --test --edition 2021 package/gpu/metal/bridge/pixel_format.rs -o out/rust-check/pixel_format.exe
./out/rust-check/pixel_format.exe
test result: ok. 5 passed; 0 failed
```

The Python table and the Rust module are compared rather than trusted, because two copies of a mapping drift silently. The first run reported four drifts:

```
drift: RGB10A2Unorm rust says None, table says VK_FORMAT_A2B10G10R10_UNORM_PACK32
rust module covers 8 of 12 format(s), 4 drift(s)
```

The Rust was right and the parser was blind: those arms group three variants and wrap across lines, so a single-line pattern saw nothing. Flattening the text first gives twelve of twelve and zero drift. The reading was wrong in the direction that never fails loudly, which is why the drift count is printed instead of only the verdict.
## The copy geometry is arithmetic, so it is tested as arithmetic

package/gpu/metal/bridge/rotation_extent.rs answers the three questions a blit asks: how wide is a row, how many bytes is the copy, and what are the sides after a quarter turn. Alignment is a parameter rather than a constant, because what a device requires for a linear row pitch depends on the device and the tiling, and a constant here would make a wrong copy look like a right one.

Six tests pin the parts that fail quietly:

```
align_up(257, 256) == 512        rounding happens only when needed
row_pitch(1260, BGRA8Unorm, 256) == 5120     4 bytes per pixel pull 1260 up to 5120
row_pitch(1260, RGBA16Float, 256) == 10240   8 bytes per pixel land on 10240
extent(u64::MAX, 2, ...) is None  overflow is refused, not wrapped
rotated_dimensions(1260, 2800, 1) == (2800, 1260)      and 5 turns read as 1
turned != straight                padding per row changes with the row length
```

The last one is the point: a rotated copy of a 1260 by 2800 surface is not the same byte count, because the padded row length changes when the sides swap. A cached extent reused across a rotation is therefore wrong, and the test says so.

scripts/nx769j-rust-tests.py compiles every tested module into one crate, because they import each other as crate:: paths and a module compiled alone cannot resolve those:

```
pixel_format + rotation_extent   ok     11 passed, 0 failed
NativeMetalRotation.rs           held   needs CARGO_MANIFEST_DIR, NMB_ROTATE_AIR at build time
```

A module that reads a build variable is reported as waiting for it rather than as broken: the air shader path comes from the build, and inventing one here would prove nothing.

One constraint came out of the work: a file that starts with //! inner comments cannot be included as a module, so both new files open with outer comments instead.
## The shader was three copies, and it targets the wrong platform

The imported rotate_surface.ll was 348 lines of the same module three times: the header marker sits at lines 0, 116 and 232, and the three module bodies are byte identical. Removing the repeats leaves 116 lines with one datalayout, one triple and one kernel.

With that readable, the second problem shows:

```
one module                     ok     1 module(s)
triple platform                failed macosx, wanted ios
triple version                 failed 26.0.0, wanted 16.5
triple is one                  ok     1 triple(s)
one kernel                     ok     rotate_surface
kernel name matches the worker ok     rotate_surface vs rotate_surface
6 check(s), 2 failed
```

The triple is air64_v28-apple-macosx26.0.0. That is the sibling port, which targets iOS 26 on a macOS 26 toolchain, and the metadata agrees: Apple metal version 32023.921.

Rewriting the triple string to ios16.5.0 would make the check pass and the file wrong, because the AIR version and the metal version in the metadata would still be the newer toolchain. The file has to be compiled from source with the 16.5 SDK, so the mismatch stays visible instead.

scripts/nx769j-metal-air.py checks the three things that make an air file unusable and that no compiler would report: the module concatenated twice, the triple naming another platform, and the kernel name disagreeing with the name the worker requests. The selftest fails each of the three by name.
## A shader that is not a container fails like a driver error

package/gpu/metal/bridge/air_container.rs names what the bytes are before anything decodes them, and keys them so a second rotation reuses the library:

```
MTLB...                        metallib
42 43 C0 DE ...                bitcode
starts with ; or target ...    text module
empty / anything else          empty / unknown
```

The point is the error message. from_air on bytes that are not a container produces an opaque failure after a stall, and the first question anyone asks is which of the three files ended up in the bundle. classify answers that in one line.

The cache is FNV-1a over the bytes rather than a digest dependency, and it counts observations instead of storing libraries, because the library type belongs to the driver and not to this module. Six tests cover the three magics, the empty input, key stability, and that the first look is fresh while the second is not.

The judge now reports the container too:

```
container is readable          ok     text
build step                     ok     NMB_ROTATE_AIR must point at the compiled metallib
8 check(s), 2 failed
```

So the file in the tree is text, which is correct and still not loadable: the build has to compile it into the metallib that NMB_ROTATE_AIR names. The two failures remain the platform and version of the triple.

One compile error came out of writing it: the last expression of classify carried the trailing comma that the enum above it needs, so the module would not build until the comma went.
## The cache belongs to the caller, not to this module

LoadCache is generic over the library type, because what a library is belongs to the driver and this module only knows keys and counts:

```
pub fn open<E, F>(&mut self, bytes: &[u8], build: F) -> Result<&L, E>
where F: FnOnce(&[u8]) -> Result<L, E>
```

So the call site becomes one line and stays driver-agnostic:

```
let lib = cache.open(AIR, |b| Library::from_air(b));
```

Three behaviours are worth their own test rather than one general test:

```
the same bytes are decoded once      builds 1, hits 1, and the second answer is not the rebuilt value
different bytes are built separately  builds 2, hits 0
a failed build is not remembered     builds stays 0, so a retry really retries
```

The middle one is the quiet bug: a cache that stores the bytes rather than the result would pass a hash check and still decode every time. The third is worse, because remembering a failure turns a transient driver error into a permanent one for the life of the process.

The judge now reads the call site too:

```
from_air call site             ok     2 call(s)
call site goes through the cache failed from_air is called directly, so each rotation decodes again
10 check(s), 3 failed
```

Three failures, all named and all real: the platform and version of the triple, and the worker decoding the metallib on every rotation instead of once. Wiring the cache into the worker needs a build to compile it, so the check stays red rather than the edit landing unverified.
## There is no shader toolchain on this machine at all

The rotation kernel is LLVM IR with an Apple triple, so it has exactly two routes to a GPU: Apple metal or llc produce AIR, or a translator lowers it to SPIR-V for the Adreno. scripts/nx769j-shader-toolchain.py asks which route this machine can actually take:

```
triple is an AIR target    ok     air64_v28-apple-macosx26.0.0
AIR toolchain present      gap    none of xcrun, metal, llc, clang
SPIR-V toolchain present   gap    none of glslangValidator, spirv-as, spirv-val, spirv-cross, dxc
no shader tool here: air64_v28 cannot be built on this machine
3 check(s), 2 gap(s)
```

That closes a question this port had been treating as a version-matching problem. It is not one yet: the only kernel in the tree is air64_v28 built for macOS 26 by the sibling port, and nothing here can turn it into anything a GPU runs. Choosing an AIR version for iOS 16.5 is moot until a compiler exists.

The shader is still useful as documentation: the doc comment above the IR states the kernel signature and the nine parameter words, and the pixel format work already pins what a replacement must handle. A replacement is written as SPIR-V or GLSL, not as AIR, because the Adreno is reached through Vulkan.
## The kernel has an executable specification, and one value misbehaves

The IR cannot be compiled here, so its meaning is pinned by reimplementing the index arithmetic in Python and proving the property the descriptor pair exists for: storing a logical image and then reading it back through the same descriptor returns it unchanged.

That holds for rotations one, two and three, over five shapes, both word widths:

```
for w, h in ((5, 3), (7, 4), (3, 6), (1, 4), (6, 1))
    for rot in (1, 2, 3)
        for wpt in (1, 2)
selftest ok
```

It does not hold for rotation four, which the kernel comments list as part of the range 1..4:

```
rot 1 rows 5 cols 3 identity True
rot 2 rows 3 cols 5 identity True
rot 3 rows 5 cols 3 identity True
rot 4 rows 5 cols 3 identity False
  back    [201, 208, 215, 222, 229, 101, ...]
  logical [1, 8, 15, 22, 29, 101, ...]
```

Reading back a rotation-four image returns the rows reversed. The store direction flips while the load direction does not, so the two are not inverses. Either the value is unused, or the sibling port has been shipping a vertical flip wherever it appears; this port does not have to guess which, because the reference now asserts the flip explicitly and a replacement kernel can either match it or be written correctly and tested against the reference.

Two more properties are pinned because they are the easy ones to get wrong: the plane offset moves the stored image and leaves everything before it untouched, and threads outside the image write nothing.
## Two index derivations, and a check that can fail

One pass drives the logical rectangle through the forward map; a second drives the stored rectangle through an inverse map written out separately. A sign error survives a test that only ever uses one of them, so both are run over four shapes, four rotations, both word widths and both directions:

```
for w, h in ((5, 3), (4, 4), (7, 2), (2, 7))
    for rot in (1, 2, 3, 4)
        for wpt in (1, 2)
            for direction in (0, 1)
                assert forward == backward
selftest ok
```

Rotation four needs two separate inverses for exactly the reason the round trip failed: the store direction flips the rows and the load direction does not. Writing both out means the asymmetry is handled rather than absorbed.

The comparison is then shown to be able to fail, because an assertion that cannot fail is decoration:

```
first  = run(..., rot 1)
second = run_stored(..., rot 2)
assert first != second, a wrong rotation must not agree
```

Twelve assertions in one file now cover round trip, cross-derivation, non-triviality, the stored shape of a single row, the plane offset, and threads outside the image.
## The call site agrees with the kernel word for word

The module cannot be compiled here, so the parameter block is checked by reading it: order, units, and which buffer is the source in each direction.

```
word 0 is logical_width                ok     self.plan.logical_width
word 1 is logical_height               ok     self.plan.logical_height
word 2 is logical_stride               ok     logical_stride
word 3 is stored_stride                ok     stored_stride
word 4 is rotation                     ok     u32::from(self.plan.rotation)
word 5 is dir                          ok     dir
word 6 is wpt                          ok     wpt
word 7 is plane_off                    ok     plane_off
logical stride is in words             ok     ...checked_mul(wpt)...
stored stride divides by four          ok     ...bytes_per_row / 4)
plane offset divides by four           ok     ...offset / 4)
words per texel divides by four        ok     (bytes_per_pixel / 4) as u32
store binds staging as source          ok     dir == 0 -> staging at 0
14 check(s), 0 failed
```

Everything the kernel expects is in words, and the caller converts all three byte quantities before handing them over. So the rotation-four anomaly recorded earlier belongs to the kernel and not to this caller: the descriptor it passes is the one the kernel documents.

Two failure modes have their own fixture, both of them things a compiler would accept: swapping the last two words, and leaving the stored stride in bytes. The first names words six and seven, the second names only the stride check, so a failure points at the line rather than at the file.
## The bound is exact, not merely present

Two sources describe the stored rectangle: stored_extent in the module and the index arithmetic the shader performs. They are compared shape by shape, and then the plan span is compared with the highest byte the kernel actually writes across four shapes:

```
rotation 1  swapped True  rust width x height 3 x 7  kernel rows x cols 3 x 7  ok
rotation 2  swapped False rust width x height 7 x 3  kernel rows x cols 7 x 3  ok
rotation 3  swapped True  rust width x height 3 x 7  kernel rows x cols 3 x 7  ok
rotation 4  swapped True  rust width x height 3 x 7  kernel rows x cols 3 x 7  ok
quarter turns [1, 3, 4]
4 shape(s), 0 mismatch(es); 16 bound(s), 0 loose
```

Rotation four belongs in the quarter turns, which is the half of the earlier anomaly that is correct: the shader does treat it as a swap, so the extent and the buffer check describe the same rectangle the kernel writes. The remaining rotation-four defect is only the direction asymmetry.

The span check is the interesting one. A bound that is merely present can be wrong in both directions: too small writes past the buffer, too large refuses a valid surface. Here stored_end equals the last byte the kernel touches plus one in all sixteen cases, so the check refuses exactly the surfaces it should.

The selftest removes four from the quarter turns, which is the real mistake, and requires that rotation to be reported alone. Without that, the comparison could agree for a reason that has nothing to do with the code.
## The short-pitch flag is half a guard, and nothing reads it

Two questions about row_pitch_short, which its comment describes as the reason direct row access must be refused. First, does the condition catch every rotation whose rows cannot be copied as one run:

```
2688x1216 rot 3 pitch 10748  rows strided True  flag True   agree
2688x1216 rot 3 pitch  4864  rows strided True  flag True   agree
1216x2688 rot 3 pitch 10752  rows strided True  flag False  disagree
2688x1216 rot 1 pitch 10748  rows strided True  flag True   agree
2688x1216 rot 1 pitch  4864  rows strided True  flag True   agree
1216x2688 rot 1 pitch 10752  rows strided True  flag False  disagree
 640x480  rot 2 pitch  2560  rows strided False flag False  agree
7 case(s), 2 disagree
```

The condition is bytes_per_row < logical_width * bytes_per_pixel, and the constructor also requires bytes_per_row >= stored_width * bytes_per_pixel. Both can hold at once only when the stored width is the smaller one, so the flag is true only for a landscape logical over a portrait surface. Turn that around and a portrait logical over a landscape surface is equally strided with the flag false.

Second, whether anything acts on the flag:

```
flag is read in 0 place(s) outside its own definition and test
```

So the documented refusal does not exist in code. A caller reading the flag today would be the first one, and in the portrait case it would be told rows are fine when they are not.

A half turn is a different shape and the flag gets it right: stepping x walks the stored row backwards, so a row is still one run, only reversed, and a copy with reversal works. That is why the reference distinguishes ascending, descending and strided rather than testing contiguity one way only.
## The guard that covers the cases the flag misses

The measurement gives a condition instead of an opinion: rows are unsafe whenever a quarter turn makes stepping x walk the stored image. Written as code it is one line, and it needs the width because a single-texel row has no steps to interrupt:

```
pub fn row_access_unsafe(rotation: u8, width: u32) -> bool {
    is_quarter_turn(rotation) && width > 1
}
```

Checked against the mapping over five shapes and all four rotations, twenty combinations:

```
proposed guard vs measurement: 0 disagreements
```

including the two the flag misses and the half turn both call safe. The one shape that needed care is 1x1, where a quarter turn is a no-op: the guard excludes it, and the first version of the guard that did not exclude it disagreed with the measurement on three rotations.

The flag itself is left alone. It answers a narrower question, whether the pitch covers a logical row, and changing its meaning in place would quietly change a published field. What the caller needs is a different predicate, named for what it decides.

Nothing consumes either predicate yet, so this stays a specification until the frontend that copies rows is written.
## The bundle is a directory name before it is anything else

Metal discovery looks for a bundle whose directory is named after MetalPluginName. A plist that agrees with the kernel is not enough if the directory around it is named something else, and that failure is silent: nothing is found and nothing is logged. The layout is now laid out and judged:

```
the kernel names a plugin              ok     NativeAdrenoMetal
bundle directory exists                ok     out/gpu-bundle/NativeAdrenoMetal.bundle
bundle carries a plist                 ok     .../NativeAdrenoMetal.bundle/Info.plist
plist name matches the directory       ok     NativeAdrenoMetal vs NativeAdrenoMetal
executable name is a plain file name   ok     NativeAdrenoMetalPlugin
executable is built                    gap    NativeAdrenoMetalPlugin absent
identifier is reverse dns              ok     com.unixnu.NativeAdrenoMetal
7 check(s), 1 gap(s)
```

The one gap is the same file the import could not rebuild. Before this, the plist judge could pass while the bundle was never assembled, which would have been a green check on a directory that did not exist.

Two failure modes come with fixtures: a bundle directory named after something else, which reports the directory and the plist because the path moved with it, and a bundle present without its binary, which reports only the executable. The first fixture taught the assertion: expecting one failed check when the judged path disappears is wrong, and the two are separate facts.

The layout lives under out/ because it is a build product, not a source tree. What is checked in is the plist and the name.
## Who gets a GPU device is a text file

The plugin hands a device to a process only when the allow-list names it, and an absent list allows everyone. The recovered entry reads it, so the decision can be evaluated instead of guessed:

```
recovered plugin reads an allow-list: yes
packaging default list: vktest, mtltest

no file              vktest device  mtltest device  backboardd device  SpringBoard device
default list         vktest device  mtltest device  backboardd nil     SpringBoard nil
plus the compositor  vktest device  mtltest device  backboardd device  SpringBoard device
compositor only      vktest device  mtltest device  backboardd device  SpringBoard nil

SpringBoard reaches the GPU in 2 of 4 setups.
```

Two rows matter. The packaging default list is built for the test programs and leaves the compositor on the software renderer, which looks exactly like a working boot with no acceleration. And naming backboardd alone is not enough: SpringBoard asks for a device in its own name too, so a list with only the compositor still gives it nil.

Absence is the other way to allow everyone, and it is the one to be careful with: an empty file is a list that names nobody, while a missing file names everybody. A packaging step that creates the file unconditionally turns a working setup into a silent one.

The sibling notes record that a later generation of the plugin dropped the allow-list entirely. That is a real difference between the two generations rather than an inconsistency in the notes: the patches this port carries still have the reader, so the file has to ship with both names in it.
## The packaging step now says what it leaves out

The addon step defaults to vktest and mtltest and leaves the compositor out on purpose, which is the right default before the GPU path is trusted: a broken driver then cannot take the interface down with it. What was missing is that the run said nothing about the consequence. It now prints it, with the corrected list in the same line:

```
addon entry:   addons/NativeAdrenoMetal.clients
default list:  vktest, mtltest
composer gap:  backboardd, SpringBoard

the packaging step ships a list that gives the compositor no device, and that failure is silent: the
system boots, every window is composed on the software renderer.
fix: --clients vktest,mtltest,backboardd,SpringBoard

0 of 2 compositor processes reach the GPU with the shipped list.
```

The default itself is unchanged. Turning the compositor on is a decision that needs a boot behind it, and a default that silently makes that decision for whoever runs the script would be the same mistake in the other direction.

Three fixtures hold the judge to the plugin rather than to a wish: the current default reports both names, a list with backboardd reports only SpringBoard, and a list with both reports nothing. Two more pin the reading of the packaging script itself, that the default is read from its single-quoted form and that a double-quoted one would be missed rather than guessed.
## The package now describes itself

An addon is a binary the build produced, and the build log does not travel with it. Whoever picks up the file later has to be able to tell what is inside without trusting a transcript, so the packer writes one more entry, addons/NativeAdrenoMetal.manifest:

```
format NGPUADD2
bundle NativeAdrenoMetal
clients vktest,mtltest
compositor missing
```

The reader parses the artifact and checks it against that description:

```
the packer writes a manifest                   ok     manifest entry and count both present
the addon was built                            gap    missing .cache/gpu-user/gpu-addon.bin
1 check(s), 1 gap(s)
```

With an addon present the same reader reports the magic, the declared count against the files it found, whether the bundle travels in the addon, whether the clients file and the manifest are both there, and whether the manifest describes the list it is next to. A package that disagrees with itself is then found here instead of on a phone.

Three fixtures: a manifest that claims a client the list does not contain, which reports both the list and the compositor line; a count one too high, which reports the count; and a foreign magic, which is refused rather than half-read.

Writing the reader exposed a weakness in how it checks the packer. The first version looked for the entry name anywhere in the packer source, which the reader's own source also contains, so the negative fixture failed: a source-level stand-in cannot tell a file that writes the entry from a file that mentions it. The check now looks for the emitting call itself, assembled from parts so it does not match its own text, and the fixture passes.
## Three of the four pinned inputs are named, not checked

The build script lists a revision for each input in its header and the body checks that each one exists. Those are different promises, and the judge keeps them apart:

```
the header pins at least one input             ok     4 pin(s)
pin nativemetal is enforced                    gap    c6d29caad6d8 named in the header only
pin metal2vulkan is enforced                   ok     720ef1ce9ae2 checked in the body
pin AdrenoPM4 is enforced                      gap    445f8fe6d115 named in the header only
pin NativeMobileDisplay is enforced            gap    8666a9950c96 named in the header only
the build records what it used                 ok     writes PROVENANCE
the record survives the output reset           ok     written after the reset
every pinned input is one the build reads      ok     all 4 pinned input(s) appear in the input list
the recording loop writes into the record      ok     redirects into the record
9 check(s), 3 gap(s)
```

Metal2vulkan is the only input the body compares against a revision. The other three are trees or single headers prepared by hand, so a rev-parse is not available for them and the build cannot refuse a different one. Mesa and Turnip have no revision at all, only a version in prose for Mesa and nothing for Turnip.

What the build can do is write down what it actually used, which it now does: out/PROVENANCE, one line per input, the resolved HEAD where the input sits in a repository and a digest of the tree where it does not. Seven inputs, seven lines. Written after the output directory is cleared, so it describes the run that produced the products rather than a previous one.

Enforcing a digest for the three trees needs a value taken from a machine that has them; no such value can be invented here. Until then the record is the honest half of the promise, and the judge says which half is missing rather than reporting the header as if it had been verified.

Checking the edit itself: no shell parser is installed on this host, and the shell shim executes rather than parses, so the block is held to balance checks on its own text, three fixtures, and the fact that the real script is read back at nine points. That is weaker than running it, and it is labelled as such.
## The record of the inputs was the one product nothing checked

The build writes SHA256SUMS over its products, and PROVENANCE was not in it. That file is the claim about which inputs produced everything else, so of all the files in the output directory it is the one where an edit matters most, and it was the one an edit could pass unnoticed:

```
the build writes one digest file               ok     SHA256SUMS
every product is covered by the digest         ok     all 4 product(s) covered, 6 entries in the digest
a skipped product is only skipped when absent  ok     the list is built at run time
the output directory was inspected             gap    no --out given, so only the script was read
4 check(s), 1 gap(s)
```

Before the change the first verdict read not covered: PROVENANCE, and it was right. The fix is one word on the shasum line, and the judge holds it there: a fixture with the word removed reports exactly that check failing and nothing else.

The second fact the judge records is that mtltest joins the list only when it exists, so a machine without Xcode's Metal toolchain produces a digest over five products instead of six. The judge reads the run-time substitute as an optional product rather than as a missing one, which is the distinction that keeps the verdict honest: skipped and omitted are different, and only one of them is a gap.

Three dynamic checks run against an output directory when one is given: every entry in the sums matches its file, the record is present, and the record is itself listed. A product edited after the build is caught by the digest and by nothing else, which the fixture demonstrates by doing it.

Writing this judge also produced a bug in the judge: the conditional-product check searched from the shasum line to the first occurrence of the word SHA256SUMS in the file, which is in the header comment above it, so the search range was empty and the check reported a gap that did not exist. A wrong reading in the direction that looks like diligence.
## The entry table and the digest describe the same five files

Two lists decide what reaches the device: the shasum line in the build, and the entry table in the packager. A file in the table and not in the digest is installed without a recorded hash, so it can be replaced later and nothing notices. A digest entry that never ships is a hash that buys nothing. Cross-checked:

```
the build writes a digest                  ok     6 name(s)
the packager has an entry table            ok     5 entry(s)
every shipped file is digested             ok     all covered
digest entries that never ship are named   ok     PROVENANCE
entry names are distinct                   ok     5 distinct of 5
5 check(s), 0 gap(s)
```

The build-only name is PROVENANCE, which is the record itself and stays in the output directory. The two generated entries, the clients list and the manifest, are counted as generated rather than as gaps, because they are produced inside the packager and have no file to hash.

Reading the two files took three corrections. The entry table names a source either by index into the executables list or by a literal bundle path, and the first version of the reader split on the slash and kept a stray quote, so every binary read as bin/ 'vktest. The digest spans a shell line continuation, and anchoring the pattern on a closing parenthesis stopped it inside the run-time substitute, so the optional product was read as two names. And the file has an earlier shasum pipeline that hashes one file into the record, so the first match in the file is not the sums line: the pattern now refuses to cross a second shasum keyword, and the last match is the sums file.

The negative fixture had to be rebuilt once as well. Renaming an entry did not break the link, because the entry still pointed at the same source; removing the source from the digest is what reproduces the failure, and it reports exactly one check.
## The trust cache records are 16 bytes of digest and 4 bytes of flags in a 20-byte field

The packager appends a module whose entries are laid out as a 16-byte digest followed by four bytes of flags:

```
struct.pack('<I16sI', 2, ident, len(hashes)) + b''.join(h + bytes([2, 0, 0, 0]) for h in hashes)
```

The module header is the v1 shape, a version, a uuid and a count. The record is not: a v1 record is one 20-byte cdhash, so a reader of that format takes the four flag bytes as part of the digest. Every entry then ends in the same four bytes, which no set of real digests does:

```
the writer names its executables           ok     4 executable(s)
every executable is hashed                 ok     bytes.fromhex(cdhash(p)) for p in executables
the module is appended and written         ok     append and write
records carry a full digest                gap    4 record(s), 1 distinct tail(s): the last four bytes are the same in every record
```

Two readings are live and this repository cannot settle which one applies. If the loader reads 16 bytes of digest and 4 of flags, the writer is right and the shared tail is a version field. If it reads one 20-byte cdhash, as v1 does, then no lookup can ever match and the package trusts nothing. The judge reports the property that separates the two readings rather than picking one.

What the search established: there is no trust cache reader in this repository. The packager writes the file and nothing here parses it, so the consumer is in another component and the answer has to come from there. The search itself is the evidence, not a conclusion.

The tripwire is worth keeping because the failure is otherwise invisible: a trust cache that trusts nothing installs cleanly, and the refusal arrives later as an exec that dies with no argument attached to it.
## Correction: the trust cache layout was consistent, and the judge was wrong

The previous entry said the module declared a v1 header while writing 16-byte digests and four flag bytes, so a v1 reader would take the flags as part of a cdhash. That was measured against a stand-in hash that was 16 bytes long. The real hash is not:

```python
def cdhash(path):
    detail = subprocess.run(['codesign', '--display', '--verbose=4', str(path)], ...).stderr
    return re.search(r'^CDHash=([a-f0-9]{40})$', detail, re.M)[1]
```

Forty hex characters is twenty bytes. The record is therefore a 20-byte cdhash followed by a four-byte hash type, and the module declares version 2:

```
records carry a full digest                ok     version 2, 4 record(s) of 24 bytes, 4 distinct digest(s)
```

Version 2 with 24-byte records is self-consistent. The writer was right and the judge was measuring a shape the writer never produces.

The judge is now version aware: the version picks the record size, one is 20 bytes and two is 24, and a body whose length does not equal the count times the entry size is a gap. Three fixtures hold it there: the writer's own shape passes, a version 2 module holding 20-byte records fails with the arithmetic named, and a version with no known record size fails rather than being guessed at.

What the false reading teaches: a stand-in has to be the same size as the real value, or the check measures the stand-in. The 16-byte hash came from an earlier entry where the flag bytes were assumed to sit inside a 20-byte field, and every later reading inherited that assumption.
## The width that was wrong now has a check

The mistake last round was a number: a 40-character cdhash read as a 16-byte digest. Two things can be checked without running anything, and both are now checks:

```
packager->writer: writer DIGEST 20, packager widths [20]
0 hex width(s) read, 4 check(s), 0 gap(s)
```

The packager is where the cdhash comes from:

```python
return re.search(r'^CDHash=([a-f0-9]{40})$', detail, re.M)[1]
```

and the writer is where its width turns into a record size. Forty characters is twenty bytes, the writer stores twenty, and the record is that plus a four-byte tail for version two. The judge reads the character count out of the packager, halves it, and requires the writer constant to be one of the widths it produces. The two files never agreed by construction; they agree because something now compares them.

An odd character count is a gap on its own: half of it is not a whole number of bytes, so no digest can be stored in it. The judge reported one while it was still reading itself, which is the argument for excluding the reading script from its own scan.

Three fixtures hold the judge to failing: the real pair agrees, a packager reading 32 characters produces 16 bytes and is not among the writer widths, and an odd width is flagged without needing a second file.

What this does not check: whether the code that consumes the cache agrees with the record size it reads. That reader is on the iOS side, so the pair checked here is the half that exists in this repository.
## The record sizes now come from the header, and the table was wrong

The writer stamps version 2 and appends four bytes to a twenty-byte digest, which is twenty-four. That part was right. The table that decodes records was not:

```python
ENTRY = {1: 20, 2: 24}   # v2 adds a four-byte hash type to the same 20-byte digest
```

From `TrustCache/RawTypes.h`:

```c
typedef struct _TrustCacheEntry1 {
    uint8_t CDHash[kTCEntryHashSize];
    uint8_t hashType;
    uint8_t flags;
} TrustCacheEntry1_t;                 /* 22 */

typedef struct _TrustCacheEntry2 {
    uint8_t CDHash[kTCEntryHashSize];
    uint8_t hashType;
    uint8_t flags;
    uint8_t constraintCategory;
    uint8_t reserved0;
} TrustCacheEntry2_t;                 /* 24 */
```

Version 1 already carried the hash type and the flags; version 2 adds two more bytes, not four. The table said a version 1 record was twenty bytes, which would have placed every record after the first two bytes early, and the comment explained the wrong thing in a way that made it look considered.

Nothing read version 1, so nothing failed. That is the failure mode this check exists for:

```
header entry sizes: {1: 22, 2: 24, 0: 20}, module header: {0: 24, 1: 24, 2: 24}
the header defines entry sizes             ok     {1: 22, 2: 24, 0: 20}
every judged version is in the header      ok     header: [0, 1, 2]
the header module header is 4 + uuid + 4   ok     v2: 24
the judge table is read                    ok     {0: 20, 1: 22, 2: 24}
the judge table matches the header         ok     all versions agree
the writer stamps a version                ok     2
the writer tail completes the header record ok     digest 20 + tail 4 vs header v2 24
7 check(s), 0 gap(s)
```

Sizes are derived by parsing the structs, not remembered: each field counts its width, an array counts its macro resolved through however many names it takes, and version 0 counts its array typedef because it is not a struct. The hash-size macro is not defined in this tree, so the width codesign prints is supplied and the substitution is named in the source rather than hidden.

Two things the check refuses to guess: a table entry naming a version the header never defined is reported instead of compared against nothing, and a header field whose macro never resolves is a gap rather than a zero.
## The hash type is a number nothing in this tree defines

The writer stamps two bytes into every record: a hash type and a flags byte, `bytes([2, 0, 0, 0])`, with the four bytes completing a version 2 entry. Version 2 needs the type; nothing here says what two means. The header names the field and stops. Searching the sibling patch tree for the constants returns nothing, so the number cannot be confirmed from the tree it is written against.

It can be confirmed from a port that boots. The NX789J tree builds a version 1 trust cache for its baseband module and names both constants:

```python
CS_HASHTYPE_SHA256 = 2
CS_CDHASH_LEN = 20
body = b''.join(struct.pack('<20sBB', e, CS_HASHTYPE_SHA256, 0) for e in entries)
```

Four checks follow, and all four pass:

```
a sibling port names the hash type         ok     CS_HASHTYPE_SHA256 = 2, CS_CDHASH_LEN = 20
the writer stamps that hash type           ok     writer 2 vs sibling 2
the digest width agrees across ports       ok     sibling 20 vs writer 20
the sibling v1 record matches the header   ok     header v1 22 vs sibling 20 + 2
11 check(s), 0 gap(s)
```

The last one is worth more than the other three. It was derived from the header by counting fields, and it is the correction made last round when the table said twenty for version 1. An independent port writing twenty plus one plus one agrees with the count, which is the difference between a derivation and a guess.

What this still does not prove: that the kernel accepts a version 2 module at all, and that it reads the hash type the same way. Both need the image to boot.
## Which step has no judge

A green suite says the judges that exist pass. It does not say which steps have no judge at all, and those are the ones that fail quietly later. The pipeline is now a table, and each row names the judge that covers it or the reason nothing does:

```
the kernel publishes a plugin name and class         covered   nx769j-metal-plist.py
the bundle sits where discovery looks for it         covered   nx769j-metal-bundle-tree.py
the client list names the compositor                 covered   nx769j-metal-clients-ship.py
the sources are rebuilt from the patches             covered   nx769j-metal-import.py
the entry binary is compiled                         uncovered no macOS toolchain here and the file is one of the conflicts
the Rust ABI matches the qualified paths             covered   nx769j-metal-contract.py
every pixel format maps to a Vulkan one              covered   nx769j-metal-formats.py
the AIR container is recognised and cached           covered   nx769j-metal-air.py
the rotation kernel maps texels as documented        covered   nx769j-rotate-reference.py
the rotation parameter words are the kernel words    covered   nx769j-rotate-params.py
the stored extent ends where the writes end          covered   nx769j-rotate-extent.py
a row copy is refused where the mapping is strided   covered   nx769j-rotate-rows.py
the shaders are compiled for the target triple       covered   nx769j-shader-toolchain.py
the trust cache records match the header             covered   nx769j-trust-cache-layout.py
the digest width agrees across the files that use it covered   nx769j-digest-width.py
the device loads the driver and composites           uncovered needs a boot, blocked on a power cycle
16 step(s), 14 covered (4 with an open check), 2 uncovered
```

The two uncovered steps are the two that need hardware, and they are the two the whole pipeline exists for. That is worth stating plainly rather than leaving it for a reader to work out from a green count.

Covered is also not green. Four judges examine a step and still name an open check: no toolchain here, a triple that disagrees with the source, an executable that is not built, and a flag that misses two cases. The table prints those reasons in the row, and the uncovered reasons and the open reasons are both declared constants, so a step cannot become uncovered silently: a missing script or a script without a selftest downgrades the row.

Three fixtures hold the table: a present judge covers, a judge without a selftest covers nothing and is named, and a name that is not there is uncovered rather than assumed present. A fourth assertion keeps the open notes attached to scripts the table lists, so a note cannot outlive the row it describes.
## The check that asked for something the design cannot give

The AIR judge had a red row saying the call site does not go through the cache. The row was mine, and it was wrong in a way worth recording: the worker holds a locked cell and decodes inside it on first use, so a cache above the worker could not hand out a borrow that outlives the lock. The cache is for a caller that loads per call, not for a worker that loads once per instance.

What is true, and what the row says now:

```
from_air call site             ok     1 call(s) outside tests
one library per worker         ok     1 load(s) outside tests
the load sits behind a guard   ok     inside pipeline
11 check(s), 2 failed
```

The two remaining red rows are the triple: the shader is `air64_v28-apple-macosx26.0.0` where the target is iOS 16.5, and nothing here can recompile it.

Three things make the row able to fail, and all three are fixtures rather than readings:

- test code is cut at `#[cfg(test)]` before counting, so a fixture load in a test module does not make the count two, and a second production load after the first does;
- a decode on the draw path is named as such, because that is the failure the row exists for: one decode per frame instead of one per worker;
- a worker that never loads anything fails three rows instead of passing quietly.

The lesson is the row itself: a check that encodes my idea of the design will keep failing a design that is fine, and a permanently red row teaches everyone to ignore the colour. The row should encode the property the code needs, which here is one decode per worker behind a guard.
## The kernel is the sibling's file, and now that is a check rather than a sentence

The rotation kernel in this port was copied from the sibling port, which targets iOS 26. That is why its triple says macosx26.0.0, and it is why two rows in the AIR judge are red: they are comparing this target against a file that was never built for it. Provenance is now measured:

```
the sibling patch carries the kernel           ok        116 line(s)
this port has a copy                           ok        116 line(s)
the copy is byte for byte the sibling file     ok        39f5f540af99
the triple comes with the sibling file         ok        "air64_v28-apple-macosx26.0.0"
4 check(s), 0 gap(s)
```

Byte equality is the important part. A copy that has drifted is not the sibling file any more, and the judge says which of the four facts broke rather than reporting a diff nobody reads.

The two AIR rows are renamed to say what they measure and what the target is:

```
triple platform matches this target failed macosx, this target is ios
triple version matches this target failed 26.0.0, this target is 16.5
```

They stay red on purpose. The file cannot match this target until the kernel is compiled with a 16.5 toolchain, and pretending otherwise by relaxing the row would remove the only reminder that the shader is borrowed.

What the row cannot tell: whether the borrowed AIR actually runs on this driver. That needs the device, which is the same power cycle everything else waits for.
## The shader was read, not remembered

The reference implementation in Python was written from this IR, so comparing the two proves nothing on its own: they agree because the same person wrote both from the same reading. What changes that is reading the IR as a file and running it. The judge does that, evaluating the loads, compares, selects and products in the order the file states them:

```
8  x4   rot 1 store agree
8  x4   rot 1 load  agree
8  x4   rot 2 store agree
8  x4   rot 2 load  agree
...
24 combination(s), 0 disagree
```

Twenty-four combinations: three shapes, four rotations, both directions. Each one also checks the two word indices, with a word per texel of two, a stored stride of thirteen and a plane offset of five, so the products in the file are exercised rather than reduced to the identity. That part is independent of the reference: the formula comes from the parameter contract, not from the Python.

The comparison only has teeth if it can fail, so the fixtures tamper with the file itself: swapping the operands of the rotation-3 select and of the rotation-2 select each produce disagreements in exactly the rotation that was changed. The rotation-1 select is deliberately not on that list, and the reason is instructive: for a store its two operands hold the same value, so swapping them changes nothing. A fixture built on it would have looked like proof and proven nothing.

Two facts about the IR that the reading confirms rather than assumes. First, rotation 4 is not symmetric: its stored column is y when loading and the mirror of y when storing, while the reference carries the same asymmetry. That is the borrowed kernel's behaviour, not a slip in either direction. Second, the word loop is a separate basic block guarded by words-per-texel greater than one, so a one-word format never touches the second load and store.

What this still cannot say: whether the AIR this machine cannot compile runs on the Adreno 750. The arithmetic is checked; the target is not.
## The grid is the logical extent, and the guard is why the fallback is free

```
the call names its extent                    ok   self.plan.logical_width self.plan.logical_height 1
the extent is the logical one                ok   logical
the threadgroup fits the device              ok   256 thread(s)
the shader guards both axes                  ok   2 compare(s)
the grid reaches every logical texel         ok   2688x1216 over 2688x1216 texels
the grid does not reach every stored texel   ok   stored 1216x2688 needs 1216x2688
6 check(s), 0 gap(s)
```

dispatch_threads takes threads, not threadgroups, so the grid lands on the logical extent exactly and nothing is rounded. That is the right call, and it is worth naming why: for a quarter turn the stored extent is the transpose, so a grid built from it would be short in one axis and over-long in the other. The fixture proves the judge sees that, by passing a stored-extent grid and watching the coverage check fail.

The second reason the split matters is the guard. The shader opens with two unsigned compares and an and, on x against the logical width and y against the logical height, so threads outside the logical rectangle do nothing. That is what makes a rounded dispatch safe on a driver without non-uniform threadgroups: the same kernel, a threadgroup-sized grid, and the extra threads retire immediately. The guard is not redundancy to be removed for speed.

What is not established here: whether the Metal implementation on this device supports non-uniform threadgroups at all. The call used depends on it. If it does not, the change is one line, rounding the extent up to whole threadgroups, and the guard already covers the remainder. Recorded as an open risk rather than resolved, because resolving it needs the device.
## The plane offset has one home, and it is the shader

```
bindings carry no offset of their own  ok   4 binding(s), offsets [0], indices [0, 1]
the surface index adds the plane offset ok   poff + srel
the logical index does not             ok   add i64 %lrow, %lx
both indices swap on direction         ok   %sidx/%lidx vs %lidx/%sidx
the offset is in words                 ok   rust /4 True, gep i32 True
staging is exactly the logical texels  ok   4 shape(s), staging == logical in all
6 check(s), 0 gap(s)
```

The question was whether the staging view and the surface view share the same base. They do not share it, and there is nothing to share: both bindings are at offset zero, on slot zero and slot one, so the only base shift in the system is the one the shader applies.

```llvm
%sidx = add i64 %poff64, %srel        ; surface: plane offset included
%lidx = add i64 %lrow, %lx            ; staging: no plane offset
%ridx = select i1 %is_load, i64 %sidx, i64 %lidx
%widx = select i1 %is_load, i64 %lidx, i64 %sidx
```

Both directions get it right for a structural reason: the two indices are one select pair, so a store reads the logical index and writes the surface index, a load does the reverse, and the plane offset travels with the surface by construction. Two separate code paths could drift here. One pair cannot.

The staging buffer is exactly the logical texels, `width * height * bytes_per_pixel`, so the largest staging index, `(height - 1) * logical_stride + (width - 1) * wpt` words plus one texel, lands on the last word and not past it. Slack would hide an off-by-one row; there is none to hide in.

A note on how the judge got here: its first version read the binding numbers in the wrong order and reported offsets `[0, 1]`, which looked like a second base shift. The signature is buffer, offset, index, so the pair was offset zero with index one. The wrong reading of a correct file is the same failure as the earlier width error, in the harmless direction.
## Rotation 4 does not load what it stored, and rotation 1 proves it

```
rot 1  store bijective True   round trip ok
rot 2  store bijective True   round trip ok
rot 3  store bijective True   round trip ok
rot 4  store bijective True   round trip 20 texel(s) wrong, first (0, 0)
rotations sharing a store: 1 and 4 yes
their loads: different
with the mirror on both sides, rotation 4 round trips: True
```

The argument does not need a specification, only uniqueness. Rotation 1 and rotation 4 store the same map:

```python
rot 1 store: (x, y) -> (h-1-y, x)
rot 4 store: (x, y) -> (h-1-y, x)
rot 1 load:  (x, y) -> (h-1-y, x)
rot 4 load:  (x, y) -> (y,     x)
```

A load reads the surface coordinate that the store wrote, so on both sides the same map is correct, and the inverse of a bijection is unique. Two rotations with the same store cannot have different loads and both be right. Rotation 1 round trips, therefore rotation 4's load is the one that is wrong: it reads stored column `y` where it must read `h-1-y`, which is the store reflected in the stored column.

Changing the one operand makes rotation 4 round trip, and it also makes rotation 4 equal to rotation 1 in both directions. That is the interesting part of the finding: as written, the rotation table has three distinct quarter-turn behaviours and one value that is either a fourth behaviour with a broken load or a duplicate of the first. Nothing in this repository decides which; the kernel's `rotate_surface` defines the mode, and the shader is written to match it.

So the shader is not changed here. What changed is that the defect is now a check with a strict mode, so a build that wants it enforced exits non-zero, and anyone using rotation 4 for a load direction has a named failure instead of a mirrored picture.
## Mode 0 is a trap with a guard, not a live bug

```
modes named in the sibling patches: 0 (4 times), 3 (8 times)
rot 0 store extent 2688x1216 mapping 1216x2688 WRITES PAST THE ALLOCATION
rot 0 load  extent 2688x1216 mapping 1216x2688 WRITES PAST THE ALLOCATION
rot 3 store extent 1216x2688 mapping 1216x2688 fits
rot 3 load  extent 1216x2688 mapping 1216x2688 fits
mode 0 is named 4 time(s), and a plan is built only when the descriptor rotation is not 0: g1-adrenometal-nx789j.patch
```

The mapping treats zero like a quarter turn: stored column becomes `h-1-y`, stored row becomes `x`. The extent the Rust side allocates for zero is the unrotated one, 2688 by 1216, while the mapping touches 1216 by 2688. That is 1472 rows past the end of the plane, a factor of 2.2.

And zero is named four times in the sibling tree, so the overflow is not hypothetical in the text. It is unreachable in the code because of one line:

```rust
if descriptor.rotation != 0 {
    let plan = crate::rotation::plan_rotated_surface(...)?;
    let mut twin_desc = descriptor.clone();
    twin_desc.rotation = 0;      // the twin is a plain texture, not a second rotation
```

Zero is the descriptor saying the surface is not rotated, so no plan is built and the kernel is never dispatched. The zero on the twin is the same statement for the destination: it must not be rotated twice. The guard is the contract, and the mapping's behaviour at zero is the price of removing it.

## The reference was wrong before the finding could appear

The Python reference decided the stored shape with `(h, w) if rot == 2 else (w, h)`, which makes every value except two a quarter turn, including zero. The Rust side uses `is_quarter_turn(rotation)`, which is one, three and four. The two disagreed only at zero, so the disagreement never showed in a grid that ran one to four. With the reference corrected to the same predicate, the extent judge still reports four shapes and no mismatch, and the mode judge can now see the overflow.

Two lessons, both already paid for once. A reference that is right for the cases under test and wrong for the neighbouring case is still wrong. And a finding that needs two files to disagree will not appear while one of them is the thing being trusted.
## Which modes exist, and which ones anyone asks for

```
quarter turns in the Rust: [1, 3, 4]
requested by a caller: [3]
implemented but never requested: [1, 2, 4]
requested modes that do not round trip: none
```

Three facts, separate on purpose. The kernel implements four mappings and calls three of them quarter turns. The sibling tree asks for exactly one of them, three, and eight times over. The only mode a caller uses is the one mode that round trips.

Rotation four is therefore not a live defect. It is an implemented mode with no caller, and the only way it becomes a problem is somebody starting to use it. That is a condition a check can watch, so it does:

```python
broken = [rot for rot in sorted(requested) if inverse.round_trips(module, 2688, 1216, rot)]
```

`requested` is read from the patches, not written down. The day a caller passes four, four joins `requested`, `round_trips` says it fails, and the line becomes an alarm instead of a note. `--strict` then exits non-zero.

The selftest guards the alarm from the other side: it asserts that rotation four still fails to round trip on the current shader. If someone fixes the shader, that assertion turns red and forces the fix to be recorded rather than silently absorbed. A check that can only pass is decoration.

```
selftest ok
strict exit: 0
```
## Conflict counts measured revisions, not survival

Sorting the twenty-two rebuilt files by conflict count puts a four-line header first, because twenty-one conflicting lines on four lines of text is not a small file, it is a file replaced twenty-one times. The count says how often a patch series touched something. It does not say whether a file came out the other end.

Five structural facts do better, each one cheap and each one checked against a fixture:

```
starts    the first non-empty line opens a file, not a block
closes    the last line closes and the brackets balance
balanced  no prefix of the file closes more than it opens
repeats   no run of three identical consecutive lines
distinct  no name is declared twice
```

```
22 file(s), 3 importable, 17 fragment(s), 2 not judged
```

Two of the files that pass the first four fail the fifth, and that is the finding:

```
NativeBridgeMetalFrontend.h   11 decl(s), duplicates native_bridge_metal_set_surface_note x4,
                                        native_bridge_metal_set_lost_reason x4,
                                        native_bridge_metal_set_host_touch x3
bridge/NativeMetalObjects.h   10 decl(s), duplicates nmb_set_surface_note x3,
                                        nmb_buffer_new_no_copy_surface x3,
                                        nmb_buffer_host_alias x3
```

Both are several revisions of one header in one file. Each revision is legal C. Together they are not a file, and the declaration that exists in one revision only is the tell.

The same criterion checks something already landed and passes it for the right reason:

```
rebuilt shaders/rotate_surface.ll define count: 3
landed  shaders/rotate_surface.ll define count: 1
rebuilt 348 lines, landed 116 lines
```

The rebuild concatenated three revisions of the kernel. What is in the tree is one of them, so the import step collapsed it and the structural judge agrees with the artifact rather than with the rebuild.

An earlier version of this criterion counted any `name(` at line start and flagged the rotation module, which compiles and passes eighteen tests. A call is not a declaration. The fixtures now pin that: `fn f(){ f(); f(); }` is one function used twice, and `Err(e)` on two lines is not a duplicate declaration.

The honest limit: a file can pass all five and still be wrong inside a conflicted hunk. What the score answers is whether the text is a file at all, which is the question that decides whether importing it is worth anything.
## What the render server needs, and where it is written down

The plugin source cannot be imported, but the part that decides whether a process gets a device can still be read, and it is mostly a list of switches. Read out of the sibling patch:

```
MESA_LOG_FILE                        every client    /dev/console
M2V_BLOCK_MB                         every client    big ? 16 : 8
CA_DISABLE_FRAMEBUFFER_COMPRESSION   render server   1
CA_DISPLAY_EDR_HEADROOM              render server   1
CA_FP16_MIN_HEADROOM                 render server   1e30
CA_ALLOW_EDR_MIRRORING               render server   0
NB_MIN_COMMIT_MS                     Poster          100
CAEnableFramebufferCompression       render server   false
CAEnableIOSurfaceCompression         every client    false
13 requirement(s), 8 not recorded in this tree
```

Four of them exist because of what the driver cannot back. CoreAnimation will happily compose into a compressed framebuffer, and an IOSurface compression path, and an EDR headroom it reserves for a display that will never show it; each of those either hands the GPU a surface layout a Vulkan-backed driver does not implement or reserves memory the render server then cannot spare. The switches turn those paths off before the device is created, which is why they are set here and not later.

`M2V_BLOCK_MB` is smaller for a non-compositor because a test client does not need the same block size, and `NB_MIN_COMMIT_MS` slows the Poster board's commit rate, which is a workaround for one process and not a property of the GPU.

Eight of the thirteen appear nowhere in this tree. That is the finding: the checklist exists in a patch this port cannot import, so a plugin written from the imported files alone would create a device and leave all four compression and EDR paths on.

The judge reads the patch, attributes each switch to the process it applies to by finding the innermost enclosing `if`, and reports whether this tree mentions the name at all. The attribution needed a second try: an `if` without braces guards one statement, and a stack keyed on braces alone attributes every later statement to it. The fixture now pins both forms.
## Correction: the patch is not the file

The previous entry read `adrenometal-cc0a4e8-nx789j.patch` as if it were the file it edits. It is not: it carries the removed lines beside the added ones, and both revisions of `clientDevice` were parsed together. Three of the thirteen requirements it reported no longer exist in either revision's result, and the count was wrong.

Filtering to context and added lines gives the honest list:

```
candidate 0  m2v
candidate 1  as given
candidate 2  com.apple.metal/m2v
candidate 3  m2v
pack                       NativeAdrenoMetal.m2vpack
imported once per cache    True
imported by the compositor True
fallback sets optional     1
names why it is nil        no-cachedir, no-device
7 decision(s) read, 0 missing
```

The second correction is about the other column. `recorded` counted a name written into a document as a consumer of it, so documenting a requirement made it look implemented. Restricted to code, and excluding the judges themselves, which name variables in order to look for them:

```
12 requirement(s), 12 not recorded in this tree
```

Zero, not eight. Nothing in this tree consumes any of them, which is what the first version of the table should have said.

The cache order is worth reading as a decision rather than a list. Index 1 is the shared shader cache directory and takes no `m2v` suffix, because it is already Metal's directory; index 2 gets `com.apple.metal/m2v` inside the per-user cache, because a sandboxed process may be allowed to write there when nothing else is writable; index 0 is the shared read-write path that needs uid 501, a sandbox probe for `file-write-create`, and a writability test before it is tried at all. The loop tries them in order and takes the first that both makes its directory and accepts a write.

Two things follow that are easy to miss. The pack is imported once per cache directory, marked by an `imported` file created with `O_CREAT | O_EXCL`, and the compositor imports it immediately while other clients wait for the marker. And a device can exist with no usable cache at all: the fallback sets `METAL2VULKAN_SHADER_CACHE_OPTIONAL=1` and opens anyway, so a failure to write a cache directory is slower, not fatal.

The failure message distinguishes the two reasons, `no-cachedir` and `no-device`, which is why a nil device has a readable cause instead of none.
## The knobs, read from the line that prints them

The plugin announces itself once, when the render server opens the device, and that line is an inventory:

```
16 patch(es), 22 knob(s) printed, 11 variable(s) read
M2V_BLOCK_MB                         default 4          not recorded
METAL2VULKAN_DYN_FEEDBACK_LOOP       default 1          not recorded
METAL2VULKAN_INLINE_ENCODE           default 0          not recorded
METAL2VULKAN_PASS_FUSION             default 0          not recorded
NATIVE_METAL_PRIME_YIELD             default 1          not recorded
NATIVE_METAL_RS_SYNC_WAIT            default 0          not recorded
NATIVE_METAL_SURFACE_FLUSH           default 0          not recorded
TU_AUTOTUNE_ALGO                     default bw         not recorded
TU_AUTOTUNE_LOCAL_READ_GMEM          default 1          not recorded
TU_DARWIN_CLOCK_UPTIME               default 0          not recorded
TU_DEBUG                             default (empty)    recorded
boot arguments: gpu-prime=0, gpu-rs-sync=0, gpu-rs-sync=1, gpu-surface-flush=1,
                m2v-mac-family=0, m2v-msaa=0, m2v-msaa=1, tu-clock-uptime=1
11 variable(s), 10 not recorded in this tree
```

Pairing a printed label to its argument by position looked right for the first three and then drifted, because some arguments are expressions rather than `getenv` calls. The variables do not need pairing: every one is read through `getenv` with a literal fallback, so the fallback is the default, and the fallback is what a port needs to copy.

Eight boot arguments switch behaviour from the kernel command line. `gpu-prime=0` turns priming off; the rest are the same pattern for sync waits, surface flushes, MSAA and clock source. A bring-up that does not know they exist cannot tell a driver bug from a default the image chose.

Ten of the eleven variables appear nowhere in this tree. The one that does is `TU_DEBUG`, and it is named in a document rather than read by code, so even that is a note about a knob and not a consumer of it.

Reading all sixteen plugin patches newest first matters: the current default is the one the latest patch states, and reading only the newest file missed every variable and both boot arguments that earlier patches introduce.
## What the patch set cannot supply, counted

The prime path was the question: `primeEnabled` is computed in three patches and never used in any of them, because the file that consumes it is not here. That is not one missing file, so it is worth counting:

```
65 patch(es): 182 name(s) used, 85 never defined in added text, 49 of them called
-- called, so a rebuild fails at the link:
  gConstruct
  gDestruct
  gMissing
  native_bridge_metal_open
  native_bridge_metal_quiet_problems
  native_bridge_metal_recent_commits
  native_bridge_metal_system_cache
  nmb_binary_archive_release
  nmb_buffer_gpu_address
  nmb_buffer_length
  nmb_buffer_new_no_copy
  nmb_buffer_new_no_copy_releasing
```

Forty-nine symbols are called and defined nowhere in the added text of any patch. A patch that edits around a name proves the name exists in the file being edited; it says nothing about the file being available. Rebuilt from these patches alone, the plugin fails at the link on forty-nine names, and `native_bridge_metal_open` is the first of them, which is the entry point the whole device creation hangs on.

The other thirty-six are globals referenced without a call: counters, frame numbers, a commit lock, a device object. They fail at the same place for the same reason, one compilation unit earlier.

So the earlier statement that seventeen files cannot be imported was the smaller half of the problem. The larger half is that the files which import cleanly still reference a base this tree does not carry, which is why `primeEnabled` has a gate and no consumer and why the plugin log line exists without a call site.

This makes the remaining offline work a boundary rather than a task. What can be built here is the rotation path, its formats, its parameters, its dispatch, its bundle layout and its contracts with the compositor; what cannot is the plugin that would call them, because forty-nine of its dependencies are missing rather than unmerged.
## The flash, checked before the phone is touched

The flash is three commands and one physical action. What goes wrong is never the commands: it is a missing image, a backup whose hash no longer matches what was recorded, or a capture step nobody wrote down, found after the phone is in a state that has to be recovered. All of it is now one check that runs in a second:

```
the image to flash exists                ok   out/.../shot/boot-shot.img
it is a whole partition                  ok   100663296 bytes
it is the image that was built           ok   c0b158e788587258
boot_a backup exists                     ok   out/boot-backup-20261212/boot_a.orig.img
boot_a backup is the one recorded        ok   4b9dde5899810f5c
boot_b backup exists                     ok   out/boot-backup-20261212/boot_b.orig.img
boot_b backup is the one recorded        ok   ed207321139883df
nx769j-edl-sahara.py exists              ok   scripts/nx769j-edl-sahara.py
nx769j-firehose.py exists                ok   scripts/nx769j-firehose.py
nx769j-after-boot.py exists              ok   scripts/nx769j-after-boot.py
nx769j-battery-keys.py exists            ok   scripts/nx769j-battery-keys.py
capture-nx769j-screen.py exists          ok   scripts/capture-nx769j-screen.py
the programmer is on this machine        ok   /d/FastBOOT/NX769J/.../prog_ufs_firehose_sm8650_ddr.elf
13 check(s), 0 gap(s)
```

The order carries the reasoning rather than only the commands: the power cycle comes first because one HELLO exists per power state and the client has to be listening before the phone announces itself; `--devinfo` comes before any write because `is_unlocked` has to read 1; the read-back comes before anything else because an ACK is not a successful write.

Two things about the check itself were wrong first. The programmer was reported missing because the shell maps `/d/` to `D:/` and Python does not, so the path was translated; without that the harness would have refused a flash whose inputs were all present, which is the failure mode that teaches people to ignore harnesses.

The second was an assertion that measured the wrong thing: it required every checklist entry to be three characters long, when the entries are sentences. A check that passes for the wrong reason and fails for the wrong reason in the same line is worth naming, because the fix is not a threshold, it is asking what the entry is.

The observation checklist is the part that decides when items three and four are done, and it asks for more than a keypress: the side keys have to reach iOS as an HID report rather than a GPIO edge, and the battery has to agree with the Android-side decode within one step while no power-supply node reports an error. A lock screen that changes state is not enough on its own.
## The phone is already in EDL, and that is not the same as reachable

The port list answers a question the earlier rounds could only assume:

```
COM10  USB VID:PID=05C6:9008 SER= LOCATION=1-2.2
adb devices: (empty)
```

`05C6:9008` is the Qualcomm download port, so the phone is sitting in EDL right now, not booted into Android. That is why every adb command in the last rounds returned nothing, and it is a different fact from the one it looks like: the phone is in the state the flash needs, and still silent.

Listening for fifteen seconds produced no HELLO. Sending Sahara `RESET` and listening for twenty-five more produced none either, and the port did not detach, so the phone is exactly where it was. The rule recorded earlier holds and now has a measurement behind it: one HELLO exists per power state, it was consumed, and neither waiting nor a host-side reset creates another.

```
sent reset
no hello within 25 second(s)
```

So the remaining action is unchanged and now precise: a physical power cycle, then listen, and nothing else will do it. The host side is finished and checked:

```
pyserial is installed                ok   3 port(s)
COM10 is enumerated                  ok   COM8, COM9, COM10
it is a Qualcomm download port       ok   USB VID:PID=05C6:9008 SER= LOCATION=1-2.2
the programmer is readable           ok   1553396 bytes
it is a 32-bit little-endian ELF     ok   32-bit le
its hash is pinned here              ok   01e4f38fd9ffff20
6 check(s), 0 gap(s)
```

The programmer is identified from its own header rather than its filename, because the file is chosen by a path that a tool wrote: an ELF magic, a 32-bit class and little-endian byte order are what the Sahara client needs to serve it, and the hash is what makes a second attempt comparable to the first.

The judge reports the port and the port type separately for the same reason: a serial port at that name that is not `05C6:9008` would be a Bluetooth link, and treating it as a download port would produce a handshake timeout that looks like a dead phone.
## Three layers, measured in one command

The phone sits in EDL and says nothing. Rather than re-derive that every round, the state is now one command:

```
listen             silent
after reset        silent
after configure    silent
3 layer(s), 3 silent
```

Each layer is a place the device could answer and does not. Listening covers the bootrom announcing itself. The Sahara reset covers the case where it is waiting to be re-armed by the host. The configure request covers the case where the programmer already loaded and it is waiting for XML. All three wrote nothing to flash: a listen, a five-byte reset packet, and a configure string.

The firehose client agreed, in its own words: it reached the point of sending a read request and got an empty response after ten seconds, which is a timeout rather than a refusal. That distinction matters, because `read refused:` with nothing after the colon reads like the device said no, and what happened is that it said nothing.

Two host-side routes were tried and are now closed with evidence rather than memory. `fastboot devices` is empty, so the download port is not a fastboot interface. Restarting the device node is refused:

```
pnputil /restart-device "USB\VID_05C6&PID_9008\7&2E3FCB7B&0&2"
无法重新启动设备: 拒绝访问
```

which is the same missing administrator token seen before, and the reason no software re-enumeration can substitute for the physical power cycle.

The port itself opens and its modem lines all read low, which is normal for a download interface and is not the phone being absent: the device node is present under `USB\VID_05C6&PID_9008`, the port opens, and writes are accepted. What is absent is the answer.
## The side keys agree in four places, and the fourth key has no producer

Three files each hold a copy of the key mapping and the header holds the numbers. A key can be wired and still do nothing in iOS if they disagree, and no boot log would say so: the edge is delivered, the usage is wrong, and the window server ignores it.

```
0  kHIDUsage_Csmr_Power             0x30   readme kHIDUsage_Csmr_Power             agree
1  kHIDUsage_Csmr_VolumeIncrement   0xE9   readme kHIDUsage_Csmr_VolumeIncrement   agree
2  kHIDUsage_Csmr_VolumeDecrement   0xEA   readme kHIDUsage_Csmr_VolumeDecrement   agree
3  kHIDUsage_Csmr_Menu              0x40   readme kHIDUsage_Csmr_Menu              unreached
4 key(s) mapped, 0 disagreement(s), 1 never sent by the driver
```

The chain runs from the driver's `constexpr int kKeyPower = 0; kKeyVolumeUp = 1; kKeyVolumeDown = 2;` through `sweet_hid_key_ex`'s usage array to the header's numbers, and every index the driver sends carries the usage its name promises. Volume up is `VolumeIncrement` at index 1, not `VolumeDecrement`: that is the mistake the table exists to catch, because both would deliver an edge and only one scrolls the slider the right way.

The fourth slot is a different fact, and the judge reports it as `unreached` rather than a disagreement: `kHIDUsage_Csmr_Menu` is in the service array and in the documented table, and the driver never sends index 3 because it has no home key. Nothing is wrong. What is wrong is calling that documented.

The fixtures hold the two failure directions apart. Swapping the two volume usages in the service makes both indices disagree. Naming `VolumeUp` at index 2 in the driver, where the table has `VolumeDecrement`, makes exactly that index disagree while power stays agreed. And a README that promises `0x31` for power while the header says `0x30` is a disagreement with the mapping intact, which is the case that reads as documentation drift rather than a bug.

The driver's own fault handling is worth noting beside this: after a sample fails it releases held keys through the same entry point, and it parks after a fault budget. A key that stays down across a failed read would otherwise look like a stuck volume button, and the release path exists because of it.
## Every battery reading reaches the service, and two of them through a rating

```
percent_hundredths      1 use(s)   1 publish(es)  published
voltage_uv              2 use(s)   1 publish(es)  published
current_ua              1 use(s)   2 publish(es)  published
temperature_hundredths  4 use(s)   2 publish(es)  published
present                 1 use(s)   1 publish(es)  published
charge_uah              2 use(s)   1 publish(es)  published
usb_type .. typec_cc_orient (11)   0 publish(es)  in a helper
6 field(s) reach a publish call, 11 reach one through a helper that publishes a rating
17 field(s), 0 never read
```

A field decoded and dropped is invisible in a boot: the battery appears, the percentage is right, and one number is simply never published. The eleven `usb_*` fields are not dropped, they take a longer path: `compute_adapter_rating` turns them into a rating and the publisher publishes that as `kIOPMPSAdapterDetailsKey`. Raw USB voltage is not something iOS displays, so publishing the derivation instead is the right shape.

The judge took four corrections before it could say that, and each was the same mistake in a different place. It matched a publish call on the same line as the field, so a call whose argument sits on the next line looked unpublished. It then tracked the local a field is read into, and published nothing because it had located the wrong function: the extern C `Nx769jBatteryReport` unwraps the state, and the method that publishes is `Nx769jBattery::report`. It chose the first publish marker in the file, which is a wrapper definition rather than a call site. And it counted a brace-balanced body from a point after the opening brace, which returned a fragment.

A judge that reports eleven dead fields in a driver that publishes eleven derived ones is not finding a bug, it is failing to read. The fixtures now pin the two shapes that mattered: a field read into a local and published from the local, and a field whose publish call spans lines.
## Two copies of the programmer are the same bytes, and COM10 needs its extended name

```
prog_ufs_firehose_sm8650_ddr.elf   1553396  01e4f38fd9ffff20
firehose.elf                       1553396  01e4f38fd9ffff20
7 check(s), 0 gap(s)
```

The vendor tree carries the programmer twice, once beside the firmware and once inside the flash tool. They are byte identical, so the flasher's path is a preference and not a different upload: the device receives the same 1553396 bytes either way. `nx769j-edl-ready.py` now compares the two hashes instead of assuming it, because two files with one name and different bytes would be the kind of thing that shows up as a build that works only from one directory.

The uncommitted change in `nx769j-flash-boot.py` was the port name. Both vendor tools take a bare COM name and pass it to `CreateFile`, which resolves a single digit and fails for two, so `COM10` has to arrive as `\\.\COM10`. The tools report that failure as a port that could not be opened, which reads exactly like a device that stopped answering, and it cost a round of chasing the phone instead of the string.

`scripts/nx769j-sahara.py` passes its own selftest and predates the EDL client that is now maintained; it is committed so a passing harness stops sitting outside version control. The two vendor logs moved under `out/sahara-attempts/`, where the scratch tree keeps evidence without cluttering the root.
## Where the plugin's missing symbols actually live: 74 in the patch base, 9 unseeable

```
85 name(s) the plugin needs and its own patches do not define, across 416 candidate file(s)
  0 have a body elsewhere in the tree, so the build is missing an object
  2 are declared somewhere but no body exists
  74 appear in patch context, so the tree the patches apply to owns them
  9 appear in no vendored text and no patch context, so only the base tree can settle them
-- declared here, body expected from the upstream tree:
  native_bridge_metal_open
  nmb_function_attribute_count
-- unseen here, with the line that uses it:
  gNoAnswerCache                    g29-v58-frontend.patch: if(!gNoAnswerCache && family>=1000 && family<1128)
  gPipelines                        g35-v58-frontend.patch: gPipelines++;if(error)*error=nil
  gSurfaceImportsReleased           adrenometal-cc0a4e8-nx789j.patch: static void releaseSurface(
  gTileDispatches                   g24-v58-adrenometal.patch: const std::array<uint64_t,3> threads=
  nmb_command_buffer_signal_event   g24-v58-adrenometal.patch: nmb_command_buffer_signal_event(cb->_handle)
  nmb_command_buffer_wait_event     g24-v58-adrenometal.patch: nmb_command_buffer_wait_event(cb->_handle)
  nmb_sampler_gpu_resource_id       g9-adrenometal-srgb-rt.patch: MTLResourceID rid={nmb_sampler_gpu_resource_id(
  nmb_texture_get_bytes             g10-m2v-lenient-attachment-usage.patch: nmb_texture_get_bytes(
  nmb_texture_gpu_resource_id       g9-adrenometal-srgb-rt.patch: MTLResourceID rid={nmb_texture_gpu_resource_id(
```

"The plugin cannot be linked" was true and useless. It is four different statements, and only one of them is about missing code.

Nothing in this repository defines any of the 85, which is expected: the patches are a delta and the tree they apply to is fetched at build time, pinned in the sibling docs at `UniXNU/AdrenoMetal cc0a4e8` and `metal2vulkan 46e7cc96`. Seventy-four of the names show up in a patch's context lines, meaning the base file was already using them, so those are owned by that pinned tree. Two are the plugin's own C entry points, declared and never defined here, which is what a stable ABI looks like from the caller's side.

The nine that remain are not provably missing. A definition in a base file that no patch touches leaves no trace in a patch set, so this repository cannot decide them either way. What can be said is narrower and still worth saying: no vendored text defines them, no patch context shows them, and each one has a line that would fail to link if the base does not have it.

The judge also scanned 130 more files than before, because the first version only globbed `*.patch` under the vendored tree and skipped the standalone `.mm` sources sitting beside them. That is the third time this port has caught the same mistake in a different judge: the search space was narrower than the claim drawn from it.
## The GPU work is four stages behind a missing executable, and one shader of ours names the wrong target

```
the 3/4 image exists and is 96 MiB             ok    c0b158e788587258
the bundle carries its Info.plist              ok    Info.plist
the bundle carries its executable              gap   absent: the plugin cannot be installed yet
every entry in the kernel series resolves      ok    85 entries, 0 missing
the GPU patch set is here                      ok    65 patches
the symbol split is measured, not assumed      ok    base 74 / unseeable 9
every AIR target is text, so none is frozen    ok    4 editable / 0 frozen
the shader toolchain is absent, so the retarget waits ok    2 gap(s) recorded by its own judge
7 of 8 precondition(s) met; stages S0 and S1 are reachable; S2 to S4 need the plugin executable
```

Five stages, ordered by what each can prove: the device reaches iOS, the Metal stack appears in the log, the frames advance (which software compositing cannot fake), rotation lands on the stored surface, and the boot arguments took effect. Only the first two are reachable while the bundle has an `Info.plist` and no executable, and the plan says so instead of listing five stages as if all five could run tonight.

Each stage names the command, what to see, and what a wrong result means. The third stage is the one that separates the two worlds: two captures taken during an animation must differ, because a stalled or software compositor cannot produce two different frames. That is a cheaper discriminator than reading a driver log, and it does not depend on the log's wording.

Two things the plan caught about its own preconditions. It required 82 entries in the kernel series because `AGENTS.md` said 82; the file has 85, so the count was stale and the record now says 85. A count is the wrong shape for that check anyway, since it drifts the moment the order grows: what has to hold is that every entry resolves to a patch file, which is what it now measures.

The second: the AIR retarget is four sites, all text, and none frozen in a compiled module. One of the four is ours, `package/gpu/metal/shaders/rotate_surface.ll`, which declares `air64_v28-apple-macosx26.0.0` because it was copied byte for byte from the sibling port that targets iOS 26. Editing the platform in that line is a name change; the air version is the compiler's statement about language features and cannot be chosen by editing, so the retarget stays open until a toolchain that targets iOS 16.5 is present. The judge prints that distinction rather than a confident replacement line.
## The frame comparison passed before the change, so it attests nothing

```
frame-001.png against frame-002.png: 13.9999% of pixels moved, largest channel difference 255
S2 reading: advanced
frame-002.png against frame-003.png: 14.3964% of pixels moved, largest channel difference 255
frame-003.png against frame-007.png: 14.0638% of pixels moved, largest channel difference 255
```

Those are three pairs from the capture set of the image that already boots. The plugin executable is absent, the compositor is the software path, and the picture still moves fourteen percent of its pixels between consecutive captures - because it is a lock screen with a clock and a caret, and it redraws.

The bring-up plan said S2 was the stage where software compositing could not follow: two captures during an animation must differ. Measured against the images on hand, that expectation is already met by the build that has no GPU path at all. **A check that passes before the change cannot attest the change.** S2 now asks for both halves: pixels moved above the threshold, and the console naming Metal as the compositor's renderer. The pixel half alone is the baseline, and the baseline is what the printout now calls it.

The instrument had to be built to see that. Comparing file bytes would have answered a different question, since two encoders can differ in metadata while the picture is the same; so `nx769j-frame-delta.py` decodes both PNGs with zlib and no image library, the same way the capture writer builds them, and reports the fraction of pixels that moved plus the largest channel difference. Three readings, because 'a few pixels moved' is neither a redraw nor a stall: identical, static, advanced. Different geometry is reported as a mispaired capture rather than as a difference.

The fixtures pin what the thresholds mean: a single pixel out of forty-eight is 2.08 percent of the picture and reads as advanced at a threshold of 0.001, and the same pair reads as static at 0.5. That is the whole point of asking for a fraction instead of an opinion.
## The bridge is called consistently, so a stub needs one signature per symbol

```
native_bridge_metal_first_problem      2  adrenometal-cc0a4e8-nx789j.patch:186  (problem, sizeof problem)
native_bridge_metal_last_commit_age_us 0  g26-v58-adrenometal.patch:163  ()
native_bridge_metal_recent_commits     1  g26-v58-adrenometal.patch:105  (250000)
nmb_argument_encoder_alignment         1  g9-adrenometal-srgb-rt.patch:176  (_handle)
nmb_argument_encoder_constant_data     2  g9-adrenometal-srgb-rt.patch:215  (_handle,index)
102 called but never defined, 0 with conflicting arity
```

One hundred and two bridge symbols are called and defined nowhere in the patch set. Every one of them is called with a single arity, which is the property that matters before a stub is written: one signature per symbol satisfies every caller. A symbol called with six arguments in one place and seven in another would mean one of the two callers is already broken, and no stub could satisfy both.

The number did not start at zero conflicts. Three separate readings produced conflicts that were all artifacts. A declaration read as a call gave `nmb_buffer_new_no_copy_releasing` an arity of 1 next to the six its call site passes; the fix distinguishes a body from a call by whether a type word precedes the name, with the control keywords kept on the call side so `return nmb_new(...)` stays a call. A Rust call written one argument per line with a trailing comma counted seven for six arguments; a trailing comma is punctuation. And the first corpus read only the added lines of patches, missing every symbol that ships as a whole source file beside them, which reported nothing at all.

What is left is honest and useful: 102 names, each with the arity it is called with and the file and line to read its types from. The plugin cannot be linked from the patch set, but the surface a stub has to cover is now enumerated rather than guessed.
## The bundle has to carry the Vulkan driver beside the plugin

```
the kernel names a plugin                    ok   NativeAdrenoMetal
the source asks for the driver by this name  ok   libvulkan_freedreno.dylib
bundle directory exists                      ok   out/gpu-bundle/NativeAdrenoMetal.bundle
bundle carries a plist                       ok   .../Info.plist
plist name matches the directory             ok   'NativeAdrenoMetal' vs 'NativeAdrenoMetal'
executable name is a plain file name         ok   NativeAdrenoMetalPlugin
executable is built                          gap  NativeAdrenoMetalPlugin absent
identifier is reverse dns                    ok   com.unixnu.NativeAdrenoMetal
the Vulkan driver sits beside the plugin     gap  libvulkan_freedreno.dylib absent
the client allowlist is optional             ok   NativeAdrenoMetal.clients absent, so every client is allowed
10 check(s), 2 gap(s)
```

The plugin does not link a Vulkan driver, it finds one at runtime. `turnipLibraryPath` tries `/redwood/lib/RedwoodMetal.bundle/libvulkan_freedreno.dylib` first and then the directory of its own image, and returns false if neither is readable, which the caller logs as `no-turnip` before there is any device at all. A bundle with a correct plist, a correct directory name and a built executable still composites nothing if the library is not beside it, and nothing about that failure mentions the missing file.

So the layout check now asks for the driver, and the driver name is checked against the source in the same pass rather than trusted from a constant. The second new row is deliberately not a gap: `NativeAdrenoMetal.clients` is an allowlist read through `requestedPath`, and its absence means every client is allowed, so a missing file is the permissive default rather than a fault.

Two gaps stand where one did. Neither is a new defect; one was invisible because the layout check only knew about the executable.
## Three files the plugin reads at runtime, and only one of them is fatal

```
NativeAdrenoMetal.clients          optional  ok
                                             source:128, absent is optional
libvulkan_freedreno.dylib          fatal     gap: absent in the bundle
                                             source:327, absent is fatal
NativeAdrenoMetal.m2vpack          optional  ok
                                             source:385, absent is optional
3 runtime file(s), 1 fatal, 1 gap(s)
```

The plugin takes two paths to a file. `turnipLibraryPath` looks for the driver and refuses when it is not found. `requestedPath` looks in `/redwood/lib/` and then beside its own image, and the two callers disagree about what a miss means: a missing client allowlist allows every client, and a missing pipeline pack skips the import and lets the device open with an empty cache. So the cost of absence is read from the source rather than assumed from the name: the lookup is fatal when a return nil follows it within a dozen lines, and optional otherwise.

Reading this cost the judge two corrections, both the same shape as the ones before it. The first match of each lookup is its definition, so the driver was classified by the body of `turnipLibraryPath`, where a failed snprintf returns false, rather than by the call site where the failure is fatal. Told apart by the first parameter, since a declaration begins with a type and a call does not, the offset landed on the parenthesis rather than after it, which classified nothing and left the definition in place. Both are the same mistake: a definition is not a use.

One of the three is a gap and it is the one that stops the device. The other two are absences the plugin is built to accept.
## The driver cannot be produced on this machine, and the recipe says exactly what is missing

```
the Mesa patch this build applies              ok   g23-v58-turnip-bda-preamble-ir3.patch
the Mesa source tree                           gap  /root/hakios-nx789j-gpu/mesa-gpu
the meson from its venv                        gap  /root/hakios-nx789j/mesa-venv/bin/meson
the build directory                            gap  /root/hakios-nx789j-gpu/out
the output name matches what the plugin opens  gap  libvulkan_freedreno_gpu23.dylib vs libvulkan_freedreno.dylib
1 of 5 input(s) present; recipe from apply_build_turnip_g23.py
```

The plugin refuses to open the device without `libvulkan_freedreno.dylib` beside its image, and that library is built, not linked. The sibling port builds it in WSL from a Mesa tree with its own patch series; the twenty-three builders are numbered and each builds on the last, so the newest one is the recipe. Read from that script rather than from its prose, the recipe needs a Mesa tree, a meson kept in a virtual environment beside the tree, a build directory, and the patch that this step applies.

Of the five, one is here: the patch. The Mesa tree, the meson and the build directory are all under `/root` in a WSL tree that does not exist on this machine, which is why the paths are asked of WSL rather than mapped onto a drive letter, where `/root` would silently become `D:/root` and a missing tree would look present.

The fifth row is not about presence at all. The builder names its output `libvulkan_freedreno_gpu23.dylib`, and the loader asks for `libvulkan_freedreno.dylib`. A build that succeeds and lands under the suffixed name still fails the lookup, and the failure reads in the log as a device that would not open. Whatever produces the bundle has to rename it, and the row exists so that this is stated once instead of rediscovered after a build.

A gap stated with the exact path it looked at is worth more than a gap stated as a name: the first can be closed by putting the tree there, the second only by guessing.
## The toolchain is not a package, and WSL is empty of it

```
the Mesa patch this build applies              ok   g23-v58-turnip-bda-preamble-ir3.patch
the Mesa source tree                           gap  /root/hakios-nx789j-gpu/mesa-gpu
the meson from its venv                        gap  /root/hakios-nx789j/mesa-venv/bin/meson
the build directory                            gap  /root/hakios-nx789j-gpu/out
the output name matches what the plugin opens  gap  libvulkan_freedreno_gpu23.dylib vs libvulkan_freedreno.dylib
the CLT_BIN the build calls                    gap  /opt/unixnu-linux/CommandLineTools/usr/bin
the CODESIGN the build calls                   gap  /root/hakios-nx789j/host-bin/codesign
the INT the build calls                        gap  /opt/unixnu-linux/CommandLineTools/usr/bin/install_name_tool
the NM the build calls                         gap  /opt/unixnu-linux/CommandLineTools/usr/bin/nm
the STRIP the build calls                      gap  /opt/unixnu-linux/CommandLineTools/usr/bin/strip
1 of 10 input(s) present; recipe from apply_build_turnip_g23.py
```

The builder shells out to `install_name_tool`, `strip` and `nm` from `/opt/unixnu-linux/CommandLineTools/usr/bin`, and to a `codesign` kept beside the tree. None of those is in a distribution package: they are Apple's CommandLineTools for Linux, installed at that path, and the driver is linked with them rather than with the host compiler. Installing `clang` and `meson` from apt would satisfy the names and not the build.

WSL itself is in better shape than the paths suggest. The distro runs, `git` and `python3` are there, `sudo` is passwordless, sixteen cores and 954 GB free, and the network answers through a proxy. What is missing is `meson`, `ninja`, every compiler, `cmake`, `make`, and the whole `/opt/unixnu-linux` tree. So the gap is not a broken environment; it is an environment that was never set up for this build.

Which makes the remaining work on the driver a setup rather than a repair: fetch CommandLineTools for Linux into `/opt/unixnu-linux`, clone Mesa, create the virtual environment the builder expects `meson` in, apply the numbered patches up to `g23`, build, and rename the output. Each of those steps writes down a path this table already names, which is the point of reading the recipe out of the builder instead of out of its prose.
## Five of the six tools were already installable, under other names

```
clang              ok   /usr/bin/clang Ubuntu clang version 18.1.3 (1ubuntu1)
install_name_tool  ok   /usr/bin/llvm-install-name-tool-18 llvm-install-name-tool, compatible with cctools install_name_tool
nm                 ok   /usr/bin/llvm-nm llvm-nm, compatible with GNU nm
strip              ok   /usr/bin/llvm-strip llvm-strip, compatible with GNU strip
codesign           gap
ld64               ok   /usr/bin/ld64.lld-18 Ubuntu LLD 18.1.3
5 of 6 tool(s) answer; the recipe reads them from /opt/unixnu-linux/CommandLineTools/usr/bin
```

After `apt-get install clang lld llvm ninja-build meson`, the recipe's five unbuilt tools exist on this machine under LLVM names, and `/opt/unixnu-linux/CommandLineTools/usr/bin` now holds symlinks with the names the builder calls: `clang`, `install_name_tool`, `ld64`, `nm`, `strip`. The driver input table went from 1 of 10 present to 5 of 10.

`ld64` is the one that had to be refused a candidate. The first mapping offered `ld`, and GNU ld answers `--version`, so it read as satisfied while being unable to emit Mach-O at all. A tool that answers to the name and cannot do the job is worse than a gap, so the mapping now lists only `ld64.lld` and the fixture asserts that `ld` is not in it.

Two readings cost time on the way there, both of the same kind. Quoting a shell line through `wsl.exe` mangled it, so every probe came back empty and the table said 0 of 6 while `clang` was installed. Writing the probe to a file under the repository and running that file by its mount path fixed it. Then the probe script itself contained a literal `command -v %s`, because the format string was never applied: the same zero, from a different mistake. What settled it was the shortest possible question, `wsl -- bash -c "which clang"`, answered with a path.

The absent one is `codesign`. The recipe keeps its own beside the tree, and `ldid` is not in the distribution, so it has to be built from source. Everything else the nine remaining rows need is now a clone, a virtual environment, a build, and one rename.
## The compiler half works, and the linker half does not

```
clang emits an arm64e object           ok   cpusubtype 2
and names iOS 16.5 as its target       ok   ios 16.5.0
ld64 links a dylib at all              ok   ftype 6
and keeps the arm64e subtype           gap  object 2, linked dylib 0
lld even names arm64e                  gap  0 mention(s) in ld64 --help
5 check(s), 2 gap(s)
```

The recipe compiles arm64e and then asserts that the linked dylib is arm64e. Those are two different claims, and measuring them apart turns a guess into a boundary. Ubuntu clang 18 emits a genuine arm64e Mach-O object whose `LC_BUILD_VERSION` names `ios 16.5.0`, which is the half that had to be assumed before. The linker accepts `-arch arm64e` without complaint and emits a dylib with cpusubtype 0: plain arm64. `ld64 --help` never mentions arm64e at all.

So `libvulkan_freedreno.dylib` cannot be produced on this host by this toolchain, no matter how many of the recipe's inputs are filled in. The numbers come from the file headers rather than from a tool's opinion: the object carries cpusubtype 2, the dylib carries 0, both read out of the Mach-O header at offset 8.

Filling in the inputs meanwhile went from five of ten to six. The venv now exists at the exact path the recipe names and reports meson 1.12.1, and that exposed a defect in the table itself. The venv lives under `/root`, which the login user cannot traverse, so a plain existence test said absent for a file that is there. Asked as root, it answers present. The row now carries three states and prints `(root only)`, because a path the builder can read and the login user cannot is neither missing nor the same as one everybody can read.

Two other things were of the same kind and are worth naming. Shell quoting sent through `wsl.exe` produced nothing three times, including one probe that reported zero tools while clang was installed; every probe that survived is now a file in the repository run by its mount path. And a `try` loop that ran five linker flag combinations reported `no output` for the two that failed, which is the right answer only because the loop asked whether the file existed rather than what the linker said.
## The linker was never the problem: one byte was

```
clang emits an arm64e object           ok   cpusubtype 2
and names iOS 16.5 as its target       ok   ios 16.5.0
ld64 links a dylib at all              ok   ftype 6
and the object signs a frame           ok   2 signing instruction(s)
and the link keeps them                ok   2 in the dylib
and keeps the arm64e subtype           gap  object 2, linked dylib 0
lld even names arm64e                  gap  0 mention(s) in ld64 --help
7 check(s), 2 gap(s)

dem.dylib: subtype 0 -> 2, 65856 bytes, written to dem.dylib.arm64e
original sub=0  relabeled sub=2
bytes differing: 1
```

The previous round said the linker could not produce an arm64e library. That was wrong, and the way it was wrong is worth keeping. The probe counted `pacibsp`, `autibsp` and `retab`, which are the B-key and return-authenticate spellings. Darwin arm64e signs frames with the A key, so the instructions are `paciasp` and `autiasp`, and the count was zero for a reason that had nothing to do with the toolchain. Compiling a function with a live frame and counting the right mnemonics gives two signing instructions in the object and two in the linked dylib: the link preserves them.

Signing is also not implied by the triple. `-target arm64e-apple-ios16.5` alone produces plain `stp x29, x30`; `-mbranch-protection=pac-ret` is the flag that turns signing on. Both facts were unmeasured before and are now pinned by a fixture.

What actually fails is one word. `ld64.lld` writes cpusubtype 0 while the object carries 2, so the library is arm64e code wearing an arm64 label, and its help text never mentions arm64e at all. Setting that word to 2 produces a file where exactly one byte differs from the input, the signing instructions are still there, and the header reads arm64e. That is a self-consistent artifact, not a proven loadable one: whether iOS accepts a relabeled library is a runtime question that needs the device.
## The shader was never waiting on a compiler

```
target triple = "air64_v28-apple-ios16.5.0"          (was macosx26.0.0)
llvm-as: exit 0, 3808 bytes
retargeted.ll.bc: 3904 bytes, header de c0 17 0b      (wrapped bitcode)
12 check(s), 0 failed
```

The rotation shader is LLVM IR, not MSL source, so producing its bitcode never needed the Metal frontend that Xcode ships. `llvm-as` from the Ubuntu toolchain assembles it and writes a **wrapped** Darwin module, the `de c0 17 0b` header a metallib expects, and the retarget to `ios16.5.0` survives the round trip with the `air.kernel` metadata intact.

Three earlier rounds called this a toolchain wall. It was a wall in the wrong place: what is missing is a way to compile MSL, and this file has already been compiled. The judge now performs the retarget itself, so the claim is checked rather than asserted, and the module in the tree names the platform this port targets.

Two details cost a round each and both were the same kind of mistake. The wrapper magic was read as a failed assembly because the check looked for the raw `BC c0 de` header; a wrapper is the correct output for a Darwin target, so accepting only one of the two magics reported a success as a failure. And the shared file was written to a Windows temporary directory and handed to WSL by its Windows path, which does not exist on that side; the copy has to land under the repository and be addressed as `/mnt/c/...` for both sides to see the same bytes.

The AIR version is the part this port did not choose. `air64_v28` comes from the iOS 26 sibling, and nothing in the corpus says which version iOS 16.5 accepts, so the judge prints that beside its verdict rather than deciding it. A wrong version fails at library load on the device, not here.
## An unknown version becomes seven files a boot can choose between

```
v22  ok   3936 bytes, wrapped
v23  ok   3936 bytes, wrapped
v24  ok   3936 bytes, wrapped
v25  ok   3936 bytes, wrapped
v26  ok   3936 bytes, wrapped
v27  ok   3936 bytes, wrapped
v28  ok   3936 bytes, wrapped
7 of 7 candidate(s) assembled

v25: target triple = "air64_v25-apple-ios16.5.0"
v28: target triple = "air64_v28-apple-ios16.5.0"
bytes differing between v25 and v28: 5
```

The AIR version is the one field this port cannot establish offline: the corpus carries a single triple, `air64_v28-apple-macosx26.0.0`, inherited from the iOS 26 sibling, and no 16.5 module exists here to copy. Guessing wrong means the library fails to load on the device, where the failure is expensive to read.

Building every plausible version turns that into a measurement. Seven modules assemble from the same source, each naming one version and nothing else about them raised in review: five bytes separate v25 from v28, and each disassembles to its own triple. At boot the loader can try them in order and log which one the runtime accepted, so the first run answers a question that reading cannot.

The worker is not edited to do that yet, because the crate that holds it is not in this tree, and a change there could not be compiled — an unverified edit to the load path would trade a known unknown for a possible defect.
