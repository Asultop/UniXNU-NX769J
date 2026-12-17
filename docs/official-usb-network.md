# USB and Bluetooth board port

Follow the UniXNU [USB](https://unixnu.com/porting/usb),
[Bluetooth](https://unixnu.com/porting/bluetooth) and
[bring-up](https://unixnu.com/porting/bring-up) procedures. Qualify interrupts
and DMA before enabling peripherals.
The pinned implementation references are `QcomDwc3`
`d4e96f322ed9cbf32845d08db6da24e09bb77ca8`, `QcaBluetooth`
`a47409377c4f150fa8a92e5c6199a1c9bb376e2b`, and the selected `ShengUfs`
source used by the read-only legacy SMR walk.

Two independently acquired Android device trees agree on the NX769J USB
controller, PHYs, PM8550B regulator outputs, two power domains, GCC and RPMh
clocks, reset order and three interconnect paths. The board checker resolves
phandles from the selected trees rather than relying on fixed phandle numbers.
Run `python3 scripts/nx769j_connectivity.py ANDROID_DTB ABL_DTB` on both
captures. DWC3 uses `0xa600000`, INTID 165 and SID `0x40`. The HS and SS
PHYs are at `0x88e3000` and `0x88e8000`. The repeater is on SID 7 at
`0xfd00`. Use the following NX769J supplies.

| Consumers | Provider | Range in uV |
| --- | --- | --- |
| HS vdd | ldoi1 | 880000 to 912000 |
| HS vdda12 and SS core | ldoi3 | 1200000 |
| SS vdd | ldog3 | 880000 to 912000 |
| Repeater vdd18 | ldob15 | 1800000 |
| Repeater vdd3 | ldob5 | 3104000 |

Keep ldob15 shared with WCN and WCD939X. Do not release it on USB teardown
alone. The UCSI host test does not exercise the physical Type-C link.

The paired Kiwi packaging check also resolves shared supply phandles on
both saved trees. Treat the last radio vote as a client release only.

| RPMh key | Additional consumers | Board constraint |
| --- | --- | --- |
| `ldob15` | USB repeater, WCD939X I2C charge pump and codec buck, TX and RX | 1800000 uV |
| `ldoc3` | UFS reference clock and WCD939X PX | UFS maximum 100 uA |
| `smpc1` | UFS VCCQ parent | UFS maximum 210000 uA |

The last two values are consumer current limits. They do not describe a
live vote. Resolve the identical provider handles before planning a change.
The radio backend must preserve UFS and USB requests throughout teardown
and rollback. The RAM image still makes no radio regulator writes.

The RAM59 CDC logger passively records USB SID `0x40` and IPA SID `0x4a0` while the
already-selected ShengUfs planner reads SMR and S2CR entries. It adds no MMIO
reads, does not remap the Apps SMMU, and does not change USB, IPA or radio
state. The log parser accepts the new row only alongside the complete matching
UFS walk, validates geometry and UFS-bank exclusion, and marks repeated or
conflicting mappings partial. Missing rows in older captures remain unreported.
Even one unique context mapping is diagnostic evidence only; it is not a DMA
grant or permission to start the controller.

Each `IO smmu` tuple lists hits, first slot, bank, type and hexadecimal mask.
Types 0, 1 and 2 mean context, bypass and fault. A zero hit count requires
four zero fields. Check `extra=0` and compare `WCN smmu` with `UFS RO SMMU`.

Run `python3 scripts/nx769j_bluetooth.py IMAGE --out PRIVATE_DIRECTORY`
with pyfatfs. Omit `--out` for read-only inspection. Use one image per
snapshot. The Bluetooth image tool pins complete stock and HyperOS4 image hashes,
versions and the locked driver's exact NVM request spelling. Board NVM members
use SHA-256 of sorted ASCII names each followed by NUL and the raw 32-byte
SHA-256 of that member. ROM10 has one board variant and ROM20 has 53.
The FAT file `hmtnv20.b0204` is requested as `qca/hmtnv20.b204`. The
checker also validates the QCA TLV records and rejects ambiguous requests.
Host replay exercises the pinned QcaBluetooth parser and request-name helper
using private staged copies. Firmware remains outside the source tree. The
host binds `nx_bt_firmware_get` and `nx_bt_firmware_put` to `qbt_platform`.
The owner must keep a validated immutable catalog alive for the entire
executor lifetime. Only the driver chooses a fallback NVM. The RAM build
keeps this callback disconnected until the board has a qualified power,
protocol 2 UART, DMA and interrupt path.

On RAM59 the completed 107-group walk had two valid entries and 71 banks.
It reported `usb=1,0,0,0,0 ipa=0,0,0,0,0`, no WCN matches and UFS
`106,70 reuse=0`. USB therefore matched one unmasked context at slot 0,
bank 0. This does not establish its translation tables or their owner.
Do not reuse it for QUP2, PCIe0 or IPA. Keep the UART gated until a mapped
DMA range for the shared QUP2 stream and interrupt ownership are established.

For the next hardware candidate, retain the CDC-only ownership of DWC3, build
and run host checks, require strict prelink and QEMU to pass, then use the
existing 9008 backup and `boot_a` readback procedure. Inspect the passive USB
and IPA route row before planning any controller bring-up. Keep the app launch,
Settings and widget reports as open diagnostics while major bus and peripheral
bring-up continues.


## Reference comparison and staged active path

The cihong SM8650 path is the primary implementation reference. Its
`PadWifiRuntime.cpp`, `PadWifiPower.inc`, `PadWifiPcie.inc` and `PadWifiDma.inc`
compose the portable `UniXNU-sheng` ath12k stack with board-owned RPMh votes,
PCIe0 training, a protected DMA window and the endpoint SID table. Its
`PadBluetooth.cpp` provides QUP2 SE6 UART transport, firmware staging and HCI
lifecycle. NX789J confirms the later cellular integration shape: MPSS PAS and
modem DTB, SMP2P/GLINK IPCRTR, QRTR/QMI, RMTFS and IPA data path, followed by
the CommCenter bridge. Its Mav25/SM8750 code is architectural reference only
and is not copied into the SM8650 MTP path.

Run `python3 scripts/nx769j_network_port.py --dtb DTB [--bluetooth IMAGE]` to
produce the deterministic host qualification report. It checks the stock
Kiwi, USB and MPSS/IPA bindings, validates the pinned Bluetooth FAT images and
records cihong and NX789J source identities. The report keeps firmware and
device-tree verification separate from driver readiness and always marks
hardware behavior unverified.

`package/usb/QcomDwc3.cpp` is an iOS27/SM8650 adapter over the pinned
QcomDwc3 classes. `package/usb/Nx769jUsbPhyTables.h` contains the exact
165-write NX769J QMP sequence and the eUSB2 sequence. The NX769J repeater
has no DT tuning overrides, so the adapter applies no repeater tuning writes.
The hardware port selector is GPIO29, not the SM8550 GPIO11 path. Run
`python3 scripts/build-nx769j-usb.py --dtb VENDOR_DTB --output NEW_DIR` to
generate the reviewed iOS 27 XDCI/XHCI ABI headers and verify the PHY table.

The exact pinned component sources are now restored under `drivers/`:
Ath12kWifi `61c3fac`, QcaBluetooth `a474093` and QcomDwc3 `d4e96f3`. The
active Wi-Fi path still requires the locked Linux/FreeBSD/wpa_supplicant
inputs, a reviewed NX769J replacement for the cihong-generated
`PadWifiProfile.inc`, and a mapped PCIe0/MSI/DMA backend. The Ath12kWifi
control wire and QcaBluetooth runtime/GENI tests pass on the host. QcomDwc3
UCSI passes, but its PHY sequences are documented for SM8550 and require an
SM8650 audit before board use. Bluetooth firmware reads now accept an explicit
`nx769j-bt=1` or `bluetooth=1` driver opt-in in addition to the supervised
`nx769j-bt-ro=1` inventory. The UART, DMA and interrupt transport still remain
disabled until their ownership checks pass.

The portable QMI codec from NX789J is staged under `package/baseband/` with
its original `redwood_qmi.*` and `redwood_qrtr.h` names. Its response TLV
encode/decode, truncation, capacity and declared-length checks pass on the
host. This code does not contain SM8750, Mav25 or IPA v5.5 policy.

For the baseband, retain the NX769J stock `qcom,pineapple-modem-pas` and IPA
v5 bindings as the source of truth. NX789J's implementation may guide the
QMI and CommCenter layers, but its SM8750 PAS identifiers, Mav25 ABI and IPA
v5.5 register policy must not be treated as SM8650 values. Do not write
`modemst1`, `modemst2`, `fsg`, `fsc` or calibration partitions during bring-up.
