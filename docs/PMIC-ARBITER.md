# The NX769J SPMI arbiter map

The PMIC side of this board is reachable from XNU with four frames of state: the
arbiter's APID table says which peripheral exists where, and a single-byte read
through one APID is the whole of the access path. \`package/keys/Nx769jKeys.cpp\`
implements both, and \`nx769j_spmi_dump()\` prints the map once at boot when
\`nx769j-spmi=1\` is set (it defaults to the value of \`nx769j-keys\`).

    NX769J SPMI arbiter 70010000 apids 896
    NX769J SPMI api 533 ppid 0013 owner 0
    NX769J SPMI api 559 ppid 018d owner 0
    ...
    NX769J SPMI end

A PPID is \`slave << 8 | peripheral\`, so \`0013\` is PM8550 slave 0 peripheral
0x13 (the PON block the side button and volume down live in) and \`018d\` is
slave 1 peripheral 0x8d (the PM8550 GPIO block, where volume up is GPIO 6).
Those two addresses are also what the board's UEFI key driver uses, which is
why the key sampler was the first consumer of this path.

## What the handset reports

Captured from \`NX769J SPMI\` lines of the boot console on boot_a \`ac3d1573\`
(2026-12-11), deduplicated:

| Slave | Peripherals |
| --- | --- |
| 0 | 148 |
| 1 | 73 |
| 2, 3, 4, 6 | 49 each, identical sets |
| 7 | 58 |
| 8 | 57 |
| 10 | 26 |
| 12, 13 | 19 each, identical sets |
| 14 | 1 |

Slaves 2, 3, 4 and 6 report the same 49 peripheral addresses, which is the
signature of identical PMIC dies (the two PM8550s, the PM8010s and the PMK8550
share a peripheral layout). Slave 0 is the richest map at 148, so the charger,
fuel gauge and PON of this board are all on slave 0:

    01 04 05 06 07 08 09 0b 0d 0f 11 12 13 15 16 17 18 19 1a 1b 1c 1d 1e 1f 20
    21 22 23 24 25 26 27 28 29 2b 2c 2d 2e 36 39 3d 50 51 54 55 56 57 58 59 5a
    5b 5c 5e 60 61 62 ... bd e8 e9 fe

Slave 1 carries the PM8550 GPIO bank (\`88\` to \`93\`) and the \`c1\`-to-\`d1\`
block, and slave 2 is the PMK8550 with the \`99\`-\`ac\` block that holds the ADC
channels.

## Reading the identity of every peripheral

Every QPNP peripheral answers the same two registers through its APID: the
peripheral type at \`0x00\` and the revision at \`0x04\`, both in the common
register space. Reading those two for each mapped APID turns the address list
into a table of what each address is, and identical types cluster across the
slaves that share a die. That is the next measurement: no register value for
this board is written down anywhere in this repository, and the vendor UEFI tree
that would have them is not part of the checkout.

Once the charger and fuel gauge are identified, the battery work is the standard
shape: read the fuel gauge for capacity, voltage and current, read the PMK8550
ADC for battery temperature, publish an \`IOPMPowerSource\` and let
\`AppleSmartBatteryManager\` pick it up. Do not guess the register layout: read
\`0x00\` and \`0x04\` first and record what the handset answers.
