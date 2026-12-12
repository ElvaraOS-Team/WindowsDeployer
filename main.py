import argparse
import re
import shutil
import subprocess
import os
import sys

# 常量
DEFAULT_BCDSYS = "bcd-sys"
ESP_SIZE_MIB = 512

def disk_of_partition(part:str) -> str:
    # /dev/sda1 -> /dev/sda, /dev/nvme0n1p1 -> /dev/nvme0n1
    name = re.sub(r"\d+$", "", part)
    if name.endswith("p") and re.search(r"\d", name[:-1]):
        name = name[:-1]
    return name

def partition_number(part:str) -> int:
    m = re.search(r"(\d+)$", part)
    return int(m.group(1)) if m else 0

def partition_device(disk:str, num:int) -> str:
    sep = "p" if re.search(r"\d$", disk) else ""
    return f"{disk}{sep}{num}"


def create_filesystem(disk_pos:str, disk_type ="ntfs"):
    subprocess.run(["umount", disk_pos], check=False)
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
    except Exception:
        return False
    return True

def get_disk_info():
    res = subprocess.run("lsblk", check=False, capture_output=True, text=True)
    return res.stdout

def mount_partition(target_dir:str, original_part:str):
    os.makedirs(target_dir, exist_ok=True)
    try:
        subprocess.run(["mount", original_part, target_dir], check=True)
        return True
    except Exception:
        return False

class WindowsDeployer:
    def __init__(self, bcdsys_path, wim_path, install_path):
        self.bcdsys_path = bcdsys_path
        self.wim_path = wim_path
        self.install_path = install_path
        self.wim_selected_index = 1
        self.esp_path = None

    def check_env(self) -> list:
        tool_list = [
            "wimlib-imagex", "hivexsh", "hivexregedit", "setfattr", "fatattr", "efibootmgr", "parted", "mkfs.vfat"
        ]
        missing_list = []

        for tool in tool_list:
            if not shutil.which(tool):
                missing_list.append(tool)
        bcd_sys_found = False
        if hasattr(self, 'bcdsys_path') and self.bcdsys_path:
            if os.path.isfile(self.bcdsys_path) and os.access(self.bcdsys_path, os.X_OK):
                bcd_sys_found = True
        if not bcd_sys_found and not shutil.which("bcd-sys"):
            missing_list.append("bcd-sys")
        return missing_list

    def get_wim_info(self) -> str | None:
        res = subprocess.run(["wimlib-imagex", "info", self.wim_path], capture_output=True, text=True)
        if res.stdout:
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
            create_filesystem(self.install_path, "ntfs")
            subprocess.run(["wimlib-imagex", "apply", self.wim_path, str(self.wim_selected_index), self.install_path], check=True)
            return True
        except Exception:
            return False

    def create_esp(self) -> bool:
        """从目标分区末尾分出 ESP_SIZE_MIB 空间创建 ESP 并记录位置"""
        try:
            part = self.install_path
            disk = disk_of_partition(part)
            num = partition_number(part)
            if num < 1:
                return False
            # 分区若已挂载（如上次运行残留），先卸载，否则无法改分区表
            subprocess.run(["umount", part], check=False)
            diskname = os.path.basename(disk)
            partname = os.path.basename(part)
            with open(f"/sys/block/{diskname}/{partname}/start") as f:
                start_sector = int(f.read().strip())
            with open(f"/sys/block/{diskname}/{partname}/size") as f:
                size_sector = int(f.read().strip())
            esp_sector = ESP_SIZE_MIB * 1024 * 1024 // 512
            if size_sector < esp_sector * 2:
                return False
            # 缩小原分区，边界按 1MiB（2048 扇区）对齐
            align = 2048
            new_size = (size_sector - esp_sector) // align * align
            if new_size < align:
                return False
            # 保留原分区类型
            res = subprocess.run(["sfdisk", "--part-type", disk, str(num)],
                                 capture_output=True, text=True, check=True)
            ptype = res.stdout.strip()
            script = f"start={start_sector}, size={new_size}, type={ptype}\n"
            subprocess.run(["sfdisk", "-f", "-N", str(num), disk],
                           input=script, text=True, check=True)
            # 在释放的空间创建 ESP 分区
            esp_num = num + 1
            esp_start = start_sector + new_size
            esp_size = size_sector - new_size
            script = f"start={esp_start}, size={esp_size}, type=U\n"
            subprocess.run(["sfdisk", "-f", "-N", str(esp_num), disk],
                           input=script, text=True, check=True)
            # 通知内核重读分区表
            subprocess.run(["partprobe", disk], check=False)
            self.esp_path = partition_device(disk, esp_num)
            # 格式化 ESP 为 FAT32
            subprocess.run(["mkfs.vfat", "-F32", self.esp_path], check=True)
            return True
        except Exception:
            return False

    def create_bcd(self) -> bool:
        try:
            mount_partition("/mnt/windows", self.install_path)
            subprocess.run([self.bcdsys_path, "/mnt/windows"],check=True)
            return True
        except Exception:
            return False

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

    return bcdsys, wim, install, index, esp_path

def main():
    if len(sys.argv) == 1:
        bcdsys, wim, install, index, esp = interactive_setup()
        esp = None if esp == "" else esp
    else:
        parser = argparse.ArgumentParser(
            description="使用 wimlib 应用 WIM 镜像，并通过 bcd-sys 创建 BCD 启动条目"
        )
        parser.add_argument("-b", "--bcdsys", default=DEFAULT_BCDSYS,
                            help="bcd-sys 脚本路径，默认使用 PATH 中的 bcd-sys")
        parser.add_argument("-i", "--index", type=int, default=1,
                            help="要应用的 WIM 镜像索引，默认 1")
        parser.add_argument("--esp", default=None,
                            help=f"使用现有 ESP 设备而不创建（例如 /dev/sda2）；"
                                 f"默认自动从目标分区分出 {ESP_SIZE_MIB}MiB 创建 ESP")
        parser.add_argument("wim", help="WIM 镜像文件路径")
        parser.add_argument("install", help="目标安装分区设备，例如 /dev/sda3")
        args = parser.parse_args()
        bcdsys, wim, install, index, esp = args.bcdsys, args.wim, args.install, args.index, args.esp

    deployer = WindowsDeployer(bcdsys, wim, install)

    # 1. 检查依赖
    missing = deployer.check_env()
    if missing:
        print("缺少以下命令行的依赖，请先安装: " + ", ".join(missing))
        sys.exit(1)

    # 2. 读取并显示 WIM 信息
    info = deployer.get_wim_info()
    if not info:
        print(f"无法读取 WIM 镜像信息: {wim}")
        sys.exit(1)
    print(info)

    # 3. 选择镜像索引
    if not deployer.change_index(index):
        print(f"无效的镜像索引: {index}")
        sys.exit(1)

    if esp is None:
        print(f"正在从 {install} 末尾分出 {ESP_SIZE_MIB}MiB 创建 ESP ...")
        if not deployer.create_esp():
            print("创建 ESP 失败。")
            sys.exit(1)
        print(f"ESP 已创建: {deployer.esp_path}")
    else:
        deployer.esp_path = esp
        print(f"使用现有 ESP: {esp}")

    # 4. 应用镜像到目标分区
    print(f"正在将索引 {index} 应用到 {install} ...")
    if not deployer.apply_image():
        print("应用镜像失败。")
        sys.exit(1)
    print("镜像应用完成。")

    # 5. 挂载并创建 BCD 启动条目
    if not deployer.create_bcd():
        print("创建 BCD 启动条目失败。")
        sys.exit(1)
    print(f"全部完成：已创建 BCD 启动条目。ESP 位置: {deployer.esp_path}")

if __name__ == "__main__":
    main()
