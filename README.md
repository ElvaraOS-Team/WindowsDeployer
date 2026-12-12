# WindowsDeployer

在 Linux 环境下快速完成 Windows 镜像部署与启动配置的 Python 工具。

*此项目将集中到 [EvilWorkspace](https://github.com/ElvaraOS-Team/EvilWorkspace) 中。*

## 原理
使用 `wimlib-imagex` 将 WIM 镜像应用到目标分区，再调用 [bcd-sys](https://github.com/jpz4085/bcd-sys) 复制启动文件并创建 BCD 启动条目，功能类似于在 PE/WinPE 中手动执行 `imagex /apply` + `bcdboot`。

## 目前支持的功能

- **依赖自检**：运行前自动检测 `wimlib-imagex`、hivex 工具链、`bcd-sys` 等依赖是否就绪
- **镜像信息查看**：自动读取 WIM 镜像的索引与版本信息
- **镜像应用**：自动格式化目标分区（NTFS）并通过 `wimlib-imagex apply` 部署指定索引的镜像
- **BCD 配置**：挂载部署完成的分区，调用 bcd-sys 创建 UEFI 启动文件与 BCD 条目
- **双模式运行**：支持命令行参数的自动化调用，也支持无参数时的引导式交互操作

## 环境要求

- Linux root 环境
- 与Deployer和bcd-sys相关的依赖包

### 依赖包

以 Arch Linux 为例：

```bash
# 官方仓库
sudo pacman -S wimlib hivex attr efibootmgr ntfs-3g libntfs-3g
# 这里的ntfs-3g和libntfs-3g的安装方式可能有问题。如果你知道如何解决找不到/usr/lib/libntfs-3g.so.91的方法，欢迎提交issue或PR。这里用软链接解决这个问题。
# sudo ln -s /usr/lib/libntfs-3g.so.92 /usr/lib/libntfs-3g.so.91

# bcd-sys（从源码安装或使用 AppImage）
git clone https://github.com/jpz4085/bcd-sys.git
cd bcd-sys
sudo ./setup.sh install

# 额外需要从AUR安装的内容
# fatattr(https://aur.archlinux.org/packages/fatattr)
# readpe(https://aur.archlinux.org/packages/readpe)
```

## 使用方法

### 引导交互模式（推荐）

不带任何参数运行，按照提示逐步输入即可：

```bash
sudo python3 main.py
```

交互流程：

1. 输入 bcd-sys 脚本路径（直接回车使用 PATH 中的 `bcd-sys`）
2. 输入 WIM 镜像文件路径
3. 程序自动读取并显示镜像信息与可用索引
4. 选择要应用的镜像索引（直接回车使用第一个）
5. 输入目标安装分区设备（例如 `/dev/sda3`）
6. 确认警告后开始部署（**目标分区会被格式化**）

### 命令行模式

```bash
sudo python3 main.py [选项] <WIM镜像路径> <目标分区>
```

| 参数 | 说明 |
|---|---|
| `-b, --bcdsys` | bcd-sys 脚本路径，默认使用 PATH 中的 `bcd-sys` |
| `-i, --index` | 要应用的 WIM 镜像索引，默认 `1` |
| `-h, --help` | 显示帮助信息 |

示例：

```bash
# 应用 install.wim 的索引 2 到 /dev/sda3 并配置启动
sudo python3 main.py -i 2 /path/to/install.wim /dev/sda3

# 指定自定义的 bcd-sys 脚本路径
sudo python3 main.py -b /opt/bcd-sys/Linux/bcd-sys.sh install.wim /dev/nvme0n1p3
```

## 执行流程

```
检查依赖 → 读取 WIM 信息 → 选择镜像索引
    ↓
格式化目标分区（NTFS）+ 创建ESP分区
    ↓
wimlib-imagex apply 部署镜像
    ↓
挂载分区到 /mnt/windows
    ↓
调用 bcd-sys 复制启动文件 + 创建 BCD 条目
    ↓
bcd-sys 自动注册 UEFI 固件启动项（Windows Boot Manager）
```

## 注意事项

- **数据无价**：目标分区在部署过程中会被格式化，请提前确认设备路径无误
- 需要 root 权限运行（`mkfs`、`mount`、`bcd-sys` 内部的 `efibootmgr` 均需要）
- bcd-sys 默认会将 Windows Boot Manager 注册到 UEFI 固件并置于启动顺序首位
- 仅支持 UEFI 启动方式；BIOS/Legacy 与 VHDX 虚拟磁盘场景请直接使用 bcd-sys 原生参数
- 分区挂载点固定为 `/mnt/windows`，请确保该路径未被占用


## 致谢

- [bcd-sys](https://github.com/jpz4085/bcd-sys) — Linux/macOS 下的 BCD 存储与启动文件配置工具
- [wimlib](https://wimlib.net/) — WIM 镜像处理工具集
