# NX769J FULL_ADSP handoff

## R36 handoff and diagnosis

The paired NX9MPSS2 loader checks five contiguous low pages. The last
page is dedicated to SCM and must remain separate from the two PAS slots.
The loader supports the older four-page NX9MPSS1 form when rebuilding an
older kernel. The packaging checks reject mixed revisions.

The normal DXE core may acquire a firmware file path when Mu dispatches
the matching FV. The inventory accepts the exact core GUID on a single
terminal file node with a device handle, no parent and the verified
module HOB. The original pathless core still requires that HOB.

Use `--adsp-inspect-only` on the RAM loader builder to run the five
preconditions and release the verified archives before any provider
starts. The diagnostic logs rail result 5 with count 0. Its status is
0 for success, 1 for ABL identity, 2 for configuration, 3 for reserved
memory, 4 for the RAM volume or 5 for the DXE inventory. No rail
observation, battery proof or modem authority is published in this mode.

## R34 MPSS memory handoff

Use the exact expanded combined kernel with `--wifi-kernel`. A kernel
with the NX9MPSS1 record requires the paired loader and a single aligned,
empty 32-byte record in writable file-backed memory. QEMU checks vacancy
only. The Android, TWRP and EDL actions bypass this code.

After the physical ADSP commit, the loader requests four contiguous
reserved pages below 4 GiB from the low DXE heap. It rechecks that
allocation and seven independent reserved ranges against the unmodified
map on each ExitBootServices attempt. The mask covers MPSS, modem DTB,
DSM1, DSM2, QLink logging, SMEM and IPA GSI firmware in that order.
Only a successful exit and ADSP completion publish the current generation.
Incomplete coverage or missing low pages disables MPSS submission.
The record conveys no platform, VMID or power authority.

Run `wsl -e python3 -B firmware/charger/owner/tests/test_mpss_map.py`
to exercise the map, allocation and record checks. The paired image still
uses the R32 poster clients and R33 rail observations.

## R33 rail observations

The combined kernel contains one aligned, empty 736-byte diagnostic
record. The matching DarwinBoot build enables the reader only for this
variant. The physical XNU route samples the pinned RpmhDxe after a
successful ADSP handoff and before obtaining the final EFI memory map.
The emulator checks that the destination is empty. It must never read
the command database or execute any provider.

The reader requires reserved identity mappings for all 32 CmdDB pages
at 0x81c60000. It compares two copies, resolves 11 voltage and enable
pairs, checks the live loaded image and protocol and validates the pool
blocks before repeating the cache read. No provider method is invoked
to create a vote record. Failure leaves the samples unusable.

On CDC compare the RAIL cache generation with the PIL bind. Results 0,
1, 2 and 3 mean empty, missing provider, missing command database and
rejected cache. Result 4 carries 22 observations. Each pair is voltage
then enable in the order of the eight WCN supplies followed by ldom5,
ldom1 and ldoi2. State 0 means no record, 1 means no matching DRV and
2 means the DRV record was observed. The two presence flags distinguish
missing values from zero. A late driver cache cannot establish prior
AP ownership. Nothing copies its contents into a device power grant.

## R32 combined image

The R31 loader format remains unchanged. Supply the new fileset from
`out/r32-cam/radio1/adapters.macho`. Build with a persistent Mu_Basecore
checkout and keep `out/r24-uefi/wsl-path.txt` pointing to its parent.
The R32 normal image also uses `--metal-posters`. Require the corresponding
addon with `--require-posters` in the menu test. The loader's digest is
specific to the new kernel. No vendor driver runs during the QEMU test.

## R31 wireless payload

For the [wireless build](../../docs/NX769J-WIFI.md) add
`--wifi-kernel out/r31-cam/radio1/adapters.macho` to the loader command
below and choose a fresh output directory. The generated loader pins the
expanded byte count and SHA-256 digest. Use it only with the matched
`--wifi-firmware` image. The QEMU menu harness flips an extent byte on a
temporary copy and requires a security violation followed by menu return.
The Android, recovery and EDL actions must never expand the kernel.

## R29 late providers

This is a hardware candidate. The ARM64 provider drivers and DSP have
not run on NX769J under this firmware. Keep Android available for charging.
The normal FD adds one inert Freeform file with the exact stock UI and
RAW sections. All 18 provider PEs remain data on the startup FAT until
the committed XNU path. The FD includes no vendor UFSDxe, PartitionDxe
or GLinkDxe. Transient media have no physical UFS handles.

First build the R27 archive below. Run these commands in WSL with the
original HyperOS4 UEFI and the pinned donor already available.

~~~sh
stock=/mnt/d/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/uefi.img
mu="$(cat out/r24-uefi/wsl-path.txt)/Mu_Basecore"
mkdir -p out/r29-providers
python3 -B firmware/charger/owner/ram_providers.py --uefi "$stock" --out out/r29-providers/prov.lzm
python3 -B firmware/charger/build-ram-loader.py --core "$HOME/unixnu/UniXNU" \
    --mu "$mu" --base out/r24-uefi/normal.fd \
    --menu /mnt/d/Unixnu-build/out/r38-final/menu-base/power-on/Nx769jPowerOnMenu.efi \
    --stock "$stock" --donor out/vectors-59dac3a/SILICIUM_UEFI.fd --out out/r29/loader4
for t in test_providers test_runtime test_ram_submit; do
    python3 -B "firmware/charger/owner/tests/$t.py" || exit 1
done
~~~

Use a new output directory on a rebuild. --provider-fv with the pinned
HyperOS4 uefi.img stages the original late provider files as FREEFORM
records. --provider-load-only validates loading and unloads every image.
--provider-start-limit N is a bounded handset diagnostic for N from 1
through 16: it starts N modules, validates the Nth publication and requests
EDL before PIL. The builder and C static assertion reject 17 and 18 before
an image can be produced because entry 17 is PILDxe.
Do not use it as a production path. An unqualified full FV start is
rejected because PILDxe entry has produced ZTE MemoryDump Mode on the
handset. The diagnostic runs 1, 9, 14, 15 and 16 reached EDL; 17 and 18
did not, identifying PILDxe as the first unsafe entry. Completion still
requires a replacement for that entry and independent charge evidence.

Supply both archives to the
normal image builder with --adsp-ram and --adsp-providers. R29b uses
the same kernel and payload as R29 and checks the actual DarwinBoot GUID
and unique image handles before accepting the provider list.

1. A normal NX769J boot must expose the recovery request protocol, not
   the live recovery ramdisk. Verify the ABL checksums, slot A, boot
   controller, protected memory, exact startup and transient BlockIo
   handles, FV configuration and loaded-image inventory.
2. Record the cold AP/ADSP allocation boundary under TCSR mutex 3. Arm
   the EFI watchdog, reserve the one-shot kernel mailbox and start the
   pinned providers in the order verified against stock APRIORI and DEPEX.
   A failure after commitment stops dispatch and leaves watchdog recovery
   armed. Do not retry the launch or return control to a second owner.
3. Recheck the volume, reservations, driver identities and empty AP edge
   before FULL_ADSP. After the call, retire the temporary disk and refresh
   the memory map. An EFI_INVALID_PARAMETER exit retry cannot invoke PIL
   again.
4. After a successful final exit, check the AP edge again without boot
   services. A failed final observation leaves the mailbox in PREPARING.
   XNU can still start its console and watchdog but cannot claim GLINK.

QEMU checks both archives, the 392-byte mailbox and rejection of each
corrupted archive. It explicitly takes the non-target path. The provider
tests simulate Boot Services and the vendor callbacks. Hardware evidence
still needs actual protocol installation, protected PIL memory, DSP Ready,
a PMIC channel, measured current and a rising counter on external power.

## R27 RAM media

The 24A446 normal loader can open a private 24 MiB FAT16 volume after the
user selects the XNU entry. It reads a 10058456-byte LZMA archive from the
existing 128 MiB startup FAT. It verifies both digests before publishing a
read-only logical partition, checks the 60 files through EFI Simple File
System and disconnects the RAM volume before allocating the XNU window.
The Android, TWRP and EDL actions do not call this loader.

Use Windows Python with pyfatfs for the first command. Use WSL, Mu
BaseTools and LLVM for the next two commands. Supply a new output directory,
an accepted 3 MiB UEFI FD and the current `Nx769jPowerOnMenu.efi`. The builder
checks the FD inventory, replaces the menu by GUID and then replaces
DarwinBoot. An optional `--expected-base-sha256` pins a caller-selected input.
Keep all vendor inputs and output images outside Git.

~~~powershell
New-Item -ItemType Directory -Force out/r27/charger
python -B scripts/nx769j_adsp_ram.py --modem D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/modem.img --out out/r27/charger/adsp.lzm
wsl -e bash -lc 'python3 -B firmware/charger/build-ram-loader.py --core "$HOME/unixnu/UniXNU" --mu "$(cat out/r24-uefi/wsl-path.txt)/Mu_Basecore" --base out/r24-uefi/normal.fd --menu /mnt/d/Unixnu-build/out/r38-final/menu-base/power-on/Nx769jPowerOnMenu.efi --out out/r27/loader1'
wsl -e python3 -B firmware/charger/owner/test_ram_selector.py -v
~~~

Pass the new normal.fd to scripts/build-power-on-image.py with
--adsp-ram out/r27/charger/adsp.lzm and the normal 24A446 inputs. The
loader builder uses the Mu decoder and a private streaming SHA-256
implementation. It requires the accepted 2-root-file, 42-FFS layout and
changes only the menu application and DarwinBoot. The output remains exactly
3 MiB. The normal hardware FD runs a media check only.

The pinned HyperOS4 PILDxe filter selects non-removable GPT media by type
GUID. The simulated ARM64 mount and file-open paths at RVAs 0x7a9c and
0x7cc4 both call the selector at 0x7624. The RAM disk has a vendor node,
a hard drive node, its own partition identity and the requested type
protocol. A second match, removable media and MBR media fail the replay.
The QEMU menu test exercises the actual loader and emulated EFI filesystem
separately. A modified archive must return Security Violation before exit.

The RAM disk has no physical controller and cannot grant transport
ownership. R27 has no vendor PIL or UFS producer. A future launch needs
the original FV2 Freeform configuration, audited power and secure monitor
providers, a current-boot AP grant, protected reservations and a distinct
RAM source check. Never label this disk as the physical modem_a partition.

The separate offline tools in owner/ test the next inputs. Run
`test_ram_config.py` and `test_ram_providers.py` under WSL with the
original vendor firmware. The former checks the stock Freeform file
against the donor, verifies its UI and RAW sections and preserves the
original SEC and APRIORI. The latter checks an inert archive of 18 exact
PEs with their GUIDs and dependency expressions. Archive order does not
specify dispatch order. Neither artifact is present in the R27 boot image.

## Physical UFS library

This standalone 24A446 library has no entry point or dispatcher. The RAM
loader shares media validation code but uses its own ownership checks.
The integrating application must declare the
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
