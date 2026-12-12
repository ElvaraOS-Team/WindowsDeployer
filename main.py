import argparse
import shutil
import subprocess
import os
import sys

DEFAULT_BCDSYS = "bcd-sys"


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

    def check_env(self) -> list:
        tool_list = [
            "wimlib-imagex", "hivexsh", "hivexregedit", "setfattr", "fatattr", "efibootmgr"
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

    print()
    answer = input(f"即将把索引 {index} 应用到 {install}，此操作会格式化该分区，是否继续？[y/N]: ").strip().lower()
    if answer.lower() not in ("y", "yes"):
        print("已取消。")
        sys.exit(0)

    return bcdsys, wim, install, index

def main():
    if len(sys.argv) == 1:
        bcdsys, wim, install, index = interactive_setup()
    else:
        parser = argparse.ArgumentParser(
            description="使用 wimlib 应用 WIM 镜像，并通过 bcd-sys 创建 BCD 启动条目"
        )
        parser.add_argument("-b", "--bcdsys", default=DEFAULT_BCDSYS,
                            help="bcd-sys 脚本路径，默认使用 PATH 中的 bcd-sys")
        parser.add_argument("-i", "--index", type=int, default=1,
                            help="要应用的 WIM 镜像索引，默认 1")
        parser.add_argument("wim", help="WIM 镜像文件路径")
        parser.add_argument("install", help="目标安装分区设备，例如 /dev/sda3")
        args = parser.parse_args()
        bcdsys, wim, install, index = args.bcdsys, args.wim, args.install, args.index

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
    print("全部完成：已创建 BCD 启动条目。")

if __name__ == "__main__":
    main()
