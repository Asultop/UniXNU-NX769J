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

## Firmware and local measurements

Android obtains battery properties from `qcom,battery-charger` under
`/soc/qcom,pmic_glink`. That path needs the signed ADSP firmware and its
charger service. The earlier scan of the base DTBs missed DTBO fragment 10.
The merged tree includes ADC5 Gen3 at SID 0. Fresh ADC conversions need
PMIC writes. See the [firmware comparison](official-battery-sources.md).

The D94AP development profile reads the two [BCL banks](official-bcl.md)
through the observer without starting an ADC conversion. In RAM run 27,
SID 1 reported comparator status and SID 7 supplied a voltage channel.
The charger and gauge remain separate. No local measurement has established
battery percentage, the sign of battery current or active charging.

`nx769j-adsp-ro=1` also looks for the boot record in global SMEM item 81.
Treat its three samples as historical. Keep any battery service unpublished
until it has a verified fresh source. Do not use the older 20F66 peripheral
sweep or the `0060:a0` candidate to publish a battery on 24A446.
