# One capture, one evidence set

`scripts/nx769j-capture.py` drives a bring-up session over the CDC console and
writes the transcript with the milestone verdict beside it.

```
python scripts/nx769j-capture.py --dry-run
python scripts/nx769j-capture.py --port COM7 --out out/capture-<stamp>
python scripts/nx769j-capture.py --selftest
```

## The sequence, and why each step is there

| Step | Sent | Answers with | Proves |
| --- | --- | --- | --- |
| power key type | `NX769J SPMI id 0013` | `NX769J SPMI ppid 0013 api …` | the PON block is mapped and readable |
| power key status | `NX769J SPMI r 0013 10 8` | `NX769J SPMI p 0013 r 10: …` | the status window reads, so a press is visible |
| volume up type | `NX769J SPMI id 018d` | `NX769J SPMI ppid 018d api …` | the second PMIC is mapped |
| sweep slave 0/1 | `NX769J SPMI s <slave> 20` | `NX769J SPMI sweep …` | the arbiter map matches the bus |
| volume up edge/release | `NX769J KEY 1 1` / `1 0` | `NX769J KEY inject 1 1` | the HID delivery path takes an edge |
| power edge/release | `NX769J KEY 0 1` / `0 0` | `NX769J KEY inject 0 1` | the same for the power usage |
| gauge read | `NX769J BATT id 0060 a0` | `NX769J BATT id ppid 0060 …` | one window decodes as a gauge |
| gauge scan | `NX769J BATT scan 0 a0 20` | `NX769J BATT scan: …` | a range ranks without a prior guess |

Screenshot frames are host driven — a CDC control request from the host makes
`NX769J SHOT1` appear — so that step is printed by `--dry-run` but not sent.

Two details are easy to get wrong, and both are in the table above rather than in a
comment: the console takes **key indices 0..3**, not HID usages
(`nx769j_keys_inject` refuses anything else), and the SPMI verbs are
`r <ppid> <reg> <count>`, `id <ppid>` and `s <slave> <count>` — there is no
`map` verb, so a plan that sends one burns its window on a timeout.

## Waiting

A step is sent once and awaited **by marker**, not by sleeping: the console is quiet
until something happens, so a fixed sleep either wastes the window or cuts the
answer. A step that misses its marker is recorded as `timeout` and the run
continues, because the interesting failure is usually the next step's. When the
whole plan answers, `console.log` and `verdict.txt` land in the output directory
and `scripts/nx769j-milestone.py` renders the eight milestones.

## What the self test covers

`--selftest` runs the same runner against a fake port: every step must answer, the
first and last lines sent must be the ones in the plan, a silent port must be
reported as a timeout without hanging, and the verdict renderer must produce the
milestone block. It caught two defects before the phone was ever involved — a
silent port spun for the sum of every timeout, and joining the already-joined
verdict block shredded it into one character per line.
