# NX769J ADSP split-firmware plan

The board reader parses only the bounded ELF32 headers already read from each
SHA-256-identified `.mdt`. It returns the checked board load extents, logical
piece indices, copied bytes, and zero-fill bytes. It does not authenticate,
copy, zero, write, or start firmware. It has no FAT, UFS, allocator, crypto, or
hardware dependency. `plan.family` is geometry evidence, not authentication.

## Board reservations

Use only the NX769J board extents in `dts/nx769j.dts` and the saved ABL
inspection: ADSP `[0x9df00000, 0xa1f80000)` and DTB `[0x9de80000,
0x9df00000)`. The Houji reservation is larger and must not substitute for this
board's bound.

`plan.count` includes b00 and the terminal hash segment. Thus ADSP has 57
programs, 55 PT_LOADs, and 55 present nonempty split pieces; DTB has three
programs and one load. `load_segments` excludes metadata items. `loaded_bytes`
sums PT_LOAD `p_filesz`; `zero_bytes` sums PT_LOAD `p_memsz - p_filesz`.
Gaps between segments and the unloaded tail of the DTB reservation are neither
copied bytes nor BSS.

The two ADSP BSS-only pieces are b25 and b55; these files are absent on FAT.
Their extents still participate in sorted physical overlap checks and bounds.
The last ADSP load ends exactly at the reservation limit. The DTB config load
starts at `0x9de80000`, contains a `CFGL` prefix, is 56,464 bytes, and ends at
`0x9de8dc90`; it does not fill or authorize the rest of the reservation.

| Image | MDT / b00 prefix | Hash piece offset | ADSP BSS start | Copied | Zero fill |
| --- | ---: | ---: | ---: | ---: | ---: |
| Official 9008 | 1,876 bytes | `0x1736000` | `0xa0e19000` | 24,215,265 | 43,412,688 |
| HyperOS4 | 1,876 bytes | `0x1738000` | `0xa0e1b000` | 24,231,064 | 43,396,913 |
| Both DTBs | 148 bytes | `0xe000` | none | 56,464 | 0 |

The full MDT has the exact `.b00` as its prefix in each local image. For ADSP,
the hash-piece logical file offset follows the BSS program header's end, plus
the ELF's one-page padding. For DTB the hash starts at `0xe000`, after the
configuration's `0x94 + 0xdc90` file extent. The validator allows these two
observed layouts and rejects overlap. It never requires terminal metadata to
fill a memory reservation.

## Kernel reader

The [metadata reader](../package/storage/Nx769jModemReader.h) checks each
whole-file SHA-256 before parsing its prefix. It intersects the family masks
for `battmgr.jsn`, `adsp.mdt` and `adsp_dtb.mdt`. The DSP layout must agree
with that result. Both DTB prefixes are identical and report mask 3. Only
the complete DTB metadata digest distinguishes the two releases.

The reader retains both pinned MDTs and reuses one `NxAdspPlan` outside
the kernel stack. The geometry check does not issue another UFS command. A geometry failure stops identification. Require
both `NX769J ADSP modem ok=1 step=6` and `NX769J ADSP plan status=0`.
Compare `loads`, `bytes`, `zero` and `config` with the table. These checks
are not a replacement for reading all split pieces or authenticating them.

## Replay

Set `NX769J_FIRMWARE` to the directory containing both firmware trees.
From the repository root:

```powershell
python -B -m unittest scripts.test_nx769j_adsp_plan -v
```

`test_nx769j_adsp_plan.py` uses pyfatfs in read-only mode to extract the 1,876-
and 148-byte prefixes from the two supplied local `modem.img` files into a
temporary directory. It requires both prefixes to match their complete `.b00`
files. The replay compiles and calls the production header and checks both
families, both common DTB headers, the counts, board extents, BSS totals,
metadata offsets, name and malformed-header rejection, outside-reservation
rejection, overlap, no DTB reservation fill requirement, and clearing of a
reused plan after failure. Temporary prefixes and executable are removed when
the test exits. No image or private binary is added to the repository.

## Factory load order

The two local `uefi.img` files yield identical 6856-byte `uefipil.cfg`
files with SHA-256 `a250cac9f91baa349dfe21b3602d94d78bd406a0a9d9a0511300679318e1c553`.
Both list FULL_ADSP and FULL_ADSP_DTB under RETAIL. FULL_ADSP names
FULL_ADSP_DTB as its preimage. The CORE entries select `core_nhlos_a`
and are outside the board reader policy. The FULL entries select a partition
GUID. The `modem_a` label in FULL_ADSP is commented out. Use the board's
GPT and digest checks to select the actual slot.

| Order | Image | Subsystem | Base | Bytes | OverrideElfAddr |
| --- | --- | ---: | --- | --- | --- |
| 1 | `image/adsp_dtb` | 36 | `0x9de80000` | `0x80000` | No |
| 2 | `image/adsp` | 1 | `0x9df00000` | `0x4080000` | Yes |

These bounds match the ABL tree. The list alone does not establish that UEFI
started ADSP. The read-only audit follows the dependency order. It never
relocates the firmware or writes to either region.

## Split audit

`nx769j-split-ro=1` or `nx769j-adsp-stage=1` enables [one streaming pass](../package/storage/Nx769jAdspSplit.h)
after the three metadata files match one family. The stage flag also opens the
private load window. Omit both arguments to keep just the metadata pass. Each pass uses one 64 KiB scratch buffer and the
existing UFS slot. Only the streaming phase permits runs of up to 16 sectors.
The metadata phase still permits one sector per FAT command. The total budget
is 7168 FAT sectors and 8192 callbacks. Each command releases the shared lock
before hashing. No fallback slot, DSP mapping or public block device is added.

The v7 MDT tails have a SHA-384 table at `+0x120`. Offset `+0x14` gives the
table length in bytes. The slot at `+0x120 + 48 * i` covers the corresponding
nonempty program `bNN`, including b00. The empty b25 and b55 slots and the
terminal hash program's own slot contain zeros. The audit checks b00 and the
terminal piece against the pinned MDT bytes. It also checks every nonempty
load against the corresponding slot. Each file must end at its final FAT
cluster. Both complete MDTs have independent SHA-256 pins. No firmware bytes
or second digest list are embedded in the image. Platform authentication and
startup remain separate steps.

With the supplied GPT4 fixture and both FAT images, `test_nx769j_modem.py`
replayed the kernel path with Python hashlib. Totals include both b00 files
and both terminal pieces. They exclude BSS, file gaps and sector padding.

| Image | Files | SHA-384 checks | Bytes | FAT sectors | Run commands |
| --- | ---: | ---: | ---: | ---: | ---: |
| Official 9008 | 58 | 56 | 24284137 | 6181 | 397 |
| HyperOS4 | 58 | 56 | 24299936 | 6183 | 397 |

Check `NX769J ADSP split status=0 image=0 program=0 files=58 hashed=56`
alongside the family and byte total. Error codes 1 through 7 mean missing
prerequisites, table, directory, FAT chain or I/O, metadata comparison,
segment digest and totals. Image 2 selects the configuration and 1 the DSP.
The error program is the original ELF index. A failed check retires the pass.

## UEFI evidence

`out/ios27/ram33/rea.py` uses the board's FV extractor and REA
`inspect-pe-resources` on both packages. REA identifies the PE subjects.
The Python comparison of raw `.text` sections found identical `PmicGlinkDxe`
code, SHA-256 `2a4a4a5d444863da63a5da653f1a2c633e4556e9cbb55f7b3c8093370bd509bc`.
Both contain `PMIC_RTR_ADSP_APPS` at file offset `0x8148` and `lpass` at
`0x815b`. These match the ABL route. The `.text` digests for `GlinkDxe`
and `PILDxe` differ between releases. The evidence does not identify the
executed UEFI branch or demonstrate a client connection.

| PE | Official evidence ID | HyperOS4 evidence ID |
| --- | --- | --- |
| PmicGlinkDxe | `ev_71e52f5046387cbcbfaa3b2fb8c74939aa79035ec0d362ccb15f296b87300a8e` | `ev_1eb310d60d272cd04228a06c001f52848f6984c49423f7303dfb6ed7acf4913e` |
| GlinkDxe | `ev_fc7d6a0b7a83729e1828099df06d34d6ea13d46ac7b9d8612dea2f10c834736a` | `ev_f824acb13e46a8a90e818b35e8c39994c7d70e799d5e3a0d92d2a46d0dafca81` |
| PILDxe | `ev_cd8473dfb9d68796d1cf16bda4c28a1b489fe773be575ad7675ad3cfdb8d4d84` | `ev_4b89d6517e0a147e70db7d0e819ce2e7542b133ede1419cb45cae5df0969bb21` |

## D94AP RAM33

[Run 33](EARLY-CDC.md#d94ap-ram-run-33) read family 2 through the physical
UFS driver. The split pass ended at 36.612 device seconds with `status=0`,
58 files, 56 hashes, 24299936 bytes, 6183 sectors and 1462 callbacks.
The firmware was never submitted. All 12 link samples had `items=0xc`,
empty TX cursors and no RX or `slave-kernel`.
