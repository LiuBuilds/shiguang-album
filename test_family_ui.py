"""In-memory account doubles and simulated adapters. No server or socket is opened."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QLineEdit
from family_ui import FamilyWindow, PORT, _allowed
from theme import STYLE


class FakeServer:
    def __init__(self, directory):
        self.data_dir = directory
        self.members = {}
        self.starts = []
        self.stops = 0
        self.pairs = []
        self.fail = False

    def accounts(self):
        return [r.copy() for r in self.members.values()]

    def create(self, name, quota_gb):
        key = str(len(self.members) + 1)
        self.members[key] = dict(id=key, name=name, quota_gb=quota_gb,
                                 enabled=True, used=12345678, count=9)
        return key

    def set_enabled(self, member_id, enabled):
        self.members[member_id]["enabled"] = enabled

    def start(self, address, port):
        if self.fail:
            raise OSError("private diagnostic details")
        self.starts.append((address, port))

    def stop(self):
        self.stops += 1

    def pair(self, member_id):
        self.pairs.append(member_id)
        return "FAM1|100.64.9.8|48630|" + "a" * 64 + "|" + "b" * 64


class FamilyWindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(STYLE)

    def setUp(self):
        base = Path(__file__).resolve().parent / "tmp"
        folder = TemporaryDirectory(dir=base)
        self.addCleanup(folder.cleanup)
        self.server = FakeServer(Path(folder.name))
        adapters = patch("family_ui.addresses", return_value=[
            ("私有 VPN", "100.64.9.8", True), ("Wi-Fi", "192.168.0.8", False),
        ])
        self.addresses = adapters.start()
        self.addCleanup(adapters.stop)

    def open_window(self):
        widget = FamilyWindow(server=self.server)
        self.addCleanup(widget.close)
        widget.show()
        self.app.processEvents()
        return widget

    def test_offline_members_and_usage(self):
        widget = self.open_window()
        self.assertFalse(widget.serve_saved())
        widget.name.setText("  家人甲 ")
        widget.quota.setValue(12)
        widget.create()
        self.assertEqual(widget._current()["name"], "家人甲")
        self.assertIn("/ 12 GB", widget.members.currentItem().text())
        widget.pair()
        self.assertEqual(self.server.pairs, [])
        with patch.object(widget, "_confirm", return_value=True):
            widget.change_enabled()
            self.assertFalse(widget._current()["enabled"])
            widget.change_enabled()
            self.assertTrue(widget._current()["enabled"])
        self.assertEqual(self.server.starts, [])

    def test_pairing_consent_and_hiding(self):
        self.server.create("甲", 50)
        self.server.create("乙", 25)
        widget = self.open_window()
        widget.toggle.click()
        self.assertEqual(self.server.starts, [("100.64.9.8", PORT)])
        with patch.object(widget, "_confirm", return_value=False) as confirm:
            widget.pair()
            self.assertIn("失效", confirm.call_args[0][1])
            self.assertFalse(self.server.pairs)
        with patch.object(widget, "_confirm", return_value=True):
            widget.pair()
            self.app.processEvents()
            self.assertEqual(self.server.pairs, ["1"])
            self.assertGreater(widget.code.pixmap().width(), 160)
            self.assertTrue(widget._hide_timer.isActive())
            for child in widget.findChildren(QLabel) + widget.findChildren(QLineEdit):
                self.assertNotIn("b" * 64, child.text())
            widget.members.setCurrentRow(1)
            self.assertFalse(widget._hide_timer.isActive())
            widget.pair()
            widget.hide_button.click()
            self.assertTrue(widget.hide_button.isHidden())
            widget.pair()
            widget.change_enabled()
            self.assertFalse(widget.generate.isEnabled())
            self.assertFalse(widget._hide_timer.isActive())
        widget.close()
        self.assertFalse(widget.online)
        self.assertEqual(self.server.stops, 1)

    def test_opt_in_and_exact_adapter(self):
        widget = self.open_window()
        widget.auto.click()
        settings = json.loads(widget._settings.read_text(encoding="utf8"))
        self.assertEqual(set(settings), {"card", "address", "auto"})
        self.assertFalse(widget.online)
        widget.close()
        restored = self.open_window()
        self.assertEqual(self.server.starts, [])
        self.assertTrue(restored.serve_saved())
        self.assertTrue(restored.online)
        restored.close()
        self.addresses.return_value = [("Wi-Fi", "192.168.0.8", False)]
        offline = self.open_window()
        self.assertTrue(offline.serve_saved())
        self.assertFalse(offline.online)
        self.assertIn("未自动开启", offline.message.text())
        self.assertEqual(len(self.server.starts), 1)
        offline.auto.click()
        self.assertFalse(self.open_window().serve_saved())

    def test_failed_restore_is_nonblocking(self):
        widget = self.open_window()
        widget.auto.click()
        self.server.fail = True
        self.assertTrue(widget.serve_saved())
        self.assertFalse(widget.online)
        self.assertIn("未能开启", widget.message.text())
        self.assertNotIn("diagnostic", widget.message.text())

    def test_wait_for_exact_saved_network_and_honor_manual_close(self):
        first=self.open_window()
        first.auto.click()
        saved=self.addresses.return_value
        self.addresses.return_value=[saved[1]]
        ui=self.open_window()
        self.assertTrue(ui.serve_saved())
        self.assertTrue(ui._retry.isActive())
        ui._retry_start()
        self.assertFalse(ui.online)
        self.addresses.return_value=saved
        ui._retry_start()
        self.assertTrue(ui.online)
        self.assertFalse(ui._retry.isActive())
        ui.close()
        self.addresses.return_value=[saved[1]]
        ui=self.open_window()
        ui.serve_saved()
        ui.close()
        self.assertFalse(ui._retry.isActive())

    def test_addresses(self):
        for address in ("10.1.2.3", "172.31.0.1", "192.168.0.1", "100.64.0.1", "100.127.255.254"):
            self.assertTrue(_allowed(address))
        for address in ("100.128.0.1", "1.1.1.1", "127.0.0.1", "0.0.0.0", "::", "169.254.0.1"):
            self.assertFalse(_allowed(address))


if __name__ == "__main__":
    unittest.main()
