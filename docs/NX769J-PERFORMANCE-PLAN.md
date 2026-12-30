# NX769J performance plan

**Frame 07 Prelink is the main build for CPU, GPU, display and storage
optimization on iOS 27.0.1 (24A446, D94AP).** R379 Resident serves only
as a historical reference. Measure how quickly the screen responds, how
evenly it updates during motion and how long boot and application I/O take.

## In scope

- **CPU.** Separate wakeup delays, time waiting to run, work on a core and
  the effects of CPU and shared L3 frequency requests.
- **GPU.** Separate queue submission, memory management, hardware execution
  and completion delivery. Check when bandwidth requests take effect.
- **Display.** Follow input to the first changed output, then track sustained
  frame pacing, conversion, scanout and safe buffer release.
- **Storage.** Cover cold startup, signed root reads, physical Data traffic
  and synchronization during interactive use.

The [code review](NX769J-PERFORMANCE-CODE-DIFFERENCES.md) covers all 15
[board areas](../porting.toml) and compares the relevant paths with
SnapMetal, metal2adreno, Mesa Turnip and platform implementations.
The [Fuxi reference](NX769J-FUXI-REFERENCE.md) adds a pinned source map,
shared driver tests and the boot-to-steady-state timing comparison.
**Implementation decision.** Use source inspection and host comparisons to
address related work in one candidate. Record failed checks and their cause.
Avoid automatic retries with different policies that would hide the failure.
Keep the existing data, thermal and hardware protection rules.

[Frame 08 results](NX769J-FRAME-08.md) cover the combined CPU, GPU,
display and storage changes. The experiments below describe how to measure
their effects and how to evaluate remaining proposals. The signed client
and the Frame 07 control remain unchanged.

## Selected build and evidence

Use the unchanged [Frame 07 image](NX769J-FRAME-07.md#L44-L55) as the
control for all four areas. Its boot and kernel SHA-256 prefixes are
`9f858c2126e9` and `90e396e4a3c5`. The compositor48 pair digest starts
with `2b6288e5f57d`. Use the full digests in the run record.
The package receipts say `hardware_tested=false` at assembly time.
[Four handset trials](NX769J-FRAME-09.md#handset-comparison) now cover boot,
signed scans, lock-screen previews and shutdown. Frame 09 took 0.815 s
and 1.542 s longer to scan. Keep Frame 07 as the control. Physical gestures,
visible frame pacing and foreground Data latency remain unmeasured.

Use the [R379 motion trace](NX769J-DISPLAY-DIRECT-AUDIT.md#L199-L254) to
choose timing points. The [R429 scan](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#frame-07-prelink)
helps explain the inherited storage path. Keep both historical runs out
of Frame 07 gain calculations. The plan has no parallel Resident build.

## Validation order

1. **Check the inputs on the host.** Match the release and repack receipts,
   linked objects, signed client and QEMU boot digest. Validate the Prelink
   capture reader against missing, incomplete and mismatched records.
   [The source checklist](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#choose-the-code-that-actually-runs)
   identifies which inputs each experiment can change.
2. **Qualify the unchanged build on the handset.** Bind the image, CPU
   policy, storage archives, panel mode and closed raw capture to one run.
   Check boot, physical Data mount, SpringBoard, touch, side keys, both
   pipes, GPU drain, storage sync and orderly shutdown. Preserve the rollback
   path. Record missing checkpoints and keep affected results unqualified.
3. **Establish repeatability.** Repeat cold boots, swipes, animation and
   application I/O before claiming gains. If extra tracing requires a new binary,
   measure its overhead against Frame 07 first. Give both sides of the
   experiment the same tracing and retain their separate digests.
4. **Measure the combined candidate.** Use Frame 09 against Frame 07.
   Use isolated variants to explain a regression or attribute a gain to one
   change. Keep a per-run record of the code change,
   measured effect, cross-system regressions and decision to retain or revert.

## Proposed experiments

Prepare the four measurements in parallel. On the handset, alternate the
control and candidate under the same conditions. The table lists optional
comparisons for attribution. Keep failed measurements in the report.

| Area | Signal that warrants a change | Proposed test | Result to compare |
| --- | --- | --- | --- |
| [CPU scheduling](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#input-and-producer-scheduling) | The callback becomes runnable on time but starts late. | Shorten only the measured long critical section or adjust the responsible wakeup path. | Runnable-to-running P95, first changed output, maximum preemption-off time. |
| [CPU and L3](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#gpu-bandwidth-and-cpu-capacity) | The critical thread runs promptly but uses most of the refresh period. | Compare CPU ceilings with L3 fixed. Then compare L3 policies with the same CPU policy. | Thread runtime, clock readback, frame gaps, peak temperature and idle restoration. |
| [GPU submission](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#commit-completion-and-callbacks) | An unrelated sequence delays the current surface at finish. | Test a wait through the last required sequence per queue, with the full wait for unknown dependencies. | Finish wait and Begin-to-submit P95, callback order and output identity. |
| [GPU memory](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#method-21-handle-lookup-and-cache-maintenance) | Many tracked mappings yield few actual lookups. | Compare eager Frame 07, lazy Frame 08 and the wider Frame 09 index on the same manifest. | Total method time including setup, identical output traces and pin counts. |
| [GPU completion](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#gpu-waits-and-interrupt-delivery) | Completed fences wait too long for observation. | Change only the measured wait path in the selected build. | Completion-to-wakeup and wakeup-to-run P95, timeouts and fallback count. |
| [GPU bandwidth](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#gpu-bandwidth-and-cpu-capacity) | Animation after finger lift enters the Render policy. | Compare Render index 3 with eligible index 4 at the same 578 MHz request. | Confirmed vote duration, GPU time, frame gaps and thermal behavior. |
| [Display](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#scanout-compression-and-tile-rendering) | A ready frame misses its latch or remains pinned. | Isolate fence-query cost first. Compare linear and UBWC output separately with identical content. | Frame age, missed refreshes, actual mode counts, pixel checks and release errors on both pipes. |
| [Root reads](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#frame-07-prelink) | Canceled helper work or empty pipeline time dominates a measured interval. | Change one helper scheduling threshold while holding DMA policy, startup provider and CPU policy fixed. | Cold scan wall time, device service, verification overlap and time to SpringBoard. |
| [Physical Data](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#boot-and-storage) | Interactive stalls coincide with measured Data requests or sync waits. | Test bounded read scheduling only if queued reads wait while the device is idle. Keep write and sync ordering fixed. | Read and sync P95, foreground frame gaps and clean shutdown. |

## Dependencies and combined checks

- **CPU and storage.** Record the scan hint, CPU residency and verifier
  activity over the same cold boot interval. If a CPU change shortens
  verification, repeat the storage comparison under both CPU policies.
- **GPU and display.** Match the update, queue sequence, writer fence,
  mapping generation and latch. A shorter submit wait only helps visible
  motion if the frame reaches an earlier refresh without increasing its age.
- **Client and kernel.** The [Frame packer](../scripts/pack-nx769j-frame.py#L105-L119)
  pins compositor48. Use a separately bound client variant for queue changes.
  Keep the existing pair for kernel experiments. Verify the actual linked
  objects before attributing a change to a patch.
- **All four areas.** Repeat the same scrolling workload with and without
  normal application I/O. If the combination regresses, record the affected
  interval and implicated components for the next focused test.

## How to judge results

Use the [paired comparison procedure](NX769J-PERFORMANCE-CODE-DIFFERENCES.md#how-to-judge-the-next-comparison).
Keep cold boots, physical touches, replay, no-touch animation and sustained
warm runs separate. Record starting temperature, supply, brightness,
measured refresh rate, duration, sample counts and trace loss.

For each gesture report time to the first changed output and the distribution
of subsequent enqueue gaps. At 120 Hz one period is 8.333 ms. Use the measured
period when the panel mode differs. Report the first 175 ms separately from
175–325 ms. Mark unavailable pixel evidence as unknown.

Compare repeat runs of the unchanged build first to estimate normal variation.
For each change report the paired difference, trigger count and any regressions
in the other three areas. A policy that never triggers remains untested.
Stop on a panic, thermal or supply cutoff, stale buffer release, corrupted
output, storage error or failed drain. Keep the watchdog and durability checks.

The final report should link each result to its Frame 07 control, variant
and capture. Include inconclusive and untriggered experiments so that a
missing measurement cannot be mistaken for a speedup.
