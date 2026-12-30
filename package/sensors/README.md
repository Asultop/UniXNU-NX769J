# NX769J sensor client

[Nx769jSsc](Nx769jSsc.h) implements one Qualcomm Sensor Subsystem (SSC)
session per sensor. It exchanges QMI datagrams with a caller-supplied
transport. The [Resident driver plan](../drivers/modules.json) defers
`sensors` with dependencies on `adsp` and `power`. The isolated archive
has no live transport, HID publisher or iOS motion service.

The 24A446 captures for `r367-fork` and `r368-table` both report
`votes_owned=0 submitted=0` during the ADSP survey. Q6 preparation ended
with `verified=1 release=1 submitted=0`. Both builds used UniXNU
`44ed3bf2`. Their kernel SHA-256 prefixes are `8d174938642c` and
`f63ceccf4b17` respectively. Neither capture establishes a running
sensor service or a sample.

## Android route

The [builder](../../scripts/build-nx769j-sensors.py) checks the saved
December 15, 2026 `android.dtb` and `peripherals.txt` against their SHA-256
pins when given `--android`. The device tree places
`/soc/remoteproc-adsp@03000000/glink-edge/qcom,adsp_qrtr` on the
`lpass` SMEM edge. The GLINK channel is `IPCRTR`, QRTR network ID is
2 and `qcom,no-wake-svc` is 400. Its receive intents are 5 × 2048,
3 × 8192 and 2 × 17408 bytes. Service 400 is `SNS_CLIENT_SVC`.
Discover its current QRTR node and port from the service announcement.

| Android type | Android handle | SSC lookup | Expected model | Output |
| --- | --- | --- | --- | --- |
| Accelerometer | `0x0b` | `accel` | `lsm6dso` | Three axes in m/s² × 1000 |
| Gyroscope | `0x29` | `gyro` | `lsm6dso` | Three axes in rad/s × 1000 |
| Magnetic field | `0x15` | `mag` | `ak0991x` | Three axes in µT × 1000 |
| Ambient light | `0x33` | `ambient_light` | `stk_stk3a7x` | Lux × 1000 |
| Proximity | `0x52` | `proximity` | `stk_stk3a7x` | Far 0 or near 1 |

The Android handles identify entries in that inventory only. Each SSC
session looks up its default sensor UID and checks the reported model,
availability and stream attributes. Android lists proximity as wakeup.
This client requests no-wakeup delivery for all five sensors, consistent
with the saved service policy. Suspend delivery remains untested.

## Transport still required

1. Obtain a same-boot [ADSP handoff](../../docs/NX769J-ADSP-RESIDENT.md)
   or complete the [cold launch](../battery/adsp/BatteryReadiness.md)
   with a live owner for power votes, firmware memory and supply checks.
   The Resident Q6 grant currently covers preparation only. Cold startup
   needs an accepted PAS 1 launch and a fresh Ready transition on inbound
   SMP2P item 443. The AP owns outbound item 429.
2. Use one serialized owner for the entire edge. Verify the descriptor
   in SMEM item 478, TX FIFO 479 and peer RX FIFO 480. IPCC client 3
   uses signal 2 for SMP2P and signal 0 for GLINK. The existing
   [battery adapter](../../docs/official-glink-adapter.md) owns the
   edge exclusively and serves `PMIC_RTR_ADSP_APPS`. A shared dispatcher
   must route that channel and `IPCRTR` separately before concurrent use.
   Never attach a second FIFO reader or reuse the PMIC packet limit.
3. Negotiate GLINK intents and reassemble QRTR traffic. Pass one complete
   QMI datagram without QRTR headers or padding to `receive`. Reserve an
   exclusive AP port per client. Bind the live ADSP generation, service,
   remote node and port, and local port in `Owner::endpoint`. Revoke the
   lease on service departure, edge reset or loss of ownership. The
   transport must isolate delayed replies from any new session.

## Session contract

Keep `Client` and `Batch` off the kernel stack. Serialize all calls. The
owner verifies the lease in `live` and copies outgoing packets synchronously
in `send`. Neither callback may reenter the client.

1. Call `open` once with a fresh owner. Use a monotonic millisecond clock
   for ingress and `check`, including while waiting for traffic. Each
   pending request expires at 5000 ms. Lookup and attributes each need
   both a response and a matching indication in either order.
2. At `Ready`, inspect `attributes()`. For continuous streams, pass an
   advertised rate in millihertz to `enable`. For on-change light or
   proximity, pass zero. Wait for the enable response before consuming
   samples. Once bound, an explicit foreign client ID cannot acknowledge
   or fail a request, even when the transaction number matches.
3. Consume only the first `Batch::count` samples after successful receipt.
   A batch holds up to 64 events. Failed decoding returns zero samples.
   Ticks retain the SSC timebase and increase strictly across samples.
   Verify tick conversion, axis directions, units and calibration on
   NX769J before exposing data to iOS.
4. Call `stop` and continue processing responses through `Closed`. A stop
   during enable waits for its response before issuing disable. A failed
   send, timeout or revoked lease can leave `mayBeStreaming()` true.
   Retain the binding for recovery until the owner establishes remote
   teardown. Create a new client for the next session.

## Offline checks

Run from the board checkout in WSL with the local NX789J Git checkout
at `3rds/nx789j-hakios-ios26`. The builder reads the two
`patches/xnu-12377/added/bsd/dev/redwood_sensors` source files at
`2399474bf91ca7bde0b535b628e609440dfd3cf6` and verifies their digests.
It stages the MPL-2.0 wire codec and integer conversions, selects
no-wakeup delivery and rejects reports that exceed the event limit.

```sh
PATH="/usr/bin:/bin:$PATH" python3 -B scripts/test_nx769j_sensors.py -v
PATH="/usr/bin:/bin:$PATH" NX769J_DRIVER_SANITIZERS=1 \
    python3 -B scripts/test_nx769j_sensors.py -v
```

The [synthetic peer](tests/Ssc.cpp) covers ten complete sessions,
77 truncated packet lengths, a 64-event batch, rejection of the 65th
event, foreign error responses during discovery and disable, and
retention after a failed disable. The normal and sanitized runs both
passed two tests.

For the isolated archive, use a prepared 24A446 tree containing the
`kern_exec.o.json` and `IOPlatformExpert.cpo.json` compile records.
The output directory must be new.

```sh
export PATH="/opt/unixnu-linux/CommandLineTools/usr/bin:/opt/unixnu-linux/llvm/bin:/usr/bin:$PATH"
export UNIXNU_XNU_ARCH=arm64e UNIXNU_IOS_VERSION=27.0
tree="$HOME/unixnu-out/upstream-fed8ee0a/resident/nx769j/ios-27.0.1-24A446/nx769j_ios27_resident/tree"
android=/mnt/d/Unixnu-build/out/ios27/android-live-20261215
work=$(mktemp -d)
python3 -B scripts/build-nx769j-sensors.py --tree "$tree" --android "$android" --out "$work/ssc"
llvm-ar t "$work/ssc/libNX769JSsc.a"
cat "$work/ssc/sensors.json"
```

The arm64e build checked both objects for iOS 27.0 and scanned their
disassembly for floating-point and vector instructions. The archive
contains `redwood_sensors.o` and `Nx769jSsc.o`. Its receipt records the
input and output hashes, the inventory and `hardware: false`. Device
acceptance still needs live service discovery, fresh samples from all
five sensors, confirmed disable and clean restart on a new generation.
