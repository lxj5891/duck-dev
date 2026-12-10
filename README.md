# 躺平鸭
R14 独立版 · Orange Pi Zero 3W（1 GB）· HD-1910（2S）。

[快速上手](docs/robot/GETTING-STARTED-CN.md) · [官网、工作台与开发 Skill](https://天才码力.vip/products/tangpingya-linux/) · [3D 打印盘](hardware/print/README.md) · [English](README-EN.md)

手机与机器人连同一 Wi-Fi，说「豆豆，报地址」。浏览器打开 `http://机器人IP:8080/` 遥控，`http://机器人IP:8088/` 设置对话。标定在电脑的装机工作台完成。

| 开发内容 | 从这里开始 |
| --- | --- |
| 在自己的机器人上运行程序 | [SSH 开发与改名](docs/robot/R14-SSH.md) |
| 标定、关节和运动控制 | [装机工具](tools/bringup/README.md) · [运动进程](robotd/src/main.rs) |
| 遥控、局域网图传与语音 | [R14 配置与重建说明](deploy/opi-image/r14/README.md) |
| 训练与 ONNX | [策略索引](training/policies/README.md)，先核对机型、增益与输入输出 |
| 接线、零件与装配 | [硬件接口](docs/hardware/INTERFACE-CN.md) · [装配](site/content/assembly.md) |
| 编译与测试 | [开发说明](CONTRIBUTING.md) |

本仓库是 R14 用户开发源码，下载源码不会改变在机系统。可选的云端语音识别和对话使用机主自己的配置。本仓库基于开源工作，原作者、第三方模型和许可见 [NOTICE](NOTICE)、[LICENSE](LICENSE) 和 [变更记录](UPSTREAM-CHANGES.md)。
