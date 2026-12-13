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
  | `2` | Fixed at the highest non-boost row |
  | `0` | Report only |

  The heartbeat prints one line per domain. The same line carries the GPU speed-bin fuse (qfprom `0x221c2000 + 0x9b`, bits 6:4).

`scripts/build-nx769j-probes.py` builds both files. `patches/xnu/nx769j-probes.patch` starts the governor from `bsd_init` and prints the reports from the heartbeat.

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
