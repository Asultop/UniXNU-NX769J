# Deferred local cooling on NX769J

R348's second physical boot reached the seven required pack members.
The optional power probe failed at 28.896864 s with code 4. Its ready
mask remained `0x7f`, with no dirty owner. The GPU vote worker never
started. That worker opens the GV, GM and BO reporting windows. Their
absence on this boot does not establish a zero allocation count.

The first six coherent SCPQ samples reported `state=FULLON check=1`.
The next two reported `check=0` and valid USB input, at 60.019882 and
65.200746 s with 3,936 mV on SID7. Recheck would reject the original
probe. The old error did not encode its exact failure branch.

## R349 handling

The keys worker continues to collect its ordinary bracketed samples.
No new PMIC loop runs on the GPU thread. The automatic cooling offer
uses the verified USB source, valid battery presence, voltage range
and complete fault status. Recheck or a source fault withdraws the
previous observation.

Only the original unclaimed cooling probe can report a transient input
recheck. The initial rail read, ownership release and all independent
power checks must succeed. The driver manager must have fully unwound
the failed probe. Partial claims, stale owners, other read failures and
dirty shutdown states cannot request a new attempt.

1. Require consecutive healthy periodic USB samples, one to 6.5 seconds
   apart. Touch samples cannot satisfy the pair.
2. Reserve the manager against concurrent shutdown. Consume the pending
   attempt once and rebind the retired power adapter. Preserve all seven
   pack members.
3. Probe and claim normally. Require valid USB on every fresh snapshot
   through READY. Only then may the GPU start its vote worker. The first
   regular fan offer comes from a later sample. A dirty outcome invokes
   the fan cutoff and retains the manager's dependencies.
4. Final shutdown waits up to one second for a late attachment to return.
   The manager checks a 500 ms deadline at stage boundaries. This cannot
   bound a stalled synchronous hardware call. Quick and panic shutdown
   cannot wait for the attachment or release its live dependencies.

The two paths use the same voltage, temperature, Hall and cutoff policy.
The local owner does not start charging or claim a battery fuel gauge.

## Evidence

Run the coordinator and power adapter fixtures in the device checkout.

```sh
NX769J_DRIVER_SANITIZERS=1 python3 -B -m unittest \
  scripts.test_nx769j_driver_framework.DriverFrameworkTests.test_power_adapter_ownership \
  scripts.test_nx769j_driver_framework.DriverFrameworkTests.test_production_boot_lifecycle
```

The fixtures include the observed sample spacing, gaps, revocation on
each of the five fresh reads, failure after claim, dirty expiry, a
pending stop and a concurrent normal stop. The first R349 boot passed
the original probe and reached `ready=ff dirty=0` at 35.001209 s.
The vote worker armed at 35.001258 s. A real late recovery would require
`COOLING pending input recheck` followed by `COOLING retry`, power READY
and observed GPU requests in the same boot.

## R350b hardware recovery

R350b uses the SID7 acquisition timestamp through the local battery,
Q6 and fan callbacks. Logging and queue delays cannot create a new
sample. A stale or repeated observation cannot authorize a retry.

The first physical probe returned 4 and recorded pending input recheck
at 34.716327 s. At 39.928675 and 45.111456 s the two bracketed USB
samples reported the recheck bit clear. Probe, power, protocol, service
and READY all succeeded. The manager reached `ready=ff dirty=0` at
45.130655 s and reported a 19 ms retry. The GPU worker armed at
45.130854 s. It issued level 11 with bandwidth level 6 and received
the matching acknowledgement. The four scripted Home windows each
reported 66 samples at that level without a supply veto or fan wait.
This demonstrates one late recovery with the original protections.
The charger remained independently managed.
