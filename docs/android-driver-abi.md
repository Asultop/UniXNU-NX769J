# NX769J Android driver comparisons

The [host checker](../scripts/check-nx769j-android-abi.py) compares board code
with selected AArch64 instructions in nine Android modules. It builds a C++17
bridge in a temporary directory and runs instruction slices in Unicorn with
private data and stack mappings. No kernel module is loaded by this test.

## Reproduce the RAM42 checks

Use Linux or WSL with `c++`, Python 3, `pyelftools` and `unicorn`. From the
board checkout, use the saved Android survey and module directories, or replace
them with equivalent local inputs. Keep modules, the live FDT and samples private.

```sh
live=out/ios27/android-live-20261215
python3 -B scripts/check-nx769j-android-abi.py \
  --modules "$live" out/ios27/ram39/rea out/ios27/ram37-rails out/ios27/ram41 \
  --fdt "$live/android.dtb" --samples "$live"/sample-?.csv
```

The first matching `H<name>.ko` or `<name>.ko` in directory order must match
both pins in `PINS`. A different build needs a fresh instruction review.
`--fdt` exercises board routes and the KGSL feature tables. `--samples` adds
CSV replay. For a separate live check on the same Android build, append
`--adb adb --serial "$ANDROID_SERIAL"` using the connected Android transport.
This checks the loaded Build IDs, FDT digest when supplied, and selected sysfs
readings. The offline replay works without ADB, CDC or EDL.

## Results on December 15, 2026

| Modules | Host comparison |
| --- | --- |
| `qcom-cpufreq-hw` | 2,056 row cases, 1,440 write arguments, 256 states and 42 request reads |
| `zte_tpd`, `pinctrl-pineapple` | 256 address pairs, 712 checksums, seven touch and two fan pin groups |
| `msm_kgsl` | 14 active levels, performance and bandwidth tables, 4,242 DCVS requests, 150 private queue writes, 75 capacity rejections, 64 inline replies, ACD and CP/LPAC layouts |
| `smp2p`, `qti_battery_charger`, `bcl_pmic5` | 16 AP layouts, 320 stop stores and notification branches, 11 GETs, 12 battery reply cycles and 1,536 ADC cases |
| `soc_fan`, `pwm-qti-lpg` | 72 readbacks, 12 effective requests and 7,296 PWM configurations |

The offline comparison passed all nine pins and replayed 98 rows. The saved
`out/ios27/ram42/abi-final.log` also records a separate Android session with
nine matching loaded Build IDs, 110 regular and six boost rates. The
[Android survey](NX769J-ANDROID-HARDWARE-REFERENCE.md) identifies the device
inputs. The SMP2P comparison was added after the RAM42 kernel build.

These checks cover the exercised encodings and values. Live interrupt delivery,
DMA ownership, battery freshness on XNU, cooling, touch delivery and GPU output
each need an independent board observation. SMP2P is the remote-processor
signalling protocol. XNU secondary CPU startup uses a separate ArmCpu path.
