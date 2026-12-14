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

The [modem reader](../package/storage/Nx769jModemReader.h) checks each
whole-file SHA-256 before parsing its prefix. It intersects the family masks
for `battmgr.jsn`, `adsp.mdt` and `adsp_dtb.mdt`. The DSP layout must agree
with that result. Both DTB prefixes are identical and report mask 3. Only
the complete DTB metadata digest distinguishes the two releases.

The reader reuses one `NxAdspPlan` outside the kernel stack. It retains
only counts from the DSP when checking the DTB. No new UFS request or
read grant is needed. A geometry failure stops identification. Require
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
