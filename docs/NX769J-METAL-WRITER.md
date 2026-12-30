# Deferred direct writer trial

This is a source experiment for NX769J, A750, iOS 27.0.1 24A446.
The active nine-patch series, R272 signed addon and device inputs
remain unchanged. There is no device result for this variant.

## Where the frame time goes

The physical R346 restart used kernel `0337dc8aa594`, R272 addon
`d0975010b355` and CDC capture `f8029765aa57`. The following numbers
come from the existing reports in `r346-restart/logs` for desktop
gestures 346108 through 346111.

* [Producer wake](../package/display/ProducerWake.md) records 90 swaps
  queued by lift. In 73 of them SwapBegin to SwapEnd exceeded 8.333 ms.
* `gpu-window.json` covers 84 moving intervals and 178 panel beats.
  The verified panel rate was 120 Hz. Enqueues reached 57.027 FPS and
  confirmed frames reached 56.629 FPS. Medians were 10.425 ms inside
  the swap, 3 µs from SwapEnd to enqueue, 30.5 µs to worker entry,
  31 µs for producer readiness, 2.713 ms for conversion and 6.384 ms
  from post to confirmation. In 82 single-job samples the median CP
  interval was 5.296 ms and retirement preceded enqueue by a median
  222.5 µs. These medians cover different stages and cannot be summed
  into a frame time.
* Among the 82 pairs with both enqueues and both latches inside one
  contact, 70 later SwapBegin calls preceded the previous latch.
  Waiting for the previous latch cannot explain those late enqueues.
  Separately the four peak gaps before SwapBegin were 30–41 ms.
  Their caller records had zero completed GPU methods and no reliable
  same-thread CPU delta. The writer experiment does not address them.

The table uses the first and last `cost.reports` samples strictly
inside each contact in `frame-cost.json`. Writer time is the change
in the process-wide `WriterDrainNs` counter, converted to microseconds.
The compile, compiler lock, generic queue drain, scheduled and shadow
durations and writer timeout count had zero deltas in these samples.

| Gesture | Samples | Span (µs) | Writer time (µs) | Writer time / span |
| ---: | ---: | ---: | ---: | ---: |
| 346108 | 4 | 349,659 | 176,637 | 50.52% |
| 346109 | 2 | 39,193 | 3 | 0.01% |
| 346110 | 4 | 358,515 | 182,027 | 50.77% |
| 346111 | 4 | 337,219 | 140,059 | 41.53% |

These are sparse process totals. The second window covers less than
40 ms. Calls can overlap, cross a sample boundary or include scheduling
time. The reports do not identify which buffers qualified for deferral
or how much time could be recovered.

## Submission and retirement

In the R272 frontend, `_commitBuffer:preferInline:` waits for
`_finishedSubmitSeq` on an eligible fresh IOSurface writer. The queue
advances that sequence only after `_executeCommitOnSubmitQueue` returns.
`needSyncRetire` includes every `_nxSurfaceWriter`, placing the GPU
fence wait before that return. Moving this wait can let the caller
reach SwapEnd earlier. The display still has to wait for the GPU.

NX789J `docs/scanout_sync_t121.md` at `27f726f` documents torn output
when display consumption ran ahead of the current writer. Waiting
only for the previous writer was insufficient. The [optional patch](../patches/nativemetal/ios27/experiments/0010-nx769j-defer-writer.patch)
retains the existing submit drain, its deadline and its reentrancy
checks. It tags a non-inline queue head under the existing condition
lock. A successful A750 submission must publish the same nonzero fence,
retain a live direct lease and a registered write, and target one
identified IOSurface. Missing token identities, captures, presentation,
conversion, shadows, event dependencies, segments, coalescing and
failed submissions keep the original handling.

Eligible jobs use NativeMetal's serial completion executor. The direct
wait shortcut cannot claim these jobs. The worker waits on the actual
fence, passes the lease and result to `_completeWithWaitCode:` and
preserves the existing failure and quarantine paths. CPU access checks
continue to consult committed ranges and submitted leases.
[AppleCLCD](../package/display/Nx769jResidentFence.h) still checks its
frozen producer target before consuming the surface. A wake alone
cannot authorize a conversion, release a page or count a frame.

The [IOSurface lock trap](../package/display/SweetSurface.cpp) supplies
a seed without an implicit GPU wait. The frontend therefore retains
its early fence wait for linear capture writes. Disabling capture sync
also excludes this experiment. A linear RGhA writer can fall into the
capture class. The trial may have little effect if most frames do so.

## Stage and verify

Use a local NativeMetal repository containing
`24d15979cf470f90b312c2c5db42f41a80638e0b`. Both output directories
must be new. The [stager](../scripts/nx769j_gpu_seed_trial.py) uses
committed blobs and rejects a combined compact seed and writer trial.

```sh
python3 -B scripts/nx769j_gpu_seed_trial.py --repo "$REPO" --out "$WORK/control"
python3 -B scripts/nx769j_gpu_seed_trial.py --repo "$REPO" --out "$WORK/trial" --defer-direct-writer
NX769J_NATIVE_WRITER_TRIAL="$WORK/trial/NativeMetal" \
  python3 -B -m unittest -v scripts.test_nx769j_gpu_writer_trial
```

Each output includes `sources.json` and `sources.tar.gz`. Across the
205 source files, after normalizing line endings and excluding the
generated patch stamp, the control matched the archived R272 tree.
Only `objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm` changed. Its
normalized SHA-256 prefixes are `f676e78412a2` and `89b486eb8850`.

The four host cases check option exclusion, the compiled eligibility
conditions, reversal to the pinned control and the actual Objective-C++
completion block. The last case uses host Clang, GNU Objective-C,
the Blocks runtime and a simulated serial queue with success, timeout
and failure results. Set `NX769J_BLOCKS_DIR` to the directory containing
`libBlocksRuntime.so` if needed. The tests cannot establish iOS runtime
ordering or actual CPU cache visibility.

For an isolated arm64e [plugin build](NATIVEMETAL-IOS27.md#host-build),
use the staged trial source instead of the default source directory.
The build requires the full iPhoneOS SDK, Metal tools, pinned Mesa source
and nine arm64e compiler archives, Rust sources, the pinned PAC rewriter
and functioning signing and verification tools. The local Linux check
found the rewriter but lacked the Foundation, Metal and IOSurface headers.
Its signing wrapper accepted unsigned input. The saved R272 build has
signed outputs and a manifest. The archive digest list cannot supply
the missing build inputs.

Before any promotion compare matched gestures, power votes and
temperature on the same kernel with producer wake enabled for both
variants. Confirm which writers actually defer. Compare writer drain,
SwapBegin to SwapEnd, producer wait, first response, confirmed FPS and
long gaps. Reject stale or torn surfaces, capture corruption, CPU read
ordering failures, missed callbacks, timeouts, resource leaks or errors.
