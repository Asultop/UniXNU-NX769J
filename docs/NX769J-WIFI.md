# WCN7850 board adapter

The 24A446 image still uses the passive survey in `package/WifiProbe.cpp`.
`package/WifiTransport.h` implements board callbacks against
`drivers/Ath12kWifi/include/nw_abi.h` for an owner that has already established
PCIe0, the Apps SMMU mapping and the ITS route. No image selects this adapter.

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
`tools/pin-headers.sh`, link the component's original `src/nw_pci.c` as well.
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
NX769J still needs confirmed firmware and board data. No tablet calibration
or firmware hashes are built in.

Add the generated directory and `drivers/Ath12kWifi/include` to the include
path. On a single wireless worker, call `nx_wifi::transport::bind` with the
owner's config callbacks, mapped BAR0, DMA arena, ITS allocation and immutable
firmware buffers. Keep the buffers and mappings alive for the boot. The
preflight expects memory decoding on and bus mastering off, a 2 MiB 64-bit
BAR0, PCI Express and 32-vector 64-bit MSI. These are integration assumptions
to check against the endpoint. Binding performs only configuration reads.
It installs PCI config, MSI target, DMA address translation and firmware
lookup callbacks. The caller supplies the remaining platform functions.

Before enabling any traffic, qualify shared power and clock ownership, link
training, BAR sizing, the DMA allocator and synchronization, ITS delivery,
and firmware loading from verified storage. Then test MHI, QRTR, the network
interface, scan, association, DHCP and sustained traffic separately.
