# UniXNU-NX769J

**简体中文** · [English (US)](README_EN_US.md)

UniXNU-NX769J 是面向 **努比亚红魔 9 系列** 的 iOS 移植项目。项目基于 UniXNU，通过 UEFI 引导 XNU 内核，让 iOS 直接运行在搭载高通骁龙 8 Gen 3 的红魔手机上。

本仓库负责 NX769J 的硬件适配，包括系统引导、设备树、驱动、图形渲染和存储管理。项目保留 Android，用户可在开机菜单中选择进入 iOS 或 Android。

[Frame 09 / 10 build and private input kit](docs/NX769J-FRAME-BUILD.md)

## 设备信息

| 项目 | 规格 |
| --- | --- |
| 目标机型 | 红魔 9 Pro、9 Pro+、9S Pro、9S Pro+ |
| 设备代号 | NX769J |
| 处理器 | 高通骁龙 8 Gen 3（SM8650） |
| 图形处理器 | Adreno 750 |
| 显示屏 | 1116 × 2480，最高 120 Hz |
| 触控 | 汇顶 Goodix 9916R |
| 存储 | UFS，A/B 分区，只读 APFS 系统卷和 16 GiB 实体 HFSX 数据卷 |
| 目标系统 | iOS 27.0.1（24A446） |
| 内核 | XNU 12377.121.6，arm64e |

## 移植进展

目前已在 NX769J 实机上启动 iOS 并进入主屏幕。锁屏、壁纸、控制中心和设置界面均可显示，支持触控手势与实体按键。

图形系统使用 **NativeMetal V2** 驱动 Adreno 750，支持 GPU 硬件渲染、色彩格式转换和三页直接扫描输出。面板运行在 **120 Hz**。CoreAnimation 已报告启用三缓冲，桌面横滑尚未达到持续 120 FPS。各版本的实测结果见[移植记录](docs/NX769J-24A446-PROGRESS.md)。

项目仍处于实验阶段。充电、无线连接、蜂窝通信、音频和相机功能尚未完善，部分应用仍存在兼容性问题。
