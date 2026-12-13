# NX769J SM8650 bring-up on December 13, 2026

These runs used iOS 16.5 (20F66), XNU 8796.101.5 and RAM Data
(`data-persist=0`). The test menu kept the Android entry. The checked-in
OwnerData menu selects a different storage mode. Do not substitute it for
the RAM Data test. Only the existing `boot_a` was backed up, written and
read back. The repeat boot used a fresh readback and reset without a write.

## Build and image checks

The macOS QEMU guest ran the UniXNU `defconfig`, `status`, `tree` and
`build kernel` steps with the 20F66 kernelcache. Xcode supplied Apple Clang
21.0.0. The guest ran `xcrun strip -S` on the linked kernel, repeated the
board prelink with that input and packaged the signed Quartz products.
The Windows host assembled the boot image, checked its hash footer and ran
`scripts/test_power_on_image.py` with the Android handoff DTB. WSL LLVM
built the AArch64 diagnostic fixtures for this test. The test covers the
boot handoff. The hardware results below come from USB captures.

| Artifact | SHA-256 |
| --- | --- |
| Compact kernel in all three images | `5c1960369625a77be3e095a96525f748eaf160cc2549c29c812e6245d5ea01fa` |
| SPI-only boot | `c73cca316dbc439dc4e1f05e80022e41e5cf33435d5345f623dfe1766f7a3ca4` |
| Self-IPI boot | `83ea84e83970810e68acafbf090ec8118b4ad6060a513e51a06b55df7c47e9eb` |
| Self-IPI with SpringBoard | `50ad50182b5dec09ccdaee5b47f28613db6a3f4084caba292f0488274ea494f7` |
| Four-client addon | `5d514a7e2cd59df16ea9d3f540a0a79f571f93dff03641be8bf004968c5486a2` |
| Unchanged trust cache | `4adaa972560d89474224075e158179b874d2e12df4ce33df5bb85a73217b6a81` |

## CPU and watchdog control

With `smp=1 armcpu-spi-ipi=1`, all seven secondary CPUs reached ArmCpu
step 7 and all timers advanced. The eight received-IPI counters stayed at
zero. Only the FAT menu changed for the second image. Adding
`armcpu-self-ipi=1` produced seven distinct 15-second readings with growth
on every core. This follows the startup setting in Kizashi3/UniXNU-houji.

| IPI sample | CPU0 | CPU1 | CPU2 | CPU3 | CPU4 | CPU5 | CPU6 | CPU7 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| First | 2783 | 2110 | 2397 | 2364 | 2232 | 2404 | 2175 | 1984 |
| Last | 89491 | 74032 | 81572 | 71385 | 60371 | 44829 | 35853 | 34927 |

On macOS the [CPU fixtures](../package/cpu/README.md) passed the SMP,
TSENS and eight DVFS scenarios. These include missing sensors, a failed
secondary and a fixed vote after late startup. The hardware ran the governor
with `nx769j-tsens=1`, which only proposes caps. CPU peaks reached 96.1 C
and the GPU reached 55.8 C. Check the applied limits separately before a
long run. Scheduler affinity and sleep remain unverified.

With the CDC port open and FEED stopped, the interval from the final ACK
to USB 05c6:9008 was 15.443 s during early boot and 15.585 s after reaching
userland. Neither run sent an EDL request. This exercises an expired lease
while the watchdog can run. A stalled kernel and the earlier ZTE MemoryDump
Mode incidents remain open.

## GPU, display and input

Adding SpringBoard to `vktest,mtltest,backboardd` changed only the client
list and manifest in the addon. All six packaged product files matched.
The two trials below used the same boot image. The first host capture
failed to start the screenshot because its digest was passed as text. USB
returned to 9008. The repeat passed the digest as ASCII bytes, checked the
CRC and binding of the screenshot to the console and requested EDL over CDC.

| Native submissions / retirements / drops | First boot | Repeat including verified sidecar |
| --- | --- | --- |
| SpringBoard | 1/1/0 (PID 26, fence 1265) | 1/1/0 (PID 26, fence 1348) |
| backboardd | 0/0/0 | 0/0/0 |
| vktest | 40/40/0 | 56/56/0 |
| mtltest | 1450/1450/0 | 2030/2030/0 |

Both captures show `IOUC AGXDeviceUserClient failed MACF` for backboardd.
The driver returned a client before IOKit denied the open. The repeat
completed 15 probe rounds through QuartzCore. The verified 1116 by 2480
RGB frame shows the home screen. The board still copies surfaces to the
GOP framebuffer on the CPU. A retired job alone cannot identify the
producer of a displayed surface or demonstrate sustained GPU composition.

The Goodix controller reported `BERLIN patch 9916R`. The HID queue recorded
nine finger down/up pairs on the first boot and seven on the repeat. The
last repeat console sample reported 239 frames, 215 contacts, seven downs,
zero bad packets and zero resets. Check coordinates and visible response
with a controlled gesture. The volume-up injection does not exercise the
physical keys. The battery scan found no consistent voltage pairs among
180 mapped peripherals.

## Replay

The paths below are relative to the private `out/cdc-wd-20261213/` directory.
Raw captures, screenshots and images stay outside Git.

| Console | SHA-256 |
| --- | --- |
| `houji-irq/auto/boot.cdc` | `ae37f28a2a4120084db8754154966694f681a9967880051aaa422e2d93b09fb4` |
| `houji-irq-selfipi/boot.cdc` | `945eb983760efc6a61af937ac3c7b334228a313296873c4887199826c24a2831` |
| `springboard-v1-hw/boot.cdc` | `5d630b76fe4814455d9c9cb00547cc0a956c6f6bf1ce589b4d35dd7a93f74943` |
| `springboard-v1-replay/boot.cdc` | `3ed21a558a03912a930255fdcdaa1729f4d024565ff7c694d03a660854f83560` |

```sh
run=out/cdc-wd-20261213/springboard-v1-replay
python3 scripts/nx769j-milestone.py "$run/boot.cdc" --sidecar "$run/screen.cdcshot"
```
