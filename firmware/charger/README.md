# NX769J FULL_ADSP handoff

This standalone 24A446 library has no entry point or dispatcher. The active FD
and boot path do not link it. The integrating application must declare the
library class in its package, map the INF and provide a working BaseCryptLib
SHA-256 implementation. Never use the null crypto library.

Call Nx769jChargerPrepare once from the committed normal XNU path after
BDS connects all required filesystems and the final payload read completes.
Use one zeroed flow, the loaded kernel mailbox and the current owner
provider. Stay at TPL_APPLICATION before the final memory map and keep
the recovery watchdog active. Preparation collects the evidence, checks
exclusive AP ownership, calls PIL and seals the UFS transfer. After a
successful preparation call Nx769jChargerFinish once with the final
ExitBootServices result. No boot services may run in the finish path.
Stop the transfer on any status other than EFI_SUCCESS.

The [pinned stock UFSDxe](owner/README.md) still issues requests in its
exit callback. It cannot satisfy the provider contract. Do not assert
ExclusiveUfsHandoff or dispatch this experimental image.

- Keep the normal entry shim's NX_INFO and its original FDT and initrd mapped.
  The collector checks bounds, both CRCs, /chosen addresses and the bootconfig
  trailer checksum. It accepts a flat Android config with one `_a` slot suffix
  and one `1d84000.ufshc` boot device. Duplicate keys, conflicting slot names
  and identity overrides in bootargs block the handoff. Recovery and other
  layouts must never call this routine.
- Supply the modem child and physical LUN 4 and LUN 1 handles from the same
  trusted UFS controller. This association still requires the controller owner.
  The collector checks primary and backup GPTs, pinned disk and partition IDs,
  modem parent path and the child partition record. It reads `uefi_a` from
  LUN 4 at LBA 6 for 1280 blocks and `xbl_config_a` from LUN 1 at LBA 902
  for 60 blocks. These hashes identify partition contents. They cannot prove
  which firmware executed. The loader requires the identical modem handle.
- Verify the selected FD against the stock PIL, proxy, configuration, power
  and filesystem modules. Require exclusive UFS ownership, a stable set of
  read-only LUN 4 modem handles and a tested quiesce and takeover plan for
  ShengUfs. PIL receives a name only. A second filesystem exposing an image
  directory blocks dispatch. Do not connect more devices during the call.
- Protect CmdDB, SMEM, ADSP DTB and ADSP SLPI from payload placement and
  XNU allocation. The loader checks their EFI reserved descriptors before
  and after dispatch. These checks cover only the EFI phase.
- Issue a nonzero current-boot generation. CaptureLow may fill Baseline
  with a stable low item 443 under the SMEM lock immediately before PIL.
  Leave it zero if unavailable. Never infer a low level from an absent item.
- Follow [UFS transfer](UFS-TRANSFER.md) with the same handles. Transfer
  the 368-byte proof by value through a
  trusted current-boot handoff only after UFS quiesces. On any failure
  discard the proof. A submitted PIL call may have changed hardware even
  on error. Do not retry or launch another ADSP owner in the same boot.

PIL1 records a successful FULL_ADSP protocol return. The vendor preimage
chain handles FULL_ADSP_DTB and authentication internally. No raw PAS result
is exposed. The OS must independently establish transport ownership, observe
fresh Ready and validate charger replies and battery current.

Run `python -B scripts/test_nx769j_charger_pil.py` from the board checkout.
The Windows test uses pyfatfs and WSL Clang with Mu_Basecore headers and
host libcrypto, zlib, dtc and libfdt. It compiles AARCH64 objects and runs
x64 mocks against all 60 split and metadata files and both stock firmware
images. It also runs 49 simulated boot flows and 58 UFS transfer cases.
Stock GPT entries use simulated end-of-disk headers and backup tables.
The test builds its own ABL tree and bootconfig. It neither links an FD nor
invokes vendor code.
