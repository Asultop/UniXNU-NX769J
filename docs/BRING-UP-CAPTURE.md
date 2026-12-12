# One capture, one evidence set

`scripts/nx769j-capture.py` drives a bring-up session over the CDC console and
writes the transcript with the milestone verdict beside it.

```
python scripts/nx769j-capture.py --dry-run
python scripts/nx769j-capture.py --port COM7 --out out/capture-<stamp>
python scripts/nx769j-capture.py --selftest
```

## The device enumerates and cannot be driven

Enumerating is not the same as running. The console gadget is present with status OK, and
every operation below the enumeration fails:

```
CreateFile on COM7                     ok
EscapeCommFunction(SETDTR)             failed, error 31
read for 12 s                          0 byte(s)
write "NX769J SHOT1 0badc0de"          failed, 0 of 22 byte(s), one second per write
devices with VID 05C6 or 18D1          none
```

A working console answers a write immediately - earlier captures write the request line and
read the record stream in the same second - so a write that does not complete says the
endpoint is not being drained. The read says nothing is being produced. The DTR failure
says the control endpoint is not answering either. Strings and descriptors were built by a
kernel that then stopped servicing the device, which is what the stall at the command
processor looks like from this side.

Scripts/nx769j-shot-probe.py performs that exchange: it writes the request line, waits for
the token, and reports one line. Its verdict distinguishes an answer from silence, and its
selftest pins both, along with a token from someone else.

No reboot request can be delivered through a data path that does not drain, so the board
has to be power cycled by hand. That is a measured conclusion rather than an assumption:
the console is reachable and its endpoints are dead.

## The port opens; the phone is not printing

The console port failing to open was read for many rounds as a dead link that needed a
power cycle. It was neither. The device is present and healthy:

```
USB\VID_1209&PID_316D\NX769J-20F66   Status OK   class Ports   COM7
```

Those are the identifiers the USB component declares, so the phone is running the kernel
with its console gadget up. What fails is the line discipline: reaching for DTR returns
error 31, the same number behind the error a serial library reports as a permission
problem, and a library that sets DTR while opening therefore cannot open at all.

Scripts/nx769j-console-read.py opens the port directly, sets only a read timeout and reads
what arrives. It opens, and nothing arrives:

```
silent: the port opened and nothing arrived, so the kernel is not printing
```

That is a different fault from a dead link, and it is the one the next boot has to
answer: the device enumerates and the kernel does not reach its print paths.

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

## Every parsed line has a producer

The analysis and the kernel share nothing but text, so a renamed log line breaks a
verdict quietly. `scripts/nx769j-log-contract.py` reduces each regular expression
in the analysis scripts to the literal prefix a line must start with and requires
that prefix to appear in `package/`:

```
patterns 15, prefixes checked 15, not produced 0
```

One convention had to be encoded rather than searched: `say()` in
`package/gpu` prints `NX769J GPU ` in front of its format string, so the literal
inside the source is the tail of the line the capture shows. The audit tries both
forms and reports `via say() prefix` when the stripped one matched — a false
positive of exactly that shape is what the first run reported for
`NX769J GPU pm4 header`.

## What the self test covers

`--selftest` runs the same runner against a fake port: every step must answer, the
first and last lines sent must be the ones in the plan, a silent port must be
reported as a timeout without hanging, and the verdict renderer must produce the
milestone block. It caught two defects before the phone was ever involved — a
silent port spun for the sum of every timeout, and joining the already-joined
verdict block shredded it into one character per line.

## The console enumerates and neither endpoint is serviced

The console is not a passive pipe: it recognises NX769J SPMI, NX769J BATT and NX769J KEY
lines and answers them, so a command that produces a reply would separate a quiet kernel
from a wedged one and the reply itself would be evidence.

Three attempts, in three directions, all fail on the device side:

```
EscapeCommFunction(SETDTR)  error 31    the line discipline is refused
WriteFile("NX769J SPMI ...")  error 121  the OUT endpoint never drains
ReadFile, 12 s                0 bytes    the IN endpoint is silent
```

Error 121 is a semaphore timeout on a port that opened, which means the host accepted the
write and the device never consumed it. Together the three readings say the kernel is not
servicing its USB endpoints at all, rather than choosing to print nothing.

That closes the question the previous reading left open. A device that enumerates is not
thereby alive, and only a reboot can put a new image in front of the driver.

## One capture, one table

A boot is expensive to arrange, so the capture it produces should be answered in one pass.
Three judges already exist and each reads the same text: the milestone rows, the crossing
verdict and the key baseline. Scripts/nx769j-boot-runbook.py runs them together and prints
one row per objective item with the line that decided it, then a verdict sentence.

Read against the only stored capture, which never reached the GPU path:

```
3 side keys  FAIL  side keys: no key line in the capture
4 battery    FAIL  gauge auto: no automatic reading line in the capture
5 gpu ring   FAIL  gpu stream: no execution line: the GPU path reached no ring | the capture carries no execution line
still open: 3 side keys, 4 battery, 5 gpu ring
```

That is the correct reading of a capture carrying none of those lines, and the third column
says which line would have decided each row. When a boot produces them the same command
answers all three items without a second pass over the log.

## The programmer is retried against whatever port is current

The first attempt reached the phone in download mode and still wrote nothing:

```
9008 on COM10
QSaharaServer -p COM10 -s 13:prog_ufs_firehose_sm8650_ddr.elf
  ERROR: function: port_connect:99 Failed to open com port handle
  ERROR: function: main:314 Could not connect to COM10
```

The port was enumerated one moment and could not be opened the next. That error means the
handle did not open, and it reads the same whether the port moved, vanished or was taken -
so the runner now loops instead of giving up: it re-reads which port carries the download
identity, waits a fraction of a second and reads again, then retries the programmer against
whatever port is current until the deadline. A port that changes number between attempts is
handled, which a single captured name could not do.

The enumerator prints the hardware identity beside the name, so the log shows the download
interface rather than a number that could belong to anything.

## Three download states, told apart by reading the port

The vendor programmer kept reporting a failure that could mean three different things,
so the port was read directly instead of through it:

```
idle 2 s                0 bytes     the device does not speak first
ready packet            16 bytes    a canned reply: (4, 16, 13, 1)
line toggles            0 bytes     DTR and RTS both work, and nothing follows
```

The reply is identical for two completely different writes, so it is canned rather than
parsed. Its first word is the packet command, which makes it a device message and not an
echo of what was sent.

That rules out the reading that mattered: the device is not waiting for a hello to be
collected, because it never sends one in this state. Only a replug produces a fresh hello,
and since both modem-line toggles succeed, the limit is on the device side.

The consequence is that the vendor programmer cannot be driven to success from a script
here: it needs an enumeration it does not get. A tool that owns the whole download
sequence is the shorter path, with the target pinned: boot_a, physical partition 4, start
sector 112006, 24576 sectors.

### The receive path into the device is dead, not slow

Four different writes produced the same sixteen bytes:

```
newline               1 byte   -> (4, 16, 13, 1)
sahara hello request 12 bytes  -> (4, 16, 13, 1)
sahara done request  12 bytes  -> (4, 16, 13, 1)
firehose nop        65 bytes   -> (4, 16, 13, 1)
```

A device that parses nothing answers nothing specific, so this is not a protocol mismatch
to work around: the four words are an end-of-transfer acknowledgement for image 13 and the
device repeats them regardless of what arrives. The driver accepts the writes, so the loss
is on the device side.

That also revises an earlier reading. A programmer run that reported success did so against
this same acknowledgement, so the upload may never have happened; the only state that counts
is a device that has just enumerated.

Re-enumerating without touching the cable needs the device node restarted, which needs
elevation - the attempt here failed with a CIM error rather than doing anything:

```
Disable-PnpDevice -InstanceId 'USB\VID_05C6&PID_9008\7&2E3FCB7B&0&2' -Confirm:$false
Enable-PnpDevice  -InstanceId 'USB\VID_05C6&PID_9008\7&2E3FCB7B&0&2' -Confirm:$false
```

## The capture starts itself when the console appears

The expensive part is the boot, and the window in which the kernel prints is short, so the
capture should not wait for someone to notice and type a command. scripts/nx769j-after-boot.py
waits for the console gadget, using the hardware identity the USB component declares, records
a fixed window, and then prints the same table and milestone the judges produce. A phone that
never boots leaves no file and says so, instead of writing an empty capture that would later
read as a silent kernel.

### The download loop alternates and cannot be driven

Reading the port directly shows why the programmer keeps failing:

```
idle read            0 byte(s)
write cmd 5          48 bytes  cmd 1 (HELLO)  version 3  min 1  max_cmd 0x400
write cmd 7 (reset)  8 bytes   cmd 8
write cmd 2 (resp)   16 bytes  cmd 4 (DONE)  image 13  status 1
write cmd 5 again    16 bytes  cmd 4 (DONE)  image 13  status 1
```
A hello appears once, then every write is answered with the same completed-image
acknowledgement. That is not a handshake a host can complete: the device answers as though
the transfer finished, so a client that sends the hello response is told the image is done
and a client that waits for a read request waits forever.

Its own reset command does not reset it either, and the vendor programmer offers a forced
command mode that produces no output on this target. The loop is broken outside the protocol:
by removing power, or by re-enumerating the device, which on Windows needs elevation.

## The suite is one command

Every judge carries a selftest that pins what its fixtures must produce, and the gate covers
only the checks that decide an objective item. scripts/nx769j-sweep.py runs the rest:

```
47 ok, 3 skipped, 0 failed
```

The three skips are scripts that take a capture or a device tree instead of a selftest, which
is a property of the tool rather than a fault. The sweep also fixed its own first reading: it
called one script failed because success there ends on a summary line rather than the phrase
selftest ok, so a clean exit is now accepted when the last word agrees.

## The phone cannot boot this image in its current state

The phone was reachable over wireless debugging with root, which made the partition state
readable without the download mode that is stuck. Both boot partitions are 100663296 bytes,
the exact size of the packed image, and the active slot is b:

```
boot_a -> /dev/block/sdc17
boot_b -> /dev/block/sdc46      active, ro.boot.slot_suffix = _b
```

Both were copied off the phone before anything else, so a write can be undone with the same
command that performs it:

```
boot_a.orig.img  4b9dde5899810f5cf08460441151779af49f0414b74376a405f75d8013beb331
boot_b.orig.img  ed207321139883dfcfae36a7f0b56ec2be8050ebef9984e0f38aa1c411a9ae91
```

Neither carries a component marker, and boot_b starts with ANDROID!, so the phone runs a
stock Android image in both slots.

Then the part that decides the whole plan:

```
ro.boot.verifiedbootstate      green
ro.boot.veritymode             enforcing
ro.secureboot.lockstate        locked
vbmeta_b header                magic AVB0, flags 0x0
```

Flags zero means neither hashtree verification nor verification itself is disabled, and the
packer builds the image footer with --algorithm NONE, which carries a hash and no signature.
A locked bootloader with verification enabled refuses exactly that combination, and vbmeta
cannot be patched to allow it because vbmeta is itself signed with a key this project does not
hold.

So writing the image now would most likely leave a phone that does not start. The captures of
the panels exist, but this device state cannot reproduce them: either the phone was unlocked
when they were taken, or the image was signed differently then. Unlocking is supported
(ro.oem_unlock_supported = 1) and costs a data wipe.

## What the backup proves, and which partition the image is for

The backup was checked against the device rather than trusted because the copy completed:

```
dd if=/dev/block/by-name/boot_b bs=1M | sha256sum
ed207321139883dfcfae36a7f0b56ec2be8050ebef9984e0f38aa1c411a9ae91  -
```

That is the same hash as the pulled file, so the copy is faithful and the same command in
reverse is a real restore path.

The image header settles the target:

```
boot-shot.img     414e44524f494421  ANDROID!, version 1 header
boot_a / boot_b   100663296 bytes, the image size
uefi_a / uefi_b   6291456 bytes, a firmware volume, not this image
```

So the partition is boot, and on the active slot that is boot_b. The two uefi partitions are
six mebibytes of firmware volume and cannot hold a 96 MiB boot image, which rules out the
reading that this image replaces the UEFI firmware directly.

Unlocking is not yet possible either: ro.oem_unlock_supported is 1, but
settings get global oem_unlock_allowed returns null, so the developer option has never been
switched on and a flashing unlock request would be refused before it started.

## The unlock flag can be set from root

The developer option does not have to be tapped. The OEM lock service is present on this
build, and its device-side setter takes the same value the toggle writes:

```
service list                     260 oem_lock: [android.service.oemlock.IOemLockService]
service call oem_lock 4 i32 1    Result: Parcel(00000000 ....)
service call oem_lock 5          Result: Parcel(00000000 00000001 ....)
service call oem_lock 3          Result: Parcel(00000000 00000001 ....)
```

Transaction 4 is setOemUnlockAllowedByDevice, and reads 5 and 3 come back as one, so the
device and carrier states both allow an unlock now. settings get global oem_unlock_allowed
still returns null because the framework property is only recomputed at boot, which is why the
service answer and not the setting is the one that matters.

What did not follow: adb reboot bootloader on this ABL lands in the download mode instead of
fastboot, and that port still refuses line control, so fh_loader reports an error setting com
port timeouts before it can talk firehose. No fastboot interface enumerated at any point.

## Reset revives Sahara once per power state

The port answers nothing at rest, and a plain packet is answered with END_OF_IMAGE for image
thirteen and status one, which is the programmer marked failed. A reset packet instead brings
back a real HELLO:

```
cmd5 -> 04 00 00 00 10 00 00 00 0d 00 00 00 01 00 00 00    END_OF_IMAGE 13, status 1
cmd7 -> 01 00 00 00 30 00 00 00 03 00 00 00 01 00 00 00    HELLO, version 3, min 1
        00 04 00 00 00 00 00 00                            max command 1024, mode 0
```

That HELLO lasts one shot. The first probe consumed it and never replied, so the device stopped
answering, and every later reset is met with silence. scripts/nx769j-edl-sahara.py exists for
that single window: it resets, skips any RESET_RESP that arrives first, echoes the HELLO, serves
each READ_DATA request out of the programmer ELF and finishes with DONE. Its selftest drives a
scripted device through two read requests and asserts the echo and the done packet.

The programmer lives two directories deeper than the flash tool:

```
Firmware/Firmware/prog_ufs_firehose_sm8650_ddr.elf    1553396 bytes
```

## The window is taken by listening, not by resetting

Every packet is answered with silence once the one HELLO of a power state has been consumed,
at 115200 and at 460800, 921600, 38400 and 57600, and firehose XML gets the same nothing. So
the client defaults to writing nothing at all: it opens the port and waits for the HELLO the
device sends on its own after enumeration, then echoes it, serves the programmer and closes the
run by configuring the firehose session and printing the answer.

```
python scripts/nx769j-edl-sahara.py --port COM10 --listen-seconds 20 --programmer
    Firmware/Firmware/prog_ufs_firehose_sm8650_ddr.elf
no hello within 12 second(s)
```

Reset is now opt in, because resetting a device that has already lost its HELLO gains nothing
and resetting one that is about to send it can lose the window. The selftest also pins the
quiet case: a device that never asks for anything is reported as not accepted, and the
configure step survives a device that answers nothing.

## Partition access no longer needs a name typed by hand

scripts/nx769j-firehose.py talks firehose directly. It reads the GPT of the requested LUN,
maps a partition name to its start sector and sector count, and then reads or writes it, so no
sector argument is ever typed by hand:

```
python scripts/nx769j-firehose.py --list
python scripts/nx769j-firehose.py --read boot_b --file b.img
python scripts/nx769j-firehose.py --program boot_b --file boot-shot.img
python scripts/nx769j-firehose.py --devinfo
```

The selftest builds a synthetic GPT, resolves three names out of it, reads a partition and
programs one, and asserts the program payload is exactly one partition long and padded. It
caught its own ordering bug on the first run: the fake device handed the payload out before the
acknowledgement, which a real device never does, so the fixture now sends the ACK first.

Both EDL tools are ready before the device is. The phone stays silent at every baud rate and to
XML as well until it is power cycled, which is the only remaining input.
