# D94AP GPU CX eligibility

## What RAM32 established

The initial SMP delay cleared by report 2. Supply readiness is the leading
explanation for the later skip. RAM32 lacks the individual OPP decisions
needed to establish the final cause.

The capture is `D:/UniXNU-NX769J/24A446/hw-ram32/console.log`, SHA-256
`e77101d7cee89befff68d85616001ec4fc0a08d43d9ed166a0edad433fed3bfc`.
Count only timestamped rows. The console also echoes unprefixed copies.

| Device time (s) | Lines | Observation |
| --- | --- | --- |
| 35.412994 | 439 | Report 1 had seven available CPUs, six secondaries and `ready=0x7f`. Timer and IPI masks were `0xf` and `0x7e`. |
| 35.415057 to 35.415217 | 471-479 | GMU preflight staged 17 queues, three TCM ranges, 139 backing pages and six table pages. Cache clean reported `line=64 held=1 mapped=0`. The old message said `CX deferred SMP progress`. |
| 38.473085 to 38.473837 | 978-1008 | Both masks reached `0x7f`. EPSS and TSENS mapped. SID7 measured 3487 mV. |
| 89.491123 to 89.492235 | 1733-1753 | Report 12 had both masks at `0x7f`. The worker released private memory with `mapped=0` and printed `CX skipped after 12 reports`. |

Across 14 SMP reports, SID7 logged 3487 mV once and 3537 mV twelve times.
All 39 DVFS domain samples had `failed=0`. The highest reported temperature
was 45.1 C. No BCL trip, low latch or DVFS stop appeared. The sampled
voltages fall below the admission threshold even without a latched alarm.
Report samples cannot reconstruct every intervening tick. The buffer stayed
private for about 54.077 s. This capture shows no CX transaction, live DMA
mapping, TCM write, firmware execution or rendering.

## Reading the current console

The [SMP worker](../package/usb/Nx769jPanel.c) sleeps 50 ms with EPSS
control and 250 ms otherwise. It reports after 1 s, then 3 s, then every
5 s. These are nominal intervals. The [sampler](../package/cpu/ObserverSmp.h)
checks topology on every tick. It requires seven configured and available
CPUs, six running secondaries and `ready=0x7f` with matching MPIDRs and
successful secondary startup. Physical CPU 1 remains reserved for CDC.

The first complete report selects exactly one of `nx769j-gpu-ro=1` and
`nx769j-gpu-cx=1`. Absent options leave GPU observation off. Conflicting or
invalid options produce `GPU skipped reason=mode`. Preflight runs once and
owns cleanup on failure. Read-only mode surveys once and releases immediately.
Only CX can remain pending.

`GPU CX deferred` records changes in the first unmet condition. Read
`reports`, `seen_timer` and `seen_ipi` alongside the reason. The SMP line
shows interval activity. The `seen_*` fields accumulate activity across
intervals while topology stays complete.

| Reason | Condition still required |
| --- | --- |
| `control` | `nx769j-epss=1` with read-only OPP mode off. |
| `smp` | Every logical CPU has demonstrated timer and IPI progress. Both cumulative masks must reach `0x7f`. |
| `opp` | `nx769j_opp_cx_ready()` accepts the current EPSS, supply and thermal state. |

Only a report can first reach the OPP check. This lets `nx769j_opp_report`
initialize EPSS before polling. After an OPP rejection, the worker checks
again every 20 controlled ticks (nominally 1 s) and on each report. Reports
reset the tick counter. Polls consume no reports. A rejected check emits one
`GPU CX blocked` line from [ObserverEpss.cpp](../package/cpu/ObserverEpss.cpp).
Use the raw console for repeated samples. The [CDC decoder](../scripts/nx769j_cdc_boot.py)
keeps separate progress entries for the different deferral reasons.

- `map` requires the EPSS performance mapping. `domains` marks unstarted
  or failed policies in bits 1 through 3.
- `stale` means the thermal sample is older than 150 ms. `sensors` marks
  missing or out-of-range groups. All five groups must be at least 0 C
  and below 70 C.
- With [BCL](../package/cpu/Bcl.h) enabled, `supply` requires SID1 in its
  comparator-only configuration, eight consecutive valid SID7 samples
  strictly above 3600 mV and no latch. `mv` reports SID7, `good` counts
  qualifying samples and `trip` includes the low-voltage latch. Four
  consecutive valid readings at or below 3300 mV set that latch.

Report 12 can still dispatch. A failed final check prints
`CX skipped after 12 reports` with the current reason. Loss of topology
while pending ends the attempt on that tick with `CX skipped reason=topology`.
Both paths release private memory once. Recovery cannot rearm the attempt.

`GPU dispatch mode=cx reports=N poll=0|1` identifies a report or a poll.
The worker marks the attempt terminal before calling the [GPU survey](../package/gpu/observer/Survey.cpp).
The survey rechecks supervision and OPP. Inspect `CX refused`, `GPU gates`
and `CX status` for the actual outcome. A refusal or partial transaction
also ends the attempt. The worker releases the CPU-private image on return.
Future DMA attachment will need an owner and proof of quiescence before
freeing pages.

`nx769j-adsp-ro=1` independently schedules one [ADSP survey](../package/battery/adsp/Survey.cpp)
per complete report, starting with the first. It reuses the SMEM mapping
to sample cursors and SMP2P. The twelfth call ends sampling. Loss of
topology after arming also ends sampling permanently, even between reports.

## Reference limits and open questions

The [stock GMU binding](official-gmu-smmu.md) separates SID 5 ownership
from CX power and firmware start. The [TCM layout](official-gmu-tcm.md)
explains the 119, 10 and 6 word ranges and the gap between DTCM payloads.
RAM32 recorded `written=0`.

The local SM8650 comparisons under `3rds` inform scheduling only.

- Houji lonzzi `99beb109d66d`, `kernel/overlay/iokit/Kernel/houji-ufs-root/HoujiGpuStockFirmwareProbe.inc`
  lines 48-53 and 245-259, guards a single attempt and retains DMA resources.
- Houji Kizashi3 `77e4ec3334cf`, `package-gpu/GpuPower.cpp` lines 158-191
  and 471-492, checks prerequisites and reports skipped stages.
- Caihong huohua135 `6c50d1290652`, `package/GpuPowerBoard.h` from line 64,
  bounds polling and names skipped states. It retains Sheng/SM8550 constants.
  Its register values and delays provide no NX769J validation.

The open questions are which OPP fields block the last check on hardware,
whether a qualifying window lasts through the survey recheck, and what
the CX and SMMU ownership probes report if reached. The host scenarios
simulate progress, rejection, topology loss and a partial transaction.
They cannot establish hardware readiness. Run them from the repository root.

```sh
python -B -m unittest discover -s scripts -p test_armcpu_observer.py -v
```

## D94AP RAM33

[Run 33](EARLY-CDC.md#d94ap-ram-run-33) deferred first on SMP and then on
OPP. The 46 blocked rows all had `map=1 supply=0 good=0 trip=0 stale=0`
and empty failed domain and sensor masks. Two rows reported 3487 mV and
44 reported 3537 mV. The worker skipped CX after 12 reports. No SMMU
survey or hardware command ran.
