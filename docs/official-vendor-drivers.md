# NX769J stock battery and Adreno 750 drivers

This Android 14 image uses `qti_battery_charger.ko` as a PMIC GLINK client. Its battery property IDs are **4 for charge level, 7 for voltage, 9 for current and 12 for temperature**. The driver expects hundredths of a percent, microvolts, microamps and hundredths of a degree Celsius respectively. The kernel rounds the level to whole percent and temperature to tenths of a degree before Android Health reads them.

The `gen7_9_1` KGSL descriptor names four `gen70900` firmware files. **The SQE file here is 84,756 bytes.** Its hash and the ZAP hash differ from the [board firmware manifest](../scripts/data/nx769j-adreno-inputs.json). GMU and AQE match. The [firmware table](#adreno-750-firmware) identifies each file separately.

## Image and scope

The input was `D:/FastBOOT/NX769J/Official/9008/super.img` (12,884,901,888 bytes). `/vendor/build.prop` lines 16–18, `/odm/etc/build.prop` lines 16–18 and `/vendor_dlkm/etc/build.prop` lines 13–15 agree on the July 16, 2024 build and fingerprint `nubia/NX769J-EEA/NX769J:14/UKQ1.230917.001/20240716.171840:user/release-keys`. The vendor platform is `pineapple` (line 47) and the display ID reads `REDMAGICOS9.5.8_NX769S_EEA` (line 783).

| LP partition | First byte in `super.img` | Extent bytes | ext4 directory inventory |
| --- | ---: | ---: | --- |
| `odm_a` | `0x100000` | 1,658,880 | 13 regular files |
| `vendor_a` | `0x1c7300000` | 1,675,001,856 | 3,305 regular files and 268 links |
| `vendor_dlkm_a` | `0x22b100000` | 67,600,384 | 280 regular files including 270 `.ko` files |

Each partition has one linear extent in LP metadata slot 0. The three corresponding `_b` entries have no extents. `/vendor/odm` links to `/odm` and `/vendor/lib/modules` links to `/vendor_dlkm/lib/modules`. The ODM file list contains no separate driver or GPU firmware. Its `etc/ueventd.rc` and `etc/vintf/manifest.xml` give no additional battery or KGSL binding. `/vendor/odm_dlkm` contains only `etc/build.prop` among regular files.

All findings come from offline file reads, ELF metadata, relocations and static disassembly. Module addresses below are section-relative, with `.text` implied for instructions. Userspace addresses are ELF virtual addresses. IDs and property numbers are decimal unless prefixed with `0x`. No image was mounted or booted. No device, guest, live sysfs value or firmware execution contributed evidence.

## Battery properties and units

`battery_property_id` in the module's split `.BTF` records each **remote ID** explicitly. `battery_prop_map[ID]` supplies the Linux power-supply property number (PSY). `battery_psy_get_prop` scans for the first matching PSY number at `0x2e34–0x2e58` and sends the index. For example, `voltage_now` is PSY 12 and battery ID 7. Sending battery ID 12 would select temperature.

| ID | BTF name | PSY | Driver interpretation of a successful value |
| ---: | --- | ---: | --- |
| 0 | `BATT_STATUS` | 0 | Status code. The fast-capacity worker distinguishes 1 charging, 2 discharging and 4 full. |
| 1 | `BATT_HEALTH` | 2 | Health code, separate from state of health. |
| 2 | `BATT_PRESENT` | 3 | Battery presence flag. External power has its own supply IDs. |
| 3 | `BATT_CHG_TYPE` | 1 | Charge type code. |
| 4 | `BATT_CAPACITY` | 47 | 0.01% per count. The normal getter rounds to whole percent. 10,000 means 100%. |
| 5 | `BATT_SOH` | — | `soh_show` prints a raw integer. Scale unconfirmed. |
| 6 | `BATT_VOLT_OCV` | 14 | Open-circuit voltage, passed through. µV inferred from the voltage interface. |
| 7 | `BATT_VOLT_NOW` | 12 | µV through sysfs. Health divides by 1,000 for mV. |
| 8 | `BATT_VOLT_MAX` | 8 | Maximum voltage, passed through. µV expected. |
| 9 | `BATT_CURR_NOW` | 17 | Signed µA at the consumer. The getter preserves the 32-bit pattern. |
| 10, 11 | `BATT_CHG_CTRL_LIM`, `BATT_CHG_CTRL_LIM_MAX` | 33, 34 | The public getter returns the local thermal level and level count. The driver handles charge current limits in µA separately. |
| 12 | `BATT_TEMP` | 52 | Signed 0.01 °C per count. The getter rounds to 0.1 °C for sysfs and Health. |
| 13 | `BATT_TECHNOLOGY` | 6 | Technology code. |
| 14 | `BATT_CHG_COUNTER` | 28 | Charge counter in µAh. |
| 15 | `BATT_CYCLE_COUNT` | 7 | Cycle count. |
| 16, 17 | `BATT_CHG_FULL_DESIGN`, `BATT_CHG_FULL` | 22, 24 | Design and full charge in µAh, in that order. |
| 18 | `BATT_MODEL_NAME` | 73 | String in a separate 144-byte response. |
| 19 | `BATT_TTF_AVG` | 63 | PSY 62 also resolves here. Health reads `time_to_full_now` in seconds. |
| 20 | `BATT_TTE_AVG` | 61 | Time to empty, passed through. Seconds inferred. |
| 21 | `BATT_RESISTANCE` | — | `resistance_show` prints an unsigned integer. Resistance scale unconfirmed. |
| 22, 23 | `BATT_POWER_NOW`, `BATT_POWER_AVG` | 20, 21 | Raw integers. µW would follow the usual power-supply convention. This image provides no independent scale check here. |
| 24 | `BATT_CHG_CTRL_EN` | — | Charge-control enable. |
| 25, 26 | `BATT_CHG_CTRL_START_THR`, `BATT_CHG_CTRL_END_THR` | 35, 36 | Start and end thresholds. The local setter works in whole percentage points. |
| 27 | `BATT_CURR_AVG` | 18 | Average current in µA. |
| 28, 29, 30, 31 | `BATT_FCC_USER`, `BATT_TYPEC_CC_ORIENTATION`, `BATT_RECHARGE_SOC`, `BATT_SMB139X_STATE` | — | Vendor fields. CC orientation belongs to the battery namespace. |
| 32, 33, 34, 35 | `BATT_SSOC_FULL`, `BATT_RSOC_FULL`, `BATT_CHARGE_MODE`, `BATT_SCREEN_ON` | — | Vendor fields. The two full-SOC scales remain unconfirmed. |
| 36, 37, 38 | `BATT_PMIC_TEMP`, `BATT_SMB139X_TEMP1`, `BATT_SMB139X_TEMP2` | — | Dedicated `*_show` functions print raw integers. ID 12's scaling is unproven for these sensors. |

`BATT_PROP_MAX = 39` is the count. A dash marks a zero-filled map entry after index 0. Only the first zero selects status. `battery_props` at `.data+0x2f4` advertises 26 Linux properties. Its order differs from the remote enum. `soh_show` (`0x353c`) and `resistance_show` (`0x35e8`) access IDs 5 and 21 directly. The separate `battery_charger_prop` enum assigns `BATTERY_RESISTANCE = 0` to the exported helper, which translates it to ID 21 (`0x118–0x154`).

### How the units were checked

- **Charge level.** The jump table at `.rodata+0x54` sends PSY 47 to `0x2fc4`. The code adds 50, multiplies by `0x51eb851f` and shifts right 37 bits. For normal readings this gives `(raw + 50) // 100`. `bcl_soc.ko` independently requests property `0x2f` from `battery` and computes `100 - value` at `0x2b8–0x2ec`. `battery_chg_report_fast_capacity_work` uses 10,000 for full. At `0x2fe4–0x2ff8`, `fast_capacity_enable` and a `fake_soc` in 0–100 can replace the rounded value. The module reads `qcom,fast-capacity-enable` at probe. Its setting on a handset is unknown.
- **Temperature.** PSY 52 reaches `0x2ffc–0x302c`. Signed multiplication by `0x66666667`, a 34-bit shift and sign correction implement division by 10 after adding 5 for positive inputs or subtracting 5 otherwise. Division truncates toward zero. For example, raw `2535` gives `254` (25.4 °C) and `-125` gives `-13` (−1.3 °C). These are arithmetic examples. The Health field is `batteryTemperatureTenthsCelsius`.
- **Voltage and current.** The default path at `0x2fb8` returns the indexed word. `battery_chg_check_status_work` loads ID 7 at byte offset `0x1c`, divides by 1,000 and compares with `shutdown_volt_mv` (`0x1374–0x1394`). The notification log at `0x226c–0x22b8` reads `soc`, `vbat`, `ibat` and `temp` at battery array offsets `0x10`, `0x1c`, `0x24` and `0x30`. The charge worker also divides IDs 16 and 9 by 1,000 for its timing calculation (`0x15cc`, `0x16a0–0x1704`).
- **Limits and time.** PSY 33 and 34 return `curr_thermal_level` and `num_thermal_levels` at `0x2fa8` and `0x2fb0`. Probe uses ID 11 to seed the thermal table (`0x8e4–0x910`, `0xda0–0xdc0`). `battery_psy_set_charge_current` selects `thermal_fcc_ua` for ID 10 at `0x2b88–0x2c1c`. The getter rewrites PSY 62 to 63 at `0x2e1c–0x2e28`, so this path can report an average as time to full now.

The Android Health service provides an independent unit check. `/vendor/etc/init/android.hardware.health-service.qti.rc` selects `/vendor/bin/hw/android.hardware.health-service.qti` for normal and charger modes. Its VINTF fragment declares AIDL `IHealth/default` version 2. Path discovery at `0x12394–0x126fc` populates the slots below. `Health::getHealthInfo` reads them via `getIntField` at `0x34c54`. The diagnostic formatter passes a structure at `sp+0xb0` at `0x1a474` and labels the corresponding offsets at `0x1acd4–0x1be40`.

| sysfs leaf | Path slot | Read call | HealthInfo field offset and unit |
| --- | ---: | ---: | --- |
| `capacity` | `0x20` | `0x1db74` | `+0x18` level, whole % |
| `voltage_now` | `0x28` | `0x1db88` | `+0x1c` mV after signed division by 1,000 |
| `current_now`, `current_avg` | `0x40`, `0x48` | `0x1dbc4`, `0x1dc54` | `+0x24`, `+0x50` µA, unchanged |
| `temp` | `0x30` | `0x1dd54` | `+0x20` tenths of °C, unchanged |
| `charge_counter`, `charge_full`, `charge_full_design` | `0x50`, `0x58`, `0x78` | `0x1dc30`, `0x1dbe8`, `0x1dca0` | `+0x30`, `+0x2c`, `+0x98` µAh, unchanged |
| `cycle_count`, `time_to_full_now` | `0x60`, `0x70` | `0x1dc0c`, `0x1dc78` | `+0x28` cycles, `+0x90` seconds |

`/vendor/bin/battery_record_daemon` also references the battery nodes at `0x5254–0x535c`. Its formatter at `0x5680–0x5730` divides voltage by 1,000 and temperature by 10, passes signed current through, and labels the results `mV`, `C` and `uA` (format at `0x27d3`). Only the executable was inspected. No recorded battery history was read.

`ro.vendor.feature.zte_charger_2s_battery=true` appears at `/vendor/build.prop` line 480. The property alone cannot establish whether the remote side reports a cell, a pack or a normalized value. There is no factor of two in the traced getter. The [board state structure](../package/battery/Nx769jBattery.h) expects positive charging current. Actual current polarity, remote rounding, calibration and pack scaling remain unmeasured.

### PMIC GLINK and the other supplies

`battery_chg_driver` refers to `battery_chg_match_table` (`.rodata+0xf8`, `qcom,battery-charger`). `battery_chg_probe` registers `battery_charger` with `pmic_glink_register_client` at `0x768–0x7a4`. The three `psy_state` records at `0x4d8–0x540` establish the following namespaces. The final `*_PROP_MAX` enum values are counts.

| Supply | GET opcode | Count | BTF enum offset | `.rodata` map offset | Linux PSY numbers in remote ID order |
| --- | ---: | ---: | ---: | ---: | --- |
| `battery` | `0x30` | 39 | `0x544` | `0x330` | See the battery table. |
| `usb` | `0x32` | 16 | `0x690` | `0x288` | `4 12 8 17 16 38 0 65 0 0 52 0 0 0 0 0` |
| `wireless` | `0x34` | 11 | `0x740` | `0x2c8` | `4 12 8 17 16 0 0 0 0 0 0` |

The ordinary GET path at `0x2f58–0x2f7c` builds six little-endian 32-bit words in 24 bytes. The first three are owner `0x800a`, type `1` and the supply opcode. The trailing words are battery ID `0`, property ID and `0`. `battery_chg_callback` dispatches on the opcode at `0x1f8c`. A normal battery reply has the property ID at `+12`, value at `+16` and return code at `+20`. On zero return code and an in-range ID it caches the word at `4 * ID` (`0x20f4–0x2100`, `0x21ec–0x2204`). The model path copies 128 bytes from `+16` (`0x2024–0x2078`). These are static layouts. There was no GLINK exchange.

A successful getter can reuse cached data. The `health` and `android.hard` task-name checks at `0x2ea8–0x2eec` consult `healthd_batt_prop_masks`. `battery_chg_update_healthd_prop` (`0x2a08`) refreshes selected battery and USB entries. `battery_chg_write` can also return zero without transmitting when the link state is down (`0x3a8–0x3cc`). A reported value alone cannot establish freshness.

- **USB.** IDs 0–5 are `USB_ONLINE`, `USB_VOLT_NOW`, `USB_VOLT_MAX`, `USB_CURR_NOW`, `USB_CURR_MAX` and `USB_INPUT_CURR_LIMIT`. Health reads `current_max` and `voltage_max` in µA and µV (`0x1e354–0x1e614`). The driver calls the input limit `usb_icl_ua`. The matching instantaneous units are inferred. IDs 6 and 7 are `USB_TYPE` and `USB_ADAP_TYPE`. PSY 65 maps to 7. IDs 8 and 9 are `USB_MOISTURE_DET_EN` and `USB_MOISTURE_DET_STS`. `USB_TEMP` is ID 10. `usb_psy_get_prop` applies the same signed divide-by-ten rounding at `0x2848–0x2888`. The absolute USB sensor scale lacks the battery HAL cross-check.
- **USB extensions.** IDs 11–15 are `USB_REAL_TYPE`, `USB_TYPEC_COMPLIANT`, `USB_OEM_CHARGER_TYPE`, `USB_SUSPEND` and `USB_PRESENT`. `usb_real_type_show` (`0x47dc`) labels values 0–9 as Unknown, SDP, DCP, CDP, ACA, C, PD, PD_DRP, PD_PPS and BrickID. Values 128–130 use HVDCP, HVDCP_3 and HVDCP_3P5. The enum contains no `USB_SCOPE`. `typec_cc_orientation_show` uses battery ID 29. The ZTE supply has its own enum. `zte_usb_psy_get_prop` maps ZTE 17 and 18 to USB 14 and 15. `zte_battery_psy_get_prop` reads two local enable flags for ZTE 3 and 4.
- **Wireless.** IDs 0–4 are `WLS_ONLINE`, `WLS_VOLT_NOW`, `WLS_VOLT_MAX`, `WLS_CURR_NOW` and `WLS_CURR_MAX`. IDs 5–10 are `WLS_TYPE`, `WLS_BOOST_EN`, `WLS_HBOOST_VMAX`, `WLS_INPUT_CURR_LIMIT`, `WLS_ADAP_TYPE` and `WLS_CONN_TEMP`. Only the first five have nonzero map entries. The descriptor also advertises PSY 38 and 52. The map provides no match for those two. Registration alone leaves wireless hardware support open.

### Battery driver resources

Module paths below are relative to `/vendor_dlkm/lib/modules/`. The line numbers refer to `modules.load`. The list describes packaged configuration. Probe order and runtime availability remain unknown.

| Module | Bytes | Line | Static evidence |
| --- | ---: | ---: | --- |
| `qti_battery_charger.ko` | 119,872 | 110 | `devm_power_supply_register` for `usb`, `wireless` and `battery`, then ZTE registrations for `zte_battery` and `zte_usb` at `0x990–0xa10`. |
| `pmic_glink.ko` | 40,248 | 28 | Matches `qcom,pmic-glink`. Reads `qcom,pmic-glink-channel` and `qcom,subsys-name`. `pmic_glink_write` calls `rpmsg_send` at `0x78`. |
| `qcom_glink.ko`, `qcom_glink_smem.ko` | 91,736 / 19,848 | 135 / 136 | GLINK and SMEM transport modules in the charger dependency chain. |
| `qti_battery_debug.ko`, `charger-ulog-glink.ko` | 38,416 / 30,472 | 29 / 30 | Separate GLINK clients for diagnostics and logging. |
| `charger_policy_service.ko`, `zte_misc.ko`, `zte_power_supply.ko` | 74,272 / 37,984 / 62,976 | 149–151 | ZTE policy, supporting hooks and power-supply class. Policy references `battery`, `usb`, `wireless` and both ZTE supplies. |
| `bcl_soc.ko` | 20,648 | 112 | Consumes the published capacity through `power_supply_get_property`. |
| `qcom-spmi-adc5-gen3.ko`, `qti-glink-adc.ko` | 56,256 / 21,520 | 145 / 147 | Separate ADC drivers. No direct gauge register address follows from their presence. |

The charger's `.modinfo` lists `pmic_glink`, `panel_event_notifier`, `zte_power_supply`, `zte_misc` and `nubia_hw_version`. `modules.dep` line 238 expands the local dependency chain. No standalone `nubia_hw_version.ko` appears here. Its provider and the selected RPMsg channel remain unresolved. The match table uses a hyphen in `qcom,battery-charger`. The GLINK client name uses an underscore in `battery_charger`.

## Adreno 750 firmware

All five files below are regular files in `/vendor/firmware/`. SHA-256 covers the exact logical file length, including any header. The fourth column gives the file's role or version evidence.

| File | Inode | Bytes | Evidence | SHA-256 |
| --- | ---: | ---: | --- | --- |
| `gen70900_sqe.fw` | 1939 | 84,756 | SQE version word `0x01520171` | `557859a5f5adef35263c6ef1ec8eced8ced0bcdb8e0d446d4162d8500ac065c1` |
| `gen70900_aqe.fw` | 1938 | 33,176 | AQE version word `0x01520023` | `25237c161d727b8ea92b4beb837a31651b44ea78bfc34d95672af8f346a45825` |
| `gmu_gen70900.bin` | 1942 | 78,588 | First GMU version word `0x40020014` | `9685f62c42543befcaee68d25355e16bf55cdb0d573bddcc9f6633f59eec3f72` |
| `gen70900_zap.mbn` | 1940 | 12,088 | KGSL ZAP filename. No standalone release number established. | `0e99cb5c96a927f9a3fc2750287b2fbc6a83e97c976742a40e4c86d8cc23eeed` |
| `gen70900_zap.mbn.back` | 1941 | 12,088 | Separate file. No reference from the two 7.9 descriptors. | `a935dd08311500bf0f411f2883ef2967891340073e1ee99e20bac7ea966887b6` |

The board manifest identifies a different package, stock 11.0.3. It pins SQE at 85,364 bytes (`f756bafe5f69…`), 608 bytes longer than this file. Its 12,088-byte ZAP hash starts `088dedb56cb8…`, which matches neither ZAP file here. Equal lengths do not establish interchangeability. The build cache and the reference pins remain unchanged.

### Host firmware check

[The checker](../scripts/nx769j_gpu_firmware.py) compares the full size and SHA-256 of each of the four KGSL filenames against both manifests. It accepts a set only when exactly one release matches all four files. `--profile stock` and `--profile reference` also require that specific release. The default is `auto`.

| Profile | Manifest | SQE bytes | SQE word at `+4` | ZAP SHA-256 prefix |
| --- | --- | ---: | --- | --- |
| `stock` | [NX769J-EEA 20240716.171840](../package/gpu/firmware/Nx769jGpuFirmware-20240716.171840.json) | 84,756 | `0x01520171` | `0e99cb5c96a9` |
| `reference` | [NX769J 11.0.3](../scripts/data/nx769j-adreno-inputs.json) | 85,364 | `0x01520181` | `088dedb56cb8` |

The two releases have byte-identical GMU and AQE files. Both ZAP files are 12,088 bytes. The full ZAP digest distinguishes them. Extra files such as `gen70900_zap.mbn.back` are ignored and cannot replace a missing member. The check establishes file identity. It cannot establish the origin of identical bytes or validate GPU startup.

Run from the board checkout. For the last command, set `$StockDir` to the directory containing the four extracted stock files. The [in-memory check](#check-the-local-stock-files-in-memory) works directly with this report's image reads.

```powershell
python -B scripts/test_nx769j_gpu_firmware.py -v
python -B scripts/nx769j_gpu_firmware.py --profile reference .cache/gpu-firmware
python -B scripts/nx769j_gpu_firmware.py --profile stock --json $StockDir
```

Exit 0 means the requested profile passed. Missing, unreadable, altered, mixed or ambiguous inputs fail with exit 1. The checker also rejects manifests with unexpected package versions. JSON reports the requested profile, detected release, file sizes, hashes and matching profiles. [The GPU builder](../scripts/build-nx769j-gpu.py) still checks the 11.0.3 reference pins for all four files and emits arrays for GMU, SQE and ZAP. Running this standalone check leaves the build selection unchanged.

### How KGSL selects and reads these files

1. **Model.** `/vendor/lib64/libgsl.so` at `0xc35f0–0xc360c` selects `Adreno (TM) 750` for `(uint32_t)(id - 0x43051400) < 2`. This covers `0x43051400` and `0x43051401`. The same two words occur at Vulkan file offsets `0x1000d0` and `0x1000d4`. The [board GPU notes](../package/gpu/README.md) identify `0x43051401` with `gen7_9_1`. No live chip ID was read.
2. **Core descriptor.** In `msm_kgsl.ko`, `adreno_gpulist` has a relocation at `.rodata+0xd18` to `adreno_gpu_core_gen7_9_1` at `.rodata+0x2b00` (file `0xcd680`, size `0xf0`, first word `0x00070901`). Its `R_AARCH64_ABS64` entries at relative `+0x18`, `+0x58`, `+0x60`, `+0x68` and `+0x78` resolve to `qcom,adreno-gpu-gen7-9-1`, SQE, AQE, GMU and ZAP in that order. The 7.9.0 descriptor at `0x2a10` uses the same four names. Both refer to `adreno_gen7_9_0_hwsched_gpudev`. The file prefix alone cannot distinguish those cores.
3. **SQE and AQE.** `gen7_microcode_read` uses `+0x58`. `gen7_hwsched_first_open` calls it at `0x42058` and conditionally uses `+0x60` at `0x42064–0x42080`. The descriptor has the tested feature bit set. `adreno_get_firmware` at `0xb8–0xf8` skips four bytes, copies the rest, and takes the word at file `+4` as the version. Its alternate decoding branch needs a low nibble of `0xa`. The two words here end in `1` and `3`. `adreno_prop_ucode_version` reads the saved pair at `0x4f6c–0x4f78`. Payload sizes are 84,752 bytes (21,188 words) and 33,172 bytes (8,293 words). The low 24 bits of each file's word at `+8` agree with these word counts.
4. **GMU.** `gen7_gmu_parse_fw` reads descriptor `+0x68` at `0x3a7bc`. The file has 11 length-zero metadata records and four data records. Each header is 16 bytes. `gen7_gmu_vma` at `.data+0x6ce8` maps DTCM from `0x10004000` for `0x4000` bytes. `gen7_gmu_load_fw` at `0x38e64–0x38e7c` and `0x38f80–0x38f90` uses word base `0x1c400`. `gen7_gmu_version_info` at `0x39978` reads five consecutive words starting at `0x1d3f8`. This maps to `0x10004000 + 4 * (0x1d3f8 - 0x1c400) = 0x10007fe0`. The last record starts at file `0x132d4`, with target `0x10007fdc`, length `0x18` and data at `0x132e4`.

The five **initial GMU words** at file `0x132e8–0x132fb` are `0x40020014`, `0xffffffff`, `0x40020010`, `0x00000000` and `0x20060001`. The driver compares the first with the core's expected version at `0x39a04–0x39a10`. In `gen7_hwsched_first_open`, the load, version read and device start calls are at `0x422cc`, `0x42338` and `0x423dc`. The file supplies the initial values. Runtime register contents, HFI negotiation and a semantic release string remain unverified.

## GPU driver resources

`/vendor_dlkm/lib/modules/msm_kgsl.ko` matches `qcom,kgsl-3d0` (`modules.alias` lines 242–243). It appears at line 401 of `modules.load`. Both KGSL and the battery module carry `vermagic=6.1.68-android14-11-maybe-dirty SMP preempt mod_unload modversions aarch64`. Neither has a separate `version=` field. `kgsl_prop_version` at `0x6c7a4–0x6c7c4` prepares four 32-bit values `(3, 14, 3, 1)` for the version property. The userspace build and firmware versions have separate sources.

`modules.dep` line 75 lists `msm_sysstats`, `msm_hw_fence`, `msm_performance`, `llcc-qcom`, `qcom_va_minidump` and `coresight`. `modules.softdep` line 7 names `arm_smmu`, `nvmem_qfprom` and `socinfo` as pre-dependencies. The ELF dependency list also names providers such as `cmd-db`, `clk-qcom`, `qcom-dcvs` and `qcom_iommu_util`. The local module list cannot resolve all providers. `gpucc-cliffs.ko` advertises `qcom,cliffs-gpucc`. Its presence alone does not identify the clock provider for `pineapple`.

| KGSL reference | Resource names read by the code |
| --- | --- |
| `adreno_device_probe` `0xb9c–0x1288`, `adreno_of_parse_pwrlevels` `0x5544–0x554c` | `qcom,gpu-pwrlevel-bins`, `qcom,speed-bin`, `qcom,gpu-pwrlevels`, `qcom,gpu-freq`, `qcom,bus-freq`, `kgsl_3d0_reg_memory`, `kgsl_3d0_irq`, `cx_dbgc` |
| `gen7_gmu_probe` `0x3b2b8–0x3b714`, `gen7_load_pdc_ucode` `0x38798` | `rscc`, `rdpm_cx`, `rdpm_mx`, `gmu`, `gmu_ao_blk_dec0`, `gmu_pdc`, `qcom,gmu-freq-table`, `qcom,gmu-perf-ddr-bw`. The GMU IRQ name is `gmu`. |
| `gen7_hwsched_hfi_probe` `0x4889c`, `gen7_gmu_enable_clks` `0x3af98–0x3afb4` | `hfi` interrupt, `gmu_clk` and `hub_clk` |
| `kgsl_bus_init` `0x7110c–0x71230`, `kgsl_pwrctrl_probe_regulators` `0x7bb50–0x7bb8c` | `qcom,bus-table-ddr%d`, `qcom,bus-table-ddr`, `gpu_icc_path`, `vddcx`, `vdd` |
| `kgsl_iommu_bind` `0xa128c–0xa1378` | `iommus`, `qcom,adreno-smmu`, `gfx3d_user`, `gfx3d_lpac` |

These references include optional and variant-specific resources. They establish lookup names. The selected device tree, physical addresses, IRQ numbers, frequency bins and live clock rates remain unknown from this analysis. `/vendor/etc/thermal-engine.conf` has a `SKIN_GPU_MONITOR` section with action values `834000000`, `680000000`, `500000000` and `366000000` and a separate `BATTERY_CHARGING_CTL` section. The file records thermal policy. It cannot establish the full GPU frequency table.

### Android userspace

`/vendor/build.prop` lines 580–583 select `adreno` for Vulkan and EGL. `/vendor/etc/ueventd.rc` line 86 names `/dev/kgsl-3d0`. `libgsl.so` contains that path at `0x6979f`. The following paths are relative to `/vendor/lib64/`.

| Resource | Bytes | Evidence |
| --- | ---: | --- |
| `egl/libGLESv2_adreno.so` | 5,744,144 | At `0x3a87d`, `V@0744.19 (GIT@e0e02d5532, I87746daaa7, 1704430248) (Date:01/05/24)`. Shader compiler `E031.42.23.12` at `0x3b0c2`. |
| `hw/vulkan.adreno.so` | 4,410,848 | `0744.19` at `0x1f374`. Same build identifiers, date and compiler at `0x1aab5–0x1ab31`. |
| `libgsl.so`, `libadreno_utils.so`, `libllvm-glnext.so` | 2,163,488 / 81,480 / 1,523,832 | All three are `DT_NEEDED` entries in both GLESv2 and Vulkan. |
| `egl/libEGL_adreno.so`, `egl/libGLESv1_CM_adreno.so`, `libOpenCL_adreno.so` | 48,088 / 266,520 / 167,880 | Other packaged graphics and compute libraries. |

`ro.gfx.driver.1` names `com.qualcomm.qti.gpudrivers.pineapple.api34`. Its 8,503-byte APK under `/vendor/app/` has four ZIP entries. The binary manifest declares version `0.1.0`, code `4096` and `hasCode=false`. The other entries are `resources.arsc` and two empty text assets. There is no native driver library inside the APK. `/vendor/gpu/kbc/` separately contains `sequence_manifest.bin` (2,684 bytes), `unified_kbcs_32.bin` (2,981,890), `unified_kbcs_64.bin` (3,009,594) and `unified_ksqs.bin` (350,216). No KGSL firmware selection was inferred from those files.

## Offline reproduction

The original pass used 7-Zip 26.00 to check the LP extent inventory, Python 3.13 to walk ext4 and parse ELF, and Capstone 5.0.7 for static disassembly. All offsets below refer to this image. The SHA-256 of its slot-0 header and tables covers **only** `0x550` bytes starting at `0x3000`. No full-image hash was calculated.

```powershell
& 'C:/Program Files/7-Zip/7z.exe' l -slt -tLP 'D:/FastBOOT/NX769J/Official/9008/super.img' |
    Select-String -Pattern '^Path = (odm|vendor|vendor_dlkm)_[ab](\.img)?$' -Context 0,6
```

The primary geometry at `0x1000` specifies three 65,536-byte metadata slots. Slot 0 uses LP 10.2 with a 256-byte header and 1,104 bytes of tables. The geometry, header and table SHA-256 checks passed. The partition and extent descriptors begin at header `+80` and `+92` respectively. A linear extent's target sector times 512 gives the first byte in the image.

| File | Inode | Bytes | SHA-256 |
| --- | ---: | ---: | --- |
| `/vendor_dlkm/lib/modules/qti_battery_charger.ko` | 208 | 119,872 | `328f7364f29aa395d74a81285290bc657cd3fada6ca56daeaf859d115992b440` |
| `/vendor_dlkm/lib/modules/msm_kgsl.ko` | 134 | 2,558,336 | `5033ff78e9ccf0013d7f21b0d839cd49c5a4e57cf8795e00bbac977165daa708` |
| `/vendor/bin/hw/android.hardware.health-service.qti` | 178 | 2,127,800 | `dec233adb7cb6246a6bb00e93026eb732126bff4d4bdc4e53135727ae9209e29` |
| `/vendor/bin/battery_record_daemon` | 67 | 41,928 | `345a761fb4af8b97df2c1a463b2b2485337b6c220d47aed43c6c80bb0c622570` |
| `/vendor/lib64/libgsl.so` | 2658 | 2,163,488 | `c8fc82e7ae91144eb3e3b0e23fa3f8b03a016bb9df8754d57f7bc6fcab0eafef` |
| `/vendor/lib64/egl/libGLESv2_adreno.so` | 2363 | 5,744,144 | `f8c4d3dc626848e767582412fc9a0872ec9a87b3a251b0731416bccd2ee61b29` |
| `/vendor/lib64/hw/vulkan.adreno.so` | 2424 | 4,410,848 | `25f7306512409761d5ab1cb71b7aff7ca5f68ef1563bba8a2e9390045aa7af90` |

Run the Python blocks in order in a shared namespace from the board checkout root with `python -B`. The first block uses the inode numbers above to reproduce the file hashes in memory. The original directory walk started at inode 2 and followed ext4 directory entries without following links. The selected files all have depth-zero extents. KGSL has holes at logical ranges `[0x7000, 0x8000)` and `[0x115000, 0x118000)`. Both ZAP names share their first two blocks and have different final blocks.

```python
from hashlib import sha256
from struct import unpack_from as unpack, iter_unpack

image = open('D:/FastBOOT/NX769J/Official/9008/super.img', 'rb')

def read_at(offset, size):
    image.seek(offset)
    data = image.read(size)
    assert len(data) == size
    return data

assert sha256(read_at(0x3000, 0x550)).hexdigest() == (
    '16de1dc2bece4af2f9f5124d80deb4442857366e0527c0b089e783e2a9202d9f')
O, V, D = 0x100000, 0x1c7300000, 0x22b100000

def member(base, ino):
    sb = read_at(base + 1024, 1024)
    assert unpack('<H', sb, 56)[0] == 0xef53
    assert (1024 << unpack('<I', sb, 24)[0]) == 4096
    assert unpack('<H', sb, 88)[0] == 256
    group, pos = divmod(ino - 1, unpack('<I', sb, 40)[0])
    table, = unpack('<I', read_at(base + 4096 + group * 32 + 8, 4))
    node = read_at(base + table * 4096 + pos * 256, 256)
    size, = unpack('<I', node, 4)
    assert node[108:112] == bytes(4) and size <= 6_000_000
    magic, count, limit, depth = unpack('<4H', node, 40)
    assert magic == 0xf30a and depth == 0 and count <= limit <= 4
    buf = bytearray(size)
    for i in range(count):
        block, length, hi, lo = unpack('<IHHI', node, 52 + 12*i)
        start = block * 4096
        n = min(length * 4096, size - start)
        assert 0 < length <= 32768 and n > 0
        buf[start:start+n] = read_at(base + ((hi << 32) + lo) * 4096, n)
    print(hex(base), ino, size, sha256(buf).hexdigest())
    return bytes(buf)

for base, ino in [(O, 15), (V, 526), (D, 14)]:
    print(next(s for s in member(base, ino).splitlines() if b'build.fingerprint=' in s))
bat, kgsl = member(D, 208), member(D, 134)
health, daemon, gsl = (member(V, i) for i in (178, 67, 2658))
gles, vk = member(V, 2363), member(V, 2424)
aqe, sqe, zap, backup, gmu = (member(V, i) for i in range(1938, 1943))
image.close()
```

The second block decodes the three split BTF enums and joins them to the maps. `.BTF` starts at module file `0x19a63`. Its local string section starts at `.BTF+0x172c`. The first local string, `zte_misc_ops`, has name offset `0x219112` in the struct at `.BTF+0x54`. Subtract that base for local names. The enum values are explicit signed 32-bit fields. The missing base kernel BTF prevents a full decode of shared types.

```python
btf = bat[0x19a63:0x19a63+0x2e98]
assert unpack('<H', btf)[0] == 0xeb9f
strings = btf[0x172c:]
bias, = unpack('<I', btf, 0x54)
assert bias == 0x219112 and strings.startswith(b'zte_misc_ops\0')

def name(offset):
    assert 0 <= offset - bias < len(strings)
    return strings[offset-bias:].split(b'\0', 1)[0].decode()

for at, table, count in [(0x544, 0x8388, 39), (0x690, 0x82e0, 16), (0x740, 0x8320, 11)]:
    key, info, width = unpack('<III', btf, at)
    assert (info >> 24, info & 65535, width) == (6, count + 1, 4)
    print(name(key))
    for j in range(count + 1):
        label, value = unpack('<Ii', btf, at + 12 + 8*j)
        assert value == j
        psy = unpack('<I', bat, table + 4*value)[0] if value < count else None
        print(value, name(label), psy)

for psy, (delta,) in enumerate(iter_unpack('<i', bat[0x80ac:0x80ac+41*4]), 33):
    if 0x2f98 + delta != 0x2fb8:
        print('getter exception', psy, hex(0x2f98 + delta))
```

The last standard-library block resolves the core's filename relocations and prints the firmware words. In this ELF, symbol `0x3247` is section 28 (`.rodata.str1.1`, file `0x10a118`). `.rela.rodata` starts at `0x1ba7e8` and each entry occupies 24 bytes.

```python
fields = {0x2b18, 0x2b58, 0x2b60, 0x2b68, 0x2b78}
for offset, info, addend in iter_unpack('<QQq', kgsl[0x1ba7e8:0x1ba7e8+0xfb58]):
    if offset in fields:
        assert (info >> 32, info & 0xffffffff) == (0x3247, 257)
        print(hex(offset), kgsl[0x10a118+addend:].split(b'\0', 1)[0])
        fields.remove(offset)
assert not fields
for fw in (sqe, aqe):
    version, length = unpack('<II', fw, 4)
    assert version & 15 != 10 and (length & 0xffffff) == (len(fw) - 4) // 4
    print(hex(version), len(fw) - 4)
pos = 0
while pos < len(gmu):
    target, size, kind, value = unpack('<4I', gmu, pos)
    print(hex(pos), hex(target), hex(size), hex(kind), hex(value))
    pos += 16 + size
assert pos == len(gmu) and (target, size) == (0x10007fdc, 0x18)
print([hex(v) for v in unpack('<5I', gmu, pos - size + 4)])
```

For the instruction checks, use an AArch64 disassembler on the logical files. `qti_battery_charger.ko` and `msm_kgsl.ko` have `.text` file offsets `0x2368` and `0x24ff8`. Resolve external calls and string targets through `.rela.text`. The two Android executables retain a compressed ELF symbol table in `.gnu_debugdata`, readable with Python `lzma.decompress`. Their `.text` file offsets equal the virtual addresses shown above. This optional block uses an existing Capstone installation.

```python
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
arm64 = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
for data, base, start, end in [
    (bat, 0x2368, 0x2f84, 0x303c), (bat, 0x2368, 0x21ec, 0x2208),
    (health, 0, 0x1db64, 0x1dcac), (health, 0, 0x1dd44, 0x1dd70),
    (daemon, 0, 0x5680, 0x5734), (gsl, 0, 0xc35f0, 0xc3610),
    (kgsl, 0x24ff8, 0xb8, 0xfc), (kgsl, 0x24ff8, 0x3998c, 0x39a14),
]:
    for ins in arm64.disasm(data[base+start:base+end], start):
        print(hex(ins.address), ins.mnemonic, ins.op_str)
```

### Check the local stock files in memory

The first Python block above supplies the five logical stock files. This check uses only those bytes and the four local files in `.cache/gpu-firmware/`. It needs no disassembler or temporary directory.

```python
from io import BytesIO
from itertools import product
from pathlib import Path
from scripts import nx769j_gpu_firmware as gpu

stock = {'gen70900_sqe.fw': sqe, 'gmu_gen70900.bin': gmu,
         'gen70900_aqe.fw': aqe, 'gen70900_zap.mbn': zap}
cache = Path('.cache/gpu-firmware')
reference = {name: (cache / name).read_bytes() for name in stock}
assert gpu.check_directory(cache, 'reference')['ok']
assert unpack('<I', reference['gen70900_sqe.fw'], 4)[0] == 0x01520181

def check(files, profile='auto'):
    return gpu.check_firmware(lambda name: BytesIO(files[name]), profile)

counts = {'pass': 0, 'wrong profile': 0, 'mixed': 0}
for sources in product(('stock', 'reference'), repeat=4):
    files = {n: (stock if src == 'stock' else reference)[n] for n, src in zip(stock, sources)}
    expected = sources[0] if sources[0] == sources[3] else None  # SQE and ZAP
    for requested in ('auto', 'stock', 'reference'):
        report = check(files, requested)
        assert report['detected'] == expected
        assert report['ok'] == (expected is not None and requested in ('auto', expected))
        if expected is None:
            assert report['error'] == 'mixed firmware profiles'
            counts['mixed'] += 1
        else:
            counts['pass' if report['ok'] else 'wrong profile'] += 1
print(counts)
for release in (stock, reference):
    assert not check({**release, 'gen70900_zap.mbn': backup})['ok']
```

Both complete releases passed their explicit check and `auto`. Each failed the other profile. The 16 source combinations in three modes produced 16 passes, 8 wrong-profile rejections and 24 mixed-set rejections. The shared GMU and AQE bytes make several combinations identical. Substituting the `.back` file for ZAP failed for both releases. The [host tests](../scripts/test_nx769j_gpu_firmware.py) cover missing members, length changes, same-size corruption and malformed manifests without vendor binaries.
