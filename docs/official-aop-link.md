# NX769J AOP channel handoff

The D94AP RAM image can resume the AOP channel after both ADSP images pass
[private staging](official-adsp-loading.md). Set `nx769j-aop-link=1` together
with `nx769j-adsp-stage=1`. Omit the link argument for a read-only survey.
The driver leaves ADSP power, PAS, the charger and both mailboxes untouched.

## Firmware evidence

The board extractor found `GlinkDxe` in both `uefi.img` files. REA CLI
`inspect-pe-resources` identified the PE inputs. A separate raw section walk
and Capstone disassembly supplied the offset and instruction evidence below.
All offsets here are file offsets.

| Source | REA evidence | GlinkDxe raw `.text` SHA-256 |
| --- | --- | --- |
| Official 9008 | `ev_5a238e5ea944230ead0d8aa424fe485f191fd174b551d176f6f746af9a1c3912` | `54a2dd1bb5a97a3f87564fd56ff4a5877fb116ffa06e08de80a4ab4ffab8eec3` |
| HyperOS4 | `ev_1bbc1d5a2bd023efe036dd03b8dbe414f39dfef1043422e18e359619137f806c` | `cec901aa38c08dd205b67a74321dd44339c5dd192c187c2442e44eb9bf298a58` |

Both modules check `0x4d41494c` at `0x793c`. They store local and remote
pointers at `0x8110..0x8120` using descriptor offsets `0x24` and `0x0c`.
The stores at `0x72d8` and `0x7428` select DOWN and UP at local offset 8.
The `aop_apps` string moved from `0xbab3` to `0xbad1`.

Both `aop.img` files are ELF32 RISC-V with compressed instructions. The
initializer at `0x15a6` addresses a table of 40-byte records. Its pointers
use the AOP view of this segment. Subtract `0x081ff000` to recover the
file offsets of `apps` and `aop_apps` in these builds.

| AOP.HO.5.0-00557-LANAI_E-1 version | Table | Image SHA-256 |
| --- | --- | --- |
| 46586.5 | `0x11e78` | `d9a127d02516dd697bd34c61fb51ad6971e6ec0797e0c8baecf505674240b93f` |
| 46586.6 | `0x11e90` | `c1b3912a0caa351da62b22f355baa159c0782f3ed1abef6d0cc05b0499a0afdf` |

The code at `[0x163e,0x16dc)` has SHA-256
`768156ad340f99c20347c507f6119418397dc18ebb279b4938f430023f3036ec`
in both images. It sets version 1, features 0, initializes the two AP
channel words to `0xffff0000`, then publishes the magic last. The first
record gives 1024 total bytes and 104 AOP bytes. The AOP box starts at
`0xc0`. Aligning its end to eight bytes gives AP offset `0x128` with
728 bytes left. The AP channel request at `0x2c` and its ACK at `0x30`
are compared at `0x1312..0x1318`. The AOP can store the ACK at `0x1328`.

Use the [AP route](official-adsp-loading.md) from the Android handoff.
The AOP-side table has client 8 and local address `0x01300000`. XNU sends
client 0 signal 0 at `0x0040600c` and accesses the descriptor at `0x0c300000`.
The mailbox offsets and UP/DOWN values agree with Linux `qcom_aoss.c` and
Houji `QcomQmp.c` at `99beb10`. The IPCC send layout agrees with Linux
`qcom-ipcc.c`. To repeat the table and code checks, set `NX769J_FIRMWARE`
to the directory containing `Official` and `HyperOS4`, then run
`python -m unittest discover -s scripts -p test_nx769j_adsp.py`.

## One open attempt

The UFS worker publishes a completion bit after releasing the private
buffers. The SMP worker first checks the route and inherited descriptor.
It requires both links and the AOP channel up with their ACKs, empty
mailboxes, a matching GLINK descriptor and an unused TX FIFO. It checks the
layout again after mapping IPCC. A fresh request changes only the AP channel
word and sends one doorbell. The deadline is 100 ms with at most 128 polls.
A timeout leaves the channel alone in case the peer replies late. No message,
load-state vote, receive ACK or interrupt clear follows.

`ADSP aoss` reports both length words and the raw AP channel pair.
`ADSP smp2p` reports a separate read-only walk of the full private partition.
`unique=1` means that the empty SMP2P edge and its bounds passed the walk.
A live allocator still needs the hardware lock and a fresh layout check.

| `ADSP qmp result` | Interpretation |
| --- | --- |
| 0 | AOP acknowledged this request |
| 1 | An open channel was inherited |
| 2 | Precondition or descriptor mismatch |
| 3 | Link, ownership or readback changed |
| 4 | Deadline or poll limit reached |
| 5 | IPCC mapping failed |

`blocked` reports a failed route, changed SMEM inventory or missing verified
pair. Even a confirmed ACK leaves DSP authentication, launch and battery
service registration outstanding.

## RAM35 device result

[Run 35](EARLY-CDC.md#d94ap-ram-run-35) confirmed the two box sizes,
features 0 and the initial pair `ffff0000,ffff0000`. At 38.549706 seconds
the AP observed `result=0 after=ffff,ffff up=0xff kicks=1 polls=2 pending=0,0`.
This establishes a live AOP ACK. The DSP remained unsubmitted.
