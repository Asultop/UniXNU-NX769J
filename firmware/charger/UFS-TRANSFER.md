# UFS handoff for the isolated charger loader

The R25 v2 FD is for inspection only. This helper has no firmware entry
point, no vendor protocol implementation and no active boot integration.
A real handoff remains blocked until the UFS owner and the loader supply
the evidence below.

## Order

1. Establish a controller-wide freeze mechanism before enabling PIL. Bind
   the modem child and both parent handles to the current boot. The stock
   UEFI image and modem are on LUN 4. XBL config is on LUN 1. A matching
   GPT alone cannot identify the physical controller.
2. After successful PIL, finish all file access, including unrelated
   payload reads. Close files. Require the owner to prohibit new requests
   on **all** LUNs through the final exit callbacks, retire producers and
   drain all asynchronous requests and DMA. Record zero outstanding requests
   and open files. A Block IO flush, disconnect or pair of idle reads cannot
   establish this property. The helper issues none of these operations.
3. Before the final memory map, pass a fresh zeroed NX769J_UFS_TRANSFER to
   Nx769jUfsPrepareTransfer with the trusted observer, register reader,
   current generation and handles in Lun1, Lun4, Modem order. This consumes
   the PIL result. The observer must report the controller at 0x01d84000.
   A missing observer or unknown owner state blocks transfer. Keep the
   caller, context, reader and transfer in loader-owned memory through exit.
4. Perform the loader's normal final memory map and exit sequence. Call
   Nx769jUfsFinishTransfer exactly once with the final ExitBootServices
   status. EFI_SUCCESS is required before any second register read. Do not
   use boot services or vendor protocols in that reader. The reader needs
   a confirmed accessible register window with the clocks still on. If the
   vendor callback may revoke access, leave this path disabled.
5. The loader may use the released proof only with separate current-boot
   AP endpoint exclusivity and reservation evidence. Any failure after PIL
   precludes another launch or publication in that boot. A UFS failure also
   prevents claiming a safe storage takeover. No fallback reset, retry,
   media write or SMMU change is performed by this library.

## Controller checks

ShengUfs 8f7ea0f RootQueue.h lines 14 through 40 checks HCE bit 0,
HCS low nibble 0xf, UTRLDBR and UTMRLDBR zero and IS mask 0x71880 clear.
NativeUfs.cpp hostBringUp calls hostStopQueue before changing the storage
SMMU stream 0x60. The XNU owner performs the interrupt disable, request
list stop and readback. Leave the controller and link intact for that code.
The source hashes are in scripts/build-nx769j-sheng-ufs.py.

Both loader observations repeat those eligibility checks and reject MCQ.
The NX769J Android 6.1 source in include/ufs/ufshci.h defines
REG_UFS_MEM_CFG at 0x300. drivers/ufs/core/ufshcd.c selects MCQ with bit 0.
An unreadable register, all-ones response or a mode outside this legacy
path blocks release. Even two successful reads cannot rule out future
submissions. The owner seal is an independent requirement.

## Validation

From the board checkout run the following with Mu_Basecore available.

~~~powershell
wsl -e bash firmware/charger/tests/test-ufs-transfer.sh
~~~

The test compiles an AARCH64 object and runs 56 x64 mock cases. It uses
out/r24-uefi/wsl-path.txt unless NX769J_MU supplies the WSL Mu_Basecore
path. It runs no vendor driver. Real qualification still needs the exact
UFSDxe revision's ownership and exit behavior, a verified all-LUN seal,
ordered pre-exit and post-exit samples, and matching XNU queue-stop,
SMMU takeover and first authenticated read evidence from the same boot.
