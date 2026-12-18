# WCN7850 board adapter

The R30 24A446 candidate links Ath12kWifi and the NX769J board runtime.
Radio startup still uses the passive survey in `package/WifiProbe.cpp`.
`package/WifiTransport.h` implements board callbacks against
`drivers/Ath12kWifi/include/nw_abi.h` for an owner that has already established
PCIe0, the Apps SMMU mapping and the ITS route. R30 has no live link owner.

## R30 link

Use the Linux toolchain, LLVM object tools and the staged camera link
described in [the camera guide](../package/camera/README.md). Set TREE to
the completed development tree and DEPS to a private directory containing
linux, freebsd, wpa_supplicant-2.12 and its tarball. The two repositories
must be at the exact revisions in the component source lock. A branch
name alone does not pin a moving FreeBSD release branch. The recipe checks
these inputs before compiling. The pinned driver tree stays unchanged.

~~~sh
export NX769J_CAMERA_WORKSPACE="$PWD/out/r29-camera"
radio="$HOME/unixnu-out/nx769j-ath12k/R29/target3"
python3 -B scripts/build-nx769j-wifi.py --tree "$TREE" --deps "$DEPS" \
    --kernel "$NX769J_CAMERA_WORKSPACE/adapters/adapters.native" \
    --dtb out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb --out "$radio"
python3 -B package/camera/tests/LinkUvcAdapters.py --tree "$TREE" --wifi "$radio" \
    --out "$NX769J_CAMERA_WORKSPACE/radio2"
python3 -B package/camera/tests/LinkUvcAdapters.py --tree "$TREE" --wifi "$radio" \
    --out "$NX769J_CAMERA_WORKSPACE/radio2" --verify-only
~~~

Supply new output directories on a rebuild. The locked sheng recipe
compiles 125 production objects. The board adds the WCN power controller,
PCIe link and wireless worker. Both normalized archive builds matched.
R30 used the initial archive before the two board debug paths were
normalized. The 38 imports resolve against the camera native kernel.

Wireless strings and tables occupy 128 KiB in a read-only gap of the
prelink text mapping. Mutable state occupies 16 KiB in a separate writable
data gap. The placement keeps the original permissions. The verifier
compares complete mapped bytes, 87 chained pointers and their authentication
fields. Neither range is in disposable boot or loader memory. The normal
boot image still needs the radio firmware files on Data and the worker's
power, interrupt and link providers before station registration.

## Host checks

From the device checkout, choose a new output directory.

```sh
python scripts/prepare-nx769j-wifi-inputs.py out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb --output out/wifi-24A446
python scripts/test_nx769j_wifi.py -v
```

The transport test uses the saved Android tree above and the ABL tree at
`out/menu-hardware-20261211-175320/android-abl.dtb` when available. With both
trees present it compares the generated headers. It compiles the C++17
fixture with the generated include and the local Ath12kWifi ABI. All test
config transactions use a byte array. No test accesses a device.

On Linux with clang and the generated Linux headers from Ath12kWifi's
`tools/pin-headers.sh`, link the staged PCI source as well. The board
generator hashes the original and applies the MSI patch in a private copy.
Use the resulting nw_pci.c in the board build. The original component
checkout retains its pinned identity.
The fixture calls `pci_alloc_irq_vectors`, checks each of the 32 message
addresses, data words and IRQs, then releases the vectors.

```sh
NX_WIFI_PINNED=drivers/Ath12kWifi/out/pinned python3 scripts/test_nx769j_wifi.py -v
```

The two captures agree on the eight shared radio providers, 114 PHY triples,
the PCI memory range `0x60300000 + 0x03d00000`, endpoint RID `0x100`, stream ID
`0x1401` and ITS device ID `0x1401`. CNSS uses a DMA pool of
`0xa0000000 + 0x10000000` within a geometry of `0xa0000000 + 0x10010000`.
The MSI mapping takes a 4 KiB page. The tree gives no assigned doorbell IOVA,
event IDs, IRQ base, context bank or usable kernel virtual address.

## Firmware and transport

The optional `--firmware-manifest PATH` accepts a local JSON object mapping
`amss.bin`, `m3.bin`, `board.bin` and `regdb.bin` to their lowercase SHA-256
digests. Put the files beside the manifest. The tool records lengths and
digests in `board-inputs.json`. Keep private inputs outside Git. Matching a
local digest alone cannot establish RF calibration or regulatory provenance.
The four-file layout follows caihong's split board and regulatory files.
The release staging command checks HyperOS4 modem.img, amss20.bin, the
default bdwlan.elf, regdb.bin, and the public WCN7850 hw2.0 m3.bin and
Notice.txt selected by caihong. Android device hashes matched the three
vendor inputs. The default board file remains a trial choice pending
confirmation of the board ID and the file Android actually selected.
The phone's phy_ucode20.elf differs from the public m3.bin.

~~~powershell
python -B scripts/prepare-nx769j-wifi-inputs.py out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb --kiwi-modem D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/modem.img --linux-firmware out/r29-wifi/firmware --output out/r29-wifi/release
~~~

Add the generated directory and `drivers/Ath12kWifi/include` to the include
path. On a single wireless worker, call `nx_wifi::transport::bind` with the
owner's config callbacks, mapped BAR0, DMA arena, ITS allocation and immutable
firmware buffers. Keep the buffers and mappings alive for the boot. The
preflight expects memory decoding on and bus mastering off, a 2 MiB 64-bit
BAR0, PCI Express and 32 MSI vectors. Binding performs only configuration reads.
It installs PCI config, MSI target, DMA address translation and firmware
lookup callbacks. The caller supplies the remaining platform functions.

## R29 Android observations

The active 17cb:1107 endpoint on bus 01 function 0 reported a 2 MiB
64-bit BAR and a separate 32-bit MSI capability with per-vector masking.
The chain was PM at 0x40, MSI at 0x50 and PCIe at 0x70. Control was
0x015b with MSI enabled. The low doorbell was 0xa0000040, event data
was zero at 0x58 and the live mask at 0x5c was 0x04461000. Treat those
as Android observations. Allocate fresh ITS events and an exclusive
doorbell page for XNU. The board reads back the target before enabling,
never writes the mask or pending registers through the data API and
refuses a dirty interrupt handoff.

Android assigned BAR0 at 0x60200000. The FDT reserves the first MiB at
that address for PCI I/O. The cold link model uses the aligned 0x60400000
window within the advertised memory range. This requires a separate
assignment by the XNU link owner.

WifiPcieLink.cpp and WifiRuntime.cpp are compiled in isolation. The live
image does not start the radio. The model covers 20 link cases, 17 worker
cases, the local privileged control endpoint and both MSI widths.

Before enabling any traffic, qualify shared power and clock ownership, link
training, BAR sizing, the DMA allocator and synchronization, ITS delivery,
and firmware loading from verified storage. Then test MHI, QRTR, the network
interface, scan, association, DHCP and sustained traffic separately.
