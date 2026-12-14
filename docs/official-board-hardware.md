# NX769J hardware in the stock device trees

The saved Android handoff matches **vendor_boot DTB 2 (Pineapple v2) and
DTBO entry 16 (Pineapple MTP)**. Indices start at zero. The strongest panel
match is **BF068 RM692H0 Magic9, 1116 x 2480**. The display selector and the
Goodix touchscreen both name it. Following the primary display's default
alone would give a different panel and resolution.
[Run the offline comparison](#reproduce-the-comparison) from the repository root.

| Area | Base DTB 2 | Board overlay and saved handoff |
| --- | --- | --- |
| CPU | Eight affinities, four EPSS domains | Same mapping, `0 0 3 3 3 1 1 2` in CPU order |
| Thermal | Three TSENS banks, 44 channels, 73 zones | Same banks, 101 zones, additional cooling maps and a PM8550 fan |
| Display | SDE, two DSI controllers and two PHYs | Connectors, 38 panel definitions, panel supplies and splash reservation. The handoff adds a display selector. |
| Touch | QUPv3 SE4 SPI disabled | SPI enabled, one Goodix device on chip select 0, linked to Magic9 |
| GPU | `Adreno750v2`, chip ID `0x43051401`, two power tables | Same GPU identity and tables. Cooling maps targeting KGSL increase from 8 to 17. |

This is an offline comparison of three files. All addresses, limits and
relationships below come from their FDT data. No firmware ran and no device
or guest was contacted. Boot, storage, active clocks, temperatures, scanout,
touch reports and GPU execution remain untested here.

## Inputs and identification

`V` means base DTB 2, `O` means DTBO entry 16, and `A` means the saved
`out/menu-hardware-20261211-175320/android-abl.dtb`. Both images come from
`D:/FastBOOT/NX769J/Official/9008/`. Offsets in this report are absolute file
offsets unless marked otherwise. SHA-256 covers the exact bytes indicated.

| File or byte range | Bytes | SHA-256 |
| --- | ---: | --- |
| `vendor_boot.img` | 100663296 | `c479245c1623d8ed1f41697c44c71a42251b6b1350d5d9a59d2fe0f45f60b1b4` |
| `dtbo.img` | 8388608 | `9fecb376b61a343a3d07a87b1a3bdae5f4d85b40bd90b3396183398fd67c91b4` |
| `A` (`android-abl.dtb`) | 854803 | `48eb7ad00072dc28988f4146a444371ae1519798ed2bead5620309feb496145a` |
| Vendor DTB region at `0x84e000` | 2764882 | `a83604abbf7dc60b8cf86ddf33d4dca34b83113fa79d37d8fde09a0e97f801dd` |
| `V` at `0x8b5cac` | 585254 | `cf6d934481ab63ccbd9c59c65f0cce95e4fa7e824de6c7627eee82bc7fdb5d01` |
| `O` at `0x310c8a` | 549771 | `6e9e1f04fae4c28a6c3993fd96052a5ab06a5ba709f9ef5930ff5d24c9b2bc7c` |
| [Parser](../scripts/fdt.py) | 4478 | `f8d2670cf9ebb6ca09bf3800e31c0864a19a4071aa0a4a2ff487a292c31a316f` |

### Which base and overlay fit?

The little-endian `VNDRBOOT` v4 header gives a 4096-byte page, a 2128-byte
header and an 8701235-byte vendor ramdisk. Round the header and ramdisk sizes
up separately to whole pages and add them. The resulting DTB region spans
`[0x84e000, 0xaf1052)`. Walking by each big-endian FDT `totalsize` consumes
that range exactly. There is no page rounding between these six trees.

| Index | Offset | Bytes | Model suffix | `qcom,msm-id` (hex cells) | Paths missing from A |
| ---: | --- | ---: | --- | --- | ---: |
| 0 | `0x84e000` | 212564 | Cliffs SoC | `266 10000` | 369 |
| 1 | `0x881e54` | 212568 | Cliffs 7 SoC | `278 10000` | 369 |
| 2 | `0x8b5cac` | 585254 | Pineapple v2 SoC | `22d 20000` | 0 |
| 3 | `0x944ad2` | 588573 | Pineapple SoC | `22d 10000` | 26 |
| 4 | `0x9d45ef` | 581302 | PineappleP v2 SoC | `241 20000` | 0 |
| 5 | `0xa624a5` | 584621 | PineappleP SoC | `241 10000` | 26 |

Only bases 2 and 3 have the same 1632 entries in `/__symbols__` as A.
Only bases 2 and 4 match A's `qcom,chipid` at `/soc/qcom,kgsl-3d0@3d00000`.
The intersection selects 2. Base 4 has 1627 symbols and lacks ten paths that
both V and A contain. Base 3 describes `Adreno750` with ID `0x43051400`.

The big-endian DT table has magic `0xd7b7ab1e`, version 0, 32-byte header,
26 contiguous 32-byte records starting at `0x20`, and declared size `0x664e35`.
All record ID, revision and custom words are zero. Use each record's size and
offset, even though the table advertises a 4096-byte page. Record 16 at
`0x220` points to `[0x310c8a, 0x397015)`.

Only O matches all four root properties of A byte for byte.

| Property | V | O and A |
| --- | --- | --- |
| `model` (after `Qualcomm Technologies, Inc.`) | Pineapple v2 SoC | Pineapple MTP |
| `compatible` in order | `qcom,pineapple` | `qcom,pineapple-mtp`, `qcom,pineapple`, `qcom,pineapplep-mtp`, `qcom,pineapplep`, `qcom,mtp` |
| `qcom,msm-id` | `<0x22d 0x20000>` | `<0x22d 0x20000 0x241 0x20000>` |
| `qcom,board-id` | `<0 0>` | `<8 0>` |

Entries 15 and 16 both carry the Magic9 panel, Goodix `brl-d` and fan.
Entry 15 lists revision `0x10000` for both SoCs. QRD entry 20 shares O's
SoC list but has board ID `<0xb 0>`. Use the MTP identity for this capture.
The base and overlay indices are inferred from these comparisons. The files
do not establish a selection history or the identity of every NX769J SKU.

### How the overlay was compared

[The FDT walker](../scripts/fdt.py) returns paths and raw property bytes.
For each of O's 82 fragments, follow the `target` entry from `/__fixups__`
through V's `/__symbols__`, then append the suffix after `/__overlay__`.
All 187 external labels resolve. The 1753 overlay path occurrences map to
1415 distinct paths in A. Of those, 1298 are absent from V. All 3604 V paths
survive in A. The union accounts for 4902 of A's 4907 paths. Five other paths
remain unattributed. None is in the comparison scope.

For repeated destination properties, keep the last occurrence in FDT walk
order. Resolve external references by symbol and local references by the byte
offsets in `/__local_fixups__` and O's own phandles. Express each target with
A's phandle before comparing bytes. **All 5543 distinct path/property pairs**
written by O in scope match A, excluding phandle definitions. These cover
thermal zones, display and panel supplies, splash, touch and fan resources.
The comparison does not assume a global phandle offset or reproduce a full
bootloader merge. For example, the local `pinctrl-0` fixup at byte 0 under
`/fragment@37/__overlay__/display_gpio_regulator@1` has no overlay-local
target. That node is outside the filter and is not counted as checked.

The [comparison tool](../scripts/nx769j_stock_fdt.py) also compares inherited
properties, including the CPU, EPSS, L3, TSENS, KGSL power tables, GMU, GPU
clock and IOMMU nodes. It compares inherited values as bytes, not as a
general equivalence test for trees with different phandle numbering. Only
cells marked by overlay fixups are translated. A supplies the target IDs,
not the expected paths or resource values.

FDT cells below are big-endian. `/soc` uses one address and one size cell.
`/cpus` uses two address cells and no size cell. `/reserved-memory` uses two
of each. A range is written as `base / size`. Interrupt numbers below are the
middle cell of stock GIC `<0 N 4>` specifiers unless otherwise stated.

## CPU and EPSS

V and A have identical properties throughout `/cpus` and at
`/soc/qcom,cpufreq-hw`. The controller is `qcom,cpufreq-epss`, phandle `7`,
with `#freq-domain-cells = <1>`. Each CPU's `qcom,freq-domain` contains
`<7 domain>`. `reg-names` runs from `freq-domain0` to `freq-domain3`.
The `dcvsh0_int` through `dcvsh3_int` numbers in that order are 30, 31, 19
and 738. `xo` uses the RPMh clock provider with index 0 and `alternate` uses
`/soc/clock-controller@100000` with index `0x1a`.

| Physical CPU | Node below `/cpus` | Domain | EPSS base, size `0x1000` | `capacity-dmips-mhz` | TSENS bank and channels | Zone names below `/soc/thermal-zones` |
| ---: | --- | ---: | --- | ---: | --- | --- |
| 0 | `cpu@0` | 0 | `0x17d91000` | 1024 | 1, 4 | `cpu-0-0-0` |
| 1 | `cpu@100` | 0 | `0x17d91000` | 1024 | 1, 5 | `cpu-0-1-0` |
| 2 | `cpu@200` | 3 | `0x17d94000` | 1792 | 0, 5-6 | `cpu-2-0-{0,1}` |
| 3 | `cpu@300` | 3 | `0x17d94000` | 1792 | 0, 7-8 | `cpu-2-1-{0,1}` |
| 4 | `cpu@400` | 3 | `0x17d94000` | 1792 | 0, 9-10 | `cpu-2-2-{0,1}` |
| 5 | `cpu@500` | 1 | `0x17d92000` | 1792 | 0, 11-12 | `cpu-1-0-{0,1}` |
| 6 | `cpu@600` | 1 | `0x17d92000` | 1792 | 0, 13-14 | `cpu-1-1-{0,1}` |
| 7 | `cpu@700` | 2 | `0x17d93000` | 1894 | 1, 1-3 | `cpu-1-2-{0,1,2}` |

All eight nodes use `qcom,kryo`, `enable-method = "psci"` and `reg = <0 N>`
with `N` increasing by `0x100`. The trees give no per-core Cortex names.
`dynamic-power-coefficient` is 100 for CPU0-1, 238 for CPU2-6 and 588 for
CPU7. Neither these coefficients nor capacity values specify operating MHz.
The CPU and EPSS nodes have no explicit operating-point table. The unchanged
`/soc/qcom,dcvs/l3` describes `l3-base` at `0x17d90000 / 0x4000` and
`l3tbl-base` at `0x17d90100 / 0xa0` separately. The declared `l3-base` extent
ends at `0x17d94000` (exclusive). It overlaps the domain 0, 1 and 2 windows.
The overlap alone does not assign those domains to the L3 controller.

Use the physical `reg` affinity to look up the domain. Preserve the split
between CPUs 2-4 and 5-6 even though they have equal capacity. Keep L3 outside
the CPU domain list. No EPSS LUT contents, current frequency or CPU online
mask can be recovered from these properties.

## Thermal sensors, cooling and fan

The three `qcom,tsens-v2` nodes are identical in V and A. Each has
`#thermal-sensor-cells = <1>` and two `reg` pairs, each of length `0x1ff`.
The table preserves stock order because these nodes omit `reg-names`.

| Node | First base | Second base | `#qcom,sensors` | Phandle | `uplow`, `critical` |
| --- | --- | --- | ---: | --- | --- |
| `/soc/tsens0@c228000` | `0x0c228000` | `0x0c222000` | 15 | `0x5c` | 506, 640 |
| `/soc/tsens1@c229000` | `0x0c229000` | `0x0c223000` | 16 | `0x7b` | 507, 641 |
| `/soc/tsens2@c22a000` | `0x0c22a000` | `0x0c224000` | 13 | `0x8e` | 508, 642 |

All 44 channels resolve to zones via `thermal-sensors = <provider channel>`.
The CPU table covers 15 `cpu-*` channels. Bank 0 channels 1-4 are separate
`cpuss-0` through `cpuss-3` zones. Bank 2 channels 1-8 are `gpuss-0` through
`gpuss-7`. Channel 0 on each bank is `aoss-0`, `aoss-1` or `aoss-2`.

The CPU associations above follow each zone's `cooling-maps` to the referenced
pause and hotplug devices and their `qcom,cpus` or `qcom,cpu` properties.
For example, `cpu-2-0-0` has sensor `<0x5c 5>`. Its `cpu200_cdev` references
`/soc/qcom,cpu-pause/cpu2-pause`, which points to `/cpus/cpu@200` in EPSS
domain 3. The association describes the cooling target. Physical sensor
placement requires separate evidence.

### What the board adds

All 454 original paths below `/soc/thermal-zones/` retain their properties.
O's fragments `1, 3, 5, 7, 9, 12, 13, 15` target `thermal_zones` and account
for 178 additional descendants. Counting `thermal-sensors`, `temperature`
and `cooling-device` properties gives the following totals.

| Tree | Zones | Trips | Cooling maps | Maps referencing KGSL |
| --- | ---: | ---: | ---: | ---: |
| V | 73 | 219 | 61 | 8 |
| A | 101 | 291 | 99 | 17 |

- The base CPU pause and hotplug trip pairs are `110000/10000` and
  `112000/12000` for CPU0-1, `108000/8000` and `110000/10000` for CPU2-7.
  Each pair gives `temperature/hysteresis` in millidegrees Celsius. The eight
  `gpuss-*/trips/tj_cfg` pairs are `110000/5000` and target KGSL.
- Fragment 13 adds `skin-msm-therm` and `xo-therm` on
  `/soc/qcom,spmi@c42d000/qcom,pmk8550@0/vadc@9000`, channels `0x144` and
  `0x44`. Fragment 15 links `xo-therm/trips/xo-config0` (`78000/8000`)
  to `apc1-pause` and KGSL among others. `xo-config1` (`80000/10000`)
  references CPU3-7 hotplug devices. `display-test-config1` through `4`
  each carry `125000/1000` and map to `/soc/qcom,userspace-cdev/display-fps`
  states 1-4. These state numbers give no refresh rates.
- The nine added KGSL references in O under `/__fixups__/msm_gpu` cover `socd`,
  `pm8550-bcl-lvl0..2`, `pm8550b-bcl-lvl0..2`, `pm8550vs_d_tz` and `xo-therm`.
  `socd` points to `qcom,pm8550b@7/bcl-soc`. Keep its raw trip value `98` and
  the BCL level values separate from temperature measurements.

Fragment 85 adds `qcom,fan@ef00` (`soc,fan`) and `pwms@eb00` (`qcom,pwm-lpg`)
below `/soc/qcom,spmi@c42d000/qcom,pm8550@1`. The fan uses TLMM GPIO 173
for `fan,en-gpio`, 174 for `fan,speed-gpio` and PM8550 `pinctrl@8800` GPIO 9
for `fan,pwm-gpio`. Fragments 83 and 2 contain the corresponding pin groups.
The `fan` child has `pwms = <0x80d 0 1000000>` in A. No `cooling-device`
in these zones references the fan's phandle `0x814`.

Keep separate sensor, trip and cooling-target tables. Preserve the stock
range lengths and distinguish the TSENS and PMIC providers. The fan wiring
does not establish a fan curve, measured speed or an active cooling policy.

## Display and panel selection

V already has the SDE and DSI hardware. Fragments 31 and 42 repeat the
controller definitions and add panel data. The SDE subtree grows from 10
to 198 paths including its root. The `reg` properties below agree between V
and A. Node names in this table are relative to `/soc`.

| Node | `compatible` | Named ranges in A |
| --- | --- | --- |
| `qcom,mdss_mdp@ae00000` | `qcom,sde-kms` | `mdp_phys` `0xae00000 / 0x84000`, `vbif_phys` `0xaeb0000 / 0x2008`, `regdma_phys` `0xaf80000 / 0x7000`, `ipcc_reg` `0x400000 / 0x2000` |
| `qcom,mdss_dsi_ctrl0@ae94000` | `qcom,dsi-ctrl-hw-v2.8` | `dsi_ctrl` `0xae94000 / 0x1000`, `mdp_intf_base` `0xae36000 / 0x300` |
| `qcom,mdss_dsi_ctrl1@ae96000` | `qcom,dsi-ctrl-hw-v2.8` | `dsi_ctrl` `0xae96000 / 0x1000`, `mdp_intf_base` `0xae37000 / 0x300` |
| `qcom,mdss_dsi_phy0@ae95500` | `qcom,dsi-phy-v5.2` | `dsi_phy` `0xae95000 / 0xa00`, `pll_base` `0xae95500 / 0x400`, `dyn_refresh_base` `0xae94200 / 0xa0` |
| `qcom,mdss_dsi_phy1@ae97500` | `qcom,dsi-phy-v5.2` | `dsi_phy` `0xae97000 / 0xa00`, `pll_base` `0xae97500 / 0x400`, `dyn_refresh_base` `0xae96200 / 0xa0` |

Both controllers also list `disp_cc_base` at `0xaf0f000 / 4`. SDE has interrupt
`<0 83 4>`. Its phandle changes from `0x506` to `0x6cb`. Both controllers'
`interrupt-parent` references follow SDE, with local specifiers `<4 0>`
and `<5 0>`. A's SDE `connectors` starts with `/soc/qcom,dsi-display-primary`
and `/soc/qcom,dsi-display-secondary`. Neither connector exists in V.

### Resolving the two panel references

Fragment 31 contains 38 `qcom,mdss-dsi-panel-name` properties and fragment 42
contains 37. Repeated paths collapse to 38 panel definitions in A. Read the
following two node names under `/soc/qcom,mdss_mdp@ae00000/`.

| Evidence in A | Panel node | Declared modes |
| --- | --- | --- |
| `qcom,dsi-default-panel` on the primary connector, `0x6d5` | `qcom,mdss_dsi_vtdr6130_fhd_plus_cmd` | 1080 x 2400 at 144, 120, 90 and 60 Hz |
| Display selector and Goodix `panel`, `0x6b6` | `qcom,mdss_dsi_bf068_rm692h0_6p8_magic9_dsc_cmd` | 1116 x 2480 at 60, 90 and 120 Hz |

Fragments 35 and 46 both set the primary default to VTDR6130, using local
phandles `0x8f` and `0xda`. Only fragment 31 contains the Magic9 definition,
with local phandle `0xbb`. Fragment 73 links the touchscreen to it. A has
one matching display selector in `/chosen/bootargs`, absent from V and O.

```text
msm_drm.dsi_display0=qcom,mdss_dsi_bf068_rm692h0_6p8_magic9_dsc_cmd:
```

The Magic9 `qcom,mdss-dsi-panel-name` is
`BF068_RM692H0_Full_Screen_MAGIC9_DSC_FHD_6P8Inch`. It specifies OLED,
`dsi_cmd_mode`, controller 0, PHY 0, four lanes with `lane_map_0123` and
`qcom,mdss-dsi-bpp = <24>`. All three children of
`qcom,mdss-dsi-display-timings` use DSC, 10 bits per component, 10 compressed
bits per pixel, two 558 x 20 slices per packet and topology `<2 2 1>`.

| Timing | Hz | Horizontal front / back / pulse | Vertical front / back / pulse |
| --- | ---: | --- | --- |
| `timing@0` | 60 | 248 / 336 / 8 | 56 / 8 / 8 |
| `timing@1` | 90 | 248 / 336 / 8 | 56 / 8 / 8 |
| `timing@2` | 120 | 26 / 76 / 8 | 56 / 8 / 8 |

Panel reset uses TLMM GPIO 133 and primary TE uses GPIO 86. The panel's
`qcom,panel-supply-entries` resolves to `/soc/dsi_panel_pwr_supply_tiro`
from fragment 41. Its three entries give `vddio` 1800000, `vdddtiro` 1200000
and `vci` 3000000 in microvolts. The primary `vdddtiro-supply` points to
`/soc/display_panel_vddio` on GPIO 91. `bl_ctrl_dcs` has backlight levels
15-3515 and a separate `qcom,mdss-brightness-max-level` of 2047.

Fragments 38 and 49 declare `/reserved-memory/splash_region` with label
`cont_splash_region` and `reg = <0 0xe3940000 0 0x02b00000>`. A retains this
43 MiB reservation. Both `demura_region_0` and `demura_region_1` have zero
address and length. Preserve the splash extent independently of the display
mode. Its size gives no active framebuffer address, stride or pixel format.
Use the Magic9 timings for this capture and keep the active refresh rate open.

## Touch input

The `qupv3_se4_spi` fixups in O resolve through V to
`/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000`. Its parent is `ok` in both
trees. The SPI controller changes only `status`, from `disabled` to `ok`.
The sibling `i2c@a90000` stays `disabled` at the same register address.
The QUP wrapper has `reg = <0xac0000 0x2000>`. Both `tx` and `rx` DMA
references resolve to `/soc/qcom,gpi-dma@a00000` with five argument cells,
`<0 4 1 0x40 2>` and `<1 4 1 0x40 2>` respectively.

Fragments 39 and 50 each supply four VTDR6130 references on `goodix-berlin@0`.
Fragment 73 supplies the complete child and replaces `panel` with the single
Magic9 reference seen in A. The child is absent from V. Fragment 72 also
adds `/soc/zte_tp` with `zte,tp_algo`, jitter, long-press and edge settings.

| Property or connection | Value in A |
| --- | --- |
| SPI controller | `qcom,spi-geni`, `se_phys` `0xa90000 / 0x4000`, interrupt `<0 357 4>`, `se-clk` from GCC index `0x6c` |
| Device | `goodix-berlin@0`, `compatible = "goodix,brl-d"`, `reg = <0>` (chip select 0) |
| `spi-max-frequency` | Controller 50000000 Hz, child 20000000 Hz |
| Active pin group | `/soc/pinctrl@f000000/qupv3_se4_spi_pins`, MISO 48, MOSI 49, clock 50, CS 51 |
| GPIO provider | `/soc/pinctrl@f000000` (`0xc3`), IOVDD enable 28, reset 161, IRQ 162. Each GPIO flag cell is 0. `goodix,irq-flags = <2>` is separate. |
| `avdd-supply` | External label `L14B`, phandle `0x38d`, `regulator-pm-humu-l14` at 3200000 microvolts |
| `goodix,firmware-name`, `goodix,config-name` | `goodix_firmware_9916r.bin`, `goodix_cfg_group_9916r.bin` |
| `goodix,panel-max-x`, `-y`, `-w` | 17856, 39680, 4080 |

The X and Y maxima are exactly `1116 * 16` and `2480 * 16`. This supports a
16-unit-per-pixel coordinate model for Magic9. It leaves axis orientation,
endpoint conventions and the reporting format unresolved. Use the child SPI
limit and retain raw coordinates when comparing transforms. The filenames
identify the 9916R configuration family. No controller ID or firmware version
was read.

## GPU and GMU

`/soc/qcom,kgsl-3d0@3d00000` has the same 22 properties in V and A, including
`status = "ok"`, `compatible = "qcom,adreno-gpu-gen7-9-1", "qcom,kgsl-3d0"`,
`qcom,gpu-model = "Adreno750v2"` and `qcom,chipid = <0x43051401>`.
`qcom,tzone-names` lists `gpuss-0` through `gpuss-7`. O adds the cooling
references described above without rewriting KGSL or the GMU.

| Node under `/soc` | Named ranges or `reg` | Interrupts and references |
| --- | --- | --- |
| `qcom,kgsl-3d0@3d00000` | `kgsl_3d0_reg_memory` `0x03d00000 / 0x40000`, `cx_dbgc` `0x03d61000 / 0x3000`, `rscc` `0x03d50000 / 0x10000`, `cx_misc` `0x03d9e000 / 0x2000` | `kgsl_3d0_irq` 300, cooling phandle `0x90` |
| `qcom,gmu@3d69000` | `gmu` `0x03d68000 / 0x37000`, `gmu_pdc` `0x0b280000 / 0x10000`, `gmu_ao_blk_dec0` `0x03d40000 / 0x10000` | `hfi` 304, `gmu` 305, `iommus = <0xfc 5 0>` |
| `clock-controller@3d90000` | `0x03d90000 / 0x9800` | `qcom,pineapple-gpucc`, phandle `0x4d` |
| `kgsl-smmu@3da0000` | `0x03da0000 / 0x40000` | `qcom,qsmmu-v500`, `qcom,adreno-smmu`, phandle `0xfc`, `#iommu-cells = <2>` |

KGSL also lists `qdss_gfx` `0x10900000 / 0x80000`, `qdss_etr`
`0x10048000 / 0x8000` and `qdss_tmc` `0x10b05000 / 0x1000`.
The `qcom,gen7-gmu` node changes only its phandle (`0x5eb` to `0x54e`).
Use its named `gmu` range. The unit address in `gmu@3d69000` is `0x1000`
higher than the first `reg` base. `qcom,gmu-freq-table` gives raw pairs
`<260000000 0x40>` and `<625000000 0x80>`.

### Frequency tables

All 29 nodes at and below KGSL's `qcom,gpu-pwrlevel-bins` match V exactly.
Each row lists `qcom,gpu-freq` converted from Hz to MHz in ascending child
`reg` order. The other columns are raw `qcom,sku-codes` and
`qcom,initial-pwrlevel` values.

| Child | SKU cells | Initial index | Frequencies in MHz |
| --- | --- | ---: | --- |
| `qcom,gpu-pwrlevels-0` | `3 0x100f1 0x200f1 0x100f2` | 13 | 1000, 950, 903, 834, 770, 720, 680, 629, 578, 500, 422, 366, 310, 231 |
| `qcom,gpu-pwrlevels-1` | `0` | 11 | 903, 834, 770, 720, 680, 629, 578, 500, 422, 366, 310, 231 |

Both initial indices point to 231 MHz. Keep each bin's indices with its own
frequency and bus data. For example, index 2 means 903 MHz in the first table
and 770 MHz in the second. The files leave the active bin, clock, achieved
performance and GPU readiness unresolved.

## Reproduce the comparison

Use Python 3.11 or newer from the repository root. The [tool](../scripts/nx769j_stock_fdt.py)
uses the standard library and `scripts/fdt.py`. `--live-dtb` means a saved
file. The command reads all three inputs, writes only to the console and
never opens a device, starts a guest or changes a DTS. `-B` suppresses Python
bytecode files. The [tests](../scripts/test_nx769j_stock_fdt.py) use synthetic
images in memory and need no firmware files or build tools.

```powershell
python -B -m unittest -v scripts/test_nx769j_stock_fdt.py
python -B scripts/nx769j_stock_fdt.py `
  --vendor-boot D:/FastBOOT/NX769J/Official/9008/vendor_boot.img `
  --dtbo D:/FastBOOT/NX769J/Official/9008/dtbo.img `
  --live-dtb out/menu-hardware-20261211-175320/android-abl.dtb
```

Append `--json` to the second command for SHA-256 hashes, selected indices,
offsets, path counts, differences and decoded resource tables. Compare the
hashes with the [input table](#inputs-and-identification) before reusing a
result. Neither the indices nor the file hashes are selection criteria.

For these inputs the walk covers 33 FDTs. V, O and A contain 3604, 2175 and
4907 nodes. The command returned **0**, selected **2 of 6** and **16 of 26**
(zero-based indices), and found **no focused differences**. The 5543 count
covers only final overlay writes, not inherited properties. The note about
VTDR6130 versus Magic9 is expected: the connector default is not the ABL
selector. A missing or duplicate selector, or one that disagrees with the
Goodix link, fails the check.

| Exit | Meaning |
| ---: | --- |
| 0 | Focused properties and resource checks agree. This does not verify hardware operation. |
| 1 | A focused node or property differs. Inspect `differences` for the path, property and stock versus ABL bytes or hash prefixes. |
| 2 | The inputs cannot be compared or a required relationship fails, for example an ambiguous selection, invalid fixup or wrong EPSS provider. |
