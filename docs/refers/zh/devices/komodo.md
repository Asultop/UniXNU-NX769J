---
source: "https://unixnu.com/zh/devices/komodo"
title: "Google Pixel 9 Pro XL（komodo）"
fetched: "2026-12-10"
html_sha256: "ac0e49ae83e26c721c26698fdb094673a821d81dc5ed1b36bb30bfe4f8774128"
---

# Google Pixel 9 Pro XL（komodo）

搭载 Tensor G4 的社区设备移植。当前状态依据下方固定版本的维护者记录。

| 仓库 | 维护者 |
|----|----|
| [UniXNU-komodo](https://github.com/Trijal08/UniXNU-komodo) | [Trijal08](https://github.com/Trijal08) |

## 当前状态

实机测试已到达固件菜单、测试负载，并使用预构建的 uke XNU 镜像运行入口探针，记录包含 MMU 启用后的重启探针。Tensor 平台原生支持和根卷集成待完成。

## 来源

- [板级配置: Trijal08/UniXNU-komodo](https://github.com/Trijal08/UniXNU-komodo/blob/5a4cfddef602f11c1e5a1836a089e83f1794504c/board.toml)

## 使用此移植

1.  阅读上方仓库的构建说明和固定版本记录，准备对应的固件、系统镜像和板级输入。
2.  按该仓库的命令构建，通用配置见[构建与启动](../building.md)。
3.  按[启动验证顺序](../porting/bring-up.md)逐项验证，通过[日志抓取](../porting/log-capture.md)保存结果。
4.  更新[移植记录](../porting/records.md)，记录实际使用的源码版本及最后确认的阶段。
