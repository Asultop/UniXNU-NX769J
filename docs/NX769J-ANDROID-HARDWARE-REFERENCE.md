# NX769J Android hardware reference

**15 December 2026, UTC+8.** The Android survey ran from 05:25 to 05:59.
A separate [slot A check](#slot-a-image-identities) followed at 06:23.
One RedMagic NX769J ran HyperOS4. Root ADB provided this reference for the
[iOS 27.0.1 24A446 board](../board.toml) at `f1d326f84bafa97a93726d050450e6a9e3dc3770`
(D94AP, XNU 12377.121.6, ARM64e). All runtime results below belong to Android
unless a UniXNU run is named. No UniXNU verification level changes here.

**Recovery and backup warning.** Slot A contains the RAM40 power-on image
and the dedicated UniXNU recovery menu. The original TWRP backup still
matches the local `recovery.img`. Two [RAM40 host copies](#ram40-archive-warning)
have zero-filled tails. The live boot partition matches the original build.

## What matters for bring-up

| Decision | Evidence on this phone | Implication for UniXNU |
| --- | --- | --- |
| Identify the board from the live FDT | Android reports `houji`. Magic9, Goodix 9916R, the fan and shoulder controllers bind to NX769J hardware. | Use HyperOS4 overlay 15 or Official overlay 16 with their respective inputs. Resolve phandles per tree. |
| Keep battery readings independent | Both BCL current zones returned 93 in all 98 rows. Battery current varied from 1,405 to 2,867 mA. The pack to BCL voltage ratio was about two. | Keep BCL for voltage protection. Establish fresh pack telemetry through ADSP, GLINK and Battmgr. |
| Treat the charge module's stop message as intent | Its timer fired. The kernel selected thermal level zero and logged an FCC parameter of 16,000,000 µA. Both enable flags stayed set in follow-up reads. | Do not infer charger shutdown from the script, a full icon, or a zero USB current sample. |
| Separate GPU power, firmware and rendering | Android uses Adreno750v2 and HFI. GMU and AQE match the board cache. SQE and ZAP differ. | The 24A446 preparation path consumes only GMU. RAM39 stopped before CX admission. A CPU framebuffer swap cannot establish acceleration. |
| Preserve this unit's partition geometry | `boot_a` and `vendor_boot_a` are each 96 MiB. `unixnu` is 32 GiB next to `userdata`. | Derive bounds from this unit's block devices. A recovery build variable does not establish free space. |

[Reference inputs](#reference-inputs) · [Power](#power-and-charging) ·
[ADSP](#adsp-and-pmic-transport) · [SCENE](#scene-and-bakasu) ·
[CPU](#cpu-and-memory) · [GPU](#gpu-and-thermal-policy) ·
[Peripherals](#display-input-and-peripherals) · [Storage](#ufs-and-partitions) ·
[Interrupts](#interrupt-deltas) · [UniXNU checkpoints](#unixnu-checkpoints) ·
[Evidence](#evidence-and-reproduction)

## Reference inputs

The session used wireless ADB with UID 0, context `u:r:ksu:s0`, and SELinux
Enforcing. `sys.boot_completed=1` and `_a` were present at the first identity
check and the last read. Follow-up reads checked the live FDT against the
original bytes. The survey read device state without rebooting, switching
slots, writing partitions, changing frequencies or modules, enabling tracing
or controlling the charger. Reading live drivers can cause work and interrupts.

| Field | Observed value |
| --- | --- |
| Product properties | `houji`, vendor `houji`, model `23127PN0CC`, OS4.0 |
| Android / vendor | 17 SDK 37 / 14 SDK 34 |
| Kernel / clocksource | `6.1.118-Tango-Dragon-AsulTop-1.1.4` aarch64 / `arch_sys_counter` |
| Silicon | SM8650, Pineapple MTP, SoC ID 557, revision 2.0, platform version 65536 |
| Boot | DTB 2, DTBO 15, `1d84000.ufshc`, CPUs 0–7 online |
| Census | 424 loaded modules, 752 bound device rows, 107 regulators, 99 thermal zones, 74 cooling devices |
| Live FDT | 854,803 bytes, 4,907 nodes, 23,310 properties, SHA-256 `3665d7f18758282d8d3d14aa2665b1530059458f821d29e4ac8926a30b541368` |

### Firmware selection

Both `dtbo.img` files have 26 entries. Matching `model`, `compatible`,
`qcom,msm-id` and `qcom,board-id` to the running tree selected the MTP v2
entry in each. The SoC tuples are `0x22d 0x20000 0x241 0x20000`, board `8 0`.
The alternate entry in each pair has revision `0x10000`.

| Input | Image bytes | Index | Offset | Entry bytes | Entry SHA-256 |
| --- | ---: | ---: | --- | ---: | --- |
| Official 9008 | 8,388,608 | 16 | `0x310c8a` | 549,771 | `6e9e1f04fae4c28a6c3993fd96052a5ab06a5ba709f9ef5930ff5d24c9b2bc7c` |
| HyperOS4 | 25,165,824 | 15 | `0x28a90f` | 549,985 | `d1dbafb0abd8e0b4197006f91bae38f7c5cff038fbbbfb025e3b22b4a5207cd9` |

The saved `out/menu-hardware-20261211-175320/android-abl.dtb` agreed on every
property at common paths. The hypervisor resource manager RPC node moved and
its `reg` changed. Keep the boot-specific value. The live FDT passed
[`check_handoff()`](../scripts/nx769j_adsp.py). See the
[stock tree analysis](official-board-hardware.md) for overlay construction.

### Three additional NX769J references

| Input | Pinned revision | Useful coverage |
| --- | --- | --- |
| [Device.dts](https://gist.githubusercontent.com/vengestone-dragoon/43e2d2f0579cd7eb2b7872143048cc2c/raw/fbfc7b32306b14c4d5e41c22f0bc7bf5b8f7ab80/Device.dts) | `fbfc7b32306b14c4d5e41c22f0bc7bf5b8f7ab80` | Flattened Pineapple MTP v2 hardware description. Source SHA-256 `e676922478b146878ef38c48d2e09390600160f497eedb532e5962c75993797b`. |
| [BotchedRPR/NX769J-Kernel](https://github.com/BotchedRPR/NX769J-Kernel/tree/796bfdd9254f2b273235bbdac9f4c1f46caee00a) | `796bfdd9254f2b273235bbdac9f4c1f46caee00a` | `msm-kernel` is 6.1.25. The README warns about generated overlays. Cross-check driver behavior against the 6.1.118 phone. The driver tree lacks the Gen7 KGSL scheduler used here. |
| [azzzddddd Android-15 recovery](https://github.com/azzzddddd/recovery_device_tree_NX769J/tree/20553b740e6fb94d21f591030fbb4a82a6228aa3) | `20553b740e6fb94d21f591030fbb4a82a6228aa3` | TWRP build configuration, fstab, modules and peripheral firmware. No standalone `.dts`, `.dtsi`, `.dtb` or `.dtbo` file in the tracked tree. |

The two Git checkouts under `3rds/` are sparse. The kernel subset contains
67 files checked against Git blob IDs. All driver paths below are relative to
`msm-kernel/drivers/` in that revision. The recovery subset includes the
configuration, both `modules.load` lists and selected prebuilts.

### Device.dts comparison

DTC 1.7.0 compiled the 1,319,105-byte source to 853,321 bytes with 4,907
nodes and 23,309 properties. Its ADSP handoff check passed. Of 4,906 common
paths, 21,014 properties matched byte for byte. Of 2,287 differences, 1,337
renumbered phandles and 937 changed references resolved to the same provider
paths and arguments. The comparison decoded known links, including supplies,
clocks, DMA, pinctrl, interconnects, IOMMUs, interrupts and mailboxes. It also
checked 877 byte-identical reference properties. Each tree contained one
unique hypervisor RPC path. The remaining 13 properties are below.

| Node or property | Public DTS | Live HyperOS4 | Count |
| --- | --- | --- | ---: |
| `/chosen` | Different boot arguments and initrd bounds | Use the current handoff | 3 |
| `/ddr-regions` region1 and region2, `/memory/reg` | Region sizes sum to 12 GiB | Region sizes sum to 16 GiB. Use the live ranges and reservations. | 3 |
| `csiphy2@ace8000` first compatible | `qcom,csiphy-v2.2.0` | `qcom,csiphy-v2.2.0_gn5_wifi` | 1 |
| Video MVS0 and MVS1 `parent-supply` | Both point directly to the MMCX voter | MVS0C at `0xaaf804c` and MVS1C at `0xaaf8078` are intermediate parents | 2 |
| `i2c@a98000` with `rtc6226` child | `ok` | `disabled` | 1 |
| `pm8010m_l7` initial and minimum voltage | 2,960,000 µV | 2,800,000 µV. Consumers include camera actuator0 and OIS0. | 2 |
| Sound `qcom,msm-mbhc-hs-mic-max-threshold-mv` | Absent | 2,700 mV | 1 |

The DDR region sums describe the layout. The sum of `/memory/reg` extents
is 12,112,764,928 bytes in the public tree and 16,384,663,552 on this unit.
The two video domain changes concern video codecs. No matching change appeared
in the KGSL or GMU supply graph. Do not substitute the public tree wholesale.

### Driver and firmware provenance

All 16 sampled `/vendor/lib/modules` files matched the HyperOS4
`vendor_dlkm_a` extracts by SHA-256. A separate streaming read of
`super.img.zst` located `vendor_a` at `0x179400000`, length `0x57e61000`.
The EROFS contents matched the live hashes for GMU, SQE, AQE, ZAP, the ZAP
backup, both Goodix files and `thermal-engine.conf` (8/8). Full-file checks
identify files available to load. The exact runtime selection still depends
on the loader and any firmware already resident on the controller.

The recovery copy of each sampled module has the same `.text` and GNU build
ID as the corresponding HyperOS4 file. Only five match as entire files. For
the other eleven, `.BTF` is the only differing file-backed named ELF section
in this comparison. The match supports code analysis. It does not establish
that swapping module files across builds is safe.

| Comparison with recovery | Module basenames, without `.ko` |
| --- | --- |
| Whole file matches | `msm_kgsl`, `msm_drm`, `aw882xx_dlkm`, `wcd939x_dlkm`, `qca_cld3_kiwi_v2` |
| `.BTF` differs | `qcom_q6v5_pas`, `qcom_q6v5`, `qcom_glink_smem`, `qcom_glink`, `pmic_glink`, `qti_battery_charger`, `charger_policy_service`, `smp2p`, `zte_tpd`, `soc_fan`, `aw9620x` |

Both recovery copies of `modules.load` have Git blob ID
`493bfbfea9c702ad0bfce09491b49fc0ae70943f`. The list includes SMP2P, PMIC
GLINK, Q6, the ZTE charger policy, `zte_tpd`, fan, AW9620X and KGSL. Repeated
ADSP loader entries and driver probe dependencies prevent using line order
as a boot timeline. Of seven peripheral firmware files, both AW9620X firmware
and register pairs and `haptic_ram.bin` match. The AW22XXX LED firmware and
Goodix firmware differ. Keep the phone's Goodix configuration with its own
firmware family.

### Recovery dependencies

The [Android-15 board configuration](https://github.com/azzzddddd/recovery_device_tree_NX769J/blob/20553b740e6fb94d21f591030fbb4a82a6228aa3/BoardConfig.mk#L166-L168)
requests `adsp_loader_dlkm.ko` and `qti_battery_charger.ko` and allows six
seconds for battery sysfs. The [charger fstab](https://github.com/azzzddddd/recovery_device_tree_NX769J/blob/20553b740e6fb94d21f591030fbb4a82a6228aa3/recovery/root/vendor/etc/charger_fw_fstab.qti#L33)
selects the current slot's `modem` partition for the read-only firmware
mount. This agrees with the [Android mount](#ufs-and-partitions). The wait
is a recovery setting. No DSP start latency was measured.

The [load list](https://github.com/azzzddddd/recovery_device_tree_NX769J/blob/20553b740e6fb94d21f591030fbb4a82a6228aa3/prebuilt/NX769J/vendor/lib/modules/1.1/modules.load)
has 402 lines and 271 distinct module names. After removing `.ko` and
mapping hyphens to underscores, 269 appeared among Android's 424 loaded
modules. Only `ipclite_test` and `llcc_perfmon` were absent. The `prebuilt/NX769J`
and `recovery/root` directories have identical Git blobs for `modules.load`,
`modules.dep` and all 23 sampled driver and firmware files.

The [dependency list](https://github.com/azzzddddd/recovery_device_tree_NX769J/blob/20553b740e6fb94d21f591030fbb4a82a6228aa3/prebuilt/NX769J/vendor/lib/modules/1.1/modules.dep)
covers the same 271 names. Android loaded every dependency listed for the
following rows. The list includes transitive dependencies. Use it to find
related services. Runtime readiness still requires a response from each peer.

| Recovery module | Listed dependencies | Selected names to check |
| --- | ---: | --- |
| `qcom_q6v5_pas` | 9 | `qcom_q6v5`, `qcom_sysmon`, `qcom_glink_smem` |
| `adsp_loader_dlkm` | 11 | `spf_core_dlkm`, `gpr_dlkm`, `q6_notifier_dlkm`, `q6_pdr_dlkm` |
| `pmic_glink` | 6 | `pdr_interface`, `qmi_helpers`, `qcom_glink_smem` |
| `qti_battery_charger` | 10 | `pmic_glink`, `panel_event_notifier`, `zte_power_supply`, `zte_misc` |
| `charger_policy_service` | 2 | `zte_power_supply`, `zte_misc` |
| `zte_tpd` | 1 | `panel_event_notifier` |
| `msm_kgsl` | 6 | `msm_hw_fence`, `msm_performance`, `llcc-qcom` |

## Power and charging

### Three sampling windows

The three windows cover **98 complete rows** over 456.26 seconds of sampled
time, with gaps between windows. Times are seconds since boot. The sampler
read fields sequentially. A row took 0.48–1.51 seconds, so small differences
between signals cannot establish causal order. The display was on, USB was
online, PD PPS was selected and ADSP reported `running` in every row.

| Window | Rows | Uptime in seconds | Elapsed | Charge | Battery mV | Battery mA | Battery °C | USB V | USB mA | BCL mV | Median pack / BCL |
| --- | ---: | --- | ---: | --- | --- | --- | --- | --- | --- | --- | ---: |
| A | 36 | 1365.15–1508.19 | 143.04 s | 68–72% | 8242–8457 | 1417–2501 | 43.8–44.2 | 16.531–16.995 | 0 | 4085–4235 | 2.00943 |
| B | 30 | 1732.39–1857.86 | 125.47 s | 77–80% | 8354–8479 | 1405–1819 | 44.2–44.5 | 16.738–17.009 | 0 | 4135–4235 | 2.01027 |
| C | 32 | 2207.99–2395.74 | 187.75 s | 95–100% | 8846–8922 | 2264–2867 | 43.0–43.3 | 8.618–17.908 | 0 or 2719–2806 | 4384–4434 | 2.00880 |

The battery driver's `power_now` ranges were 11.72–21.07 W, 11.74–15.41 W
and 20.16–25.54 W. `input_current_limit` was 8,000,000 µA throughout.
The first 73 USB current readings were zero while the battery reported
charging. The remaining 25 were positive. No external meter was used.
Neither the 100 W capability in the ADSP log nor the 8 A input limit
measures delivered power.

| Event | Observation |
| --- | --- |
| C7, 2244.23 s | 97%, 17.906 V, USB 0 A, battery 2.864 A |
| C8, 2250.43 s | 97%, 8.629 V, USB 2.803 A, battery 2.629 A. The selected protocol remained PD PPS. |
| C20, 2323.02 s | First sampled 100%, still `Charging`, battery 2.295 A. All 13 full-percentage rows in C reported `Charging`. |
| C22, 2334.72 s | First `fan_enable=0` in C. The displayed speed level remained 5. |
| C32, 2395.10 s | 100%, 8.889 V pack, battery 2.264 A, skin 47.100 °C, GPU ceiling 770 MHz |

ADSP charger detection changed from 18,080 to 9,000 mV between kernel log
timestamps 2241.566590 and 2241.848760. Sysfs first showed the lower voltage
at C8. The clocks, refresh periods and serial reads limit timing precision.

### Full indication and the hypercharging script

`hypercharging` 2.0 recorded its timer start at 05:41:05 and a stop message
at 05:43:05. The 120-second difference matches `FULL_CHARGE_STOP_DELAY`.
The script logs the event after calling its stop routine. It does not test
for physical cessation of current before printing the message.

| Local time | Status | Battery mV / mA | USB mV / mA | Charge control level | Enable / battery enable / USB suspend |
| --- | --- | --- | --- | ---: | --- |
| 05:45:34 | Full | 8914 / 1723 | 8727 / 2125 | 0 | 1 / 1 / 0 |
| 05:48:12 | Full | 8787 / 790 | 8846 / 975 | 0 | 1 / 1 / 0 |
| 05:54:09 | Full | 8853 / 789 | 8859 / 941 | 0 | 1 / 1 / 0 |
| 05:57:20 | Full | 8892 / 789 | 8858 / 966 | 0 | 1 / 1 / 0 |

**The module and the ZTE driver interpret level zero differently.**

1. The script's `detect_charge_limit_style()` picks zero as its block value
   when `charge_control_limit_max` exceeds 10. This phone reports 40. Its
   `stop_charging()` path also tries suspend or throttle nodes. The checked
   `power_supply` suspend paths and `battery/parallel_disable` were absent.
   The vendor enable flags reside under `/sys/class/qcom-battery/`.
2. In [qti_battery_charger.c](https://github.com/BotchedRPR/NX769J-Kernel/blob/796bfdd9254f2b273235bbdac9f4c1f46caee00a/msm-kernel/drivers/power/supply/qti_battery_charger.c#L1892-L1945),
   level zero uses the normal fast charge current (FCC) entry. Positive
   indices add ten when the screen is on and the level count is at least
   twenty. The matched module's `battery_psy_set_charge_current` at
   `.text+0x2c10` selects the same index at `0x2c58–0x2c9c`. The FDT has
   40 mitigation entries. The source also has charger-specific table
   overrides, so the FDT alone cannot establish every active FCC value.
3. At 05:57:20 the kernel ring contained 285 records of the level calculation
   with `levelcount=40,screenon=1,level=0,calc_level=0,fcc=16000000` and 285
   matching setter log lines. This is the selected **limit parameter** in
   µA before any further restrictions. Battery current read 789,000 µA in
   that snapshot. The log does not identify the writer or prove a successful
   charger transaction. Other thermal and charger controls can still act.
4. The script's separate `apply_current()` lists 17 nodes. Only
   `power_supply/usb/current_max` existed. The live kernel enum assigns
   `CURRENT_MAX=16` and `INPUT_CURRENT_LIMIT=38`. In the matching module,
   `usb_prop_map` at `.rodata+0x2d0` maps these to USB slots 4 and 5.
   `usb_psy_prop_is_writeable` at `.text+0x2a58` and the setter at `0x2a10`
   accept property 38 for `usb_psy_set_icl` at `0x2a1c`. The setter can
   return success for a mapped property without applying an input limit.
   File permissions alone cannot prove that a hardware control took effect.

The script's temperature log switched between `WARM` and `WARM_HIGH` around
43.9 °C. Its corresponding requests are 3,150,000 and 2,650,000 µA. The
samples do not establish that these requests reached the charger. The
observations support checking the stop logic independently. They do not
prove overcharging, a specific current path, or that all module functions
are ineffective. No charger or module setting was changed for this test.

### BCL and fuel gauge boundaries

- `thermal_zone3` is `vbat`. It reports mV with trips at 2790, 2600 and
  2300 mV. The pack-to-BCL ratios support two voltage scales. Keep the
  measured values separate and avoid inferring state of charge from BCL.
- `thermal_zone4` and `5` are the two PM8550B IBAT trips at 10,000 and
  11,500 mA with 200 mA hysteresis. Both read **93** in every sample and
  in the later full-state checks. All six BCL level IRQs had zero deltas.
- The [BCL source](https://github.com/BotchedRPR/NX769J-Kernel/blob/796bfdd9254f2b273235bbdac9f4c1f46caee00a/msm-kernel/drivers/thermal/qcom/bcl_pmic5.c#L330-L365)
  and [driver analysis](official-bcl-current.md) agree on SID7 register
  `0x4786`. Both zones share one signed byte. Android can return the last
  reading on a zero code. A fresh `+1` code can also yield 93 mA. Sysfs
  alone cannot distinguish the two cases. Treat missing samples as unknown.
- At 72%, Android reported `charge_full=2788000`, `charge_full_design=5500000`
  and `cycle_count=969`. At 05:57:20 the first two fields were `3628000`
  and `5500000` µAh. The changing full estimate makes a health percentage
  calculated from a single sample unreliable. Retain the units, timestamps
  and source of each measurement.

## ADSP and PMIC transport

| Component | Android observation or FDT contract |
| --- | --- |
| Remote processors | `remoteproc0` SPSS offline, `1` ADSP running, `2` MSS running, `3` CDSP running. ADSP uses `qcom_q6v5_pas`. |
| ADSP device | `0x03000000 + 0x10000`, `qcom,pineapple-adsp-pas`, XO, QMP and AOP signaling |
| Reserved ranges | ADSP `0x9df00000 + 0x4080000`, DTB `0x9de80000 + 0x80000`, SMEM `0x81d00000 + 0x200000`, command DB `0x81c60000 + 0x20000` |
| SMP2P | Local and remote PID 0 and 2, SMEM items 443 and 429, IPCC 3/2. Interrupt names include fatal, handover, ready and stop ACK. |
| GLINK | SMEM transport, IPCC 3/0, edge `adsp`, GLINK label `lpass`. RPMsg bound `PMIC_RTR_ADSP_APPS` and `PMIC_LOGS_ADSP_APPS`. |
| Service | `battmgr.jsn` identifies `msm/adsp/charger_pd`, QMI instance 74. `pmic_glink` serves the battery and USB driver. The `policy` supply uses `charger_policy_service`. |
| Proxy rails | `cx` maps to `pm_v6d_s4_level`, `mx` to `pm_v6d_l2_level`. Both had zero users and were disabled in the post-boot snapshot. |
| Bandwidth | `rproc_ddr` and `crypto_ddr` are separate clients. All 18 ADSP consumer rows in the interconnect summary had zero average and peak requests when read. |

The [Pineapple PAS driver](https://github.com/BotchedRPR/NX769J-Kernel/blob/796bfdd9254f2b273235bbdac9f4c1f46caee00a/msm-kernel/drivers/remoteproc/qcom_q6v5_pas.c#L1569-L1584)
selects PAS IDs 1 and `0x24` for ADSP and its DTB. `qcom_pas_handover()`
releases proxy regulators, clocks, domains and the remote processor's bus
vote. The crypto client has its own lifetime. An idle snapshot is consistent
with completed handover. It cannot supply the startup vote or establish
ownership of an inherited DRV2 command. Preserve the
[bandwidth ownership checks](official-adsp-bandwidth.md#ram40-drv2-reads-and-vote-ownership).

### Firmware and message checks

| File on `modem_a` | SHA-256 |
| --- | --- |
| `battmgr.jsn` | `be8c6fba330908e4683fb6282761cb08485a302d6a66e09721e102e342f27236` |
| `adsp.mdt` | `f6100269d899d42e1868d426328003de878c0d8704747fe3d6f446dd1eb2f944` |
| `adsp_dtb.mdt` | `29146fc0eacba1b5985461a2e9deb55a89e17cbfbee7d757719fca4e9bbfdd99` |

The three metadata hashes select HyperOS4 family 2 in
[Nx769jModemReader.h](../package/storage/Nx769jModemReader.h). The survey
checked 55 nonempty ADSP files and three DTB files. SHA-384 table entries
covered 54 + 2 files. Each terminal file matched its metadata tail separately.
ADSP program headers 25 and 55 have no file data. `PT_LOAD` totals are
24,231,064 bytes of data and 43,396,913 bytes of zero fill for ADSP, plus
56,464 bytes of DTB data. These checks establish file consistency. They do
not demonstrate DSP startup under XNU.

The driver's message owner `32778` equals `0x800a`. Its GET opcodes and
property numbers agree with the board's [Battmgr reader](../package/battery/adsp/Battmgr.h).
Battery GET `0x30` uses status 0, present 2, capacity 4, voltage 7, current 9,
temperature 12, counter 14, cycles 15, design 16 and full 17. USB GET `0x32`
uses online 0. These are protocol IDs. Linux property enum numbers belong to
a separate layer. Preserve signed current, voltage in µV, capacity in 0.01%
and temperature in 0.01 °C on the wire. Android exposes rounded values to
sysfs. A working XNU reader still needs a live peer, fresh responses and
valid return codes. See [battery sources](official-battery-sources.md).

## SCENE and BakaSU

The module directory scan returned 22 entries. Seventeen had no `disable`
marker. Five had one. A marker describes the installed configuration. A
running process, matching file hash or kernel readback provides separate
evidence about runtime effects. The following inventory covers the hardware
and performance policies relevant to this port. Other module metadata stays
in the private capture.

| Component | Installed version | Evidence |
| --- | --- | --- |
| SCENE module / app | R4 / 9.4.18 Alpha | Root working mode, online profile source, `scene-daemon` PID 7637, 19 threads at inspection |
| SceneX | 3.3.5 | App version observed. No separate policy owner established. |
| `hypercharging` | 2.0 | App process plus BusyBox PID 3154 running the module service. See the [stop timer](#full-indication-and-the-hypercharging-script). |
| `scene_swap_controller` | 4.2.4 | Startup scripts, application preferences and VM properties captured |
| `vendor_services_toggle` | 1.1 | Configuration present. The QTI thermal HAL, `thermal-engine-v2` and Android power service were running. |
| Disabled modules | `RedmagicFastcharge` 9, `uperf`, `zram_adaptive`, `TA_enhanced`, `tricky_store` | All five had `disable`. `TA_enhanced` lacked `module.prop`. |

The SCENE module's `config/8gen3` and the app's `files` directory had
identical SHA-256 for all five files below. A separate `666` directory had
different profile, manifest and thread files. The app recorded `pineapple`
configuration and cloud profile version `20260601`. These hashes cover device
bytes before any host line-ending conversion.

| SCENE input | SHA-256 |
| --- | --- |
| `profile.json` | `d74321cd07bf6cc9b91655db142775bdd11347448b47d2079282666fe533ec56` |
| `powercfg.sh` | `53dd5c3f505f263980efd9d66a79752e334285e7fc195c771df6a3f78d6950a0` |
| `DDR_MAPPING.CONF` | `bcd1fedb52c0e58b673152bd76cac4530838fe0446f56d67077152be8d6ac4fa` |
| `manifest.json` | `862fb4331508a2e670ec36bdbc7c847ac349b886f4a634bd4836a4037a02ae84` |
| `threads.json` | `cbf8de685af6a31fb7f28447dfdc31625c6740f37a2d962b30223a27558bcd81` |

### Policy versus readback

- In CPU policy order 0, 2, 5, 7 the script specifies `sched_fmax_cap` of
  `2265600 3148800 2956800 3302400` kHz. The full WALT read matched. SCENE's
  `balance_active` floor vector was `787200 729600 729600 787200` kHz.
  This matched 29 of 36 rows in A and 13 of 30 in B. The hardware minimum
  vector appeared in another 15 rows in B. No process-level trace identifies
  the writer of each limit.
- The profile's `p2` limiter specifies maxima of 1459.2, 2246.4, 2246.4
  and 2246.4 MHz. Its more aggressive `p4` values match `sched_fmax_cap`.
  The inactive preset requests 307.2 MHz for CPU0. Its frequency table starts
  at 364.8 MHz. Keep policy requests separate from attainable frequencies.
- The profile contained 63 distinct path strings. The shell found 35, missed
  24 and saw four relative L3 paths. Examples include `cpu5/core_ctl` under
  `/sys/devices/system/` without the `cpu/` directory, an LLCC path using
  the DDR monitor address and an absent `/proc/game_opt/disable_cpufreq_limit`.
  The power script also targets `/sys/module/msm_performance/parameters/`.
  This kernel exposes the frequency files under `/sys/kernel/msm_performance/parameters/`.
  The shell's view cannot establish how every app namespace resolves a path.
- The DDR mapping has APP, GAME and PERF tables. Their highest listed DDR
  targets are 3187, 4224 and 4224 MHz. The profile's limiter sets `ddr_boost`
  to false. No observation ties a particular sample to an active game mode.

## CPU and memory

### EPSS and scheduling

All four policies used `qcom-cpufreq-hw` with WALT. The hardware domain map
in CPU order is `0 0 3 3 3 1 1 2`. It agrees with
[ObserverPolicy.h](../package/cpu/ObserverPolicy.h). Each EPSS range spans
`0x1000` bytes. The capacity column is Linux `cpu_capacity` from this boot.
The [DT capacity values](official-board-hardware.md#cpu-and-epss) use a
different scale.

| CPUs | Core / MIDR | Domain | EPSS base | Regular MHz | Steps | Capacity | B current MHz range |
| --- | --- | ---: | --- | --- | ---: | ---: | --- |
| 0–1 | A520 `0x410fd801` | 0 | `0x17d91000` | 364.8–2265.6 | 18 | 369 | 364.8–2265.6 |
| 2–4 | A720 `0x410fd811` | 3 | `0x17d94000` | 499.2–3148.8 | 32 | 897 | 614.4–2438.4 |
| 5–6 | A720 `0x410fd811` | 1 | `0x17d92000` | 499.2–2956.8 | 29 | 842 | 499.2–2438.4 |
| 7 | X4 `0x410fd821` | 2 | `0x17d93000` | 480–3052.8 | 31 | 1024 | 480–2438.4 |

CPU7 additionally advertised 3110.4, 3187.2, 3244.8, 3302.4, 3340.8 and
3398.4 MHz boost steps. The WALT cap was 3302.4 MHz at inspection. The
[CPU frequency driver](https://github.com/BotchedRPR/NX769J-Kernel/blob/796bfdd9254f2b273235bbdac9f4c1f46caee00a/msm-kernel/drivers/cpufreq/qcom-cpufreq-hw.c#L323-L351)
reads the hardware LUT and checks the turbo indicator. Index XNU decisions
by the hardware domain. Policy numbers and Linux cluster order differ.

| Scheduling input | Readback |
| --- | --- |
| WALT migration up / down | `95 95 95` / `85 85 85`, group 90 / 80 |
| Per-policy update limits | Up 3000 µs, down 0 µs, hispeed load 90, PL 1 |
| RTG boost MHz | 787.2, 844.8, 844.8, 902.4 in policy order |
| CPU sets | Top app and camera 0–7, foreground 2–6, background and audio 0–1, system background and restricted 0–1 plus 5–6 |
| SCENE daemon | `limited` cpuset, allowed CPUs 2–6, `top-app` CPU cgroup |

### Memory and bus clocks

| Resource | Available MHz | B observed MHz | Other limits at inspection |
| --- | --- | --- | --- |
| DDR | 547, 768, 1555, 1708, 2092, 2736, 3187, 3686, 4224 | 547–3686 | BW monitor max 2736. Memlat silver 1555, gold-compute 2092, gold and prime 4224. |
| L3 | 364.8–2035.2, 18 steps | 499.2–1555.2 | Four memlat maxima at 1555.2 |
| LLCC | 300, 466, 600, 806, 933, 1066 | 300–806 | BW monitor max 806. Memlat gold 1066, gold-compute and silver 600. |

The DDR and LLCC bandwidth monitors reported a 4 ms sample and 40 ms window.
Their individual requests can differ from the aggregate rate. The DDR
monitor is at `0x24091000`, LLCC at `0x240b7400`.

`MemTotal` was 15,703,376 kB. B showed `MemAvailable` of 1,230,740–2,685,256 kB
and `CmaFree` of 30,528–301,104 kB. ZRAM0 had `initstate=1`, 17,179,869,184
bytes and `lzo-rle`. `/proc/swaps` had no active entry at the checks. All
30 B rows reported zero swap total and free. SCENE preferences had
`zram=true`, `zram_size=0`, `swap=false` and `swappiness=100`. Both vendor
swap and ZRAM properties were false. A configured block device alone does
not add swap space. The cause of the inactive swap remains open.

Full reads gave `swappiness=100`, `page-cluster=1`, `min_free_kbytes=32768`,
`dirty_ratio=10`, `dirty_background_ratio=5`, `vfs_cache_pressure=150` and
`watermark_scale_factor=10`. Use `policy-readback.txt` for multi-digit
`/proc/sys` values. Some early shell `read` results in `cpugpu.txt` and
`memory-storage.txt` captured only the first character.

## GPU and thermal policy

Android reported `Adreno750v2`, chip ID `0x43051401`, KGSL governor
`msm-adreno-tz` and bus monitor `gpubw_mon`. IFPC, HW clock gating, LPAC
and preemption were enabled. The current GPU clock was 231 MHz in 97 rows
and 310 MHz in one. This was an interactive charging session with no
controlled graphics workload. It cannot measure sustained throughput.

| Block | Live evidence |
| --- | --- |
| KGSL | `0x03d00000 + 0x40000`, GIC INTID 332 |
| GMU | Node `@3d69000`, actual `reg` at `0x03d68000 + 0x37000`, PDC `0x0b280000 + 0x10000`, AO `0x03d40000 + 0x10000` |
| Board subwindow | [nx769j.dts](../dts/nx769j.dts) starts at `0x03d6a000`, offset `0x2000` into the vendor window, length `0x35000`. Both end at `0x03d9f000` exclusive. Check the origin of each offset. |
| GMU clocks and rails | FDT pairs 260 MHz / `0x40` and 625 MHz / `0x80`. `gpu_cc_cx_gmu_clk` was enabled at 260 MHz. CX had one user. GX was disabled with zero users at inspection. |
| SMMU | `0x03da0000 + 0x40000`. User, LPAC, secure and GMU stream IDs 0, 1, 2 and 5. Linux IOMMU groups 14, 15, 16 and 17 in this boot. Group numbers are local to Linux. |
| IRQ | FDT SPIs 304 and 305 correspond to HFI and GMU INTIDs 336 and 337. See [interrupt deltas](#interrupt-deltas). |

### Frequency and bus tables

The 14 available KGSL frequencies match FDT `qcom,gpu-pwrlevels-0`.
Another bin starts at 903 MHz. The table uses raw `qcom,level` values and
bus table indices. The indices refer to bandwidth entries, separate from
the CPU's DDR rate table.

| Index | GPU MHz | Level | Bus target | Bus min | Bus max |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 1000 | 416 | 9 | 9 | 9 |
| 1 | 950 | 416 | 8 | 7 | 9 |
| 2 | 903 | 384 | 8 | 7 | 9 |
| 3 | 834 | 320 | 8 | 7 | 9 |
| 4 | 770 | 256 | 7 | 6 | 9 |
| 5 | 720 | 224 | 7 | 6 | 9 |
| 6 | 680 | 192 | 7 | 5 | 9 |
| 7 | 629 | 144 | 6 | 3 | 7 |
| 8 | 578 | 128 | 5 | 2 | 7 |
| 9 | 500 | 80 | 5 | 1 | 5 |
| 10 | 422 | 64 | 5 | 1 | 5 |
| 11 | 366 | 60 | 3 | 1 | 3 |
| 12 | 310 | 56 | 1 | 1 | 3 |
| 13 | 231 | 52 | 1 | 1 | 1 |

`qcom,bus-table-ddr` contains `0 2136718 3000000 6074218 6671875 8171875 10687500 12449218 14398437 16500000`.

### Firmware identity

| Android file | Bytes | SHA-256 | Board cache |
| --- | ---: | --- | --- |
| `gmu_gen70900.bin` | 78588 | `9685f62c42543befcaee68d25355e16bf55cdb0d573bddcc9f6633f59eec3f72` | Match |
| `gen70900_aqe.fw` | 33176 | `25237c161d727b8ea92b4beb837a31651b44ea78bfc34d95672af8f346a45825` | Match |
| `gen70900_sqe.fw` | 85300 | `8e2c5ce74140de7e161f14654b44de999855bce01b690fdd18c3358a73498cd1` | Differs, cached size 85364 |
| `gen70900_zap.mbn` | 12088 | `5129c0eb99433e9db22714b76e28c681b656a068b33c0e0643df73e194b60fa6` | Differs at the same size |

The SQE second word is `0x01520180` on Android and `0x01520181` in the
cache. The cached SQE digest starts with `f756bafe5f69a871` and ZAP with
`088dedb56cb8d2f0`. Both [board input pins](../scripts/data/nx769j-adreno-inputs.json)
and the [packaged manifest](../package/gpu/firmware/Nx769jGpuFirmware-20240716.171840.json)
agree with the cache. The local `UniXNU-houji-lonzzi` reference at
`99beb109d66d24d3a1780901cb8958ec3fb24b06` has matching GMU, SQE and AQE
hashes in `kernel/firmware-inputs.json`. It lacks a ZAP entry. Keep firmware
sets versioned together. The [24A446 preparation path](../package/gpu/README.md#24a446-gmu-memory-preparation)
includes only the GMU binary. Neither SQE nor ZAP runs at the RAM39 CX check.

### Counter interpretation

The live `msm_kgsl.ko` SHA-256 is
`a4d0117adb545c59f0b0333a3725082d66bac7ec839e9ece39b7abaa6bdb0075`,
GNU build ID `b187b68259b408c79dca311c561d175dc89740f7`. In this ELF,
`reset_count_show` reads field `0x1418` at `.text+0x7de84`.
`gen7_hwsched_gpu_boot` calls the boot routine at `0x43950` and increments
that field on success at `0x43994–0x4399c`. `gen7_hwsched_active_count_get`
calls `gen7_hwsched_boot` at `0x419b8`. The count stayed at 688 in A,
rose from 688 to 787 in B and from 1239 to 1443 in C. These changes alone
cannot count faults. Look for a matching fault, timeout or recovery event.

`gen7_hwsched_preempt_count_get` at `0x4b1c8` queries HFI `0x78` only in
state 2. It can return zero in other states. B contained twelve zero reads
while the IFPC count increased from 202616 to 212500.

### Thermal control

`thermal-engine-v2` was running. The phone and HyperOS4 image share the
`thermal-engine.conf` digest `8a4f6f9c3a1788e3ef39212d1c27654b75b03c6fa49cb2ea6cffa7b54b5b8d1b`.
Its skin GPU monitor samples every 1000 ms. The fourth column below rounds
each configured ceiling down to an available KGSL frequency.

| Skin trip °C | Clear °C | Requested MHz | Available MHz | Sampled rows at that ceiling |
| ---: | ---: | ---: | ---: | ---: |
| 47 | 46 | 832 | 770 | 33 |
| 49 | 47 | 607 | 578 | 34 |
| 53 | 49 | 525 | 500 | 0 |
| 56 | 53 | 342 | 310 | 0 |

A had 32 rows at level 4 and four at level 8. B stayed at level 8 with
skin at 47.474–49.482 °C and `gpuss-5` at 46.7–55.4 °C. C had 31 rows
at 1000 MHz ceiling and one at 770 MHz as skin reached 47.100 °C. The
pattern fits the first two thresholds and their hysteresis. The last two
ceilings are estimates from the table. No trace pinned the decision maker.

Battery cooling device 47 reported state 3 in 23 B rows, then 2 in seven,
1 throughout C and 0 at the full-state checks. The vendor skin monitor
starts battery mitigation at 46 °C. Use `type` to find sensors each boot.
Here zone 57 was `skin-msm-therm`, 46 was `gpuss-5`, 74 was `battery`, and
9 was `aoss-0`. Recovery sets its CPU temperature path to zone 35, which
reported `nsphmx-3` on this boot. CPU thermal decisions need the CPU zones.

## Display, input and peripherals

### Magic9 and Goodix

- The command-mode panel was `qcom,mdss_dsi_bf068_rm692h0_6p8_magic9_dsc_cmd`.
  DRM reported DSI-1 connected, enabled and on. The display advertised
  1116 × 2480 at 60, 90 and 120 Hz. Active samples showed 120 and 60 Hz.
  Physical density was 480 with Android override 460. DSC uses 558 × 20
  slices, two per packet, 10 bits per component and 10 bits per pixel.
  The FDT splash range is `0xe3940000 + 0x2b00000`.
- The backlight showed 1512 of 2047 while `actual_brightness` read zero.
  The latter alone cannot establish a blank display. No luminance or frame
  latency measurement was taken.
- `spi1.0` used `gtx8_spi` from `zte_tpd`. The controller reported BERLIN
  ROM `020004`, patch `9916R` version `07800246`, config ID `65a4fefe`,
  config version 65 and driver v1.3.3. IRQ 393 was enabled on GPIO 162.
  Reset uses GPIO 161 and I/O enable GPIO 28. L14B (`pm_humu_l14`) read
  3.2 V. The SPI controller is at `0x00a90000`, CS0, 20 MHz maximum.
- The [9916R driver](https://github.com/BotchedRPR/NX769J-Kernel/blob/796bfdd9254f2b273235bbdac9f4c1f46caee00a/msm-kernel/drivers/vendor/common/touchscreen_v2/goodix_berlin_driver_9916r/goodix_brl_spi.c#L95-L139)
  uses mode 0 and eight bits per word. Berlin-D reads have an eight-byte
  prefix, `F1`, a big-endian 32-bit address and three dummy bytes. The
  separate Berlin-A routine uses four dummy bytes. The matching module's
  `goodix_spi_read` starts at `.text+0x9cb8` and consumes data at offset 8
  at `0x9df8`. This agrees with [GoodixBus.h](../package/touch/GoodixBus.h).
- Android exposed slots 0–9 and coordinate maxima 17856 × 39680, or 16
  units per display pixel. [GoodixTouch.cpp](../package/touch/GoodixTouch.cpp)
  uses this scale. At 05:48:12 SPI statistics showed 124,766 messages,
  zero errors and zero timeouts. IRQ activity does not validate every
  gesture, coordinate transform or XNU HID event.

| File | Android bytes | Android SHA-256 |
| --- | ---: | --- |
| `goodix_cfg_group_9916r.bin` | 1621 | `e8ef7090f8ea6544f95b78d98e5c97331ee8c84b7c8914513731a036dadc899f` |
| `goodix_firmware_9916r.bin` | 199168 | `b8e92f3d6f40920bddc51c52718167fc636634fb8bfe8b671eadc8505dbd7d4d` |

The recovery Goodix binary is also 199,168 bytes. Its digest is
`5da4216a8c29f526d2167a0e21d0c7d1fa1614fa71b2b4e820dfc0294a25cf2c`.
Use hashes when selecting a firmware family.

### RedMagic fan and controls

The fan node is under PM8550 at `0xef00`. Enable and speed GPIOs are 173
and 174. PM8550 GPIO 9 carries PWM. The FDT fan child declares a period of
1,000,000 ns. The [fan driver](https://github.com/BotchedRPR/NX769J-Kernel/blob/796bfdd9254f2b273235bbdac9f4c1f46caee00a/msm-kernel/drivers/vendor/common/fan/soc_fan.c#L133-L155)
requests 40,000 ns and a duty time of `8000 × level` ns for levels 1–5.
The matching `soc_fan.ko` loads both constants at `.text+0xebc–0xec0`,
multiplies at `0xec8` and calls `pwm_apply_state` at `0xedc`. This describes
a 25 kHz request with 20% steps. Debug PWM readback was unavailable.
Actual frequency, tachometer calibration and airflow remain unmeasured.

`fan_level_show()` returns the saved level while disabled. The phone showed
`1 / 5` during charging, `0 / 5` near full and `0 / 2` at 05:59:17 for
`fan_enable / fan_speed_level`. Require enable state and tachometer feedback
before treating a nonzero value as active cooling.

| Function | Binding or declared wiring |
| --- | --- |
| Volume up | `gpio-keys`, PM8550 GPIO 6 active low, Linux key 115 |
| Volume down / power | PMK8550 RESIN / PWRKEY, key 114 / 116 |
| Game switch | `gpio-keys_nubia`, GPIO 65 and 182 IRQs |
| Shoulder inputs | AW9620X on I²C `2-0012` and `3-0013`, GPIO 84 and 171, `sar1` and `sar0` |
| Haptics / RGB | `haptic_hv` at `1-005a`, `aw22xxx_led` at `0-006a` |
| Fingerprint / infrared | `goodix_fp` input, `zte_ir` at SPI 2.0 |

Both shoulder IRQs and both switch IRQs had zero deltas during the three
windows. No scripted key press, fingerprint, vibration or fan test ran.

### Other hardware

| Area | Observation | Remaining evidence |
| --- | --- | --- |
| Wi-Fi | CNSS Kiwi, PCI `17cb:1107` at `0000:01:00.0`, link 2.5 GT/s ×1, advertised 8 GT/s ×2 | XNU transport and firmware startup |
| Bluetooth and NFC | `bt_kiwi` bound `bt_power`, ST21NFC on I²C `4-0008`, `st54spi` on SPI 0.0 | Radio operation and NFC transactions |
| Audio | Pineapple MTP sound card, WCD939X, AW882XX at `0-0034` and `0-0035`, headset and button inputs | DSP routing, playback and capture |
| Sensors | LSM6DSO accelerometer and gyro, AK0991X magnetometer, STK3A7X light and proximity | Calibration and live XNU samples |
| Cameras | Service enumerated five devices. Vendor files include GN5, JN1, OV16 and GC02M1 variants. | Physical sensor population, mode and power sequence |
| USB | DWC3 at `0x0a600000`, UDC maximum `super-speed-plus`. UDC showed `not attached` and speed `UNKNOWN` while charging. | Data link speed and XNU CDC on a separate boot |

## UFS and partitions

Android identified a Samsung `KLUFG8RHHD-B0G1`, revision `1501`, on
`1d84000.ufshc`. The device descriptor showed manufacturer `0x01ce`, UFS
specification `0x0400`, six logical units and queue depth 32. RX and TX used
Gear 5, two lanes, FAST mode and Rate B. PA, DL, DME and request abort
counters were zero at inspection. Software Hibern8 entries and exits both
read 9,779. These counters cover the observed boot only.

All six disks reported 4,096-byte logical and physical blocks. Linux
`/sys/class/block/*/{start,size}` reports 512-byte sectors. Divide both
columns by eight to get 4 KiB LBAs on the **same parent disk**. The table
lists only the partitions checked during this survey.

| Partition | Linux device | Start in sectors | Size in sectors | Capacity |
| --- | --- | ---: | ---: | ---: |
| `boot_a` | `sde11` | 896048 | 196608 | 96 MiB |
| `boot_b` | `sde42` | 3702480 | 196608 | 96 MiB |
| `vendor_boot_a` | `sde22` | 2253360 | 196608 | 96 MiB |
| `vendor_boot_b` | `sde53` | 5059792 | 196608 | 96 MiB |
| `init_boot_a` | `sde27` | 2720816 | 16384 | 8 MiB |
| `init_boot_b` | `sde57` | 5465808 | 16384 | 8 MiB |
| `recovery_a` | `sde25` | 2511920 | 204800 | 100 MiB |
| `recovery_b` | `sde55` | 5256912 | 204800 | 100 MiB |
| `dtbo_a` | `sde15` | 1093200 | 49152 | 24 MiB |
| `dtbo_b` | `sde46` | 3899632 | 49152 | 24 MiB |
| `modem_a` | `sde6` | 36912 | 716800 | 350 MiB |
| `modem_b` | `sde37` | 2843344 | 716800 | 350 MiB |
| `super` | `sda7` | 71744 | 25165824 | 12 GiB |
| `metadata` | `sda10` | 25237824 | 131072 | 64 MiB |
| `userdata` | `sda12` | 26417472 | 898490048 | ~428.43 GiB |
| `unixnu` | `sda13` | 924907520 | 67108864 | 32 GiB |

- `userdata` ends exactly where `unixnu` begins. The latter occupies 4 KiB
  LBAs **115613440 through 124002047** inclusive on `sda`. The earlier
  RAM40 GPT check returned the same bounds. Partition presence alone says
  nothing about filesystem integrity or free space. The survey did not
  mount `unixnu`, resize any volume or modify either partition.
- `modem_a` started at 4 KiB LBA 4614 for 89600 blocks on `sde`. The block
  device showed `ro=1`. Android mounted it at `/vendor/firmware_mnt` as
  read-only VFAT. This is the source of the [ADSP files](#firmware-and-message-checks).
- `/data` and `/metadata` were read-write F2FS. `/vendor` and
  `/vendor_dlkm` were read-only EROFS. The [recovery fstab](https://github.com/azzzddddd/recovery_device_tree_NX769J/blob/20553b740e6fb94d21f591030fbb4a82a6228aa3/recovery/root/system/etc/recovery.fstab)
  lists both EROFS and ext4 for vendor volumes. Its `/data` policy depends
  on `/metadata`. Preserve both Android volumes together.

### Image size and recovery boundaries

The [TWRP build](https://github.com/azzzddddd/recovery_device_tree_NX769J/blob/20553b740e6fb94d21f591030fbb4a82a6228aa3/BoardConfig.mk#L38-L80)
uses 4,096-byte pages, header v4 and an LZ4 ramdisk. It excludes the kernel
from the recovery image. `prebuilt/kernel` is the empty Git blob. The
[slot flags](https://github.com/azzzddddd/recovery_device_tree_NX769J/blob/20553b740e6fb94d21f591030fbb4a82a6228aa3/recovery/root/system/etc/twrp.flags#L7-L15)
list `boot`, `init_boot`, `vendor_boot`, `dtbo` and `recovery` separately.
Its 100 MiB recovery size matches this phone. Its `super` constant is
9,126,805,504 bytes (8.5 GiB), marked TODO. Android reported 12 GiB.
Do not use the difference as available space or as a GPT template.

The [RAM40 board payload](../board.toml) expands to a 128 MiB FAT volume in RAM.
The complete slot image must fit 96 MiB including the Android boot path and
footer. For example, the previous RAM40 pack log reported 64,910,697 bytes
for gzip plus DTB and 15,180,800 free bytes inside FAT. The padded image was
100,663,296 bytes. Check compressed size and FAT capacity independently.

### Slot A image identities

At 06:23 the same Android ADB transport reported `_a`, `sys.boot_completed=1`,
UID 0, SELinux Enforcing and the original live FDT hash. Two read-only
checks covered five headers and full block-device SHA-256 digests. These
results describe the bytes stored on slot A. The check did not boot recovery
or select a new menu entry.

| Partition | Whole partition SHA-256 | Matching local image |
| --- | --- | --- |
| `boot_a` | `a11a9733f62b6f0d8b96fb1bf2de2b0ee82d4ac3b115539b7ab9c71d6e3ea364` | RAM40 `ram40/boot-fileset128.img` |
| `init_boot_a` | `1137e5528d003ef8b32eaf5a41415051637eee11bb2eee7aefb5aea4ecb91bfd` | HyperOS4 `init_boot.img` |
| `vendor_boot_a` | `8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906` | HyperOS4 `vendor_boot.img` |
| `dtbo_a` | `b4d88ffc5ee95a8d2d77e25f19f0423f0d1d0b94249c318bda360b99fddcb984` | HyperOS4 `dtbo.img` |
| `recovery_a` | `b67a8acaa3da3255c9877fc64bbf680de0a9c7e32cd40f9c26b9097053b3ad1f` | `NX769J-recovery-menu.img` and the 11 December readback |

### Later dedicated recovery image

The 18 December readback from the `e31ca823` installation matched
`D:\FastBOOT\NX769J\twrp\TWRPNX769J.img` at SHA-256
`cbd81f25fa8b6746e26eb2eaf5deec9a13ab1e08965b18fda867cc601030df6b`.
This 100 MiB v4 recovery image has a zero-length kernel and a 48,973,166-byte
legacy LZ4 ramdisk with CRC32 `0x209f0dd8`. The normal menu and Tango kernel
reside in `boot_a`. The table above describes the earlier Android survey.
See [recovery dispatch](UEFI-FIRMWARE.md) for the two boot contexts.

The older backup at
`out/menu-hardware-20261211-175320/backup/recovery_a.img` matches
`twrp/recovery.img` at SHA-256
`75b30836a9d16a105e7648f9f4e8ff39c822a6b83ebd7b0a4fa0a2b615c6361a`.

The two local TWRP ramdisks were inspected as LZ4-compressed `newc` archives.
The backup had no regular `.ko` files. The separate `twrp/TWRPNX769J.img`
had 251. Its `modules.load` matched the Android-15 checkout, while
`modules.dep` and all 251 common module files differed. Of the 16 sampled
Android drivers, 13 were present, nine had identical `.text` and none had
matching build IDs. KGSL, Kiwi, the battery charger and touch modules had
different `.text`. All seven sampled peripheral firmware files matched the
recovery checkout. Keep these comparisons separate from the [16 code
matches in Git](#driver-and-firmware-provenance).

### RAM40 archive warning

Use `ram40/boot-fileset128.img` under the local `24A446` archive for the
RAM40 comparison. Its SHA-256 agrees with the device, `pack-final.log` and
`hw.log`. **Exclude the following saved host files from restoration.**

| File under `hw-ram40/` | Observed on disk |
| --- | --- |
| `boot.img` | Matches the original up to 52 MiB. All remaining bytes are zero. |
| `after/boot_a.img` | Matches the original up to 57 MiB. All remaining bytes are zero. |
| `verified.json` | All 413 bytes are zero. The `after` and `reset` session logs are also zero-filled. |

The earlier `before/boot_a.img` still matches the saved RAM39 image and
readback at `207f7ebf8aa08e5bf5a17b6ed09de034d16de08af1959246a5fec643f8d8f773`.
This is the previous development build. The cause of the zero-filled files
is unknown. The comparison left the saved images unchanged.

## Interrupt deltas

Each `/proc/interrupts` pair brackets one [sampling window](#three-sampling-windows).
Each delta sums eight per-CPU differences. The snapshots include collection
overhead and the windows differ in length. Linux IRQ numbers apply to this
boot. Use controller IDs and the FDT for routing across kernels.

| Linux IRQ | Source | A | B | C |
| --- | --- | ---: | ---: | ---: |
| 11 | `arch_timer`, GIC 27 | 896816 | 511794 | 350306 |
| IPI0 | Rescheduling | 1044773 | 500052 | 255413 |
| 18 | `ipcc_0`, GIC 261 | 24931 | 23284 | 24721 |
| 284 | `hfi`, GIC 336 | 44970 | 16593 | 2724 |
| 283 | `gmu`, GIC 337 | 0 | 0 | 0 |
| 285 | `kgsl_3d0_irq`, GIC 332 | 0 | 0 | 0 |
| 390 | `msm_drm`, GIC 115 | 29232 | 11869 | 2112 |
| 393 | `goodix_ts`, GPIO 162 | 8008 | 1844 | 0 |
| 396 | `glink-native-adsp`, IPCC 3/0 | 29358 | 26782 | 29422 |
| 179 | `ufshcd`, GIC 297 | 2046 | 1604 | 1096 |
| 207 | `smp2p_2`, IPCC 3/2 | 10 | 0 | 0 |

HFI recorded 64,287 interrupts while the GMU and KGSL lines stayed at zero.
A future XNU check should inspect HFI responses separately from fault IRQs.
The ADSP GLINK line recorded 85,562 interrupts. It carries multiple services.
Attributing those counts to Battmgr alone would require message traces.
All six BCL level IRQs and the Q6 ready and handover IRQs stayed unchanged.
ADSP was already running when the first window began.

The trace inventory includes 198 filtered event names and nine format
records. The formats cover `rpmh_send_msg`, `rpmh_tx_done`,
`bcm_voter_commit`, `icc_set_bw`, `rproc_qcom_event`, `spmi_read_end`,
`kgsl_gmu_pwrlevel`, `kgsl_hfi_send` and `kgsl_hfi_receive`. All nine
showed `enable=0` and `tracing_on` was zero. The inventory describes where
to observe a future startup. It contains no runtime vote or HFI payload.

## UniXNU checkpoints

The [RAM39 CDC record](EARLY-CDC.md#d94ap-ram-run-39) covers one D94AP
boot. The saved 414,833-byte `boot.cdc` still matches its recorded digest.
Repeated console lines with and without a timestamp count once.

| Area | RAM39 result | What remains open |
| --- | --- | --- |
| Boot and storage | OS and SystemOS verified. Volatile Data mounted. All 56 private load operations completed. | The private stage included 55 ADSP loads and one DTB load. The 58 Android split files include metadata and have a different count. |
| CPU and memory | Seven XNU CPUs reached timer and IPI masks `0x7f`. EPSS votes ended at 219/137/269 without failure. | Android exposed eight cores. Check sustained scheduling, memory pressure and domain limits in XNU. |
| Supply | BCL reached 3388 mV. All 29 [IBAT samples](official-bcl-current.md) were invalid. The USB limits were 500 mA and the charge phase was disabled. | A USB connection and a full battery in another boot cannot establish XNU charging. |
| ADSP | The proxy deferred its rail request with `supply=0`. The [PAS query](official-adsp-startup.md#ram39-pas-coverage) found four operations. No firmware was submitted. The last link sample had `items=0xe ready=0`. | Confirm ownership, startup, Ready, Handover and the live GLINK service. |
| GPU | All 51 CX checks were blocked by supply. The worker released its private GMU pages. | No GMU execution, HFI response or hardware rendering was established. |
| Input | Both HID paths registered. Three touch frames contained no contact. No key events were recorded. | Correlate physical contacts and key events with XNU delivery and UI response. |
| Display | GOP completed three swaps. The saved preview shows an Apple logo. | This run did not establish a desktop. The [earlier UI observations](ios27-desktop-analysis.md) belong to separate captures. |

The RAM40 build and image checks passed. `out/ios27/ram40/hw.log` records
the installation, a matching full readback digest and `reset: OK`. The
[06:23 device hash](#slot-a-image-identities) confirms the installed image.
The archive has no `hw-ram40/boot.cdc`. Android boot completion cannot
confirm RAM40 kernel entry or any later XNU stage.

### Next measurements in order

1. Check [DRV2 BCM ownership](official-adsp-bandwidth.md#ram40-drv2-reads-and-vote-ownership)
   and the [Q6 owner handoff](official-smp2p.md#ram40-persistent-q6-owner).
   Trace the active request, its owner and withdrawal across handover.
   Idle Android votes and zero DRV2 replies cannot recover that history.
   RAM40 only grants preparation. Check `ADSP binding` step and return code
   before interpreting any later startup attempt.
2. Establish a live ADSP peer and query Battmgr over PMIC GLINK. Check
   transaction results and freshness for pack voltage, signed current,
   capacity, temperature and USB state. Retain BCL as independent protection.
3. Verify [CX eligibility](gpu-cx-eligibility.md#reading-the-current-console)
   including eight consecutive valid SID7 readings above 3600 mV, no latch,
   valid domains and fresh temperatures. Record CX admission, GMU startup,
   HFI replies and a rendered frame as separate results.
4. Correlate CPU policy and TSENS readings with frame time, app launch and
   physical touch. Compare the home and lock screens on the same build.
5. Check fan feedback, shoulder inputs, audio routing and Kiwi connectivity
   independently. Linux driver names and matched firmware narrow the search
   for hardware dependencies. Each service still needs an XNU functional test.

## Evidence and reproduction

The private capture directory is `out/ios27/android-live-20261215/` in the
survey checkout. It contains raw device data and is excluded from Git. The
main log covers 52 successful ADB invocations and 4,291,857 bytes of stdout.
The last main snapshot at 05:59:17 showed 100%, `Full`, fan disabled, ADSP,
modem and CDSP running, SPSS offline and tracing off. The 06:23 image check
has a separate manifest and did not repeat the charging measurements.

| Question | Local artifacts relative to the capture directory |
| --- | --- |
| What was sampled? | `log.jsonl`, `summary.json`, `identity.txt`, `drivers.tsv`, `modules.txt`, `android-runtime.txt` |
| What changed across windows? | `samples-{1,2,3}.tsv`, `sample-{1,2,3}.csv`, `irq-*-before.txt`, `irq-*-after.txt`, `irq-*-delta.csv` |
| Which board and drivers match? | `android.dtb`, `Device.dts`, `public.dtb`, `tree.txt`, `refs.txt`, `gdsc-diff.txt`, `driver-pins.txt`, `driver-compare.txt`, `compare-twrp.txt`, `hyperfw.txt` |
| Which firmware and services were present? | `fw-inventory.txt`, `adsp.mdt`, `adsp_dtb.mdt`, `hash-check.txt`, `interconnect_summary.txt`, `regulator_summary.txt`, `trace-available.txt` |
| Which policies and sensors were active? | `scene-hashes.txt`, `scene-profile.json`, `scene-powercfg.txt`, `scene-ddr.txt`, `module-policy.txt`, `policy-readback.txt`, `extra.txt`, `thermal.txt`, `thermal-engine.conf` |
| Did the charge timer act? | `power.txt`, `timer-check.txt`, `after-full.txt`, `recovery-live.txt`, `driver-policy-confirm.txt`, `pwm-reader.txt` |
| How were the images compared? | `memory-storage.txt`, `postcheck/slot-a.txt`, `postcheck/images.txt`, `postcheck/local-images.json`, `postcheck/archive-integrity.json`, `postcheck/twrp-cpio.json`, `postcheck/twrp-sample.json` |

| File | SHA-256 |
| --- | --- |
| `evidence-manifest.json` (86 files) | `283699d252d5936e4c44e790d123f6a53077c6fd37c976e8cd0a9f30f201a001` |
| `postcheck/manifest.json` (8 files) | `978f450d35e177b437ea3c08cf3ce9acbc3c7abab12242fb7da9bce2d525bb02` |
| `report.py` | `9d120d35e57b2864973bdab571aab85e8a64c5add782c0a0695e63158cd35a91` |

For an offline check on the survey host, verify the two manifest digests
and the script digest above. From the repository root run the following
against the saved copies. The last command regenerates `summary.json` and
`evidence-manifest.json`. Compare the resulting digest with the table.

```powershell
$survey = 'out/ios27/android-live-20261215'
Get-FileHash "$survey/evidence-manifest.json", "$survey/postcheck/manifest.json", "$survey/report.py"
python -B -X utf8 "$survey/report.py"
```

The report checks acquisition hashes, compares TSV and CSV values, validates
all 316 IRQ rows per window against eight CPU counters and checks the saved
comparison reports. `refs.py` resolves the FDT links. `hashes.py` checks
firmware metadata against the device-side hashes. `compare-twrp.py` needs
the local HyperOS4 `vendor_dlkm` extract and recovery checkout. The manifests
cover selected evidence. A clean clone lacks the private capture and the
local firmware extracts.

Two captures had stderr despite the successful shell exit codes. Reading
`zram0/mem_limit` returned `Permission denied`. The two CPU frequency files
were absent from `/sys/module/msm_performance/parameters/`. `extra.txt`
records the successful `/sys/kernel/msm_performance/parameters/` reads.
There was no external power meter, PWM probe or controlled GPU benchmark.
