"""Read-only photo preview. The parent owns all classification updates."""
from pathlib import Path
from threading import Event

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

from vision import CATEGORIES, UNCERTAIN

register_heif_opener()


def _preview(path):
    with Image.open(path) as source:
        # Lower the JPEG decoder's working resolution before loading pixels.
        source.draft("RGB", (1920, 1920))
        if source.width * source.height > 64_000_000:
            raise ValueError("图片尺寸过大")
        source.thumbnail((3200, 3200), Image.Resampling.LANCZOS)
        rgb = ImageOps.exif_transpose(source).convert("RGBA")
        return QImage(rgb.tobytes(), rgb.width, rgb.height, rgb.width * 4,
                      QImage.Format.Format_RGBA8888).copy()


class _Result(QObject):
    ready = Signal(int, QImage, str)


class _Load(QRunnable):
    def __init__(self, serial, item):
        super().__init__()
        self.serial = serial
        self.paths = item["path"], item["thumb"]
        self.cancelled = Event()
        self.result = _Result()

    def run(self):
        for i, path in enumerate(self.paths):
            if self.cancelled.is_set():
                return
            try:
                image = _preview(path)
            except Exception:  # Missing volume, corrupt photo, or unsupported codec.
                continue
            if not image.isNull():
                label = "原图暂时无法预览，正在显示缩略图" if i else ""
                self.result.ready.emit(self.serial, image, label)
                return
        self.result.ready.emit(self.serial, QImage(), "暂时无法读取原图和缩略图")


class _Canvas(QWidget):
    def __init__(self):
        super().__init__()
        self.image = QImage()

    def paintEvent(self, event):
        if self.image.isNull():
            return
        fit = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        area = self.rect()
        area.setSize(fit)
        area.moveCenter(self.rect().center())
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(area, self.image)


class Viewer(QDialog):
    changed = Signal(int, object)
    tagRequested = Signal(int, QImage)

    def __init__(self, items: list[dict], index: int, parent=None):
        super().__init__(parent)
        self.items = list(items)
        self.index = -1
        self._serial = 0
        self._request = None
        self._edits = {}
        self.setWindowTitle("照片预览")
        self.setMinimumSize(720, 430)
        screen = self.screen().availableGeometry()
        self.resize(min(1210, int(screen.width() * .88)),
                    min(890, int(screen.height() * .87)))
        self.setObjectName("viewer")
        self.setStyleSheet("""
            QDialog#viewer { background: #101217; }
            #viewer QWidget { font: 14px "Microsoft YaHei UI"; color: #f1f4fb; }
            #viewer QWidget#footer { background: #1b1f28; }
            #viewer QLabel { background: transparent; border: none; padding: 0; }
            #viewer QLabel#name { font-weight: 600; font-size: 16px; }
            #viewer QLabel#meta, #viewer QLabel#count { font-size: 13px; color: #a8b1c3; }
            #viewer QLabel#notice { color: #f8d090; font-size: 13px; }
            #viewer QPushButton, #viewer QComboBox {
                background: #282e39; border: 1px solid #3a404e;
                border-radius: 7px; padding: 7px 14px; min-height: 20px;
            }
            #viewer QPushButton:hover, #viewer QComboBox:hover { background: #363e4e; }
            #viewer QPushButton:focus, #viewer QComboBox:focus { border-color: #356df3; }
            #viewer QPushButton:disabled { color: #687180; background: #1b2028; }
            #viewer QPushButton#close { background: #356df3; border-color: #356df3; }
            #viewer QPushButton#close:hover { background: #497ffc; }
            #viewer QComboBox QAbstractItemView {
                color: #eef3fc; background: #262c37; selection-background-color: #356df3;
            }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(22, 12, 22, 12)
        top.setSpacing(10)
        self.count = QLabel()
        self.count.setObjectName("count")
        top.addWidget(self.count)
        top.addStretch()
        self.notice = QLabel()
        self.notice.setObjectName("notice")
        top.addWidget(self.notice)
        top.addStretch()
        self.prev = QPushButton("上一张")
        self.next = QPushButton("下一张")
        close = QPushButton("关闭")
        close.setObjectName("close")
        for button, action, key in (
            (self.prev, lambda: self._show(self.index - 1), "Left"),
            (self.next, lambda: self._show(self.index + 1), "Right"),
            (close, self.reject, "Esc"),
        ):
            button.setAutoDefault(False)
            button.setToolTip(f"{button.text()}  ·  {key}")
            button.clicked.connect(action)
            top.addWidget(button)
            QShortcut(QKeySequence(key), self, activated=action)
        layout.addLayout(top)
        self.canvas = _Canvas()
        layout.addWidget(self.canvas, 1)
        bar = QWidget()
        bar.setObjectName("footer")
        footer = QHBoxLayout(bar)
        footer.setContentsMargins(24, 16, 24, 16)
        footer.setSpacing(14)
        info = QVBoxLayout()
        self.name = QLabel()
        self.name.setObjectName("name")
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.meta = QLabel()
        self.meta.setObjectName("meta")
        info.addWidget(self.name)
        info.addWidget(self.meta)
        footer.addLayout(info, 1)
        self.tag = QPushButton("标记人物")
        self.tag.setAutoDefault(False)
        self.tag.setEnabled(False)
        self.tag.clicked.connect(lambda: self.tagRequested.emit(
            self.items[self.index]["id"],self.canvas.image))
        footer.addWidget(self.tag)
        self.status = QLabel()
        self.status.setObjectName("meta")
        footer.addWidget(self.status)
        self.category = QComboBox()
        self.category.setAccessibleName("照片分类")
        self.category.setMinimumWidth(170)
        self.category.setMaxVisibleItems(len(CATEGORIES) + 1)
        self.category.addItem("自动", None)
        for category in CATEGORIES:
            self.category.addItem(category, category)
        self.category.activated.connect(self._select)
        footer.addWidget(self.category)
        layout.addWidget(bar)
        if self.items:
            self._show(max(0, min(index, len(self.items) - 1)))
        else:
            self.notice.setText("没有可预览的照片")
            for control in (self.prev, self.next, self.category):
                control.setEnabled(False)

    def _show(self, index):
        if not 0 <= index < len(self.items):
            return
        if self._request:
            self._request.cancelled.set()
        self.index = index
        item = self.items[index]
        self.count.setText(f"{index + 1}  /  {len(self.items)}")
        self.prev.setEnabled(index > 0)
        self.next.setEnabled(index + 1 < len(self.items))
        self.name.setToolTip(item["path"])
        self._filename()
        source = {"exif":"拍摄","mtime":"文件修改"}.get(item.get("taken_source"),"记录")
        self.meta.setText(f'{source}  {item["taken"]}    ·    {item["width"]} × {item["height"]}')
        self.tag.setEnabled(False)
        self._classification()
        self.canvas.image = QImage()
        self.canvas.update()
        self.notice.setText("正在读取照片…")
        self._serial += 1
        self._request = _Load(self._serial, item)
        self._request.result.ready.connect(self._loaded)
        QThreadPool.globalInstance().start(self._request)

    @Slot(int, QImage, str)
    def _loaded(self, serial, image, message):
        if serial != self._serial:
            return
        self.canvas.image = image
        self.tag.setEnabled(not image.isNull())
        self.canvas.update()
        self.notice.setText(message)
        self._request = None

    def _classification(self):
        item = self.items[self.index]
        manual = self._edits.get(item["id"], item["category"] if item["manual"] else None)
        self.category.setItemText(0, f'自动 · {item["predicted"]}')
        self.category.setCurrentIndex(self.category.findData(manual) if manual else 0)
        uncertain = item.get("score", 1.0) < UNCERTAIN
        self.status.setText("手动分类" if manual else "AI 已复核" if item.get("reviewed") else "智能分类")

    @Slot(int)
    def _select(self, index):
        item = self.items[self.index]
        value = self.category.itemData(index)
        self._edits[item["id"]] = value
        self._classification()
        self.changed.emit(item["id"], value)

    def _filename(self):
        filename = Path(self.items[self.index]["path"]).name
        self.name.setText(self.name.fontMetrics().elidedText(
            filename, Qt.TextElideMode.ElideMiddle, self.name.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.index >= 0:
            self._filename()

    def done(self, result):
        if self._request:
            self._request.cancelled.set()
        super().done(result)
