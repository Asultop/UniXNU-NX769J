# NX769J battery and charger

The 24A446 battery worker waits for a complete PMIC GLINK sample before
registering AppleSmartBattery through IOPMPowerSource. R26 links the PIL
consumer into XNU. Its normal FD has no launch provider and cannot yet
supply a live reading. The [stock UFS exit callback](../../firmware/charger/owner/README.md)
can submit new commands during exit. Keep the experimental FD offline.

The standalone voltage and typed diagnostic paths leave raw charge,
full capacity and design capacity unknown. The publisher omits those
fields from the battery dictionary and removes stale values from the
power source and registry. A measured zero charge remains distinguishable
from a missing counter. These changes leave charger controls untouched.
The [resident supply cache](../../docs/NX769J-ADSP-RESIDENT.md#resident-supply-observations-after-r349)
belongs to the existing local publisher. Keep the standalone battery
object out of the resident kernel.

## R35 PMIC transport

The AP advertises eight 1 KiB GLINK receive intents on the PMIC channel.
Both the PIL handoff and the cold adapter can read a complete 1 KiB DATA
frame across a ring wrap. Only control messages and known short replies
reach the gauge decoder. The NX769J vendor tree has no intent override
for this channel. A host peer requesting 1 KiB at open reproduced a
rejection with the previous 256-byte limit.

The boot survey, PIL battery service and AP modem endpoint serialize
their claims on TCSR mutex 3. All three use the same AP hardware token.
The local gate covers the first token read through hardware release.
Retries happen outside the local gate with preemption enabled. The host
test exercises 30,000 acquisitions and foreign or revoked tokens.
Verify real charging with sustained positive current and increasing
charge counter values in a single generation.

## R32 PMIC connection and event polling

The authenticated PIL service allows 15 seconds for the PMIC channel
to open, then up to 15 seconds for the first GET to leave the AP.
The first sampling window starts with that GET. The channel and first
GET log lines give the two elapsed times. The worker still retires a
connection after a polling gap over 15 seconds, loss of ownership,
loss of Ready or a timeout on a required GET.

The NX769J Android 14 `qti_battery_charger.c` implementation of
`battery_chg_notify_enable` sends seven little-endian words
`[0x800a, 2, 4, 0, 0, 0, 0]`. Its probe can read properties before
subscribing. The PIL path attempts that subscription once and waits
up to two seconds for an opcode 4 reply. A 24-byte grant, a rejected
intent request or a missing reply permits regular polling. After four
seconds without a promised intent, the AP requests a GET-sized grant
again. It never treats an acknowledgement as a free buffer.

Battery, USB and generic change indications shorten the next refresh
interval from two seconds to one. Only a complete set of required
replies can update the power source. The code does not send caihong's
board-specific gauge initialization or any charger property SET.
Twenty simulated PIL boots exercise these paths, including a slow
open, missing and late replies, small grants and cable removal.

## R31 sampling

The UEFI and XNU unlock paths verify AP ownership before writing zero
to TCSR mutex 3. A remote holder can acquire the mutex before readback.
The AP rejects its own token and an invalid all-ones value on release.
After 12 seconds of a 15-second cycle, the transport stops issuing new
optional GETs. A pending request must complete or expire. A timed-out
required property still retires the connection. A valid sample requires
all eight gauge fields from the same cycle.

The CDC observer keeps 64 distinct gauge observations. It reports the
net change in microampere-hours across consecutive logged samples in
one authenticated generation with positive battery current, external
power and charging status. Check the current and charge counter together
across cable transitions. Firmware controls charging. A USB attachment,
a gauge reading or a QEMU pass alone cannot prove that the cell charges.

## R29 RAM launch

The [late provider path](../../firmware/charger/README.md) passes a
current-boot record of the cold AP/ADSP allocation boundary. The marker
0xffffffff is outside the SMEM region. Its five words describe the
partition, the end of the two inherited GLINK items, host IDs and cache
line. No slave value is synthesized. If the DSP publishes a new item 443
with Ready before XNU starts, the reader checks that the item lies beyond
the measured boundary and that the original descriptor and TX buffer
still match. A stale Ready without that evidence is rejected. Restart,
loss of Ready and malformed cursors retire the connection as before.

## Authenticated firmware handoff

The separate charger library accepts a normal boot with verified media,
protected DSP memory and exclusive AP ownership. It stages a proof in
private memory after FULL_ADSP and checks the UFS owner. Only a successful
final exit, idle UFS registers and a fresh AP grant allow publication in
the kernel's aligned 392-byte mailbox. A saved image must contain an empty
mailbox. No boot argument can grant ownership.

With a transferred mailbox, the UFS worker verifies the HyperOS4 firmware
pair after publication of both root windows. It starts PilService once and
arms the battery worker on success. The path needs no console input. An
incomplete or invalid mailbox prevents a cold launch. Without a provider,
the normal image logs the missing grant and skips the extra LUN 4 reads.
The legacy cold proxy stops at the unverified ARC votes.

## Cold survey and sample publication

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
4. The cold adapter or the exclusive PIL service opens the PMIC GLINK channel named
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

Each sample requires capacity, presence, status, USB online, voltage,
temperature, pack current and charge counter in one fresh cycle. A rejected
property discards that cycle. A timeout on a required field retires the
session because the wire format cannot distinguish a late reply. Charging
requires a present battery, connected input, no reported suspension, a
charging status and positive pack current. Android PPS readings can show
zero USB current during charge. All property requests are GETs.

## XNU ADSP cold-launch preparation

`adsp/AdspPas.h` encodes the documented ADSP PAS 36/1 Init, Setup, Auth,
Shutdown and availability calls. `adsp/AdspScm.h` supplies the shared
SMCCC transport and conservative Unknown handling. `adsp/Nx769jAdspMemory.h`
restricts placement to the two NX769J carveouts and verifies the written
bytes. `adsp/Nx769jAdspOwnership.h` binds one generation to live,
initial-HLOS and quiesced proofs. Host tests cover the exact call encoding,
range and alignment checks, gap preservation, revocation and no rebinding.
`Nx769jAdspPlatform.h` composes those helpers with a hardware-policy
surface, and `Nx769jAdspPhysical.h` supplies the XNU IODeviceMemory sink.
Survey's AOP bus exposes the mailbox operations required by `AdspLoadState`.
No production cold-launch platform is wired yet: the hardware ownership
proof, production bandwidth owner and AOP/SMP2P/GLINK composition still
need to be implemented and verified before enabling a launch. The trusted
UEFI handoff and `PilService` remain the current runtime path. Do not call
the vendor `PILDxe` entry as a substitute.

## Validation

Run the targeted tests from the repository root.

    python3 -B scripts/test_nx769j_battery.py
    python3 -B scripts/test_nx769j_battmgr.py -v
    python3 -B -m unittest discover -s scripts -p test_nx769j_adsp.py -v
    python3 -B scripts/test_nx769j_transport.py -v
    python -B scripts/test_nx769j_charger_pil.py -v
    wsl -e python3 -B firmware/charger/owner/test_exit_producer.py -v

Host tests establish protocol parsing, unit conversion, stale generation
rejection and source selection. They do not establish a live PMIC GLINK
connection, an iOS status-bar update or a physical charger transition.
