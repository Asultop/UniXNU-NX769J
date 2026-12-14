# NX769J Adreno 750 GMU binding and cold start

**Keep GMU stream ID 5 and its own translation domain.** Stock reserves banks 0 and 1 for graphics streams 0 and 1. Its GMU search starts at CB2 and takes the first free bank. The archived NX769J 20F66 run reached firmware ready, HFI replies and a GPU scratch write on CB1. A bank change alone has no demonstrated benefit. Separate LPAC support would change the ownership decision.

This offline comparison uses NX769J-EEA 20240716.171840, the 20F66 board code and two SM8650 houji trees. `K` and `S` mark hexadecimal `.text` offsets in `msm_kgsl.ko` and `arm_smmu.ko`. Other sections are explicit. `V` marks big-endian property payload offsets within vendor DTB 2.

## Binding and context ownership

| Node under `/soc` | Stock evidence |
| --- | --- |
| `qcom,kgsl-3d0@3d00000` | `V+26b20/26c94` identifies `0x43051401`, `qcom,adreno-gpu-gen7-9-1`. KGSL `.rodata+2b28` selects `adreno_gen7_9_0_hwsched_gpudev` at `+fa28`. Its `+fac8` pointer leads to power ops at `+10490` and `gen7_hwsched_first_open` at `K+42020`. |
| `qcom,gmu@3d69000` | `V+6b6a4` gives `qcom,gen7-gmu`. `iommus = <0xfc 5 0>` at `V+6b528` and saved ABL `+9a854` selects provider `0xfc`, SID 5, mask 0. `arm_smmu_of_xlate` packs SID low and mask high at `S+4eb0-4f14`. |
| `kgsl-smmu@3da0000` | `V+2ba54/2ba84/2ba98/2bd00` gives `qcom,qsmmu-v500`, `qcom,adreno-smmu`, `0x03da0000/0x40000`, two cells and phandle `0xfc`. The node declares `dma-coherent` and `qcom,use-3-lvl-tables`. |
| `qcom,kgsl-iommu@3da0000` children | `gfx3d_user`, `gfx3d_lpac`, `gfx3d_secure` have SIDs 0, 1, 2 with zero masks at `V+6b384/6b3f8/6b470`. `kgsl_iommu_bind` sets up user and LPAC at `K+a133c/a1390`. Secure setup is conditional at `K+a16c0-a18bc`. |

`qcom,iommu-dma = "disabled"` at `V+6b510` skips default DMA policy (`S+51a0-51b4`). KGSL explicitly attaches the GMU. `gen7_gmu_bind` calls GMU probe then HFI probe (`K+3e924/3e96c`). `gen7_gmu_probe` saves the GMU platform device, allocates a platform-bus domain, requests fault model `4`, attaches that device and installs `gen7_gmu_iommu_fault_handler` (`K+3b290-3b2a4`, `3b4d0-3b51c`). The model call is unchecked. Attach failure frees the domain (`3b74c-3b774`). Faults log `context=kernel`, address, direction and fault class (`3d55c-3d5d8`). `S+41e4-4228`, `51d8-524c` distinguish `stall-disable` (4) from `HUPCF` (8).

### What the provider selects

1. `S+955c-9574/a204-a224` selects `qsmmuv500_adreno_impl` at `.rodata+d98`. The callback at `+e18` points to `qcom_adreno_smmu_alloc_context_bank` (`S+c230`), called through `S+5654-5690`.
2. `S+c250-c314` tests each ID with `SID & 0xfffe`. Any zero result selects `_find_next_zero_bit(bitmap, 2, 0)`. Otherwise the arguments are `(bitmap, NUMCB, 2)`. The allocator retries a contested claim and returns `-28` on exhaustion. SID 5 and secure SID 2 share the latter pool. Probe order and existing claims determine the result. SID 5 skips the graphics TTBR1 switching path (`S+b100-b19c`). The ordinary stage-1 ASID derives from the bank (`S+57ac-5814`, `70c0-70f4`).
3. SID 5 matches `qcom,actlr = <0 0x3ff 0x32b>` (`V+2bba4`, `S+a094-a130/c020-c0c8`). `qsmmuv500_init_cb` writes `0x32b` at CB+4 and calls the available flush hook (`S+b234-b2a4`). The three-level option caps ordinary stage-1 input width at 39 bits (`S+1f50-1f70/555c-5580`).
4. Stream match slots are allocated separately (`S+6bfc-6ca4`). Initial entry programming writes S2CR then SMR (`6dd4-6e1c`). Attach builds the context, runs `init_cb`, writes the bank and requests its IRQ before updating the translation route (`59d0/5a08/5a14/5a5c/5a74` to `53a4-53f0`). Decode the S2CR bank field separately. The writer also ORs `0x300` and handles feature bits (`6a34-6a9c`).

## Power and resources

GPUCC is at `0x03d90000` and GCC at `0x00100000`. The clock lists describe different consumers. Branch offsets follow the pineapple providers' indexed pointer tables (`gpucc` `.data+2a8`, `gcc` `.data+1a0`).

| Consumer | Dependencies in stock |
| --- | --- |
| SMMU | `vdd` uses CX GDSC `GPUCC+9108`. `V+2bb1c/2bb48` lists HLOS1 SMMU vote `GPUCC+7000`, MEMNOC `GCC+71010`, SNOC DVM `GCC+71018` and AHB `GPUCC+911c`. Attach can resume the provider (`S+5040`). First power takes the optional interconnect vote, enables the regulator and prepares/enables clocks (`S+d9ec-da78/dbd0`). |
| GMU | `vddcx` uses CX and `vdd` uses GX `GPUCC+905c`. `V+6b56c` lists GMU, CXO, AXI, MEMNOC, AHB and hub at `GPUCC+913c`, `GPUCC+9144`, `GCC+71154`, `GCC+71010`, `GPUCC+911c`, `GPUCC+9148`. HFI and GMU use SPIs 304 and 305 (`V+6b634`). |
| Register windows | `V+6b680` gives `gmu` `0x03d68000/0x37000`, PDC `0x0b280000/0x10000`, AO decoder `0x03d40000/0x10000`. Use `reg` because the unit address differs. KGSL supplies RSCC `0x03d50000/0x10000` and CX misc `0x03d9e000/0x2000`. |

Probe acquires RSCC, regulators, clocks and rates before domain attachment (`K+3b2d4/3b378/3b39c/3b400-3b4a4`). Afterwards it adds GMU and AO regions and builds RPMh tables (`3b580/3b5a0/3b5a8`). The AO return is unchecked. `gen7_build_rpmh_tables` uses `gfx.lvl`, `cx.lvl`, `mx.lvl`, DDR and CNOC (`4fbb8/4fc10/4fc68/50084/500e8`, `.data+a660/a6a8` for SH0, MC0, ACV and CN0). GMU and HFI IRQ requests occur at `3b714/488ac`.

## Stock cold path

`gen7_hwsched_first_open` branches to the already-started path at `K+42044/42194`. The following sequence covers the cold branch. Static code shows requested rates and calls. It cannot establish delivered rates or secure call results.

| Stage | KGSL `.text` call sites in execution order |
| --- | --- |
| Prepare memory | `42050-420b0` starts the scheduler, reads SQE and feature-selected AQE, runs Gen7 init, parses GMU firmware and initializes memory. `42124-42258` reserves VRB and trace storage and initializes HFI queues. |
| Power and load | `42298-422dc` sends ACD state if available, enables CX, selects GMU index 1 **625 MHz** and hub **200 MHz**, prepares/enables clocks, initializes the CX timer, loads firmware and shadows ITCM. See `V+6b550`, KGSL `.rodata+2bd0` and `K+3af68-3aff4`. |
| Configure while stopped | `422ec-42304` loads PDC before RSCC once (`387e4-38800`, `386bc-38774`). `42320` requests SCM CX initialization. Core `0x70901` and features `0xf79c6` produce `0x0b` (`362b0-362f4/95a00`). `-95` is accepted at `36328-3632c`. Register setup and the firmware version check follow (`42330/42338`, `39a04-39a10`). |
| Release and check | `423a0/423d4/423dc` enables IRQs, requests peak bandwidth from the active power level's bus table and starts GMU. The ICC return is unchecked. `388b0-388d8` clears SYSRESET at `0x03d7e000`, issues `dsb st` and polls `(FW_INIT & 0x1ff) == 0x100` at `0x03d7e070`. |
| Start HFI | `423ec/423f4` reads features and starts HWSCHED HFI. `475dc` reaches `389a8-389d8`, writing 1 at `0x03d7e618` and polling bit 0 at `0x03d7e600`. Both polls use 100 ms (`789f0-78a64`). Performance, feature and core-start messages follow (`47740-479e8`). |
| Start graphics | `42404/43a2c-43a30` requests index 0 **260 MHz**. `42470` clears transient bandwidth. GPU boot at `42488` calls `kgsl_mmu_start`, then GPU OOB, then `gen7_start` (`43824/43838/43864`). Conditional PRR zero-page setup at SMMU `+6008/+600c` belongs to this later MMU path (`a3e48-a3e74/a47b4-a47e4`). |

### Backing needed before release

`gen7_gmu_vma` at KGSL `.data+6ce8` has six `0x18`-byte entries. ITCM and DTCM occupy `0/0x4000` and `0x10004000/0x4000`. External ranges are I-cache `0x4000/0xffc000`, kernel `0x60000000/0x20000000` and extended kernel `0xc0000000/0x20000000`. One entry is empty. These are address ranges, not allocation sizes.

| `gmu_gen70900.bin` header offsets (hex) | Target IOVA and bytes (hex), in order |
| --- | --- |
| `10, 30, 40, 50` type 1 external reservations | `4000/12ff0`, `100000/1ab78`, `200000/12c80`, `300000/24bf8` |
| `90, a0` type 7 reservations | `60000000/1000`, `60001000/1000` |
| `b0, 29c, 1329c, 132d4` data | ITCM `0/1dc`, external `4000/12ff0`, DTCM `10007f98/28`, `10007fdc/18` |

`K+3a55c-3a714` skips TCM reservations. `_map_gmu` uses the GMU domain through `gmu_core_map_memdesc` and `iommu_map_sg` (`39e8c-39f00/78af8/78b24/7a58c`). Loading writes TCM directly and copies external data into existing backing (`38dec/38f78-38fa4`). Kernel allocations search gaps (`39d68-39de4`). Queue, VRB and log addresses come from allocations (`39b7c-39b90/39be0-39c00/39c30-39c4c`).

`gen7_hwsched_hfi_init` requests `0x11358` bytes, **0x12000 page-rounded** (`K+464a4-4659c`). The 210-word table has six header words and 17 queue headers of 12 words each. The first ring starts at `+0x350`, with `0x1000` bytes per ring. A 16 KiB HFI allocation cannot hold this layout.

## Comparison and implementation priorities

| Path | Context and order |
| --- | --- |
| NX769J 20F66 | [GpuPower.cpp](../package/gpu/GpuPower.cpp) lines 157-190 selects SID 5, CB1, ASID 1, slot 2 after CX, a completed SMMU probe, no I/O error and no valid SMR. It logs GFSR. Lines 223-263, 315-388 and 448-479 handle clocks, command DB `0x81c60000/0x20000`, cold start, GX vote and OOB. [GpuCommand.cpp](../package/gpu/GpuCommand.cpp) lines 95-102 and 500-513 then use CB0, ASID 2, slots 0/1 for SIDs 0/1. Its `0x301` ACTLR write targets the GPU bank. |
| SM8650 houji lonzzi | `GpuSmmuProfile.h:7-15` defaults to CB2. `GpuStockGmu.h:117-210` uses ASID `0x750`, slot 0, SID 5. It publishes memory, programs PDC then RSCC, loads TCM and boot registers, checks counter progress and republishes. It programs the context, zero page and ACTLR `0x32b`, synchronizes, checks readback, enables translation and writes S2CR then SMR. It verifies the live route twice and held reset before release, then checks FW, HFI and a property reply. Later SIDs 0/1 use CB0, ASID `0x751`, slots 1/2 (`HoujiGpuFullHostProbe.inc:161-192`). |
| SM8650 houji Kizashi3 | `package-gpu/GpuPower.cpp:158-191,471-492` uses the same CB1, ASID 1, slot 2 scheme as NX769J. The two houji trees differ. |

**Archived NX769J evidence.** `out/gpu-turnip-20f66/boot.cdc` SHA-256 `30c07bb9a580c20a13593f5420d838d5f936f611637949a8119431494bb053e4` lines 4592-4596 show IDs `4c017e18/40000016/5511`, GFSR zero and zero valid streams. Lines 4682-4684 report five spans, one verified route, SMR `80000005`, S2CR `1`, TTBR0 `00010008cc07a000` and SCTLR `167`. The logged mismatch `0x108` flags TCR2 and SCTLR comparisons. Lines 4696-4706 and 4834-4886 show clock configs `505/303`, command DB success, FW `100`, HFI `1`, four commands, GX on, GPU context ready and scratch `05e9a750` with fence 2. This earlier boot cannot identify stock Android's actual CB, slot or ASID.

1. **Check ownership before reset release.** The pinned `NativeAdrenoGmuContext.cpp:26-88` programs a 4 KiB TTBR0 context with 32-bit input, attaches the stream, then maps the buffers. Audit completed mappings, table visibility, route, fault state and masked readback together. `NativeAdrenoSmmuContext.cpp:15-17` requests coherent walks, stall off and continue on fault. Compare the separate stock fault bits and GMU ACTLR policy independently of the `0x108` mismatch. Reserve CB0/1 if moving to separate graphics contexts.
2. **Keep clock and reset assumptions explicit.** [GpuPowerBoard.h](../package/gpu/GpuPowerBoard.h) lines 110-211 and 346-400 check CFG AHB enable, CX and SMMU vote, sample DVM, and enable MEMNOC later with nominal GMU/hub rates of 260/200 MHz. The [builder](../scripts/build-nx769j-gpu.py) lines 54-55 and 147-159 uses GMU subwindow `0x03d6a000/0x35000` and emits RSCC before PDC. The wrapper checks reset/TCM retention/RSC busy/HFI `1/0/0/0`. It has no explicit stock CX SCM or transient ICC step. Houji lonzzi requires completed secure CX init, stable clocks, clear GFSR, 24 empty SMRs with S2CR `0x20000` and 22 disabled banks (`HoujiGpuStockFirmwareProbe.inc:48-53`, `GpuPowerOnlyHandoff.h:115-140`). Its GCC masks would reject the archived `80000003/80000003/80000001` CFG/MEMNOC/DVM sample.
3. **Keep queues and protocol together.** `NativeAdrenoGmuMemory.cpp:5-58` covers the external reservations with a full I-cache span and `0x4000` dummy span. Log and HFI use `0x60004000/0x4000` and `0x60008000/0x4000`, debug uses `0x60400000/0x7000`. Houji lonzzi coalesces the adjacent reservations and uses HFI `0x60010000/0x12000`, log `0x60030000/0x10000`, VRB `0x60040000/0x1000` (`GpuFirmwareMemory.h:59-126`, `vendor/Ace5Gmu/giulia_gpu_hfi.h:9-13`). Keep these fixed addresses local to houji. Distinguish a missing FW indication from HFI readiness, a missing message ACK and a later GPU failure.

## Offline reproduction

Use `D:/FastBOOT/NX769J/Official/9008/` as the image directory. The [ext4 reader](official-vendor-drivers.md#offline-reproduction) reconstructs `/vendor_dlkm/lib/modules/msm_kgsl.ko` from `super.img` at `vendor_dlkm_a` base `0x22b100000`, inode 134, 2,558,336 bytes, SHA-256 `5033ff78e9ccf0013d7f21b0d839cd49c5a4e57cf8795e00bbac977165daa708`. Use `member(V, 1942)` in that reader for `/vendor/firmware/gmu_gen70900.bin`. [GMU and AQE match the board pins](official-vendor-drivers.md#adreno-750-firmware). SQE and ZAP differ.

Use the [image and DTB hashes](official-board-hardware.md#inputs-and-identification). The following command passed with base 2 at `0x8b5cac`, overlay 16 at `0x310c8a`, 82 fragments and 5,543 focused properties. The saved ABL tree is local input.

```powershell
python -B scripts/nx769j_stock_fdt.py --vendor-boot D:/FastBOOT/NX769J/Official/9008/vendor_boot.img --dtbo D:/FastBOOT/NX769J/Official/9008/dtbo.img --live-dtb out/menu-hardware-20261211-175320/android-abl.dtb
```

Read `vendor_boot.img` at `0x1000` for `0x84c533` bytes. Skip legacy LZ4 magic `02 21 4c 18`. For each little-endian 32-bit length, decode that many following bytes with `lz4.block.decompress(block, uncompressed_size=8<<20)`. Concatenate four outputs into a 29,492,992-byte `newc` archive. Offsets below point at decoded `lib/modules/` file data.

| Module | Archive offset (hex) / decimal bytes | ELF file starts for `.text`, `.rodata`, `.data` (hex) | `.rela.text`, `.rela.rodata`, `.rela.data` (hex) |
| --- | --- | --- | --- |
| `msm_kgsl.ko` | `super.img` as above | `24ff8, cab80, e8c88` | `121b48, 1ba7e8, 1cae20` |
| `arm_smmu.ko` | `1d9d0` / 224432 | `3810, 12f98, 11bb8` | `1a0c8, 24bc8, 23de8` |
| `gpucc-pineapple.ko` | `66c0a8` / 36760 | `10d0, 1258, 2028` | |
| `gcc-pineapple.ko` | `5a58f0` / 142136 | `10d0, 1360, 5130` | |

`arm_smmu.ko` SHA-256 is `39b96669ef84bca3003b97ad97528db4eae5c59cde48df182158f83e46dabbd8`. Disassemble AArch64 little-endian at section offset zero. Match each ELF64 RELA `<QQq>` offset to its instruction or pointer. Use `.symtab[info >> 32]`, the defining section and `st_value + addend` for local targets. Resolve undefined calls by symbol name and direct local branches by displacement. This pass used Python 3.13 and Capstone 5.0.7 in memory.

The [20F66 inputs](../scripts/data/nx769j-adreno-inputs.json) pin `c6cb924f630e3ce5e173192e29b132400fe9f828` for the `NativeAdreno*` sources checked in `out/adreno740-full/`. Houji references use `3rds/UniXNU-houji-lonzzi/kernel/overlay/iokit/Kernel/houji-ufs-root/` at `99beb109d66d24d3a1780901cb8958ec3fb24b06` and `3rds/UniXNU-houji-Kizashi3/` at `77e4ec3334cfdcc9901965f8d930c0cd2a3aeb7a`. Neither reference verifies NX769J behavior. No device access, module execution or new boot was involved.
