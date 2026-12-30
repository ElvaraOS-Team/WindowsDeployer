# WindowsDeployer

在 Linux 环境下快速完成 Windows 镜像部署与启动配置的 Python 工具。

*此项目将集中到 [EvilWorkspace](https://github.com/ElvaraOS-Team/EvilWorkspace) 中。*

## 原理
使用 `wimlib-imagex` 将 WIM 镜像应用到目标分区，再调用 [bcd-sys](https://github.com/jpz4085/bcd-sys) 复制启动文件并创建 BCD 启动条目，功能类似于在 PE/WinPE 中手动执行 `imagex /apply` + `bcdboot`。

## 目前支持的功能

- **依赖自检**：运行前自动检测 `wimlib-imagex`、hivex 工具链、`bcd-sys` 等依赖是否就绪
- **镜像信息查看**：自动读取 WIM 镜像的索引与版本信息
- **镜像应用**：自动格式化目标分区（NTFS）并通过 `wimlib-imagex apply` 部署指定索引的镜像
- **BCD 配置**：挂载部署完成的分区，调用 bcd-sys 创建 UEFI 或 Legacy BIOS 启动文件与 BCD 条目
- **双模式运行**：支持命令行参数的自动化调用，也支持无参数时的引导式交互操作

## 环境要求

- Linux root 环境
- 与Deployer和bcd-sys相关的依赖包

### 依赖包

以 Arch Linux 为例：

```bash
# 官方仓库
sudo pacman -S util-linux parted dosfstools wimlib hivex attr efibootmgr ntfs-3g libntfs-3g
# bcd-sys（从源码安装或使用 AppImage）
git clone https://github.com/jpz4085/bcd-sys.git
cd bcd-sys
sudo ./setup.sh install

# 额外需要从AUR安装的内容
# fatattr(https://aur.archlinux.org/packages/fatattr)
# readpe(https://aur.archlinux.org/packages/readpe)
```

需要 Python 3.10+ 和提供 peres 的软件包。BIOS 模式另需 [ms-sys](https://ms-sys.sourceforge.net/)，无需 efibootmgr、FAT 格式化工具或 ESP。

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
6. 选择 uefi（默认）或 bios，UEFI 模式还需选择 ESP 创建方式
7. 确认警告后开始部署（**目标分区会被格式化**）

### 命令行模式

```bash
sudo python3 main.py [选项] <WIM镜像路径> <目标分区>
```

| 参数 | 说明 |
|---|---|
| `-b, --bcdsys` | bcd-sys 脚本路径，默认使用 PATH 中的 `bcd-sys` |
| `-i, --index` | 要应用的 WIM 镜像索引，默认 `1` |
| `--firmware {uefi,bios}` | 默认 uefi |
| `--esp` | 同盘已有的 FAT EFI 系统分区，仅用于 UEFI |
| `-h, --help` | 显示帮助信息 |

示例：

```bash
# 应用 install.wim 的索引 2 到 /dev/sda3 并配置启动
sudo python3 main.py -i 2 /path/to/install.wim /dev/sda3

# 指定自定义的 bcd-sys 脚本路径
sudo python3 main.py -b /opt/bcd-sys/Linux/bcd-sys.sh install.wim /dev/nvme0n1p3
```

## 引导模式与风险

**命令行模式不会再次确认。两种模式都会格式化目标分区。** 请先备份数据和分区表，核对设备名并卸载相关分区。仅支持 512 字节逻辑扇区，程序不会转换分区表。中途失败不会自动回滚。

- UEFI 使用 GPT。已有 ESP 时必须指定，例如 sudo python3 main.py --esp /dev/sda1 install.wim /dev/sda3。否则程序从安装分区尾部划出约 512 MiB，下一分区号必须空闲。程序会检查固件启动项，缺少时尝试创建。若环境无法访问 EFI 变量，请在固件中手动选择 EFI/Microsoft/Boot/bootmgfw.efi。
- Legacy BIOS 使用有非零磁盘签名的 MBR 磁盘。请选择类型 07 的主分区，不能有其他活动分区。Windows 分区同时存放 bootmgr 和 Boot/BCD。程序会写入 NTFS 引导扇区、设置活动标志并覆盖磁盘的 MBR 引导代码，可能导致 GRUB 等原有引导器无法启动。

```bash
# BIOS 示例，仅在确认目标和整盘引导影响后运行
sudo python3 main.py --firmware bios install.wim /dev/sda1
```

运行模拟测试可使用 python3 -m unittest -v，无需 root 或真实磁盘。

## 致谢

- [bcd-sys](https://github.com/jpz4085/bcd-sys) — Linux/macOS 下的 BCD 存储与启动文件配置工具
- [wimlib](https://wimlib.net/) — WIM 镜像处理工具集
