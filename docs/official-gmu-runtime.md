# NX769J GMU cold image and SMMU root

RAM34 prepares the memory inputs for the stopped GMU. The private image
holds one L1 physical base, the lower-region walk parameters, three
[TCM transfers](official-gmu-tcm.md) and five KGSL register values.
The worker never publishes the root, selects an ASID or writes a GMU register.

[RAM33](gpu-cx-eligibility.md#d94ap-ram33) used 139 backing pages. Its 46
blocked checks all reported `supply=0`. The worker released the image after
12 reports without inspecting the streams. The RAM34 changes leave that
power decision, the ownership checks and the release policy intact.

## Cold memory contract

The [stock cold path](official-gmu-smmu.md#stock-cold-path) allocates the
log, a virtual register block (VRB), trace storage and the HFI queue table.
`K` denotes a hex offset in `msm_kgsl.ko` `.text`. The stock descriptor
loads each GMU IOVA from offset `0xb8` of its memory descriptor. The board
keeps its existing placements and adds the trace buffer after VRB.

| Use | Board IOVA | 4 KiB pages | Stock code |
| --- | --- | ---: | --- |
| Firmware | Five extents, first at `0x4000` | 104 | External payload at file `0x2ac`, length `0x12ff0`. TCM stays outside the tree. |
| HFI | `0x60002000` | 18 | `K+464a4-4659c` requests `0x11358` bytes. All 17 rings start at offset `0x350` within successive pages and cross a page boundary. |
| Log | `0x60014000` | 16 | `K+3a920-3a938` requests `0x10000` bytes. |
| VRB | `0x60024000` | 1 | `K+42110-42148` sets word 0 to size in words, `1024`. |
| Trace | `0x60025000` | 4 | `K+42160-42184` requests `0x4000` bytes. `K+42238-42250` puts the IOVA in VRB word 2 and initializes the header before HFI setup. |

`gmu_core_set_vrb_register` indexes 32-bit words (`K+78bb4-78bbc`).
`gmu_core_trace_header_init` (`K+79128-79168`) stores `0x40000001`, `0x50`
and the byte count at byte offsets `4`, `8` and `0xc`. Offset `0x20` holds
the zero-extended 64-bit trace IOVA. Offsets `0x28` and `0x2c` hold `5` and
`1`. [GmuHwsched.h](../package/gpu/observer/GmuHwsched.h) builds this
header in zeroed RAM. No trace reader or trace enable operation runs.
The new pages occupy L3 slots 37 through 40 in the last table. The hole
starts at `0x60029000`. All four caller extents are Normal NC and XN.

## Binding before the cache clean

[Survey.cpp](../package/gpu/observer/Survey.cpp) calls
[bindRuntime](../package/gpu/observer/GmuRuntime.h) after building the six
4 KiB tables. A descriptor walk alone cannot prove the L1 address. No
parent descriptor contains it. The binder checks every descriptor and the
cold headers, compares the external and TCM bytes with the pinned file,
then repeats `ml_vtophys` for every backing and table page, including L1.
A mismatch stops preflight before the cache clean. The caller discards the
allocation on failure. The binding only lives with that wired allocation.

The ASID-free TTBR0 base keeps all 36 physical bits. The 39-bit lower-only
profile uses `TCR=0x80802019`, `TCR2=0x38011` and `MAIR0=0xff44`. This
selects an outer-shareable NC walk. The houji lonzzi `99beb109d66d`
`vendor/ArmSmmu4K/ArmSmmu4KContext.c` encoder gave the same fields with
IAS 39, OAS 36, ID0 `0x4c017e18`, ID2 `0x5511` and `coherent_walk=0` in a
host fixture. The board walker handles scattered frames. The encoder
comparison covers the fields only. Live walk attributes remain unverified.

`gen7_gmu_register_config` supplies these five values in the order below.
The word indices are GPU-relative. A byte address equals `0x03d00000` plus
four times the word index. These entries omit intervening operations and
cannot serve as a register programming sequence.

| KGSL word | Board value | Meaning and evidence |
| --- | --- | --- |
| `0x1f985` | `0x60002000` | HFI table base, `K+39b7c-39b90`. |
| `0x1f984` | `1` | Table info, `K+39b94-39ba0`. |
| `0x1f9d0` | `0x60024000` | VRB base when allocated, `K+39be0-39c00`. |
| `0x1f9cf` | `0x07090100` | Core revision `0x70901` from `.rodata+2b00` shifted left eight, `K+39c18-39c2c`. |
| `0x1f9cd` | `0x6001400f` | Page-aligned log base OR `15`, `K+39c30-39c4c`. |

The [SM8650 comparisons](official-gmu-smmu.md#comparison-and-implementation-priorities)
use different placements. Houji `GpuStockGmu.h` agrees on the five register
indices. Its ASID, bank and queue addresses stay local to that port.

## Offline comparison

The [stock ext4 reader](official-vendor-drivers.md#offline-reproduction)
returned KGSL from `member(D, 134)` and the GMU from `member(V, 1942)` in
`D:/FastBOOT/NX769J/Official/9008/super.img`. For HyperOS4, stream-decompress
`D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/super.img.zst`. LP metadata
at `0x3000` gives one linear extent per partition below. The block numbers
are partition-relative. For these files, remove leading zero padding from
each 4096-byte compressed block, decode LZ4 and concatenate in block order.

| HyperOS4 partition and start | EROFS file | NID | Blocks inclusive |
| --- | --- | ---: | --- |
| `vendor_a` `0x179400000` | `gmu_gen70900.bin` | 2541052 | 18948 to 18963 |
| `vendor_dlkm_a` `0x1d1300000` | `msm_kgsl.ko` | 399744 | 2884 to 3122 |

Both GMU files match the local cache byte for byte. The 78,588-byte SHA-256
is `9685f62c42543befcaee68d25355e16bf55cdb0d573bddcc9f6633f59eec3f72`.
Both KGSL modules contain 2,558,336 bytes. Their 22 differing bytes fall in
`.modinfo` and `.note.gnu.build-id`. The HyperOS4 module SHA-256 is
`a4d0117adb545c59f0b0333a3725082d66bac7ec839e9ece39b7abaa6bdb0075`.
`.text` at file `0x24ff8` and `.rela.text` at `0x121b48` match exactly.
The [ELF method](official-gmu-smmu.md#offline-reproduction) uses local
ELF64 parsing, relocations and Capstone. REA's `inspect-binary-layout`
reported `unsupported_provider` on Windows. No module was executed.

Both `vendor_boot.img` files have Pineapple v2 DTB 2, at `0x8b5cac`
(stock) and `0x8d1cac` (HyperOS4). Both give GMU `<0xfc 5 0>`, provider
`0x03da0000/0x40000`, three-level tables and ACTLR `<0 0x3ff 0x32b>`.
Their `arm_smmu.ko` files differ, with matching `.text` and `.rela.text`.
These observations establish no live SID 5 lease.

## Verification and remaining work

```sh
python -B -m unittest discover -s scripts -p 'test_nx769j_gmu_*.py' -v
python -B -m unittest discover -s scripts -p 'test_nx769j_gpu_*.py' -v
```

The [runtime fixture](../package/gpu/observer/tests/GmuRuntime.cpp) walks
from the encoded root through scattered frames to the payload, both ends
of each ring, the log, VRB and trace. It replaces the L1 address with a
valid unused PA and tests a failed translation at each of the 149 frames.
Use the local pinned file for the full replay. No firmware is distributed.

With `NX769J_STAGE_GMU`, expect `GPU GMU tables=0 pages=143 pt=6 ias=39
oas=36 mapped=0` followed by `GPU GMU clean=1 line=64 held=1 mapped=0`
and eventual private release. The worker
still requires [CX eligibility](gpu-cx-eligibility.md). Live use needs an
exclusive stream, bank and ASID lease, retained DMA storage, compatible CPU
attributes and queue synchronization, stopped-master checks and independent
readback before release. Firmware ready, HFI ready and a reply each need
separate device evidence.

## D94AP RAM34

[Run 34](EARLY-CDC.md#d94ap-ram-run-34) reported `tables=0 pages=143 pt=6`
and `clean=1 line=64 held=1 mapped=0`. CX blocked on supply 51 times,
49 at 3537 mV and two at 3587 mV. The private image was released at
83.765 seconds. No TTBR was published.
