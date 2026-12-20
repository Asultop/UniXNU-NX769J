# WCN7850 board adapter

R83 takes two snapshots of all eight voltage and enable pairs under one
DRV2 reservation when the loader reports a refused provider. CDC records
the command database address, both responses and the requested millivolts.
On two boots all sixteen words were zero in both passes. The driver rejected
the baseline before any WCN vote or PCIe transition. The four firmware files
and notice in the boot payload matched their size and SHA-256 pins.
The next checkpoint is an independent AP vote from the same boot.

R31 adds a late XNU worker beside the passive survey in `package/WifiProbe.cpp`.
It waits up to 90 seconds for Data, reads four firmware files through VFS
and checks their exact sizes and SHA-256 digests. One worker owns start,
step, station registration and teardown. The interface appears only after
ath12k reports station readiness and a valid address. A synthetic fallback
address prevents registration. The Apple80211 association record requires
the 24A446 kernel event patch at the end of the board series.

R34 validates the command database after reading all four files. It
requires eight distinct VRM bases on 16-byte boundaries and the five
PCIe BCM entries. A valid table produces `WIFI cmd-db count=13 valid=1`.
Without an independent live WCN and PCIe owner, the next result is
`files=4 error=0 result=3 stage=wcn-grant-missing`. No power request has
been issued at that point. The addresses identify resources only.

The platform must exclude Bluetooth transitions, reserve PCIe0 and
verify the cold pins before the first WLAN rail request. The reservation
spans link training, packet DMA, endpoint shutdown and rail withdrawal.
An early put while the link is active is rejected. Loss of ownership or
an uncertain DRV2 command retains the affected resources. A capture from
a different boot cannot supply the missing AP baseline.

## R35 PCIe bandwidth

Set `Providers.coldCrm` with an empty `interconnect` only when the
independent platform claim pins the RC0 clock and state machine, grants
read access before link power and excludes other CRM HW0 writers.
The board checks the running CESTA program, D3cold, the command database
and both channel banks twice. A published idle channel is required for
rollback. A fresh controller with no published channel fails this check.
The state machine is never programmed. The first CRM mapping is read-only
and closes before WCN votes. The driver opens a writable mapping only
after the PCIe power domains are up. An external authenticated CRM grant
remains supported. Both paths require live WCN and PCIe ownership.

## Combined link

Use the Linux toolchain, LLVM object tools and the staged camera link
described in [the camera guide](../package/camera/README.md). Set TREE to
the completed development tree and DEPS to a private directory containing
linux, freebsd, wpa_supplicant-2.12 and its tarball. The two repositories
must be at the exact revisions in the component source lock. A branch
name alone does not pin a moving FreeBSD release branch. The recipe checks
these inputs before compiling. The pinned driver tree stays unchanged.

~~~sh
export NX769J_CAMERA_WORKSPACE="$PWD/out/r34b-cam"
radio="$HOME/unixnu-out/nx769j-ath12k/R29/r34b"
python3 -B scripts/build-nx769j-wifi.py --tree "$TREE" --deps "$DEPS" \
    --kernel "$NX769J_CAMERA_WORKSPACE/adapters/adapters.native" \
    --dtb out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb --out "$radio"
python3 -B package/camera/tests/LinkUvcAdapters.py --tree "$TREE" --wifi "$radio" \
    --out "$NX769J_CAMERA_WORKSPACE/radio1"
python3 -B package/camera/tests/LinkUvcAdapters.py --tree "$TREE" --wifi "$radio" \
    --out "$NX769J_CAMERA_WORKSPACE/radio1" --verify-only
~~~

Supply new output directories on a rebuild. The locked sheng recipe
compiles 125 production objects. The board adds the WCN power controller,
PCIe link, runtime, hardware adapter, network interface, worker and the
shared Sm8650AppsSmmu object. The archive check allows exactly one override
of the display archive's weak callback. The fileset check reads back both
late callbacks and the network class initializer in `__mod_init_func`.

Wireless constants occupy a read-only gap in the prelink text mapping.
Mutable state uses a separate writable data gap. The verifier compares
complete mapped bytes, chained pointers and their authentication fields.
Neither range is in disposable boot or loader memory.

Build the ordinary intermediate payload with the original R25 addon and
owner trust cache. Pass the very same uncompressed fileset to the late
[DarwinBoot build](../firmware/charger/README.md) with `--wifi-kernel`.
Add `--wifi-firmware out/r29-wifi/release/firmware/ath12k/WCN7850/hw2.0`
to the normal image command. On a private FAT copy the builder preserves
the eleven original records and appends the four blobs and notice.
For the R32 desktop pass `--metal-posters` as well. This changes only
the client list and manifest outside the signed Metal bundle. The
new list includes five ExtensionKit wallpaper providers. The camera,
wireless and signed launchd cache payloads are independent of this list.
Run the QEMU menu test with `--require-posters` for this variant.
The kernel file uses DBRDISK1 zero-page elision. The RAM Data seed keeps
its own encoding. The loader reconstructs the fileset and checks its
digest before Mach-O parsing. These options must be used together.

## Host checks

From the device checkout, choose a new output directory.

```sh
python scripts/prepare-nx769j-wifi-inputs.py out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb --output out/wifi-24A446
python scripts/test_nx769j_wifi.py -v
python scripts/test_nx769j_wifi_net.py -v
python scripts/test_nx769j_wifi_platform.py -v
python scripts/test_nx769j_wifi_payload.py -v
python scripts/test_nx769j_wifi_icc.py -v
python scripts/test_nx769j_wifi_crm.py -v
python scripts/test_nx769j_wifi_worker.py -v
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

Nine captured trees and the Official and HyperOS4 qnoc modules select
PCIe CRM client 0 for the path from 5003 to 5512. The intermediate
nodes are 5515, 5002, 5514 and 5001. Resolve the voter by the name
`pcie_crm_hw_0` in each provider. Its index changes between providers.
The route uses SN4, SH1, SH0, MC0 and ACV. The offline verifier identifies
the path. R32 installs the bandwidth request after powering both GDSCs,
then raises the D0 performance vote before reset. After DMA quiescence
it restores D0, clocks, bandwidth and the GDSCs in that order. A lost
owner or uncertain bank switch quarantines the reservation. Admission
requires an independent current-boot baseline for both banks, clocks,
the CESTA state machine and the command database. An uninitialized
channel has no verified restore operation.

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
owner's config callbacks, mapped BAR0, DMA arena, MSI target and immutable
firmware buffers. Keep them live until verified shutdown. The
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
as Android observations. Reserve an exclusive doorbell page for XNU.
The board reads back the target before enabling,
never writes the mask or pending registers through the data API and
refuses a dirty interrupt handoff.

Android assigned BAR0 at 0x60200000. The FDT reserves the first MiB at
that address for PCI I/O. The cold link model uses the aligned 0x60400000
window within the advertised memory range. This requires a separate
assignment by the XNU link owner.

The default mode needs a real ITS reservation and drain operation.
The caihong polling mode requires `Providers.polling = true` with neither
callback installed. The endpoint writes MSI to a private uncached 4 KiB
sink at IOVA 0xaffff000. Only the shim uses IRQ base 1000. The executor
rejects external events and limits idle waits to one millisecond. Both
modes require the same independent WCN and interconnect grants.

## Android supply cross-check

On 2026-12-18 the active Android CNSS device exposed eight regulator
suppliers in sysfs. All showed enabled and each microvolts file reported
the lower bound of the regulator range. The table uses millivolts.

| Supply | Android readback | CNSS request | Android users |
|---|---:|---:|---:|
| ldob15 | 1800 | 1800 | 6 |
| ldoc3 | 1200 | 1200 | 4 |
| ldok6 | 1776 | 1800 | 2 |
| smpc1 | 1224 | 1316 | 3 |
| smpc3 | 904 | 916 | 5 |
| smpc6 | 1856 | 1864 | 2 |
| smpc2 | 500 | 976 | 1 |
| smpi4 | 300 | 940 | 1 |

The readbacks identify the consumers and their regulator constraints.
They cannot establish physical voltage or the AP request at the next
UEFI handoff. In particular, using the Android S1C value as a prior
request would fail the shared UFS ownership check.

Before enabling any traffic, qualify shared power and clock ownership, link
training, BAR sizing, the DMA allocator and synchronization, MSI handling,
and firmware loading from verified storage. Then test MHI, QRTR, the network
interface, scan, association, DHCP and sustained traffic separately.
