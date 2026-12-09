---
source: "https://unixnu.com/zh/reference/"
title: "技术参考"
fetched: "2026-12-10"
html_sha256: "529354dad7762e547b605b6f2b9fe3b9a940e43fe1f57650a1dd02dd51d6c6ef"
---

# 技术参考

从这里查找一次修改对应的文件、操作步骤和验证方法。完整流程见[移植设备](../porting/steps.md)和[构建与启动](../building.md)；板级参数与当前结果见[设备列表](../devices/index.md)。

## 1. 找到配置或实现

| 修改内容 | 文件或实现 | 操作步骤 |
|----|----|----|
| 本地输入路径 | 主仓库 `unixnu.local.toml` | [配置构建输入](configuration.md#local-build-inputs) |
| 设备、SoC 或组件选择 | 设备 `board.toml`、`feeds.toml`、`configs/` | [解析设备配置](../porting/steps.md#_4-解析并检查构建配置) |
| 硬件资源 | SoC DTSI 和板级 DTS | [设备树](../porting/device-tree.md#procedure) |
| 驱动行为 | 所选组件或设备 package | [适配硬件](../porting/drivers.md)、[开发驱动](../drivers/overview.md#procedure) |
| 内核行为 | 所属 profile 或组件的补丁序列 | [修改 XNU](../xnu/source-and-patches.md#procedure) |
| XNU 启动参数 | `[payload] kernel_args` 或本地 `[build] kernel_args` | [应用启动参数](../xnu/boot-arguments.md#apply-arguments) |
| 启动菜单或 kit | payload 的 `EFI/UniXNU/unixnu.toml`、kit 的 `Kit.toml` | [启动配置](boot-configuration.md#procedure) |
| 设备支持记录 | 设备 `porting.toml` 与主仓库 `devices.toml` | [更新和发布记录](../porting/records.md#procedure) |
| 文档 | 主仓库 `docs/` 中英文页面 | [编辑和发布文档](../contributing/documentation.md#procedure) |

**完成结果：** 编辑前确定文件归属和对应操作步骤。

## 2. 查阅对应规范

| 内容 | 参考文档 |
|----|----|
| 构建工具 | [命令与参数](cli.md)、[配置字段](configuration.md)、[输出路径与报告](output-layout.md) |
| 组件 | [组件目录与源码身份](components.md)、[仓库和组件页面](../drivers/repositories.md) |
| 驱动接口 | [UEFI 驱动](../drivers/uefi-drivers.md)、[内置 XNU 驱动](../drivers/xnu-drivers.md)、[kext 包](../drivers/kexts.md)、[设备树匹配](../drivers/device-tree-matching.md) |
| XNU | [源码与补丁归属](../xnu/source-and-patches.md)、[补丁目录](../xnu/patch-reference.md)、[4 KiB 页表](../xnu/four-k-page-tables.md) |
| 启动与镜像格式 | [启动链](../concepts/boot-chain.md)、[预链接](../concepts/prelink.md)、[payload](../concepts/payload.md)、[userdata 布局](../concepts/userdata.md)、[启动配置](boot-configuration.md) |
| 完整性 | [trust cache 与启动策略](../concepts/security.md) |
| 项目结构 | [仓库归属](../contributing/repository.md)、[术语](glossary.md) |

字段表列出可用值和路径，操作顺序与构建命令见对应步骤链接。

## 3. 验证受影响的输出

在主仓库中选定目标设备，运行：

``` sh
./unixnu status --json
```

核对设备、OS profile、配置、模块来源和输出目录，再执行对应验证：

| 改动 | 验证方法 | 预期结果 |
|----|----|----|
| 内核、驱动或补丁 | [构建内核](../guide/build-kernel.md)，再按[启动验证顺序](../porting/bring-up.md)检查 | 内核与预链接成功，受影响的设备检查点单独记录 |
| 固件或 payload | [构建与启动](../building.md) | 更新的 FD、payload 和启动镜像使用指定输入 |
| 启动参数 | [检查 payload 配置](../xnu/boot-arguments.md#apply-arguments) | 打包后的 `args` 与预期命令行一致 |
| 公共 UEFI 行为 | [QEMU 操作步骤](qemu.md#procedure) | 所选场景出现预期日志标记 |
| 适配记录或文档 | [记录检查](../porting/records.md#procedure)、[站点构建](../contributing/documentation.md#procedure) | 记录验证和文档构建通过 |

步骤失败时按[故障排查](troubleshooting.md#procedure)处理，保存命令、输入版本和相关[日志](../guide/debugging.md#procedure)。
