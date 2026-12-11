# Who owns the charger and the fuel gauge

The power work needs one answer before any driver code: on this board, which
component reads the battery. The handset's own images answer it, and the answer
rules out the obvious approach.

## The PMICs on the bus

The console's arbiter dump
(`out/power-on/xnu-first/lockscreen/panel-observation/shot/capture/spmi-id-1/console.bin`)
reports 597 mapped peripherals. Grouped by slave:

| Slave | Peripherals | PMIC from the device tree |
| --- | --- | --- |
| 0 | 148 | pmk8550 |
| 1 | 73 | pm8550 |
| 2 | 49 | pm8550vs |
| 3 | 49 | pm8550vs |
| 4 | 49 | pm8550vs |
| 6 | 49 | pm8550vs |
| 7 | 58 | pm8550b |
| 8 | 57 | pm8550ve |
| 10 | 26 | pmr735d |
| 12 | 19 | pm8010 |
| 13 | 19 | pm8010 |
| 14 | 1 | (unnamed) |

`scripts/nx769j-pmic-inventory.py` prints the right column from any board or
vendor tree; `scripts/nx769j-spmi-map.py` prints the left one from a capture.
The tree names eleven PMICs and slave 14 answers without a name in it.

The right column is read from `out/a-probe-20261211-002813/nx769j.dtb`: every
`qcom,spmi-pmic` child carries its slave number in `reg`, and the node names
give the part. The two agree on the topology, so the arbiter map is the
authoritative inventory of what exists, and the device tree says which part sits
where.

## The charger is not on that bus

A scan of every flattened device tree inside `boot_a.img` and
`vendor_boot_a.img` (six fragments plus the installed board tree) finds no
charger, fuel gauge or ADC node at all: no `qpnp,smb5`, no `qcom,fg-gen4`, no
`qcom,spmi-adc5`, no external part either. The only battery node is

    /soc/qcom,pmic_glink/qcom,battery_charger   compatible = "qcom,battery-charger"

that is, a child of the PMIC GLINK transport, whose driver speaks to a service
that runs on the ADSP firmware. On this design the charger and the fuel gauge
are firmware owned: the vendor kernel never reads their registers, it asks the
firmware.

## What that means for iOS

Two implementations exist.

1. A GLINK client. Faithful to the vendor design, and it needs the ADSP running
   with the vendor-signed firmware and its IPC transport. This port does not run
   the ADSP, so the client would have nothing to talk to.
2. A direct SPMI read. The registers are physically reachable: the arbiter maps
   them, and `NX769J SPMI r` reads any window. What is missing is the address of
   the charger block, which no local document names because the vendor never
   needed it.

The second path is the one this port can take, and the address is discoverable
from the device: every SMB5-class charger answers at a fixed register layout
(`CHGR_*_STATUS`, `BATTERY_STATUS`, `USBIN_*_VOLTAGE`), and the fuel gauge block
exposes a monotonic battery-voltage pair. A sweep of the two power PMICs is what
turns that into an address. `nx769j-spmi=3` does it at boot for slave 1 and
slave 7, 32 bytes per peripheral, and `NX769J SPMI s <slave> <count>` does it at
run time.

Until that sweep runs, the power area stays `planned`: there is nothing to
publish to iOS because nothing is yet known to be a battery.
