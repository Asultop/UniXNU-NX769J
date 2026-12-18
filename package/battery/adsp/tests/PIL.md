# NX769J stock PIL preparation

Run from the board checkout with Python 3.11+ and pyfatfs. The first command
uses only the extracted HyperOS4 firmware package. The second also compares
local 24A446 artifacts and the saved Android capture. Both emit JSON to
stdout. Keep the vendor inputs, captures and experimental FD out of Git and
out of boot packaging.

~~~powershell
$stock = 'D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware'
python -B package/battery/adsp/tests/prepare_pil.py $stock
python -B package/battery/adsp/tests/prepare_pil.py $stock --base out/r24-uefi/normal.fd --fd out/r25-pil/offline-only.fd --android out/r25/android-charge
python -B package/battery/adsp/tests/test_prepare_pil.py -v
~~~

The inventory reproduces the input selection without assembling firmware.
It checks the UEFI/XBL pair, LUN 4 GPT entry arrays, rawprogram4.xml,
modem FAT, charger registration and split ELF ranges. Both slot entries
point to the same packaged modem.img. The optional Android comparison uses
id.txt, state.txt and adsp-images.txt. Its slot observation applies only
to that Android boot.

## Dispatch review

HyperOS4 repeats a 92-entry APRIORI list in two volumes. The first contains
50 matching entries including PartitionDxe, UFSDxe and Fat. The second
contains 42 including PILProxyDxe and PILDxe. R25 retains all 40 named
R24 records and the original 13-entry APRIORI. The 25 stock additions
and isolated PartitionDxe close the 16 gaps in the 18-item comparison.
None of the additions has an APRIORI position. The board full APRIORI
also names GLinkDxe, commented out in DXE.inc.

UFSDxe and PILProxyDxe have TRUE dependency expressions. PILDxe requires
only ae37b942-457f-4c91-a196-d9669fd347a3. Adding them can affect hardware
before an explicit PIL call. The pinned PartitionDxe restricts GPT children
to both modem names and blocks child writes. Parent protocols remain exposed.

## Handoff evidence still needed

The local UniXNU-caihong-breezeczz reference has PadProbeResetDxe.c with SHA256
`d101ff453bc6db3a95fc65e39c7a91e992a9752188b36a0cead28959bfa2645a`.
It calls StartChargerAdsp
from PrepareWatchedHandoff under PAD_CHARGER_ADSP. After BDS at
TPL_APPLICATION it checks ELF magic in two MDTs on modem_a, refreshes the
watchdog and passes only FULL_ADSP to ProcessPilImageExt. This argument
does not bind the checked FAT handle.

For NX769J, verify actual protocol installation, UFS connection, active slot
and the volume opened by PIL. Exclude ambiguous handles. Preserve the DTB
and ADSP reservations across ExitBootServices, establish UFS quiescence
before ShengUfs takes ownership and avoid double-starting the XNU ADSP path.
Require separate evidence for PAS 36 then 1, proxy votes, SMP2P readiness,
PMIC_RTR_ADSP_APPS and a complete battery sample. This inventory performs
none of those runtime operations.

## Reproduce the isolated R25 v2 FD

Use a fresh output directory. The Windows command runs the AARCH64
PartitionDxe build under WSL and refuses to overwrite an existing directory.
It requires the original R24 WSL workspace in out/r24-uefi/wsl-path.txt,
Mu_Basecore BaseTools, CLANGPDB, out/ios27/core/scripts, the R24 normal.fd,
boot.img and status.json, and out/vectors-59dac3a/SILICIUM_UEFI.fd for FFS
wrappers. Use --reuse-partition only after building the pinned PE separately
in the same output directory. Keep the FD offline. Its extra drivers can
touch hardware during dispatch.

~~~powershell
$stock = 'D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware'
python -B scripts/prepare-nx769j-pil-firmware.py $stock --android out/r25/android-charge
wsl -e bash -c 'clang -std=c11 -Wall -Wextra -Werror -fshort-wchar package/battery/adsp/tests/TestApprovedModem.c -o out/r25-pil-v2/test-selector && out/r25-pil-v2/test-selector /mnt/d/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/gpt_main4.bin'
~~~

The v2 selector accepts only the sixth GPT entry on a disk matching the
saved 917504-block geometry. It requires the packaged modem_a type, GUID,
name and LBA range 4614 through 94213. It rejects duplicate names and GUIDs
before creating any child. The backup array location follows the HyperOS4
patch4.xml rule of disk sectors minus five. The filter checks both tables,
disables GPT restore and blocks child writes. It cannot rule out cloned
disks, other drivers, writes through parent protocols or a future slot
change. The saved Android evidence covers only that boot.

Inspect out/r25-pil-v2/inventory.json for the original 13-entry APRIORI,
25 compared vendor files and isolated driver. The eight DEPEX GUIDs all
occur in other executable payloads. A reference may be another consumer.
Actual providers, dispatch and the volume selected by PIL remain unverified.
