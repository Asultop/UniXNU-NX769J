# NX769J processor set ticket handoff

## R374 IPC priority inheritance

At 64.088079 s CPU3 restored interrupts after 15,413 ticks, 802.760 µs
at 19.2 MHz. The limit was 12,000 ticks. The send queue was full.
The call from `ipc_mqueue_send_locked+0x33c` follows the port unlock
and precedes `thread_block`. The location at
`turnstile_update_inheritor_priority_chain+0x810` is a shared exit.
The eight saved addresses cannot identify a lock, port or sending task.
The corresponding instruction sequences also occur on R370.
Keep the existing timeout and the R364 clutch fix.

The optional [timing overlay](../package/cpu/Nx769jTurnstileTiming.patch)
is private to the arm64e 24A446 Resident IO build. Leave
`NX769J_PI_TIMING` unset for the R370 code. Setting it to 1 in a new
object directory pairs `turnstile.o` and `timeout.o`. Both source hashes,
both compile commands, both link positions and the single fatal call
must match. The test build replaced 21 of 1,067 entries. The other 19
private objects retained the R374 instructions. No tested phone image
contains this instrumentation.

Only an outer synchronous IPC boost reaching the ordinary exit can
supply a completed measurement. The added counters track visits,
lock operations, priority work, remaining ticks and the longest operation.
The fatal report retains the existing interrupt clocks and stack.
Timing adds counter reads during the sampled path. It does not change
ticket order, propagation, the watchdog limit or the decision to panic.
Use the decoder only on a saved fault. It rejects R374, which lacks
the measurements, and rejects incomplete or inconsistent clocks.

```sh
NX769J_XNU_WORK="$TREE/.cache/xnu-work" NX769J_PI_OUT="$OUT" \
  python3 -B -m unittest scripts.test_nx769j_turnstile_timing
python3 -B scripts/nx769j_turnstile_timing.py "$CAPTURE/cdc.raw"
```

## R363 clutch maintenance

CPU0 spent 12,944 ticks with interrupts disabled at 69.100873 s.
The 19.2 MHz counter gives 674.167 µs against the 625 µs limit. The
five return addresses lead through the timeout and interrupt restoration
functions to `sched_clutch_thread_update_scan+0x33c` and then to the
timeshare maintenance continuation. The matching phase counters were
9 ticks entering the lock, 1 for bound work, 12,921 for the unbound scan
and 10 for unlock. The counters do not identify an individual bucket
or prove that all the elapsed time came from list length.

R362 and R363 used the same scheduler object. The old 128-reference
limit only counts stale threads added to the update list. Walking
current threads and other QoS groups could still exceed the budget.

For R364, `NX769J_CLUTCH_SLICES=1` applies the [two-unit fix](../package/cpu/Nx769jClutchSlices.patch)
to private copies of the pinned 24A446 sources. The original ordered
series and both timeout thresholds remain unchanged. The scanner
counts every inspected group and thread. It yields at 32 work items
or when a time check between items reaches 3,072 ticks. This is a
cooperative budget. It cannot interrupt a single long operation.

Only the processor set lock protects the per-set cursors. Removals
advance the saved endpoints before unlinking. The scanner does not
reorder the scheduling list. The native thread reference and update
path runs once per selected candidate in a batch. A resumed scan checks
the existing references when a thread changes group. The host
[fixtures](../scripts/test_nx769j_clutch_slices.py) exercise concurrent
queue mutations at the release boundary, both processor sets, movement
between groups, capacity, endpoint removal and same-address reinsertion.

The linked R364 scan calls the new helper at `0xfffffff0073bd348`.
Its time comparison is at `0xfffffff0073bd32c` and its work comparison
at `0xfffffff0073bd4bc`. The R363 and R364 `timeout.o` hashes both
start with `3f1d4adc38c1`.

R347 and both physical R346 sessions passed the failure point described
below and completed orderly shutdown. No observed counter proves the
additional deadline acquisition ran on those boots. Keep the original
12,000-tick limit and the distinction between R336 and R345.

The R345 kernel registered the SystemOS mount and installed all 31
R272 entries in the RAM shadow. It reached Data at 37.371 s, SpringBoard
at 52.338 s and a positive PRESENT at 64.482 s. Slot 2 latched at
112.151417 s. A ticket timeout stopped the main capture at 112.254 s.
There was no scripted motion or normal shutdown.

The R364 and R365 runs reached orderly shutdown. Their observed peaks
were 4,064 and 1,373 ticks respectively. The 4,064-tick sample exceeded
the cooperative budget, which is tested between items. Both peaks stayed
below the original 12,000-tick timeout. The largest reported scan
components were 4,050 and 1,129 ticks. These are sampled results only.

## R353 and R354 assertion delivery

The R353 interrupt timeout has a different stack from either ticket
timeout. CPU0 recorded 1,374,671,114 to 1,374,696,347 ticks, or
1,314.219 µs. The last PC in `lck_rw_lock_count_inc` follows its call
to `act_set_debug_assert`. The latter tail-calls the interrupt restore
routine. It does not take a thread lock. The shared VM entry lock
was already held. There is no measured breakdown of the 25,233 ticks.

The [R354 change](../patches/xnu-12377/nx769j-resident-local-ast.patch)
is limited to an arm64e Resident assertion build with LSE. It preserves
the thread's AST flag and the existing pending check. Only the current
thread's first RW hold, a sole debug assertion and canonical AIF-enabled
state can use a pinned local atomic OR. The CPU address is resolved
inside the preemption pin. Ordinary IRQ-masked, mixed-AST and other hold
counts keep the splsched path. XNU preemption timing and urgent
rescheduling still run. Its internal timing hooks can briefly mask IRQs.
No timeout, assertion or panic mode changed.

The [C fixture](../scripts/test_nx769j_local_ast.py) passed 4,608 cases
per mode with ASan and UBSan. The [linked replay](../scripts/verify-nx769j-ast-linked.py)
exercised 32 cases, including all DAIF combinations, migration before
the pin, interrupts surrounding the LSE update and urgent work. It
models telemetry, the fallback interrupt API and final urgent consumer.

```sh
NX769J_XNU_WORK="$RUN/release-src" python3 -B scripts/test_nx769j_local_ast.py
python3 -B scripts/verify-nx769j-ast-linked.py "$RUN" --sha256 "$KERNEL_SHA"
```

R354 passed the R353 point. At 73.953964 s, a separate clutch scan
reported a peak of 11,801 ticks. The breakdown was 4 for lock, 512
for bound work, 11,280 for scan and 5 for unlock. The processor set
observer measured 11,794 ticks on CPU3. This remains close to the
12,000-tick limit. Neither reading establishes the R353 cause.

## Two different timeout states

The lock address in R345 corresponds to `_pset_array_actual + 0x80`.
The compiled scheduler hook uses this exact member for processor set 0.
The spin policy computed the same 12,000-tick deadline used on R336.
At 19.2 MHz this is 625 microseconds.

| Capture | Current | Next | Reserved | Owner at timeout | Elapsed ticks |
| --- | --- | --- | --- | --- | --- |
| R336 | 0x4d | 0x50 | 0x4e | Original owner still present | 12,003 |
| R345 | 0x76 | 0x79 | 0x76 | Cleared | 12,793 |

The R345 panic printed the serving ticket after the owner check.
It does not establish the exact instant of release. The ARM64 unlock
clears the advisory owner and then advances the current ticket with a
release operation. The old wait loop could finish its last unsuccessful
batch before the release and enter the panic handler after the handoff.
The log cannot identify what delayed the original holder.

## Terminal check

The board patch applies to the native development processor set with
`NX769J_PSET_TRACE=1`. The original timeout computation runs first.
Only the non-PV processor set 0 ticket lock using the standard policy
can select the return-on-expiry callback. Hardware tickets, validation
waiters, custom policies and other locks retain their original policy.

On expiry the [terminal check](../package/cpu/Nx769jPsetHandoff.inc)
loads the word once with acquire semantics. It requires a valid native
ticket lock, the exact reservation held by this caller, one to eight
outstanding tickets modulo 256 and a cleared owner. The ordinary
acquisition fence and ownership assignment still run. Any mismatch
calls the existing panic handler with the same timeout and wait state.
No extra interval, forced unlock or ticket increment is added.
The existing periodic observer emits `NX769J PSET handoffs=` only
after a successful terminal check.

## Host replay

Run the source harness with the patched release tree, then run the
ARM64e replay with its linked output. Use the same output directory
for the kernel, symbols and receipt.

```sh
NX769J_XNU_WORK="$RUN/release-src" python3 -B scripts/test_nx769j_pset_handoff.py -v
python3 -B scripts/verify-nx769j-pset-linked.py "$RUN"
```

The source harness builds the actual timed spin decision and ticket
wait loop with synthetic releases, unchanged-owner cases, invalidation,
custom return policies and all 2,048 legal ticket and depth combinations.
It also compiles the path with tracing disabled.

The linked R347 test covers 65,536 current/next pairs, 256 reserved
values and 23 targeted paths. All 65,815 cases passed. The R345 state
advanced to normal acquisition. Both versions of the R336 mismatch,
including an empty advisory owner, reached the fatal handler. The replay
executes the actual polling, return callback and final load. It models
time, event delivery, release, per-CPU state, PPL, counters and panic
entry. Concurrent handset behavior needs separate evidence.

R347 kernel SHA-256 is
`025be630b9e392db1afc47378dd18dd0e9fb5759f11f381bb8a76fd6a8259832`.
Its private `logs/pset-linked.json` SHA-256 is
`c754cb9cddd72eb21ad8bcfdb39a439470f81ead70063f988dfd9248796d5d23`.
