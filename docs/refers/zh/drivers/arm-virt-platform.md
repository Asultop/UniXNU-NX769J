---
source: "https://unixnu.com/zh/drivers/arm-virt-platform"
title: "ArmVirtPlatform"
fetched: "2026-12-10"
html_sha256: "d43cc182221e623e506194193d5d1db6dfecf8d3aaa109a2544b7ed81f2da881"
---

# ArmVirtPlatform

用于 QEMU 的 ARM 虚拟平台。发布 QEMU virt 平台设备。

| 仓库 | 维护者 | 范围 |
|----|----|----|
| [ArmVirtPlatform](https://github.com/UniXNU/ArmVirtPlatform) | [UniXNU](https://github.com/UniXNU) | 用于 QEMU 的 ARM 虚拟平台。发布 QEMU virt 平台设备。 |

## 状态

QEMU 移植使用它。

## 构建

选择 QEMU 平台组件及内核配置，配方生成 `build/armvirt-platform/libArmVirtPlatform.a`。虚拟硬件和入口 fixture 见 [QEMU 测试](../reference/qemu.md)。
