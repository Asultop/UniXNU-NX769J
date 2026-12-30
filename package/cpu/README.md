# CPU

- `SmpReport.cpp`: a heartbeat line with the per-core ArmCpu bring-up state, from step 1 (nub started) to step 7 (running), the PSCI `CPU_ON` result and the failure code. drivers/ArmCpu starts the secondary cores only with `smp=1`.
- `CpuDvfs.cpp`: the EPSS frequency governor for the four domains:

  | Domain | CPUs | Cores |
  |---|---|---|
  | 0 | cpu0-1 | A520 |
  | 3 | cpu2-4 | A720 |
  | 1 | cpu5-6 | A720 |
  | 2 | cpu7 | X4 |

  It reads the factory lookup table, keeps the non-boost rows, and samples the idle ticks of each core every 50 ms. It raises the frequency at once and lowers it after four low samples. For one second after a touch it keeps at least 75 % of the cap. It writes only the perf-state request; EPSS chooses the voltages.

  | `nx769j-dvfs` | Behaviour |
  |---|---|
  | `1` (default) | Governor |
  | `2` | Request the highest non-boost row after SMP is ready; a worker defers a late vote without blocking `bsd_init` |
  | `0` | Report only |

  The heartbeat prints one line per domain. The same line carries the GPU speed-bin fuse (qfprom `0x221c2000 + 0x9b`, bits 6:4).

`scripts/build-nx769j-probes.py` builds both files. `patches/xnu/nx769j-probes.patch` starts the governor from `bsd_init` and prints the reports from the heartbeat.

## Secondary CPU startup

`SmpState.h` checks both `processor_avail_count == 8` and the ArmCpu step and
failure fields of CPUs 1 through 7. Registration can return a processor before
`initCPU`. Step 7 can precede the scheduler counting the processor. The governor
stops sampling on an incomplete topology. All EPSS requests, including thermal
limits and fixed votes, check the same condition. On recovery the governor
clears its low-load streaks and takes a new baseline. XNU 8796 adds to the
supplied tick array, so every read starts from zero. An unchanged tick count
supplies no load measurement.

With `nx769j-psci=1`, a `NX769J PSCI affinity` row reports `core:state` for
step 4 targets using the SMC conduit, a matching MPIDR and zero result and
failure fields. `AFFINITY_INFO` at level 0 returns 0 for ON, 1 for OFF or 2
for ON_PENDING. Negative replies stay signed. The query defaults to off and
never retries `CPU_ON`. A zero result field alone also fits a call in progress.

Run `c++ -std=c++17 package/cpu/tests/SmpState.cpp -o /tmp/smp-state && /tmp/smp-state`.
Compare `NX769J DVFS hold`, `NX769J SMP`, affinity and domain request counts.
Record the last CDC ACK and the observed USB mode separately. The two earlier
1/8 boots shared the step 4 pattern before the owner saw ZTE MemoryDump Mode.
The evidence does not identify the cause of either reset.

## SM8650 temperature sensing

The board uses the three TM banks at 0x0c228000, 0x0c229000 and 0x0c22a000.
The NX769J vendor_boot tree at index 2 and the live Android FDT agree on all 23 channels.
The SM8550 TM addresses differ. The probe never accesses SROT or writes TSENS registers.
The status layout follows Linux v6.16 `drivers/thermal/qcom/tsens-v2.c`.
The grouping and recovery timing follow Kizashi3/UniXNU-houji at `77e4ec3`.

| Group | Bank | Channels |
|---|---|---|
| d0 | 1 | 4-5 |
| d1 | 0 | 11-14 |
| d2 | 1 | 1-3 |
| d3 | 0 | 5-10 |
| GPU | 2 | 1-8 |

`nx769j-tsens` applies only to `nx769j-dvfs=1`. The default `0` skips mapping.
`1` measures temperatures and computes proposed limits. `2` also bounds CPU requests,
including touch boosts, using the existing EPSS path. GPU frequency stays unchanged.
Every second governor tick samples the hottest reading in each group, nominally every 100 ms.
One missing channel after three reads invalidates the group. `deciC -401` denotes a missing
sample. `bad`, `retry` and `limited` are cumulative. `cap` indexes the non-boost list from zero.

The initial policy uses a 70 C trip and a 66 C recovery threshold. At 70 C the cap drops
one row every two samples down to 60 percent of the list. At 76 C and 82 C it drops two
and four rows per sample respectively. A missing sample or 105 C selects the lowest row.
Eight consecutive cool samples restore one row. These are experimental thresholds.

Compile and run `tests/Tsens.cpp` with C++17. Run `python3 package/cpu/tests/check_tsens_dtb.py
board.dtb nx769j-stock.dtb android-abl.dtb` from the device repository. Use `dtc` with the
pinned SoC include directory for `board.dtb`. Record five `NX769J TSENS` rows per sample
interval next to the EPSS requests. Verify the policy with synthetic inputs before enabling
limits. Ordinary operating temperatures alone cannot verify thermal throttling.

## NX769J IPI startup

The normal `power-on.toml` and the OwnerData diagnostic menu pass `smp=1`,
`armcpu-spi-ipi=1` and `armcpu-self-ipi=1`. The SPI switch selects the board's
software-pended SPI delivery path. On this NX769J, it was not sufficient by
itself: all seven secondaries reached step 7 and all eight timers
advanced, but every received-IPI counter stayed at zero. The ArmCpu component's
`armcpu-self-ipi=1` sends each core an initial signal from `initCPU`, allowing
XNU to clear `SIGPdisabled`. After enabling it, all eight receive counters
increased on every 15-second device heartbeat. `SmpReport.cpp` prints the
per-core timer and IPI receive counters; these are cumulative driver counts,
not a scheduler-affinity or sleep/wake test.

Run the governor fixture from the repository root on macOS with
`SDKROOT="$(xcrun --sdk macosx --show-sdk-path)" python3 package/cpu/tests/test_dvfs_smp.py /usr/bin/clang++`.
It runs the production governor against simulated EPSS and XNU calls, including
late startup, temporary CPU loss and invalid thermal samples. The target still
uses ARM memory barriers. See [the matched boots](../../docs/SM8650-BRINGUP.md).

## D94AP observer topology

Use `cpumask=0xfd smp=1 armcpu-spi-ipi=1 armcpu-self-ipi=1 armcpu-diagnostics=1`
only with the matching DarwinBoot and the ordered eight-node NX769J ADT.
The packer checks the CPU names, states, MPIDRs and PSCI SMC method. XNU
12377 consumes one mask bit per child. Logical CPUs 0 through 6 should map
to 0x000, 0x200, 0x300, 0x400, 0x500, 0x600 and 0x700. Physical 0x100
runs the observer. Do not use `cpus=7` or `cpus=8` in its place.

The RAM panel worker reports ArmCpu counters independently of UI handoff.
Check `avail=7`, `ready=0x7f` and all six target and observed affinities with
step 7, PSCI result 0 and failure 0. `timer` and `ipi` are bitmasks of logical
CPUs whose counters changed since the preceding sample. Check more than one
interval. `cdc_busy` counts dropped console writes, not USB disconnects.
Those counters do not establish EPSS, per-process affinity or thermal policy.

On XNU 12377 the secondary sets `StartedState` before `PE_cpu_machine_init`.
`processor_cpu_reinit` still requires `SIGPdisabled` until it unmasks IRQs.
Keep the startup SPI enabled and let the receiving CPU clear the bit in its
IPI handler. A sender clearing it early can queue `SIGPast` in this window,
as seen in the [run 13 panic](../../docs/EARLY-CDC.md#d94ap-ram-run-13).
The board patch keeps the secondary boot data cache writebacks. It leaves
XNU's signal, idle and reinitialization checks intact. Repeat the ordinary,
stop-FEED and unfed boots. Check each capture for a panic separately from
its watchdog return, then verify recurring timer and IPI deltas under load.

## D94AP frequency and temperature control

The supervised RAM image selects `nx769j-epss=1`. Replace it with
`nx769j-opp-ro=1` for observation only. Omit both to disable EPSS and TM.
The image checker rejects conflicting governors. This path uses the D94AP
logical CPU map and keeps the eight-core 20F66 driver separate.
Temperature reports require seven registered and available CPUs, the expected
MPIDRs and six step-7 secondaries with zero PSCI and failure codes. ArmCpu
7620b651 uses a non-atomic startup count. RAM42 reported `running=5` with
all six secondaries online. `SMP count` preserves that discrepancy. A positive
undercount requires full timer and IPI coverage before EPSS control or GPU
and ADSP surveys. Zero and excessive counts cannot authorize control. The timer and IPI masks can stay partial
when a core idles. Only the initial EPSS mapping waits for both masks to
have each covered `0x7f` across intervals with stable topology. OPP may start after THERM. Compare matching
sequence numbers. Loss of topology resets load baselines and suspends both
reports. A missing TM mapping reports `-401` for all groups.

The SMP worker reports at about 1 and 4 seconds from startup and every
5 seconds afterwards. CDC and display
copy callbacks do no sensor work. The host still fails the capture on an
incomplete group, the configured ceiling or a 35-second gap.

The NX769J stock tree at vendor_boot index 2 and Android handoff FDT
agree on four EPSS windows starting at `0x17d91000` with 4096-byte stride.
The physical CPU order maps to domains `0,0,3,3,3,1,1,2`. Logical CPUs map
to `0,3,3,3,1,1,2`. Domain 0 still has two hardware cores, but only logical
CPU0 contributes scheduler load. The first 4 KiB window stays read-only in both modes. The other three
windows are mapped together. `nx769j-opp-ro=1` keeps them read-only too.

The controller adapts `HoujiCpuDvfs.inc` and `HoujiDvfsPolicy.h` from
UniXNU-houji-lonzzi 99beb10 and the board's `Tsens.h`. Check the RAM23
row counts, minimum and maximum, boost endpoint and single request slot
before writing. Use only the raw row number at +0x320. Recheck that row
and the old request and read back every write. Stop on an external change,
readback failure or topology loss. No request goes to L3, d0 or the GPU.

A 50 ms load loop uses the busiest logical CPU in each domain. It measures
idle time in Mach units directly from XNU recount, following the houji iOS 27
helper. A missing CPU, a regressing counter or a delayed window resets the
baseline. The five-second CDC report keeps its separate tick counters. Allow four
low samples before a downshift. A frame stream applies houji's 60 percent floor.
Every accepted Goodix report renews a one-second touch window and requests the
current thermal and supply ceiling on the P domains, so a long drag keeps the
boost. Input and accepted backboardd submissions wake the 50 ms worker, while
successive touch reports coalesce worker wakes to 16 ms. The governor uses every
non-turbo factory row by default. nx769j-opp-full=0 retains the earlier 75 percent
bring-up ceiling. Apply the thermal ceiling last. The XNU watchdog heartbeat
remains a separate nx769j-kick=1 path and is never advanced by an input or
GPU wake. Sample TM every 100 ms. A missing group or a
delay over 300 ms selects the minimum row. A transient 85 C sample
suppresses boosts and repeated samples reduce the frequency ceiling.
See [the R59 thresholds](../../docs/NX769J-POWER-THERMAL-WATCHDOG.md).

* `LUT`: number of non-boost XO rows, range and last boost rate in kHz.
  Skip alternate-clock rows. Reject decreasing or invalid tables.
* `OPP`: domain state L value times 19200 kHz, not a clock measurement.
  `busy` is the largest XNU user plus system tick percentage in the domain
  over the previous interval. `-1` means no usable delta. `req` gives raw
  hardware indices, not filtered row numbers. `-1` is absent or invalid.
* `THERM`: hottest channel per domain in order 0 through 3 and GPU, in
  tenths of a degree Celsius. `-401` means an incomplete group. No SROT,
  L3 or GPU control register is accessed. These are sparse snapshots, not
  a peak temperature guarantee.
* `BCL window` reports the lowest valid SID7 reading and time spent at the
  minimum supply band in 50 ms ticks. `BCL current` samples the independent
  signed current channel. See the [supply policy](../../docs/official-bcl.md#ram39-supply-policy).
* `DVFS` gives the target and combined thermal and supply cap in kHz, cumulative
  confirmed changes, hint windows and the write failure latch. Compare
  these against OPP request indices. A request alone cannot establish speed.

Compile `dts/nx769j.dts` with the pinned SoC include directory. Run the
`check_tsens_dtb.py` comparison above and `python -m unittest discover -s
scripts -p test_armcpu_observer.py`. The latter exercises the production
observer with mock MMIO, invalid rows, missing sensors, counter rollover
and the logical CPU mapping. On the phone check repeated sample numbers,
request slots and all four enabled domains. Compare the unchanged d0 request
with the previous read-only capture and check that CDC remains responsive.
