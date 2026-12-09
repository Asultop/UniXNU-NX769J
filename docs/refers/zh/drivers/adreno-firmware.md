---
source: "https://unixnu.com/zh/drivers/adreno-firmware"
title: "AdrenoFirmware"
fetched: "2026-12-10"
html_sha256: "287c55098cd64728b2da904cf8d0bcf33c5a03ca0acfac99ada118a9938b6188"
---

# AdrenoFirmware

先按[适配流程](../porting/gpu.md)准备板级输入、修改源码、接入构建并逐步验证。

Adreno GMU 固件和 HFI kit。加载 GMU 固件并使用 HFI 协议。

| 仓库 | 维护者 | 范围 |
|----|----|----|
| [AdrenoFirmware](https://github.com/UniXNU/AdrenoFirmware) | [UniXNU](https://github.com/UniXNU) | Adreno GMU 固件和 HFI kit。加载 GMU 固件并使用 HFI 协议。 |

## 状态

Adreno740 使用它。

## 构建

板级 GPU 归档配方编译固件/HFI kit 并嵌入固定的本地固件镜像。提取路径、板级投票和启动检查点见 [GPU 适配](../porting/gpu.md)。
