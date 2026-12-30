# WCN7850 board adapter

## R367 shared clock lifetime

The [stager](../scripts/nx769j_bluetooth_gcc.py) applies the
[UART14 change](../patches/drivers/Unixnu-sm8650-common/uart14-lifetime.patch)
to a private copy of Sm8650Gcc.c. It checks the locked SM8650 revision
`c99896dd`, the local source, patch and final digest. The mainline
display archive and the Bluetooth check use the same resulting source
`e92be347b2da`. The common checkout remains unchanged by this fix.

Each acquisition captures a new wrapper baseline while holding the GCC
lock. An inherited SE6 vote or changed register mapping denies the
request. A release preserves sibling and IBI votes. Duplicate releases
leave later owners untouched. Lost ownership or failed readback blocks
new operations. The Bluetooth worker also reports interrupt mask and
service publication errors. If it cannot park the interrupt, it keeps
the clock and rail ownership for another stop attempt.

The [host fixture](../scripts/test_nx769j_bluetooth_gcc.py) covered
208 combinations with two terminal loss cases. The R366 radio experiment
linked nine radio objects and one shared GCC object into a private
24A446 kernel. It found 18 required definitions exactly once, including
the lock and sysctl startup entries, and no unresolved symbols. No
image used that experimental kernel. R367 links the GCC fix once and
does not select the Bluetooth worker. The UART route, power owner,
firmware, controller address and HCI traffic still need a real session.

Use the prepared tree and a private output on the Linux build host.

```sh
NX769J_DRIVER_SANITIZERS=1 python3 -B -m unittest scripts.test_nx769j_bluetooth_gcc
PATH=/usr/bin:$PATH python3 -B scripts/check-bluetooth-runtime.py --tree "$tree" --out "$work/bt"
```

## Active request observations

The [passive decoder](../package/drivers/Nx769jAmcFloor.h) keeps two
reads and the corresponding IRQ samples within one live preparation.
Its X and Y fields use the encoding of Linux bcm-voter.c at
`a79543c10b2022bbe6bc557a4c2f945f3b959e9e`. The local Android modules
use a bandwidth query stub. The driver cannot recover the previous
voter's exact requests from that stub.

Replaying R311 and R312 yielded MC0 and SH0 values 1103 and 9900,
ACV bit 3, and eight zero WCN voltage and enable pairs. An observed
minimum is insufficient to restore an earlier client's requests.
The normal physical Resident image issues no extra TCS transactions.
The R358 PMIC observations describe aggregate settings. In particular
smpc3 was already at 976 mV, above the 916 mV Kiwi target. Never lower
the shared rail to a radio's minimum.

## R355 Resident radio survey

The [offline check](../scripts/nx769j_wifi_resident.py) matched the
Android vendor FDT, the 24A446 kernel's supply and pin tables, the A
installation and readback records, and the digest of each saved main
console. It reads local files only. The two runs use the same
[system image](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#r355-merged-mainline-and-restart)
with kernel SHA-256 prefix `d055a9dfeb54`. The archived Android vendor
FDT has prefix `219e7bf84cbd`. Each main console ends with a single
incomplete byte. All four observed rows per run have timestamps.

| Run | Console SHA-256 prefix | Cmd-db (s) | Radio (s) | DRV2 (s) |
| --- | --- | ---: | ---: | ---: |
| `r355-main` | `e918101daa93` | 50.189490 | 50.189806 | 50.519173 |
| `r355-cadence` | `e57ec80581cb` | 50.141865 | 50.142199 | 50.400882 |

The [survey](../package/drivers/Nx769jResidentPeers.cpp) found all
eight VRM keys (`wcn=ff`). The following targets come from the linked
`nx_radio::supplies` array and the Kiwi regulator bindings. Its order
defines the mask bits. It gives no original HLOS voltage or enable vote.

| Bit | Key | Target mV | Radio consumers |
| ---: | --- | ---: | --- |
| 0 | ldob15 | 1800 | WLAN and Bluetooth |
| 1 | ldoc3 | 1200 | WLAN and Bluetooth |
| 2 | ldok6 | 1800 | WLAN and Bluetooth |
| 3 | smpc1 | 1316 | WLAN and Bluetooth |
| 4 | smpc3 | 916 | WLAN and Bluetooth |
| 5 | smpc6 | 1864 | WLAN and Bluetooth |
| 6 | smpc2 | 976 | WLAN |
| 7 | smpi4 | 940 | WLAN |

USB and audio share L15B. UFS shares L3C and S1C. The separate passive
ADSP sample read DRV2 version `0x30200`, idle mask 7, pending 0 and
empty 1. That describes the controller at the sample time. The R355
kernel defines `nx769j_power::appsDrv2` and the peer observer. Its symbol
table lacks `nx769j_wifi_late`, `nx769j_wifi_start`,
`nx769j_bluetooth_start` and both `sheng_wcn_power_get` and
`sheng_wcn_power_put`. It also lacks the two VOTES trace strings.
Neither an idle TCS nor the [R311 zero responses](NX769J-RESIDENT-SPRINGBOARD-HANDOFF.md#r310-and-r311-drv2-responses)
can establish this boot's prior votes.

Both [pin samples](../package/WifiRadio.h) reported GPIO inputs, mux
and latch masks zero, and input mask `0x60`. Only GPIO95 (CLKREQ#)
and GPIO96 (WAKE#) read high. The other pins were GPIO16 (WLAN_EN),
17 (BT_EN), 18 (SW_CTRL), 19 (WLAN_SW_CTRL) and 94 (PERST#).
The observer does not sample the UART data pins.

* UART14 at `0x898000` uses QUP2 SE6, GPIO24 to GPIO27, SPI 461 and QUP2
  SID `0x423` on the [pinned SM8650](../drivers/Unixnu-sm8650-common/dts/sm8650.dtsi).
  The branch word `0x80004000` set CLK_OFF. The sample provides no
  protocol, FIFO, wake interrupt or HCI evidence. NX789J revision
  `27f726f` also uses SE6, but routes BT_EN to PM8550VE GPIO3.
* PCIe0 returned core `0x22f801` and PHY `0x222801`. Both fail the
  [driver's GDSC checks](../package/WifiPcieLink.cpp). The CLK_OFF
  mask `0x3f` covers slave AXI, master AXI, CFG AHB, AUX, PIPE and
  slave Q2A AXI. The PHY rate-change bit was clear. PIPE is checked
  separately after PHY setup. The archived FDT routes endpoint
  RID `0x100` to SMMU SID and ITS device `0x1401` for Kiwi `17cb:1107`.
  NX789J uses Peach `17cb:110e`. No endpoint was probed in this survey.

Keep both radios inactive until an independent current-boot owner
attests the original supply requests, shared AP users and DRV2
arbitration. Bluetooth also needs the UART and pin lease. WLAN needs
the PCIe0 and CRM leases, DMA isolation and interrupt handling.

```sh
python3 -B scripts/nx769j_wifi_resident.py "$OUT/r355-main"
python3 -B scripts/nx769j_wifi_resident.py "$OUT/r355-main" --run "$OUT/r355-cadence"
python3 -B -m unittest scripts.test_nx769j_wifi_resident
```

Use `--vendor-fdt` for a saved DTB or the Android facts archive.
The seven host tests cover table drift, changed routes, stale
receipts, observer echoes, missing keys and invalid samples.

## Resident radio boundary on 24A446

The R346 Data boot, R346 restart and R348 repair main captures each
reported `wcn=ff` for the eight command database addresses. At 50.547536,
50.364073 and 50.465171 s respectively the passive observer returned
`wlan=0 core=22f801 phy=222801 off=3f bt=0 se=80004000 gates=1 pin=0 mux=0 oe=0 in=60 latch=0`.
Zero is the successful read status. The pins were inputs and the UART
engine branch was off. The R346 and R348 linked symbol lists contain
the resident peer survey and lack the WLAN worker hook, Bluetooth
startup and WCN power entry points. Neither capture establishes a radio
session.

The archived NX769J vendor FDT routes Kiwi WLAN over PCIe0 with PERST#
on GPIO94. BT_EN uses GPIO17 and UART14 uses GPIO24 through GPIO27.
The NX789J reference uses Peach PCI ID 17cb:110e and its Bluetooth
driver uses a PM8550VE GPIO. Keep the NX769J 17cb:1107 endpoint, UART14
clock configuration and Hamilton firmware selection.

## Bluetooth-only ownership

An independent AP owner can call
[`nx_radio::bindBluetoothOwner`](../package/Nx769jWcnPower.h) before
`nx769j_bluetooth_start`. This is an alternative to installing the WLAN
provider for that boot. Binding does not access DRV2 or start either radio.

1. Supply the current boot epoch, the owner's eight original voltage
   and enable pairs, an immutable command database copy, a pinned
   `NX_RAIL_REPORT` and ordered `WcnRsc` callbacks. The owner must
   independently attest its requests, other AP consumers, WLAN exclusion
   and DRV2 arbitration. A missing, denied, dirty, zero or conflicting
   report cannot create a grant.
2. Keep the owner's callbacks and report live for the boot. The ready
   check covers the UART, clock, IRQ and reset pins. The quiescence
   check applies before acquisition and before each withdrawal. Any
   ownership or report mismatch after binding blocks further changes.
3. The existing `sheng_wcn_power_get` and `sheng_wcn_power_put` calls
   use the six Bluetooth supplies. Inherited enabled rails stay unchanged.
   WLAN remains disabled. There is no PCIe, DMA or CRM session.

The ten radio objects from the isolated 24A446 build import 102 names
after resolving their own symbols. Both R346 and R348 have 97 global
matches, including `armcpu_spi_attach`, `armcpu_spi_mask` and the shared
`nx769j_power::appsDrv2`. Five startup and UBSan names are local in the
finished kernels. The R348 inputs `lock_group.o`, `locks.o`,
`kern_newsysctl.o` and `ubsan_minimal.o` define them before final link.
Link the radio objects at kernel build time with their startup records.
The symbol comparison alone cannot verify initialization or a full link.

This path still needs the live AP owner, an attested report, a valid
device Bluetooth address, the matching firmware under
`/private/var/ngpu/firmware/qca`, and the resident driver and native
stack integration. Host tests use a mock register bank. They cover
owner loss during admission, an issued command and teardown, plus the
R311 zero response. The routing test reads the archived vendor FDT
directly when the unpacked copy is absent.

```sh
python3 -B scripts/test_nx769j_wcn_power.py -v
python3 -B scripts/check-bluetooth-runtime.py --tree "$tree" --out "$work/bluetooth"
```

## Earlier Wi-Fi bring-up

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
