# NX769J physical entry

On 24A446 the ABL entry validates the live FDT and memory ranges,
preserves Android's boot information and hands control to BootShim.
The normal split layout carries XNUP before Android. It retains both
accepted load addresses and the detached 64-byte copy loop. This
change leaves Android key handling, the eight-second menu, boot
selection and recovery waits unchanged.

## R350 Android initrd check

The split path still checks the first 8,815,839 Android bytes against
IEEE CRC32 `0x315df825` before accepting XNUP. The entry uses that
verified result for the Android handoff. An optional recovery tail
continues the same checksum, reading single bytes until its address
is aligned for the eight-byte loads. The Android-only path starts
from zero and covers the full ramdisk. Neither path adds padding to
the checksum. The FDT edit cannot overlap the initrd.

The R349 reference has a 75,096,392-byte XNUP followed by exactly
8,815,839 Android bytes. This removes one 8,815,839-byte read before
relocation. [AndroidBoot](../Platforms/ZTE/nx769jPkg/Drivers/Nx769jRecoveryFatDxe/AndroidBoot.c)
still independently recalculates the kernel, FDT and complete Android
initrd CRCs. The [Resident loader](../xnup/ResidentLoader.c) separately
checks XNUP and its members.

## Offline verification

Use a new output directory and a closed reference pair with its
`manifest.json`. The ABL FDT must match the board's saved initrd
bounds. From the checkout run the following checks.

```sh
python -B scripts/verify-nx769j-power-entry.py --llvm-bin "$LLVM" \
  --libfdt "$LIBFDT" --reference "$REFERENCE" --abl-fdt "$FDT" \
  --qemu "$QEMU" --out "$NEW"
python -B scripts/test_nx769j_power_entry_crc.py
python -B scripts/test_nx769j_power_entry_crc.py --tails --llvm-bin "$LLVM" \
  --reference "$REFERENCE" --abl-fdt "$FDT" --qemu "$QEMU" --verified "$NEW"
```

Windows NDK 27.0.12077973 and Mu Basecore `8f10084c` libfdt reproduced
the original R349 entry exactly. Three builds of the revised entry
produced 8,485 bytes, SHA-256
`00490d35f6334a890d8319e27f25a3d4f3bf89ea798aa0a855a499a5e5385aa6`.
The first 472 bytes were unchanged. The entry begins at `0xaa801000`,
the detached copy spans `[0xaa801160, 0xaa8011d8)` and the last
read-only section ends at `0xaa803125`, below the `0xaa810000` stack
boundary. The linked entry has no writable data or BSS.

The QEMU checks covered fixed and shifted placement, a rejected
corrupt Android suffix, a 128 MiB FAT, Android alone with zero or
33 extra bytes, and split payloads with 1, 66 or 4,099 extra bytes.
All accepted cases verified the original payload bytes, guards,
handoff fields and timing record. A separate AArch64 guest with
alignment faults enabled matched zlib on 1,088 split vectors.

For device timing compare `entry_validation_us` from
`scripts/nx769j_loader_timing.py --require-entry` with matched load
placement and payload sizes. Record `post_validation_us` and
`dxe_to_fv_us` separately. QEMU establishes no boot-time saving.

## R350b device timing

The verified `r350b-wire` pair used the revised entry above. The
[R349 and R350b captures](../../docs/NX769J-WIDGET-LSFS.md#r350b-ordinary-boot)
both reported a 19.2 MHz counter, a 524,288-byte shift and a
112,332,800-byte bundle. Both carried a 75,096,392-byte XNUP and
8,815,839 Android bytes. R349 used entry SHA-256 prefix
`defd041cda6a1f1c`. Its original pre-gap stream retained the full
EFI records. Only that stream was used for R349.

| Observed interval | R349 µs | R350b µs | Change µs |
| --- | ---: | ---: | ---: |
| Entry through validation | 2,472,889 | 2,235,932 | −236,957 |
| Validation through BootShim handoff, including relocation | 1,327,589 | 1,327,661 | +72 |
| BootShim handoff through DXE | 2,983,245 | 2,990,908 | +7,663 |
| DXE through FV request, including menu time | 11,311,834 | 11,310,996 | −838 |
| Resident loader | 297,857 | 298,384 | +527 |

Entry validation took 9.58% less time in this comparison. The interval
includes all board entry checks and the panel marks. The firmware,
loader and kernel contents also changed. One boot per image cannot
isolate the CRC contribution or establish a repeatable end-to-end gain.
