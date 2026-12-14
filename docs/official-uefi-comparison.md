# NX769J UEFI code comparison for RAM29

The two builds have matching clock, SMEM and display code sections. The
IOMMU code section differs in a build path, adjacent messages and their
addresses. These modules do not report live GPU ownership or charging.
Use the [stock bindings](official-gmu-smmu.md) and the observed GR0 values
before inspecting any stream or context.

## Inputs and method

Use `scripts/extract-uefi-drivers.py` with `flatten(collect(image))` on
`D:/FastBOOT/NX769J/Official/9008/uefi.img` (O) and
`D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/uefi.img` (H).
The SHA-256 values are `a22f44633ce6e861e650fdc745fead1b2e50120c12e889d506d022f6ce84bd53`
and `862c3c1af2a19364213d11070ee72b371e55d2f2d5c073859599273a1900e804`.
Run `rea inspect-pe-resources MODULE --json` on each named PE payload.
REA identified the images. The section comparison uses PE raw offsets and
sizes. Capstone decoded the changed AArch64 instructions. No EFI module ran.

| Image | PE SHA-256 | REA evidence |
| --- | --- | --- |
| O HALIOMMU | `aaab62e68be485b323a566c9b4e3a60590888aaf55fd63144be15e55b27f0aec` | `ev_142a626ae68fd608158531f15390016f535f105d4699f2b74e3196e619ebaaf4` |
| H HALIOMMU | `058514c0832aeedcdae40d7ccd9efed1799e80890513c32e2ea3a0c292614ea3` | `ev_c558d2d8dd062e03f4c13629e639b96f16afcccf64a264612d594b855aa14c98` |
| O ClockDxe | `f507c847810f860b8c4cd41488c4d5274488834a52a4f8fa2acb4260c8e9becc` | `ev_7a264ba63408429d81ca68a86c2e52061b201997300a0225c9062e001cbb6696` |
| H ClockDxe | `fa78164f95fceccc2a07ccd9085d9f3579d916e8d5e312924f334022fddaed7d` | `ev_ecae04f52ce2efc8a1f6a7d027e2e3688ac417e90fc89f2f0eeb8a310464325c` |
| O SmemDxe | `d5b58a3c5cb2bca9a1c75e6185cf89184d8d46e2fe89d736134034978ac2033d` | `ev_6fb546c5bbdf6b4721cddf371e56a11e90abf371aa52b7599328ceba8df4f373` |
| H SmemDxe | `9a731f2c613fb1245eaafd5d16c79c0d812d72930bea1feadebb0bc16a008468` | `ev_9c738fa16e2cd80a0312732bccdc3e6fbbd5e33fb84161becba3f68699c89263` |
| O DisplayDxe | `444331244d97d4c52938e4267f5bc715cddba12ac271a6cd8d09df281303cbe3` | `ev_5b8c9594215088299620db4d844e3bf446f72606c469b4242e76712acb43ea52` |
| H DisplayDxe | `ac19d4d8631787b17e11cc125e9b1e168adfd3606bcc2aeb6e99d83a27521dd2` | `ev_b93def4d3c104cc2990046f72e118f59c88bbeb5f416f53b8b7ecc193dbac7a9` |

## Raw `.text` starting at 0x1000

| Module | Bytes | SHA-256 |
| --- | ---: | --- |
| OHALIOMMU | 40960 | `517640f7943d0261c38fc3e650217b48cbda686ae95f59d28702858f51a80ef7` |
| HHALIOMMU | 40960 | `b9aa1f98e3145bfb021b7f0691c9b517d7408801c82b452cd40a7a5355ba7184` |
| ClockDxe (both) | 126976 | `cb9df25d9d4447162f88dbb81ab1522aef39fe947195b04ffcf8f732b452a75c` |
| SmemDxe (both) | 28672 | `b04259e28fdd7774e006371f09553909580a5e79731288dbbf2dd21c6f74bc45` |
| DisplayDxe (both) | 258048 | `b490ccbcbade889104087e6243a3c1a666377d95f9268913b58beff6958eeeb9` |

`HALIOMMU` differs at 241 byte positions. At file offset `0x8523` the
embedded `HALIOMMUDxe/mmu.c` build path names `NX769S_EEA_U_USER` in O
and `NX769J_V` in H. The latter path is three bytes longer. The four
changed `ADD` instructions at `0x2830`, `0x28b4`, `0x2a48` and `0x2b1c`
move references from `0x85ac`, `0x85bc`, `0x85fa` and `0x8617` by three
bytes each. The referenced assertion and diagnostic strings match. All
remaining differences in `.text` lie in `0x8523..0x8633`.

This comparison does not establish identical module data, DT overlays,
reset state or power policy. The build path alone cannot identify a board.
Use the ABL tree, live identifiers and verified firmware hashes separately.
