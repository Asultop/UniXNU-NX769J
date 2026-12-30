# GPU completion during a deferred swap

The 24A446 resident presenter freezes the submitted GPU fence on the
first valid producer query. A long wait used to leave the copy loop
asleep until another VSync even when the GPU had since completed the
work. The notification timer runs independently at the measured panel
rate.

## Where the wait occurs

Both traces predate this change. Join `TL b q` to `TL l swap` and join
the latter to `TL d` by `n`. Remove identical echoes first. Counting
release tails gives 143 rows for R347 shadow gestures 347008 to 347011
and 292 for R346 physical restart gestures 346108 to 346111.

| Interval at least 8 ms | R347 shadow | R346 restart |
| --- | ---: | ---: |
| Enqueue to first worker entry | 16 | 1 |
| First entry to producer readiness | 8 | 0 |
| Conversion reply to DPU post | 1 | 0 |

These intervals can occur on the same frame. Readiness includes the
time until the worker observes the fence. The trace cannot isolate the
hardware completion time. The R347 contacts ran at the floor vote under
the supply guard. The traces do not establish equal power conditions.
The full R346 restart audit flagged two malformed or unsupported display
records. Counts here include only complete, ordered timing triples.

In `r346-restart`, 90 of the 292 submissions were queued by lift.
SwapBegin to SwapEnd exceeded 8.333 ms on 73 of those 90. Median time
was 10.384 ms in the swap, 0.032 ms from enqueue to worker, 0.031 ms
to producer readiness, 2.732 ms to the conversion reply and 0.058 ms
from reply to post. Post to observed latch took a median 6.384 ms.
The wake targets occasional deferred work. The longer interval before
enqueue remains open.

## Ownership and wakeup

After the short waits, the first interactive full-screen compositor
attempt can leave one fence watch armed. This requires the warmed DIRECT
path, both pipes, 120 Hz and a known nonzero target. The copy loop
immediately checks the same target again to cover completion during
registration. The GPU callback only signals the existing copy event
after dropping the submit lock.

The worker consumes the signal once and verifies the retired prefix on
a copy of the producer state. The FIFO head must still have the same
enqueue time and one prior attempt. Presentation checks the original
frozen target again. An early or lost signal leaves the regular timer
in charge. A timer that arrives first cancels the outstanding watch.
There is no extra VSync or second opportunity for a new submission.

AppleCLCD owns the copy event for the boot. Its work loop retains the
event on registration. Closing a framebuffer client removes that client.
Display quiesce retires the publication and keeps the loop and provider
attached. The watch borrows the event only between arm and synchronous
disarm or consumption under the watch lock. A future detach path must
cancel the watch and drain callbacks before removing the event source.

With a front page and an unconfirmed post, only the third page can take
the conversion. The matching completion still holds that page until
the preceding post has a verified hardware edge. GPU progress alone
cannot release any surface or count a frame.

## Verification

Build the native resident display and SweetFramebuffer archives from the
same tree. Their private presentation call carries the copy event.

```sh
cd scripts
python3 -B -m unittest test_nx769j_display_resident test_nx769j_display_surface_use test_nx769j_display_wake
```

The host cases cover early, missed and duplicated signals, timer and
registration races, failed queries, mode loss, interrupted waits and a
third conversion behind two occupied pages. A runtime comparison still
needs matched gesture windows, supply and temperature, confirmed hardware
intervals, and separate queue and producer delays.
