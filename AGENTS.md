# Agent instructions

This repository owns the NX769J board configuration: hardware description,
component selection, firmware and partition policy, and packaging. Shared SM8650
resources and operations belong to `UniXNU-sm8650-common`. The documentation
site, component catalog and common build tools belong to `UniXNU`.

Read the following before editing:

| Task | Required reading |
| --- | --- |
| Every port | [Porting](https://unixnu.com/porting/), [repository format](https://unixnu.com/porting/device-repository), [component catalog](https://unixnu.com/reference/components) |
| Hardware | [Device trees](https://unixnu.com/porting/device-tree), [matching](https://unixnu.com/drivers/device-tree-matching), the pinned SoC README and `sm8650.dtsi` |
| Components | Selected component README, catalog metadata, build interface and relevant source |
| Kernel | Selected OS profile, XNU source, [patch reference](https://unixnu.com/xnu/source-and-patches), ordered patch series |
| Images | [Prelink](https://unixnu.com/concepts/prelink), [payload](https://unixnu.com/concepts/payload), [UEFI firmware](https://unixnu.com/porting/uefi-firmware) |
| Verification | [Building](https://unixnu.com/building), [bring-up](https://unixnu.com/porting/bring-up) |
| Migration | [Migration guide](https://unixnu.com/porting/migration) |

Search UniXNU's `components.toml` and read existing implementations before
adding a capability. Select components by interface, hardware scope, OS ABI and
board dependencies. Use canonical component names in sources, paths, build
commands and dependencies. Preserve source filenames, runtime classes, bundle
IDs, plugin filenames, symbols and protocol IDs.

Use `dts/nx769j.dts` for board hardware and include the selected SoC DTSI.
Inspect `local.toml` and CLI overrides before changing source pins.

Run from the UniXNU checkout after installing
`os-profiles/ios-27.0.1-24A446/` under
`profiles/os/ios-27.0.1-24A446/`:

```sh
./unixnu defconfig nx769j_ios27_defconfig --device ../UniXNU-NX769J
./unixnu status --device ../UniXNU-NX769J --json
./unixnu tree --device ../UniXNU-NX769J
./unixnu build kernel --device ../UniXNU-NX769J
```

The standalone `nx769j_ios27_native_defconfig` build omits `--os` so the CLI
keeps that defconfig selected. Use a separate output directory for every
24A446 build configuration.

Use the README for firmware and payload inputs. Run existing checks relevant to
the change. Report commands, outputs, missing inputs and hardware observations
separately. Record device boot, storage, display, input and GPU checkpoints.

Write concise English for this repository. Describe current behavior with direct
statements and ordinary punctuation.

## Board facts that are easy to get wrong

- The target is **iOS 27.0.1 (build 24A446, Darwin 25.5.0,
  XNU 12377.121.6)** with the `iPhone17,2` / D94AP identity. Its profile is
  `os-profiles/ios-27.0.1-24A446/`. Install that profile in
  `UniXNU/profiles/os/` before resolving a build. Keep prelink values and
  runtime evidence bound to this profile.
- `board.toml` selects four ordered series for 24A446: the shared arch series,
  the SM8650 `xnu-12377` series, the shared OS series and the device
  `xnu-12377` series. Preserve this order.
- The SoC source is `UniXNU-sm8650-common`. Its `sm8650.dtsi` supplies the
  SM8650 CPU compatibles and the GIC, UFS, GPU, GMU and GPU SMMU nodes. The
  board keeps the GPU, GMU and GPU SMMU overrides in `dts/nx769j.dts` (chip ID,
  GPU model, rscc and cx_misc regs, gmu_ao_blk_dec0 window, GMU OPP table and
  qcom,qsmmu-v500). Preserve these board overrides.
- SM8650 CPU clusters are 2x Cortex-A520 (E) then 5x Cortex-A720 and 1x
  Cortex-X4 (P), with the MPIDR affinities 0x100 apart. `sm8650.dtsi` supplies
  the CPU compatibles; the board CPU nodes set only `qcom,freq-domain`.
- `soc:configs/sm8650.config` enables `CONFIG_XNU_NATIVE_ADRENO`. The 24A446
  board config disables it in `configs/nx769j_ios27.config`.
- Keep the two boot image formats distinct. `board.toml` sets header version 0
  for the intermediate image produced by `unixnu bootimg`, whose verifier
  handles v0/v1/v2 headers. `scripts/build-power-on-image.py` builds the
  complete 96 MiB normal Android v4 image and validates its v4 header. Preserve
  the matching verifier and hardware-tested path for each format.
- This port has device evidence for 24A446, but its areas have different
  completion levels. Check `porting.toml` and the referenced run artifacts for
  the current status. Tie each result to its OS profile, source revision and
  image. Host checks and QEMU runs do not establish device behavior.

## Porting record

Read `porting.toml` before implementation. Identify the affected areas and their
existing components, then update the implementation and each affected area's
findings or evidence in the same change. Update configuration, procedure and
completion criteria when an interface changes.

Every area needs the `evidence` key even when it is empty. A changed code path
must be owned by an area's `paths`, and each owning area must gain a new
`findings` or `evidence` entry with that change.

```sh
python3 scripts/porting-record.py check --device ../UniXNU-NX769J
python3 scripts/porting-record.py check --device ../UniXNU-NX769J --base origin/main
```
