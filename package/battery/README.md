# NX769J battery and charger

The 24A446 battery worker waits for a complete PMIC GLINK sample before
registering AppleSmartBattery through IOPMPowerSource. The current ADSP
proxy stops at the unverified ARC votes. It never submits firmware to PAS
or grants live service, so this boot path cannot yet supply a sample.

## Runtime path

1. dts/nx769j.dts enables the SM8650 SPMI arbiter and identifies the PMK8550,
   PM8550 and PM8550B population. The ADSP firmware retains charger and gauge
   ownership.
2. adsp/Survey.cpp creates AP item 429 only after the cold FIFO and AOP/QMP
   checks pass. The cold recheck requires idle cursors and no inbound item.
3. A launch owner must pass the actual PAS 1 AUTH_AND_RESET reply to
   Smp2pBoot::begin and grant Service for that generation. The live check
   follows item 443 under the SMEM mutex. The launch owner binds GLINK on
   a low slave sample and transfers the adapter to the worker once. The worker
   requires a fresh Ready edge and RX item 480 before sending traffic.
   Loss of ownership retires the link for the rest of the boot.
4. transport/GlinkAdapter.h opens the PMIC GLINK channel named
   PMIC_RTR_ADSP_APPS. adsp/Battmgr.h sends bounded serialized GET requests
   to owner 0x800a and rejects stale, malformed or incomplete samples.
5. Nx769jBatteryTransport.h converts Android power-supply units into the
   board ABI. Capacity is hundredths of a percent, temperature is hundredths of
   a degree Celsius, and current and charge counters stay signed or scaled as
   supplied by Battmgr.
6. Nx769jBattery.cpp converts voltage and current to mV and mA and publishes
   Temperature in tenths of a kelvin. It also reports capacity, external
   power, charging state and adapter details. Presence
   edges also update the PM root domain's AC adaptor state.

## Current polarity

NX769J Android captures report positive battery current while charging. The
transport preserves that sign. The publisher clamps the value to its diagnostic
range but does not invert it.

## Validation

Run the targeted tests from the repository root.

    python3 -B scripts/test_nx769j_battery.py
    python3 -B scripts/test_nx769j_battmgr.py -v
    python3 -B scripts/test_nx769j_adsp.py -v
    python3 -B scripts/test_nx769j_transport.py -v

Host tests establish protocol parsing, unit conversion, stale generation
rejection and source selection. They do not establish a live PMIC GLINK
connection, an iOS status-bar update or a physical charger transition.
