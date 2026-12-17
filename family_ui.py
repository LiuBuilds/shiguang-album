"""Opt-in family account management and private-network pairing."""
import ipaddress
import json
from pathlib import Path
import re

import qrcode
from PySide6.QtCore import Qt, QTimer, QSaveFile, QIODevice, QUrl
from PySide6.QtGui import QImage, QPixmap, QDesktopServices
from PySide6.QtNetwork import QNetworkInterface
from PySide6.QtWidgets import (
    QWidget, QComboBox, QListWidget, QListWidgetItem, QSpinBox, QCheckBox,
    QMessageBox, QLineEdit, QSizePolicy,
)

from art import icon
from theme import box, btn, frame, label


from project_paths import PROJECT
DATA = PROJECT/"FamilyData"
BACKUP = PROJECT/"FamilyBackup"
PORT = 48630
_PRIVATE = tuple(map(ipaddress.ip_network, (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
)))


def _allowed(address):
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return any(ip in net for net in _PRIVATE)


def addresses():
    result = []
    flags = QNetworkInterface.InterfaceFlag
    for card in QNetworkInterface.allInterfaces():
        status = card.flags()
        if not status & flags.IsUp or not status & flags.IsRunning or status & flags.IsLoopBack:
            continue
        name = card.humanReadableName()
        for entry in card.addressEntries():
            address = entry.ip().toString()
            if not _allowed(address):
                continue
            virtual = (ipaddress.IPv4Address(address) in _PRIVATE[-1]
                       or bool(re.search("tailscale|zerotier|wireguard|vpn|wintun|虚拟", name, re.I)))
            result.append((name, address, virtual))
    return sorted(result, key=lambda row: (not row[2], row[0], row[1]))


def _qr(value):
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=4, border=4)
    qr.add_data(value)
    bitmap = qr.make_image().convert("RGB")
    return QPixmap.fromImage(QImage(bitmap.tobytes(), bitmap.width, bitmap.height,
                                     bitmap.width * 3, QImage.Format.Format_RGB888).copy())


def _size(value):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{value} B"
        value /= 1024


def _note(text):
    note = label(text, "note")
    note.setWordWrap(True)
    return note


class FamilyWindow(QWidget):
    """The owner may call serve_saved(); constructing or showing does not listen."""
    def __init__(self, parent=None, server=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.online = False
        self.server = server
        self._data = DATA if server is None else getattr(server, "data_dir", None)
        self._settings = Path(self._data) / "family-window.json" if self._data else None
        self._saved = self._load()
        self._members = {}
        self._hide_timer = QTimer(self, singleShot=True, interval=90_000)
        self._hide_timer.timeout.connect(self.hide_code)
        self.setObjectName("canvas")
        self.setWindowTitle("拾光 · 家庭空间")
        self.setWindowIcon(icon("mark"))
        self.resize(882, 666)
        self.setMinimumWidth(820)
        self.setStyleSheet("""
            QListWidget { background:white; outline:none; border:0; }
            QListWidget::item { padding:10px 13px; margin:2px 0; border-radius:10px; color:#405777; }
            QListWidget::item:selected { background:#eaf1ff; color:#2459c3; }
            QListWidget::item:hover:!selected { background:#f5f8fd; }
            QSpinBox { background:#f6f8fd; border:1px solid #e4eaf4; padding:7px;
                       min-height:22px; border-radius:9px; }
            QLabel#subhead { color:#213757; font-size:17px; font-weight:600; }
            QCheckBox { color:#465e81; font-size:13px; }
        """)
        layout = box(self, True, 18, 12)
        top = frame("panel")
        layout.addWidget(top)
        panel = box(top, True, (22, 16, 22, 15), 9)
        heading = box()
        heading.addWidget(label("家庭空间", "title"))
        heading.addStretch()
        self.state = label("服务未开启", "note")
        heading.addWidget(self.state)
        panel.addLayout(heading)
        panel.addWidget(_note("异地备份时，电脑和手机须先加入同一私人虚拟网络，选择对应的 VPN 网卡并保持电脑服务开启。在家也可选择同一局域网。"))
        network = box()
        self.address = QComboBox()
        self.address.setAccessibleName("服务网卡")
        self.address.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        network.addWidget(self.address, 1)
        self.refresh = btn("刷新网卡", self.populate, "flat", "refresh")
        network.addWidget(self.refresh)
        self.toggle = btn("开启家庭空间", self.switch, "primary", "lock")
        network.addWidget(self.toggle)
        panel.addLayout(network)
        self.auto = QCheckBox("打开手机连接时自动开启家庭空间")
        self.auto.setChecked(bool(self._saved))
        self.auto.clicked.connect(self._save_choice)
        panel.addWidget(self.auto)

        body = box(gap=12)
        layout.addLayout(body, 1)
        members = frame("panel")
        body.addWidget(members, 6)
        left = box(members, True, (20, 17, 20, 16), 9)
        actions = box()
        self.heading = label("家庭成员", "subhead")
        actions.addWidget(self.heading)
        actions.addStretch()
        actions.addWidget(btn("刷新用量", self.reload, "flat", "refresh"))
        left.addLayout(actions)
        left.addWidget(_note("每位成员只能通过手机查看自己的空间。备份保存在 项目目录下的 FamilyBackup，各账号分开存放。"))
        self.members = QListWidget()
        self.members.setAccessibleName("成员与备份用量")
        self.members.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.members.currentRowChanged.connect(lambda _: self.hide_code())
        left.addWidget(self.members, 1)
        self.enabled = btn("停用账号", self.change_enabled)
        row = box(gap=8)
        self.locate = btn("打开成员目录", self.open_folder, "flat", "folder")
        row.addWidget(self.locate)
        row.addStretch()
        row.addWidget(self.enabled)
        left.addLayout(row)
        form = frame("bar")
        left.addWidget(form)
        fields = box(form, True, 12, 6)
        fields.addWidget(label("新增成员   ·   姓名与空间上限", "note"))
        create = box(gap=7)
        self.name = QLineEdit()
        self.name.setPlaceholderText("成员姓名")
        self.name.setMaxLength(32)
        self.name.setAccessibleName("成员姓名")
        self.name.returnPressed.connect(self.create)
        create.addWidget(self.name, 1)
        self.quota = QSpinBox()
        self.quota.setRange(1, 100000)
        self.quota.setValue(50)
        self.quota.setSuffix(" GB")
        self.quota.setAccessibleName("空间上限（GB）")
        create.addWidget(self.quota)
        create.addWidget(btn("新增", self.create, "primary"))
        fields.addLayout(create)

        pairing = frame("panel")
        body.addWidget(pairing, 5)
        right = box(pairing, True, (18, 18, 18, 16), 9)
        self.title = label("手机配对", "subhead")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        right.addWidget(self.title)
        self.code = label("")
        self.code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code.setMinimumSize(236, 236)
        right.addWidget(self.code, 1)
        self.hint = _note("")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right.addWidget(self.hint)
        controls = box()
        self.generate = btn("生成配对二维码", self.pair, "primary")
        self.hide_button = btn("隐藏", self.hide_code)
        controls.addWidget(self.generate, 1)
        controls.addWidget(self.hide_button)
        right.addLayout(controls)
        self.message = _note("")
        layout.addWidget(self.message)
        self.populate()
        self.address.activated.connect(self._interface_changed)
        self._retry = QTimer(self,interval=10000)
        self._retry.timeout.connect(self._retry_start)
        self._remaining = 0
        for widget in (self.toggle, self.refresh, self.auto):
            widget.clicked.connect(self._retry.stop)
        self.address.activated.connect(self._retry.stop)
        if self.server is None:
            try:
                from family_server import FamilyServer
                self.server = FamilyServer(DATA, BACKUP)
            except Exception:
                self._notice("无法初始化家庭空间，请检查 数据盘是否可用及家庭数据目录的读写权限。", True)
        self.reload()
        self._sync()

    def _load(self):
        if self._settings is not None:
            try:
                record = json.loads(self._settings.read_text(encoding="utf8"))
                if (isinstance(record, dict) and record.get("auto") is True
                        and isinstance(record.get("card"), str)
                        and isinstance(record.get("address"), str) and _allowed(record["address"])):
                    return record["card"], record["address"]
            except (OSError, ValueError):
                pass
        return None

    def _notice(self, text, error=False):
        self.message.setText(text)
        self.message.setStyleSheet("color:#b44432;" if error else "color:#52698e;")

    def _selection(self):
        key = self.address.currentData()
        return tuple(key) if key else None

    def populate(self):
        previous = self._selection() or self._saved
        self.address.clear()
        selected = -1
        for name, ip, virtual in addresses():
            if (name, ip) == previous:
                selected = self.address.count()
            kind = "虚拟网候选" if virtual else "局域网"
            self.address.addItem(f"{kind}   ·   {name}   ·   {ip}", (name, ip))
        if selected >= 0:
            self.address.setCurrentIndex(selected)
        elif not self.address.count() or previous:
            self.address.insertItem(0, "请连接私人网络后刷新，或选择其他网卡", None)
            self.address.setCurrentIndex(0)
        self._sync()

    def _save_choice(self):
        key = self._selection() if self.auto.isChecked() else None
        if self.auto.isChecked() and not key:
            self.auto.setChecked(bool(self._saved))
            self._notice("请先选择一张可用的私人网络网卡。", True)
            return
        # Atomic settings file contains only the explicit opt-in and binding.
        record = dict(auto=True, card=key[0], address=key[1]) if key else dict(auto=False)
        try:
            if self._settings is not None:
                self._settings.parent.mkdir(parents=True, exist_ok=True)
                save = QSaveFile(str(self._settings))
                data = json.dumps(record, ensure_ascii=False).encode("utf8")
                if (not save.open(QIODevice.OpenModeFlag.WriteOnly)
                        or save.write(data) != len(data) or not save.commit()):
                    raise OSError("save failed")
        except OSError:
            self.auto.setChecked(bool(self._saved))
            self._notice("未能修改自动开启设置，仍保留上次选择。请检查家庭数据目录的写入权限。", True)
            return
        self._saved = key
        self._notice("下次打开手机连接时，仅在这张网卡和地址可用时开启家庭空间。"
                     if key else "已关闭自动开启选项。")

    def _interface_changed(self):
        if self._saved and self._selection() != self._saved:
            self.auto.setChecked(False)
            self._save_choice()
        self._sync()

    def serve_saved(self) -> bool:
        """Resume only the explicitly saved interface. Never fall back to another one."""
        if not self._saved:
            return False
        if self.online:
            return True
        self.populate()
        if self._selection() != self._saved:
            self._notice("暂未自动开启，正在等待已保存的私人网卡和地址，最多等待两分钟。", True)
            self._remaining=12
            self._retry.start()
        elif self.server is not None:
            self.switch()
        return True

    def _retry_start(self):
        if not self._saved or self.online or not self.isVisible():
            self._retry.stop()
            return
        self._remaining -= 1
        self.populate()
        if self._selection() == self._saved:
            self._retry.stop()
            self.switch()
        elif not self._remaining:
            self._retry.stop()
            self._notice("自动开启已超时。请连接原来的私人网络并刷新网卡。", True)

    def open_folder(self):
        member=self._current()
        if not member or not re.fullmatch("[0-9a-f]{32}",member["id"]):
            return
        folder=BACKUP/member["id"]
        try:
            from phone_server import _check_path
            _check_path(folder)
            if folder.is_dir() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                return
        except Exception:
            pass
        self._notice("无法打开此成员的备份目录，请检查 数据盘。",True)

    def _sync(self):
        self.state.setText(f"已开启   ·   端口 {PORT}" if self.online else "服务未开启")
        self.state.setStyleSheet("color:#24715d;font-weight:600" if self.online else "")
        self.address.setEnabled(not self.online)
        self.refresh.setEnabled(not self.online)
        self.toggle.setText("  停止家庭空间" if self.online else "  开启家庭空间")
        self.toggle.setEnabled(bool(self.server is not None and (self.online or self._selection())))
        self.auto.setEnabled(bool(self.server is not None and (self._saved or self._selection())))
        self.hide_code()
        if not self.message.text():
            self._notice("关闭本窗口会停止家庭空间。停用账号或重新生成配对码，才会撤销该成员的旧配对。")

    def switch(self):
        if self.server is None:
            return
        self.hide_code()
        if self.online:
            try:
                self.server.stop()
            except Exception:
                self._notice("无法确认服务已停止，请重试或退出手机连接程序。", True)
                return
            self.online = False
            self._notice("家庭空间已停止，已配对的设备将在服务恢复后重新连接。")
        else:
            key = self._selection()
            if not key or not _allowed(key[1]):
                self._notice("请选择私人网络网卡。", True)
                return
            try:
                self.server.start(key[1], port=PORT)
            except Exception:
                self._notice("服务未能开启，请刷新网卡并检查私人网络连接、端口占用和 数据盘可用空间。", True)
                return
            self.online = True
            self._notice("家庭空间已开启。关闭本窗口会停止服务，已有配对将保留。")
        self._sync()
        self.reload()

    def _current(self):
        item = self.members.currentItem()
        return self._members.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def reload(self, selected=None):
        current = self._current()
        if not selected and current:
            selected = current["id"]
        self.members.clear()
        self._members = {}
        if self.server is not None:
            try:
                self._members = {row["id"]: row for row in self.server.accounts()}
            except Exception:
                self._notice("无法读取成员与用量，请检查 数据盘连接并重试。", True)
        self.heading.setText(f"家庭成员   {len(self._members)}")
        for key, row in self._members.items():
            status = "已启用" if row["enabled"] else "已停用"
            usage = f"{row['count']:,} 张    ·    {_size(row['used'])} / {row['quota_gb']:,} GB"
            member = QListWidgetItem(f"{row['name']}    ·    {status}\n{usage}")
            member.setToolTip(f"{row['name']}    ·    {status}")
            member.setData(Qt.ItemDataRole.UserRole, key)
            self.members.addItem(member)
            if key == selected:
                self.members.setCurrentItem(member)
        if self._members and self.members.currentRow() < 0:
            self.members.setCurrentRow(0)
        if not self._members:
            empty = QListWidgetItem("还没有家庭成员\n请在下方填写姓名并设置空间上限。")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.members.addItem(empty)
        self.hide_code()

    def create(self):
        if self.server is None:
            return
        name = self.name.text().strip()
        if not name or len(name) > 32 or not name.isprintable():
            self._notice("请填写 1 至 32 个可见字符的成员姓名。", True)
            return
        try:
            account = self.server.create(name, self.quota.value())
        except Exception:
            self._notice("未能新增成员，请检查姓名是否重复、额度和磁盘状态。", True)
            return
        self.name.clear()
        self.reload(account)
        self._notice("已创建独立空间。开启服务后，可为这位成员生成配对二维码。")

    def _confirm(self, title, text):
        dialog = QMessageBox(self)
        dialog.setWindowTitle(title)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(text)
        dialog.setIcon(QMessageBox.Icon.Warning)
        yes = dialog.addButton(title, QMessageBox.ButtonRole.AcceptRole)
        no = dialog.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(no)
        dialog.setEscapeButton(no)
        dialog.exec()
        return dialog.clickedButton() == yes

    def change_enabled(self):
        row = self._current()
        if not row:
            return
        self.hide_code()
        if row["enabled"] and not self._confirm("停用账号",
                f"停用「{row['name']}」将使旧配对立即失效，已有备份会保留。再次启用后需重新配对。"):
            return
        try:
            self.server.set_enabled(row["id"], not row["enabled"])
        except Exception:
            self._notice("账号状态未能更新，请刷新后重试。", True)
            return
        self.reload(row["id"])
        self._notice("已停用，旧配对已失效，已有备份仍保留。" if row["enabled"]
                     else "已启用，请生成新二维码重新配对。")

    def hide_code(self):
        self._hide_timer.stop()
        self.code.clear()
        self.code.setPixmap(icon("lock", "#87a4dd").pixmap(60, 60))
        self.hide_button.hide()
        row = self._current()
        self.enabled.setEnabled(bool(row))
        self.locate.setEnabled(bool(row))
        self.enabled.setText("重新启用" if row and not row["enabled"] else "停用账号")
        self.generate.setEnabled(bool(self.online and row and row["enabled"]))
        self.generate.setText("生成配对二维码")
        text = "手机配对" if not row else f"手机配对   ·   {row['name']}"
        self.title.setText(self.title.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 278))
        if not row:
            hint = "新增成员后，为每位家人单独配对。"
        elif not row["enabled"]:
            hint = "此账号已停用。重新启用后需要再次配对。"
        elif not self.online:
            hint = "先在上方开启家庭空间，再为当前成员生成二维码。"
        else:
            hint = "每个账号只保留一份有效配对码。生成新码会让旧配对立即失效。"
        self.hint.setText(hint)

    def pair(self):
        row = self._current()
        if not self.online or not row or not row["enabled"]:
            return
        self.hide_code()
        if not self._confirm("生成新码",
                f"为「{row['name']}」生成新二维码？\n\n该成员原有配对将立即失效，旧设备须重新扫码。"
                "持码者可以访问该成员的备份，请只给本人扫码。"):
            return
        try:
            pairing = self.server.pair(row["id"])
            self.code.setPixmap(_qr(pairing))
        except Exception:
            self._notice("未能显示新码，旧配对可能已失效，请检查服务状态并重试。", True)
            return
        self.generate.setText("重新生成")
        self.hide_button.show()
        self.hint.setText("请本人用拾光相册扫码。二维码 90 秒后自动隐藏，隐藏不会撤销配对。")
        self._notice("新码已生效。若二维码泄露，请立即停用该账号或重新生成。")
        self._hide_timer.start()

    def hideEvent(self, event):
        self.hide_code()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._retry.stop()
        if self.online:
            self.switch()
            if self.online:
                event.ignore()
                return
        self.hide_code()
        super().closeEvent(event)
