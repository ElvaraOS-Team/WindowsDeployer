import json
import unittest
from unittest.mock import patch, call
from contextlib import ExitStack, nullcontext
import main


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.d = main.WindowsDeployer("bcd-sys", "install.wim", "disk", "bios")
        self.d.install_path = "/dev/sda1"
        self.part = {"node": "/dev/sda1", "type": "7"}
        self.table = {"label": "dos", "sectorsize": 512, "id": "0x1234",
                      "partitions": [self.part]}
        stack.enter_context(patch("main.partition_info", return_value={"pkname": "/dev/sda"}))
        stack.enter_context(patch("main.output", side_effect=lambda *args:
                                json.dumps({"partitiontable": self.table})))
        self.run_cmd = stack.enter_context(patch("main.subprocess.run"))

    def test_bios(self):
        self.d.preflight()
        with patch("main.mounted", return_value=nullcontext("/win")), patch("main.Path.is_file", return_value=True):
            self.d.create_bcd()
        self.assertEqual(self.run_cmd.call_args_list, [
            call(["ms-sys", "-n", "/dev/sda1"], check=True),
            call(["sfdisk", "--activate", "/dev/sda", "1"], check=True),
            call(["bcd-sys", "-f", "bios", "-s", "/win", "/win"], check=True),
            call(["ms-sys", "-7", "/dev/sda"], check=True)])

    def test_other_active(self):
        self.table["partitions"].append({"node": "/dev/sda2", "bootable": True})
        with self.assertRaises(ValueError):
            self.d.preflight()
        self.run_cmd.assert_not_called()

    def test_wrong_table(self):
        self.table["label"] = "gpt"
        with self.assertRaises(ValueError):
            self.d.preflight()

    def test_occupied_slot(self):
        self.d.firmware = "uefi"
        self.table["label"] = "gpt"
        self.table["partitions"].append({"node": "/dev/sda2", "type": "other"})
        with self.assertRaisesRegex(ValueError, "占用"):
            self.d.preflight()

    def test_format_failure(self):
        with patch("main.create_filesystem", return_value=False):
            self.assertFalse(self.d.apply_image())
        self.run_cmd.assert_not_called()

    def test_uefi(self):
        self.d.firmware = "uefi"
        self.d.esp_path = "/dev/sda2"
        with patch("main.mounted", side_effect=[nullcontext("/win"), nullcontext("/esp")]),                 patch("main.Path.is_file", return_value=True), patch("main.os.path.isdir", return_value=False):
            self.d.create_bcd()
        self.run_cmd.assert_called_once_with(["bcd-sys", "-f", "uefi", "-s", "/esp", "/win"], check=True)

    def test_unmount_on_error(self):
        with patch("main.tempfile.mkdtemp", return_value="/temporary"), \
                patch("main.os.makedirs"), patch("main.os.rmdir"), \
                self.assertRaises(RuntimeError):
            with main.mounted("/dev/sda1"):
                raise RuntimeError("BCD failed")
        self.run_cmd.assert_called_with(["umount", "/temporary"], check=True)
