# NX769J A750 GMU TCM staging

The stock loader transfers **119 ITCM words, then 10 and 6 DTCM words**.
Block 12 between ITCM and DTCM targets external memory. The first DTCM
payload explicitly writes ten zeros. The next seven words have no payload.
Clearing the gap or copying all 16 DTCM words contiguously changes the image.

## Stock evidence

I read `D:/FastBOOT/NX769J/Official/9008/super.img` using the
[ext4 reader](official-vendor-drivers.md#offline-reproduction). The NX769J-EEA
20240716.171840 GMU file from `member(V, 1942)` matched the local
`.cache/gpu-firmware/gmu_gen70900.bin` byte for byte. It has 78,588 bytes
and SHA-256 `9685f62c42543befcaee68d25355e16bf55cdb0d573bddcc9f6633f59eec3f72`.
`member(D, 134)` returned `msm_kgsl.ko`, 2,558,336 bytes, SHA-256
`5033ff78e9ccf0013d7f21b0d839cd49c5a4e57cf8795e00bbac977165daa708`.
`K` below denotes hex offsets in its AArch64 `.text` section at file
`0x24ff8`. See the [ELF method](official-gmu-smmu.md#offline-reproduction).

### Address and unit checks

KGSL `.data+6ce8` gives 16 KiB each at GMU addresses `0` and `0x10004000`.
`gen7_gmu_load_fw` subtracts the appropriate base, divides the byte delta
by four, then adds `0x1b400` for ITCM or `0x1c400` for DTCM
(`K+38e28-38e44`, `38dd4-38dec`, `38e64-38e7c`, `38f80-38f90`).
`kgsl_regmap_add_region` stores the resource delta in words (`K+80cc8-80cf8`).
The [GPU base](official-board-hardware.md) is `0x03d00000`. Thus the byte
address is `0x03d00000 + 4 * kgslWord`. The vendor `gmu` resource starts
at `0x03d68000`. The [board DTS](../dts/nx769j.dts) starts its subwindow
at `0x03d6a000`. The two byte offsets differ by `0x2000`.

Block numbers are zero-based. Offsets and addresses are hex. Counts are decimal.

| Block | File payload | GMU address | KGSL word | Vendor bytes | DTS bytes | Packed bytes offset | Words |
| --- | --- | --- | --- | --- | --- | --- | ---: |
| 11 | `c0` | `0` | `1b400` | `5000` | `3000` | `0` | 119 |
| 13 | `132ac` | `10007f98` | `1d3e6` | `cf98` | `af98` | `1dc` | 10 |
| 14 | `132e4` | `10007fdc` | `1d3f7` | `cfdc` | `afdc` | `204` | 6 |

The pinned Linux v6.16 `a6xx_gmu.c:770-806` and `a6xx_gmu.xml:45-46`
use the board subwindow with word bases `0xc00` and `0x1c00`. The houji
lonzzi [reference](official-gmu-smmu.md#comparison-and-implementation-priorities)
`GpuStockGmu.h:153-161` also resolves the two bank starts to `0x03d6d000`
and `0x03d71000`. Its sequencing differs from stock.

### Load order and content

1. The [cold path](official-gmu-smmu.md#stock-cold-path) calls the loader
   at `K+422cc` after CX timer setup. It skips 11 zero-length records and
   advances by header plus payload (`K+38df0-38e1c`). On the fresh load,
   block 11 precedes the external copy from file `0x2ac` to GMU `0x4000`
   (`0x12ff0` bytes, `K+38ef0-38f7c`). Blocks 13 and 14 follow.
2. `kgsl_regmap_bulk_write` bounds the range in words, issues `dsb st`,
   converts the count and relative index to bytes and calls `__memcpy_toio`
   (`K+819b0-819e8`). The loader ends with `dsb st` at `K+38f94`.
   The first ITCM shadow reads all 4,096 words (`K+422dc`, `39aa8-39b08`).
   Only the first 119 words come from this file.
3. PDC and RSCC setup, CX initialization and register configuration precede
   `gen7_gmu_version_info` at `K+42338`. Block 14 starts with `ffffffff`.
   The five version reads start one word later at `0x1d3f8` (`K+39990-39a00`).
   The initial file values are `40020014 ffffffff 40020010 00000000 20060001`.
   Device start follows at `K+423dc`. These values describe file content only.

To reproduce the packed digest with `gmu` from the ext4 reader, run

```python
packed = gmu[0xc0:0x29c] + gmu[0x132ac:0x132d4] + gmu[0x132e4:0x132fc]
assert len(packed) == 540
assert sha256(packed).hexdigest() == '2129dc1bf6576923fc4144e5098640e017e55df5699ee82fc5235d5e4c65ff47'
```

## Observer integration

[stageTcm](../package/gpu/observer/GmuTcm.h) packs three descriptors and
540 bytes into private RAM. `stage()` owns full-file authentication and
external staging. Keep its firmware immutable. `stageTcm()` reuses the table
walker's `tableStage()` geometry check and hashes only the packed bytes.
It leaves the output unchanged on failure. No transfer touches a live device.

In the `NX769J_STAGE_GMU` branch of `Survey.cpp`, include `GmuTcm.h` and
append `gmu::TcmStage tcm` to `Scratch` after `staged`. Keep `backing` and
`words` at their current offsets. After `stage()` and before `buildTables()`
use the existing status gate.

```cpp
if (status == gmu::Status::Ok) {
    status = gmu::stageTcm({nx769jGmuImage, sizeof(nx769jGmuImage)}, staged, tmp->tcm);
}
```

Only consume `tmp->tcm` on `Status::Ok`. Each `transfers[i]` identifies a
source `block`, a GPU-relative `kgslWord` and `wordCount` little-endian
words at `data + dataOffset`. The packed buffer omits all gaps and external
bytes. `StageBytes`, backing pages and page table entries stay unchanged.
The helper issues no MMIO, barriers, DMA publication, reset or firmware start.

Run `python -B scripts/test_nx769j_gmu_tcm.py -v` from the board root.
The [host test](../package/gpu/observer/tests/GmuTcm.cpp) checks disjoint
storage, unchanged output on rejection, transfer order, both address bases,
all 32,768 bytes of a sentinel-filled replay, the version words and corruption
of each payload. Set `NX769J_GMU_IMAGE` to an existing `gmu_gen70900.bin` to
override the cache. A missing default file skips the stock replay.
