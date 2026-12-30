import posixpath
import json
import tempfile
from contextlib import contextmanager, ExitStack
from pathlib import Path
import argparse
import re
import shutil
import subprocess
import os
import sys

# 常量
DEFAULT_BCDSYS = "bcd-sys"
ESP_SIZE_MIB = 512

ESP_TYPE = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def partition_info(path):
    path = os.path.realpath(path)
    if not path.startswith("/dev/"):
        raise ValueError("目标必须是 /dev 下的分区")
    data = json.loads(output("lsblk", "-Jpo", "NAME,TYPE,PKNAME,MOUNTPOINTS,FSTYPE", path))
    device, = data["blockdevices"]
    if device["type"] != "part" or device.get("children") or any(device["mountpoints"]):
        raise ValueError(f"{path} 必须是未挂载且未被占用的分区")
    return device


@contextmanager
def mounted(part):
    # 卸载失败时保留目录，避免递归删除仍挂载的文件系统。
    directory = tempfile.mkdtemp(prefix="windeploy-")
    try:
        if not mount_partition(directory, part):
            raise RuntimeError(f"挂载失败: {part}")
        try:
            yield directory
        finally:
            subprocess.run(["umount", directory], check=True)
    finally:
        if not os.path.ismount(directory):
            os.rmdir(directory)


def partition_device(disk:str, num:int) -> str:
    sep = "p" if re.search(r"\d$", disk) else ""
    return f"{disk}{sep}{num}"


def create_filesystem(disk_pos:str, disk_type ="ntfs") -> bool:
    args = []
    if disk_type == "ext4" or disk_type == "xfs":
        args.append("-L")
        args.append("data")
    if disk_type == "vfat":
        args.append("-F")
        args.append("32")
    args.append(disk_pos)
    try:
        subprocess.run([f"mkfs.{disk_type}"] + args, check=True)
    except subprocess.CalledProcessError:
        return False
    return True

def get_disk_info():
    res = subprocess.run("lsblk", check=False, capture_output=True, text=True)
    return res.stdout

def mount_partition(target_dir:str, original_part:str) -> bool:
    os.makedirs(target_dir, exist_ok=True)
    try:
        subprocess.run(["mount", original_part, target_dir], check=True)
        return True
    except subprocess.CalledProcessError:
        return False

class WindowsDeployer:
    def __init__(self, bcdsys_path, wim_path, install_path, firmware="uefi", esp=None):
        self.bcdsys_path = bcdsys_path
        self.wim_path = wim_path
        self.install_path = os.path.realpath(install_path)
        self.firmware = firmware
        self.wim_selected_index = 1
        self.esp_path = os.path.realpath(esp) if esp else None

    def check_env(self) -> list:
        tools = ["wimlib-imagex", "hivexsh", "hivexregedit", "setfattr", "peres",
                 "lsblk", "sfdisk", "mount", "umount", "mkfs.ntfs", self.bcdsys_path]
        if self.firmware == "bios":
            tools.append("ms-sys")
        else:
            tools.extend(["fatattr", "efibootmgr"])
            if not self.esp_path:
                tools.extend(["mkfs.vfat", "partprobe", "udevadm"])
        return [tool for tool in tools if not shutil.which(tool)]

    def preflight(self):
        device = partition_info(self.install_path)
        self.disk = posixpath.join("/dev", device["pkname"])
        table = json.loads(output("sfdisk", "--json", self.disk))["partitiontable"]
        parts = table["partitions"]
        self.part, = [p for p in parts if p["node"] == self.install_path]
        self.number = int(re.search(r"(\d+)$", self.install_path)[1])
        if table["sectorsize"] != 512:
            raise ValueError("目前仅支持 512 字节逻辑扇区")
        if self.firmware == "bios":
            if self.esp_path or table["label"] != "dos" or self.number not in range(1, 5):
                raise ValueError("BIOS 需要 MBR 主分区且不能指定 ESP")
            if int(self.part["type"], 16) != 7 or not int(table.get("id", "0"), 16):
                raise ValueError("BIOS 需要类型 07 的主分区及非零 MBR 磁盘签名")
            if any(p.get("bootable") and p != self.part for p in parts):
                raise ValueError("同盘已有其他活动分区，请先确认引导布局")
            return
        if table["label"] != "gpt" or self.part["type"].lower() == ESP_TYPE:
            raise ValueError("UEFI 安装目标必须是 GPT 上的非 ESP 分区")
        if self.esp_path:
            esp = partition_info(self.esp_path)
            if esp["fstype"] != "vfat" or not any(
                p["node"] == self.esp_path and p["type"].lower() == ESP_TYPE for p in parts
            ):
                raise ValueError("请选择同一磁盘上的 FAT ESP 分区")
        elif any(p["type"].lower() == ESP_TYPE for p in parts):
            raise ValueError("磁盘已有 ESP，请使用 --esp 指定")
        elif any(p["node"] == partition_device(self.disk, self.number + 1) for p in parts):
            raise ValueError("下一分区号已占用，无法自动创建 ESP，请手动准备并指定 --esp")

    def get_wim_info(self) -> str | None:
        res = subprocess.run(["wimlib-imagex", "info", self.wim_path], capture_output=True, text=True)
        if res.returncode == 0 and res.stdout:
            return res.stdout
        else:
            return None

    def change_index(self, index = 1) -> bool:
        if index < 1:
            return False
        self.wim_selected_index = index
        return True

    def apply_image(self) -> bool:
        try:
            if not create_filesystem(self.install_path, "ntfs"):
                return False
            subprocess.run(["wimlib-imagex", "apply", self.wim_path, str(self.wim_selected_index), self.install_path], check=True)
            return True
        except subprocess.CalledProcessError:
            return False

    def create_esp(self):
        start, size = self.part["start"], self.part["size"]
        reserve = ESP_SIZE_MIB * 2048
        if size < reserve * 2:
            raise ValueError("目标分区过小")
        boundary = (start + size - reserve) // 2048 * 2048
        for number, spec in [
            (self.number, f"size={boundary - start}"),
            (self.number + 1, f"start={boundary}, size={start + size - boundary}, type={ESP_TYPE}"),
        ]:
            subprocess.run(["sfdisk", "-N", str(number), self.disk],
                           input=spec + "\n", text=True, check=True)
        subprocess.run(["partprobe", self.disk], check=True)
        subprocess.run(["udevadm", "settle"], check=True)
        self.esp_path = partition_device(self.disk, self.number + 1)
        partition_info(self.esp_path)
        if output("lsblk", "-ndo", "PARTTYPE", self.esp_path).lower() != ESP_TYPE:
            raise RuntimeError("新 ESP 类型校验失败")
        subprocess.run(["mkfs.vfat", "-F32", self.esp_path], check=True)

    def create_bcd(self):
        bios = self.firmware == "bios"
        if bios:
            subprocess.run(["ms-sys", "-n", self.install_path], check=True)
            if not self.part.get("bootable"):
                subprocess.run(["sfdisk", "--activate", self.disk, str(self.number)], check=True)
        with ExitStack() as stack:
            windows = stack.enter_context(mounted(self.install_path))
            system = windows if bios else stack.enter_context(mounted(self.esp_path))
            subprocess.run([self.bcdsys_path, "-f", self.firmware, "-s", system, windows],
                           check=True)
            files = ("bootmgr", "Boot/BCD") if bios else (
                "EFI/Microsoft/Boot/bootmgfw.efi", "EFI/Microsoft/Boot/BCD")
            for name in files:
                if not (Path(system) / name).is_file():
                    raise RuntimeError(f"未找到启动文件 {name}")
        if bios:
            subprocess.run(["ms-sys", "-7", self.disk], check=True)
        elif os.path.isdir("/sys/firmware/efi/efivars"):
            loader = r"\EFI\Microsoft\Boot\bootmgfw.efi"
            uuid = output("lsblk", "-ndo", "PARTUUID", self.esp_path).lower()
            if not uuid:
                raise RuntimeError("无法读取 ESP 的 PARTUUID")
            entries = output("efibootmgr", "-v").lower().splitlines()
            if not any(uuid in line and loader.lower() in line for line in entries):
                number = re.search(r"(\d+)$", self.esp_path)[1]
                subprocess.run(["efibootmgr", "-c", "-d", self.disk, "-p", number,
                                "-L", "Windows Boot Manager", "-l", loader], check=True)
        else:
            print("未检测到 EFI 变量目录，请手动添加 Windows Boot Manager 启动项")


def parse_wim_indexes(info:str) -> list:
    # 从 wimlib-imagex info 输出中解析可用的镜像索引
    indexes = []
    for line in info.splitlines():
        line = line.strip()
        if line.startswith("Index:") or line.startswith("索引:"):
            try:
                indexes.append(int(line.split(":", 1)[1].strip()))
            except ValueError:
                pass
    return indexes

def interactive_setup() -> tuple:
    # 无参数时进入引导交互
    print("未检测到命令行参数，进入引导交互模式。\n")

    bcdsys = input(f"bcd-sys 脚本路径 [{DEFAULT_BCDSYS}]: ").strip() or DEFAULT_BCDSYS

    while True:
        wim = input("WIM 镜像文件路径: ").strip()
        if wim:
            break
        print("路径不能为空，请重新输入。")

    info = WindowsDeployer(bcdsys, wim, "").get_wim_info()
    if not info:
        print(f"无法读取 WIM 镜像信息: {wim}")
        sys.exit(1)
    print()
    print(info)

    indexes = parse_wim_indexes(info)
    if indexes:
        print(f"可用镜像索引: {', '.join(map(str, indexes))}")
    default_idx = indexes[0] if indexes else 1
    while True:
        idx_str = input(f"请选择要应用的镜像索引 [{default_idx}]: ").strip()
        if not idx_str:
            index = default_idx
            break
        try:
            index = int(idx_str)
            break
        except ValueError:
            print("请输入有效的数字。")

    print(f"您的分区信息：\n{get_disk_info()}")
    while True:
        install = input("目标安装分区设备（例如 /dev/sda3）: ").strip()
        if install and os.path.exists(install):
            break
        print("设备路径不能为空或遇到错误，请重新输入。")

    firmware = input("启动方式 [uefi/bios]，默认 uefi: ").strip().lower() or "uefi"
    if firmware == "bios":
        answer = input(f"将格式化 {install}、设为活动分区并覆盖所在磁盘的 MBR 引导代码，继续？[y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            sys.exit(0)
        return bcdsys, wim, install, index, None, firmware, info
    if firmware != "uefi":
        raise ValueError("启动方式必须是 uefi 或 bios")
    # ESP 处理方式
    print()
    print("ESP 处理方式:")
    print(f"  [回车/y] 从 {install} 末尾自动分出 {ESP_SIZE_MIB}MiB 创建 ESP（会缩小该分区）")
    print( "  [n]      使用现有 ESP，不创建（手动输入 ESP 设备）")
    esp_path = ""
    while True:
        esp_choice = input("请选择 [y]: ").strip().lower()
        if esp_choice.lower() in ("", "y"):
            break
        if esp_choice.lower() == "n":
            esp_path = input("现有 ESP 设备（例如 /dev/sda2）: ").strip()
            if esp_path:
                break
            print("设备路径不能为空，请重新输入。")
            continue
        print("请重新输入选项。")

    print()
    esp_note = f"并从该分区分出 {ESP_SIZE_MIB}MiB 创建 ESP" if esp_path == "" else f"使用现有 ESP {esp_path}（不创建）"
    answer = input(f"即将把索引 {index} 应用到 {install}，该分区将被格式化，{esp_note}，是否继续？[y/N]: ").strip().lower()
    if answer.lower() not in ("y", "yes"):
        print("操作已被取消。")
        sys.exit(0)

    return bcdsys, wim, install, index, esp_path or None, firmware, info

def main():
    if len(sys.argv) == 1:
        bcdsys, wim, install, index, esp, firmware, info = interactive_setup()
    else:
        parser = argparse.ArgumentParser(
            description="使用 wimlib 应用 WIM 镜像，并通过 bcd-sys 创建 BCD 启动条目"
        )
        parser.add_argument("-b", "--bcdsys", default=DEFAULT_BCDSYS,
                            help="bcd-sys 脚本路径，默认使用 PATH 中的 bcd-sys")
        parser.add_argument("-i", "--index", type=int, default=1,
                            help="要应用的 WIM 镜像索引，默认 1")
        parser.add_argument("--firmware", choices=["uefi", "bios"], default="uefi",
                            help="默认 uefi，bios 会覆盖目标磁盘 MBR 引导代码")
        parser.add_argument("--esp", default=None,
                            help=f"使用现有 ESP 设备而不创建（例如 /dev/sda2）；"
                                 f"默认自动从目标分区分出 {ESP_SIZE_MIB}MiB 创建 ESP")
        parser.add_argument("wim", help="WIM 镜像文件路径")
        parser.add_argument("install", help="目标安装分区设备，例如 /dev/sda3")
        args = parser.parse_args()
        bcdsys, wim, install, index, esp = args.bcdsys, args.wim, args.install, args.index, args.esp

        firmware, info = args.firmware, None
        if firmware == "bios" and esp is not None:
            parser.error("BIOS 模式不能指定 --esp")

    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        raise RuntimeError("请在 Linux 下使用 root 权限运行")
    deployer = WindowsDeployer(bcdsys, wim, install, firmware, esp)
    missing = deployer.check_env()
    if missing:
        raise RuntimeError("缺少依赖: " + ", ".join(missing))
    if info is None:
        info = deployer.get_wim_info()
        if not info:
            raise ValueError("无法读取 WIM")
        print(info)
    if index not in parse_wim_indexes(info) or not deployer.change_index(index):
        raise ValueError(f"无效的镜像索引: {index}")
    deployer.preflight()
    if firmware == "uefi" and not esp:
        deployer.create_esp()
    if firmware == "bios":
        print(f"将覆盖 {deployer.disk} 的 MBR 引导代码")
    print(f"正在格式化 {install} 并应用镜像索引 {index} ...", flush=True)
    if not deployer.apply_image():
        raise RuntimeError("格式化或应用镜像失败")
    deployer.create_bcd()
    print(f"{firmware.upper()} 部署完成，启动分区为 {deployer.esp_path or install}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"部署失败: {exc}")
