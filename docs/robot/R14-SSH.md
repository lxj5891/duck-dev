# R14 独立版：机主 SSH 二次开发

只连接机主这次提供的同网 IPv4。「豆豆，报地址」可获取；Mac 用终端，Windows 用装有 OpenSSH 的 PowerShell。把下面所有示例地址换成实际 IP。

```sh
ssh orangepi@192.168.1.23
```

首次连接先与本机控制台 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` 的指纹核对，再确认。出厂密码 88888888，改过用新密码，只在本地终端输入。可用 `passwd` 修改。指纹变化先核对是否换卡或 IP 被重新分配，不要关掉校验。

登录后先只读检查系统、内存和运动服务；退出后再上传自己的程序：

```sh
hostname
free -h
systemctl --user is-active robotd-dev.service
mkdir -p ~/apps/my-duck
exit
```

在电脑上新建 `hello.py`，内容为 `print("你好，躺平鸭")`，然后：
```sh
scp hello.py orangepi@192.168.1.23:apps/my-duck/
ssh orangepi@192.168.1.23 python3 apps/my-duck/hello.py
```

输出「你好，躺平鸭」即验证自己的程序已运行；删除自己的文件即可撤回。无需工厂账号或公网端口。不要上传密码、API Key、SSH 私钥或别台机器的零位。R14 不使用 r11 绑定、动作登记 SDK 或 r11 工位；使用[官网下载的 R14 工作台](https://天才码力.vip/products/tangpingya-linux/#r14)。做纯软件检查不启动服务、不操作舵机。要动作实测时由机主托稳先核对校准、安全和控制权。

## 改自己的鸭子名字

从官网下载 `rename_r14.py`，或进入源码的 `tools/persona/`。在该目录用电脑终端执行：
```sh
scp rename_r14.py orangepi@192.168.1.23:rename_r14.py
ssh -t orangepi@192.168.1.23 python3 rename_r14.py
```
填写昵称和可选的带调拼音。只更新自己的 `~/.config/duck/persona.json` 和对话服务的 `90-owner-name.conf`。托稳卸力后正常重启，再在 8088 的对话页看名字。热点、SSH 账号及固定唤醒词「豆豆」不改；恢复时再运行并填原名。不会重新标定或主动重启服务。
