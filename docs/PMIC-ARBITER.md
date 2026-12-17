# The NX769J SPMI arbiter map

The PMIC side of this board is reachable from XNU with four frames of state: the
arbiter's APID table says which peripheral exists where, and a single-byte read
through one APID is the whole of the access path. `package/keys/Nx769jKeys.cpp`
implements both, and `nx769j_spmi_dump()` prints the map once at boot when
`nx769j-spmi=1` is set (it defaults to the value of `nx769j-keys`).

    NX769J SPMI arbiter 70010000 apids 896
    NX769J SPMI api 533 ppid 0013 owner 0
    NX769J SPMI api 559 ppid 018d owner 0
    ...
    NX769J SPMI end

A PPID is `slave << 8 | peripheral`, so `0013` is PM8550 slave 0 peripheral
0x13 (the PON block the side button and volume down live in) and `018d` is
slave 1 peripheral 0x8d (the PM8550 GPIO block, where volume up is GPIO 6).
Those two addresses are also what the board's UEFI key driver uses, which is
why the key sampler was the first consumer of this path.

## Reading registers without rebooting

The console carries three requests once `nx769j-keys=1` (or `nx769j-spmi`)
enables the debug path:

    NX769J SPMI id 0060              identity of one peripheral
    NX769J SPMI r 0060 0 40         0x00 to 0x3f of one peripheral, sixteen a line
    NX769J SPMI r 0013 10 20        any window, up to 256 bytes
    NX769J SPMI s 7 32              every mapped peripheral of one slave

`out/cdc-shot-host/spmi-probe.py` drives them from the host, and the console
path needs `nx769j-keys=1`. With `nx769j-spmi=2` the boot itself dumps the power
candidates once - PON plus the single-instance block at `0x0050`, `0x0051` and
`0x0060`-`0x0063` - so one captured boot console already carries the registers
that identify the charger and the fuel gauge, without a single request.

## Reading one capture

`scripts/nx769j-capture-report.py CAPTURE` answers both open questions from a
single console capture: the gauge candidates ranked by the paired read (the
same rule as `scripts/nx769j-batt-decode.py`, imported rather than copied), and
the command processor stop point with `CP_INTERRUPT_STATUS` decoded as opcode
error, ucode error, hardware fault and register protection. `--selftest` pins
both, including the `0x4000` count that reads 2.000 V one way and 4.000 V the
other.

`nx769j-spmi=4` sweeps the whole bus instead of three PMICs: every mapped
peripheral of slaves 0 to 15, first at `0x00` for the part number and then at
`0xa0` for the function window a gauge or charger keeps its measurements in.
Sixteen, not eight: the captured map below lists slave 14, and stopping at 7
would have walked half the bus and reported it as complete. The first version of
this probe did exactly that, which is why the capture report now cross-checks the
sweep against the map instead of trusting the sweep's own claim of success.
`scripts/nx769j-spmi-scan.py CAPTURE` ranks the result with the gauge rule, so a
single boot names the block instead of a guess per flash. It reports a shadow
copy once, under the register it shadows, and treats a zero shadow address as
absence rather than as a torn read - the distinction that decides between "this
block has no gauge" and "the gauge updated mid-read".

## Naming the charger bit

The charger is not in the register map the way the keys are. QPNP fixes where each
block sits, but which real-time-status bit means "a cable is in" belongs to the
charger firmware, and the vendor kernel on this board never describes it: the
charger sits behind ADSP. So the bit is measured rather than read out of a
datasheet. `scripts/nx769j-pmic-diff.py` takes two boot consoles, one with the
cable out and one with it in, and ranks what moved:

    $ nx769j-pmic-diff.py unplugged.txt plugged.txt
    2 byte(s) moved
      0060 03  bit   bit 7 0->1
      0060 11  bit   bit 0 0->1
    summary: 2 bit flip(s), 0 value change(s)

A single-bit change is a status latch, the kind a plug flips; a numeric move is a
measurement and cannot be a presence flag by itself; a byte that was `?` on one
side is reported and says nothing. That ordering is the whole tool: it turns the
question "which bit is the charger" into one cable pull instead of one flash cycle
per guess, and it cannot invent an answer the captures do not contain.

One image enables every probe at once:

    nx769j-keys=1 nx769j-spmi=4 nx769j-batt=1 nx769j-gpu=11

so the SPMI sweep, the gauge window and the GPU exec line share a boot. A GPU
panic is fine there: `nx769j-panic-edl=1` drops the handset into EDL, which the
host drives without touching the phone.

## One capture, three verdicts

`scripts/nx769j-capture-report.py CAPTURE` now answers three questions from a
single boot console: where the CP stopped when a draw hung, whether the sweep
walked every mapped peripheral of every slave at `0x00` and `0xa0`, and which
address is plausible as the gauge under exactly one decoder. A slave that the
arbiter map lists but the sweep never walked is reported as a gap, because an
unidentified gauge from an incomplete sweep is a capture problem rather than a
hardware one. It also prints the arbiter ownership: every one of the 1296 mapped
APIDs in the recorded capture reports `owner 0`, the AP's channel, which is the
evidence that direct access is available while the ADSP is down. A block owned by
another channel is listed instead of being treated as ours. `--selftest` pins the
gap, the short walk, the coverage and the foreign owner.

## Publishing a battery before the gauge is known

The service that powerd reads does not depend on where the numbers come from.
`NX769J BATT pub <percent> <millivolts> <milliamps> <external> <status>` fills
the reading struct with typed values and hands it to
`Nx769jBatteryReport()`. Start attaches an `AppleSmartBattery`
`IOPMPowerSource`, but publication is delayed until the first complete reading.
Registering the empty object first leaves iOS with a cached 0% status-bar icon.
The first reading sets `CurrentCapacity`, `MaxCapacity`, `IsCharging`,
`ExternalConnected`, `ExternalChargeCapable`, voltage, current, `BatteryData`
and `MaximumCapacityPercent`, then registers the service and sends the status
change. A typed reading can prove that path before the physical gauge decode is
complete. It does not prove that the panel shows the requested percentage or
charging symbol.

`scripts/nx769j-power-gate.py` runs the six checks that do not need the
handset and prints one line each: the capture report, the bus scan, the decoder,
the rule agreement and the boot driver. A capture read through a broken checker
produces a confident wrong answer, so the gate runs before every hardware round.

`NX769J BATT id <ppid> <register>` closes that gap on the device: it reads the
window through the keys archive, applies the shadow-pair rule and names the
decoder when exactly one is plausible. `scripts/nx769j-batt-rule-agree.py`
compares the scales, the plausibility window and the shadow offset between the
kernel and `scripts/nx769j-batt-decode.py`, because one rule written twice drifts
unless something compares the numbers.

## One command for the fuel gauge

The arbiter map says which peripherals answer; the gauge question is narrower:
which of them holds a cell voltage. `NX769J BATT scan <slave> <first> <count>`
walks a peripheral range and applies the identification rule to the four window
starts it accepts, so the answer is one line instead of a dump to read:

```
NX769J BATT scan: candidate ppid 0060 r 0a raw 0ce4 direct 4008 uV 78%
NX769J BATT scan: 1 candidate(s) from 4 window(s)
```

The rule is the one the host scripts already use: the shadow pair in the window
must agree with the value, and exactly one of the two decoders must land inside
the 3.0-4.5 V cell window. The 0060 result shown above is retained as a
diagnostic transcript only; the later complete capture found no live pair and
the default publisher uses PMIC GLINK instead. An absent peripheral answers
zeros, and zeros fail both decoders, so "no candidate" and "not there" are the
same observation — which
is why the milestone verdict separates a scan that ran from a scan that found
something.

## From an identified gauge to a battery reading

Identification answers "which peripheral holds the cell voltage" once.
`NX769J BATT auto <ppid> <register>` is what makes the answer visible: a kernel
thread reads that window every two seconds, applies the same rule as
`NX769J BATT id` — shadow pair agrees, exactly one decoder plausible — and
publishes through `Nx769jBatteryReport`. A read that fails the rule publishes
nothing and increments a reject counter, so a torn or absent gauge shows up as
`N reject(s)` rather than as a stale percentage. Charger state is not this path's
input: `NX769J BATT pub` sets the external/status fields and `auto` keeps them, so
voltage refresh and charger detection stay separate.

A parked sampler is not a partial result: parking stops the poll loop, so a
delivered boot self-test edge no longer means a press can reach iOS. The verdict
table therefore reads `KEYS parked after N faults` as a failure of the side keys
row, not as a quiet boot.

## One capture, a verdict per milestone

`scripts/nx769j-milestone.py CAPTURE` reads the same capture and says what it
proves for the porting order, so a boot either advances a step or names why it
did not:

    cdc frames   PASS    1 frame(s), no refusal
    side keys    PARTIAL the boot self test was delivered and nothing was pressed
    power gauge  FAIL    ppid 0060 r a0, later full capture found no live pair
    gpu stream   FAIL    lost alignment: [6] word deadbeef: ...

A sweep that covered the bus but ranks nothing is a different verdict from a sweep
with gaps, and a refused key edge is different from a missing key line. The gate
runs its self test with the other six checks.

## What the handset reports

Captured from the `NX769J SPMI` lines of
`out/power-on/xnu-first/lockscreen/panel-observation/shot/capture/spmi-id-1/console.bin`
(boot_a `ac3d1573`, 2026-12-11). A PPID can answer on more than one APID, so both
counts are given: the map lines a sweep has to walk, and the unique peripherals
behind them.

| Slave | Mapped APIDs | Unique PPIDs |
| --- | --- | --- |
| 0 | 334 | 148 |
| 1 | 156 | 73 |
| 2 | 100 | 49 |
| 3 | 98 | 49 |
| 4 | 98 | 49 |
| 6 | 100 | 49 |
| 7 | 164 | 58 |
| 8 | 116 | 57 |
| 10 | 52 | 26 |
| 12 | 38 | 19 |
| 13 | 38 | 19 |
| 14 | 2 | 1 |

The names come from the handset's own device tree, not from a guess at the bus
order: `qcom,spmi-debug@10b14000` carries one `qcom,spmi-pmic-debug@N` child per
slave, and each child's `compatible` names the die.

| Slave | PMIC | Device tree node |
| --- | --- | --- |
| 0 | PMK8550 | `qcom,pmk8550-debug@0` |
| 1 | PM8550 | `qcom,pm8550-debug@1` |
| 2 | PM8550VS | `qcom,pm8550vs-debug@2` |
| 3 | PM8550VS | `qcom,pm8550vs-debug@3` |
| 4 | PM8550VS | `qcom,pm8550vs-debug@4` |
| 6 | PM8550VS | `qcom,pm8550vs-debug@6` |
| 7 | PM8550B | `qcom,pm8550b-debug@7` |
| 8 | PM8550VE | `qcom,pm8550ve-debug@8` |
| 10 | PMR735D | `qcom,pmr735d-debug@a` |
| 12, 13 | PM8010 | `qcom,pm8010-debug@c`, `@d` |

Slave 14 answers with two APIDs and no device tree node names it, so the capture
report prints it as `undescribed` instead of guessing. Anything read there stays
unattributed until a part number comes back from `0x00`.

## The vendor battery interface is ADSP-mediated, and this port has no ADSP

The device tree puts the charger behind the ADSP rather than behind a register
block a kernel driver can own:

    /soc/remoteproc-adsp@03000000/glink-edge/qcom,pmic_glink_rpmsg
    /soc/remoteproc-adsp@03000000/glink-edge/qcom,pmic_glink_log_rpmsg
    /soc/qcom,pmic_glink/qcom,battery_charger        compatible = qcom,battery-charger

`qcom,battery-charger` is a client of the PMIC GLINK rpmsg channel, so on the
vendor kernel battery voltage, current, state of charge and charger state arrive
as GLINK messages from firmware. The main `spmi@c42d000` bus in the same tree has
no `pm8550b` child at all: nothing describes the charger's registers for direct
use, because firmware owns them.

This port has no SMEM, no GLINK transport and no ADSP remoteproc support, so that
interface is not reachable here, and the ADSP is not started either. Direct SPMI
access to PM8550B is therefore both the only available path and a safe one: no
other agent has those registers. Two consequences worth stating before any write:

- a write to the charger block is a write to registers firmware would otherwise
  own, so nothing else may be brought up that assumes ownership of them;
- if the ADSP stack is ever added to this port, the charger has to move to
  GLINK and the direct driver has to be retired rather than run alongside it.

Slaves 2, 3, 4 and 6 report the same 49 peripheral addresses, which is the
signature of identical PMIC dies (the two PM8550s, the PM8010s and the PMK8550
share a peripheral layout). Slave 0 is the richest map at 148, so the charger,
fuel gauge and PON of this board are all on slave 0:

    01 04 05 06 07 08 09 0b 0d 0f 11 12 13 15 16 17 18 19 1a 1b 1c 1d 1e 1f 20
    21 22 23 24 25 26 27 28 29 2b 2c 2d 2e 36 39 3d 50 51 54 55 56 57 58 59 5a
    5b 5c 5e 60 61 62 ... bd e8 e9 fe

Slave 1 carries the PM8550 GPIO bank (`88` to `93`) and the `c1`-to-`d1`
block, and slave 2 is the PMK8550 with the `99`-`ac` block that holds the ADC
channels.

## What the peripherals answer

`nx769j-spmi=2` (the value the keys switch selects) reads the QPNP common
registers of every mapped APID: the 32-bit peripheral type at `0x00` and the
revision at `0x04`. All 597 peripherals answered. The types cluster exactly the
way the address map suggested:

| Type | Count | What it is |
| --- | --- | --- |
| `0x00000100` | 160 | the most common block on every die |
| `0x00000000` | 87 | answer zero, so they have no QPNP common block |
| `0x01000300` | 54 | GPIO - the block volume up lives in (`0x018d` is in it) |
| `0x01010400` | 38 | |
| `0x01000100` | 35 | |
| `0x00000001` | 28 | |
| `0x00000200` | 18 | |
| `0x01000000` | 16 | |
| `0x01000200` | 10 | PON/RTC - one per die, and PON `0x0013` belongs to it |
| `0x00000101` | 9 | |
| `0x00000104`, `0x01060000`, `0x02010300`, `0x06020d01`, `0x02010200` | 8 each | one peripheral on each of the eight siblings |
| `0x02000020`, `0x00010000` | 7 each | |
| `0x00000300` | 6 | |
| `0x03000300` | 5 | includes `0x000d` |

Two labels are anchored by evidence rather than by guessing: `0x0013` (the PON
the UEFI key driver reads) sits in the `0x01000200` group, and `0x018d` (the
PM8550 GPIO block that drives volume up) sits in the `0x01000300` group.

Slave 0 has eleven peripherals whose type appears exactly once across the whole
system, which is the shape a charger or a fuel gauge has:

    ppid 0004 api 615 type 00000003 rev 0b     ppid 003d api 616 type 00000101 rev 0b
    ppid 0005 api 002 type 00000200 rev 0a     ppid 0050 api 617 type 01010300 rev 06
    ppid 000b api 007 type 01010200 rev 0e     ppid 0051 api 040 type 00010c02 rev 06
    ppid 000d api 008 type 03000300 rev 32     ppid 0060 api 608 type 00000b00 rev 06
    ppid 0061 api 609 type 00000501 rev 07     ppid 0062 api 536 type 00000502 rev 07
    ppid 0063 api 537 type 00000102 rev 07

The `0x0060`-`0x0063` run shares a revision family and sits together, which is
where a charger block and its fuel gauge usually are.

## Probing at run time

`NX769J SPMI r <ppid> <reg> <count>` reads bytes of one peripheral and prints
them sixteen to a line; `NX769J SPMI id <ppid>` prints one type and revision.
`out/cdc-shot-host/spmi-probe.py` drives both over the console, so identifying a
peripheral no longer needs a reboot:

    NX769J SPMI p 0060 r 00: 05 00 00 00 ...

## Reading the identity of every peripheral

Every QPNP peripheral answers the same two registers through its APID: the
peripheral type at `0x00` and the revision at `0x04`, both in the common
register space. Reading those two for each mapped APID turns the address list
into a table of what each address is, and identical types cluster across the
slaves that share a die. That is the next measurement: no register value for
this board is written down anywhere in this repository, and the vendor UEFI tree
that would have them is not part of the checkout.

**A pair that cannot be wrong.** The gauge row used to pass on any ppid, which made it
toothless: a capture reporting a different peripheral read as progress even though the
pair had been identified on this board by a live scan and nothing else.

The older milestone carried ppid 0060 and register a0, but the later complete
capture recorded all zero at that window and no consistent voltage pair across
180 mapped peripherals. `docs/official-battery-sources.md` therefore treats
0060:a0 as a disproved diagnostic candidate, not a live gauge identity. The
current publisher does not arm it by default.

The gap is now explicit: local SPMI voltage is suitable for a supervised sweep
and decoder exercise only. Live battery capacity and charger state come from
the authenticated PMIC GLINK `Battmgr` GET path.

**The addresses and the senses come from the UEFI driver.** A capture can confirm a press,
but it cannot confirm an address: if the sampler reads the wrong peripheral, nothing is
pressed and the log looks like a working sampler on an idle phone. The board ships its own
driver, firmware/Platforms/ZTE/nx769jPkg/Drivers/Nx769jKeysDxe/ShengSpmiKeys.h, and it
states every number the sampler uses.

Scripts/nx769j-keys-pins.py compares the two sources: PON at 0x13, PM8550 GPIO6 at 0x18d,
RT_STS at 0x10, the power bit at 7 and the volume-down bit at 6 all agree, and so do the
senses - both PON bits mean pressed when set, and GPIO bit 0 means pressed when clear,
which the driver writes as if (!(v & 1)).

The check also caught its own first reading. It reported the kernel senses as clear for
the PON bits because the pattern read the register name as an inversion flag; with the
groups in the right order the two tables match, and the comparison now counts a sense
mismatch as a difference rather than printing it.

**A press decided from the first sample.** [object Object]edge()[object Object] compares a decoded
state against a mask that starts empty - all released. That is right for the second
sample and wrong for the first: a PON bit with the opposite sense, or a GPIO line
that floats, reads as pressed on the only sample where nothing distinguishes it from
a hand on the phone, and three presses reach iOS before the console has printed
anything.

The first sample now decides nothing. It records what relaxed looks like and logs
the raw bytes beside the decoded states:

```
NX769J KEYS baseline pon 00 gpio 01 -> power 0 volume-down 0 volume-up 0
```

kPonKpdpwr is bit 7 and kPonResin is bit 6, so both are testable from that line; the
volume-up line is active low, so it reads pressed when bit 0 is clear.
[object Object]nx769j-keys-baseline.py[object Object] recomputes all three fields from the bytes and
reports [object Object]INCONSISTENT[object Object] when a field disagrees with its own raw value - a
printf that prints the raw bit instead of the decoded state - [object Object]PRESSED[object Object] when a
line reads pressed at boot, and [object Object]RELAXED[object Object] otherwise. That turns the polarity
question into something a capture answers instead of something the comment claims.

**The baseline line and its three readers.** The boot baseline is one line and three
questions: is it there at all, does each field agree with the byte it came from, and
does a line read pressed while nobody is touching the phone. [object Object]nx769j-keys-baseline.py[object Object]
answers those; [object Object]keys_section[object Object] in the capture report prints them per key, and
the milestone turns them into the side-keys row.

The row order matters more than it looks. A press must outrank a relaxed baseline -
otherwise a capture that delivered a key reads as merely clean - and a self-
contradicting line must outrank everything, because a field that disagrees with its
own bytes is not evidence for anything downstream. Phantom presses rank above clean
for the same reason a fault outranks a success. The first attempt had the clean branch
ahead of the press branch and reported a real press as [object Object]PARTIAL[object Object].

The PASS reason is selected by name rather than by position, since the section now
opens with the baseline. The selftest pins both the state and the reason, which is
what caught the first line being reported as a press.

## The live battery source, armed from boot

`Nx769jBatteryBoot()` attaches `AppleSmartBattery` without registering an empty
service. Mode 2 of `nx769j-batt` starts the worker and waits for one complete,
fresh PMIC GLINK sample from `Battmgr`. That sample supplies capacity, voltage,
signed battery current, temperature when present, charge counters, charger
status, USB type and input limits. Only then does the service register for
powerd.

The AP endpoint is created through the same guarded SMP2P owner used by the
ADSP transport. `nx769j-smp2p=1` and `nx769j-aop-link=1` establish item 429
and the AOP channel; the battery adapter consumes the authenticated PMIC GLINK
FIFO and rings IPCC client 3 signal 0. Every GET cycle rechecks the owner and
drops a sample on a generation, layout, cursor or lease change.

The former `NX769J BATT auto 0060 a0` voltage path remains an explicit
diagnostic override only. It cannot prove charger presence or direction and is
not used by mode 2. `NX769J BATT pub` remains available for controlled UI
fixtures. Unchanged battery and adapter fields throttle `updateStatus()` to
once per 60 seconds; a percentage, external-power, charging, status,
temperature or 50 mV voltage change notifies immediately.

Each external-power edge also calls the root domain's private AC notification
with `kIOPMSetACAdaptorConnected` and `kIOPMSetValue`. The explicit notification
lets the status bar clear on unplug without waiting for an unrelated power
event.

A qualifying capture must show the ADSP owner publication, `NX769J BATT adsp
start gen=1`, a growing sample count and matching UI power transitions. A
reset line names the failed transport step. No zero-capacity service is
registered from an absent or partial sample.

## The gauge window

A fuel gauge answers the batt-info registers at `0xa0` and shadows every value
six bytes later, so a measurement is a pair: read the value and its copy, and
accept it only when the two agree, because the gauge updates between the two bus
accesses. `nx769j_batt_probe()` does exactly that for every mapped peripheral of
slaves 1, 2 and 7 when `nx769j-batt=1` is set, and prints only the pairs that
agree:

    NX769J BATT p 01xx v 79a2 d 3722 uV s 7445 uV current follows
    NX769J BATT p 01xx i 00c8 d 977 uA s 977 uA
    NX769J BATT scanned 183 mapped peripherals, 1 consistent voltage pairs

Two decoders exist for the same count: 122.070 uV per count for the direct
registers and 244.141 uV for the SRAM copy, and 488.281 uA per count for current
with the sign in bit 15 of the count. The factor of two is the trap: one raw
count of `0x4000` reads as 2 V through the registers and 4 V through the SRAM, so
a battery voltage between 3.0 V and 4.5 V names the path by itself. Both are
printed beside the raw count, and `scripts/nx769j-batt-decode.py` ranks the
windows of a capture the same way, with `--selftest` pinning the constants, the
trap, the sign extension and the rejection of a torn pair.

The sibling alioth port puts its gauge at slave 2, peripherals `0x40` to `0x43`.
This board has no APID in that range: slave 2 answers 49 peripherals, including a
dense run from `0x99` to `0xac`, so the block has to be found here rather than
copied from there.

Once a gauge answers, the battery work is the standard shape: capacity, voltage
and current from the gauge, temperature from the PMK8550 ADC, an
`IOPMPowerSource` for `AppleSmartBatteryManager` to publish.

Once the charger and fuel gauge are identified, the battery work is the standard
shape: read the fuel gauge for capacity, voltage and current, read the PMK8550
ADC for battery temperature, publish an `IOPMPowerSource` and let
`AppleSmartBatteryManager` pick it up. Do not guess the register layout: read
`0x00` and `0x04` first and record what the handset answers.

## D94AP reset history

The NX769J Android ABL FDT used for the power-on test has SHA-256
`48eb7ad00072dc28988f4146a444371ae1519798ed2bead5620309feb496145a`.
Its `/soc/pmic-pon-log` node names `pon_log0` and `pon_log1`. Phandles
`0x611` and `0x612` resolve to `sdam@7400` and `sdam@7500` under
`/soc/qcom,spmi@c42d000/qcom,pmk8550@0`. The arbiter finds PPIDs `0x74`
and `0x75` at runtime. The separate reboot reason cell stays untouched.

The [Qualcomm PON driver](https://github.com/LineageOS/android_kernel_qcom_sm8650/blob/lineage-22.2/drivers/soc/qcom/pmic-pon-log.c)
used for the format has SHA-256
`0a20ffb271d736d610db5f9d14c80f2fd201e5c241e0cae64a86ca4811835bb3`.
Bank zero supplies count minus one at `0x45`, the next byte at `0x46` and
its bank at `0x47`. Each bank contributes bytes `0x4b` through `0xbf`.
Count backwards from the next byte to find the oldest complete entry.
The reader walks forwards through state, event, high data and low data.
It skips unused zero entries and checks the header again before publishing.

On the 24A446 key monitor, `nx769j-pon-log=1` makes one bounded snapshot.
An unavailable status of 1 means a read failed, 2 means invalid geometry
and 3 means the header changed. All three leave key polling enabled.
The reader never writes a PMIC register. Run `scripts/test_nx769j_pon.py`
through unittest for the one-bank and two-bank split cases.

Use the separate attachment option in [early CDC](EARLY-CDC.md#reset-history).
A snapshot can cover many earlier boots, including requests from Firehose
and the EDL watchdog. Compare entries across a known transition before
interpreting an event. A power fault gives no battery percentage or current.
