from PySide6.QtWidgets import (QPushButton, QLabel, QHBoxLayout, QVBoxLayout, QFrame,
                               QWidget, QDialog, QRadioButton, QButtonGroup)
from PySide6.QtCore import QSize, Qt
from art import icon, BLUE

STYLE = """
QWidget { font-family: "Microsoft YaHei UI"; font-size:14px; color:#203352; }
QWidget#canvas {background:qlineargradient(x1:0, y1:0, x2:1, y2:1,stop:0 #edf3ff,stop:.52 #f3f5fe,stop:1 #eff5fc);}
QDialog, QMessageBox {background:white;}
QFrame#panel {background:white;border:1px solid #e6ecf6;border-radius:18px;}
QFrame#side {background:rgba(255,255,255,188);border:1px solid #e6ecf6;border-radius:18px;}
QLabel#brand {font-weight:700; font-size:22px;color:#192947;}
QLabel#section {font-weight:600;color:#8291ad;font-size:12px;}
QLabel#title {font-weight:700;font-size:22px;color:#172943;}
QLabel#note {font-size:13px;color:#7788a3;}
QLabel#good {font-size:13px;color:#24715d;font-weight:600;}
QLineEdit,QComboBox {background:#f6f8fd; border:1px solid #e4eaf4;border-radius:9px;padding:6px 10px;min-height:22px;}
QLineEdit#search {background:white; border:1px solid #e0e8f8;min-height:28px;border-radius:13px;}
QLineEdit:focus,QLineEdit#search:focus,QComboBox:focus {border:1px solid #83aaff;}
QComboBox QAbstractItemView {background:white; padding:4px; outline:none;selection-background-color:#e9f0ff;selection-color:#2456c4;}
QPushButton {background:#f2f5fb;color:#354b6a;border:0;border-radius:9px;padding:8px 13px;font-weight:500;}
QPushButton:hover {background:#e7eefd;color:#265fe4;}
QPushButton:pressed {background:#deebff;}
QPushButton#primary {background:#356df3;color:white;font-weight:600;padding:10px 18px;border-radius:11px;}
QPushButton#primary:hover {background:#215bdf;}
QPushButton#nav {text-align:left;background:transparent;border-radius:10px;font-size:15px;padding:4px 13px;color:#4b607d;}
QPushButton#nav:hover {background:#f0f4ff;}
QPushButton#nav:checked {background:#e4eeff;color:#275fdb;font-weight:600;}
QPushButton#flat {background:transparent;padding:6px;color:#43619b;}
QPushButton#flat:hover {background:#edf3ff;color:#2057cc;}
QPushButton:disabled,QPushButton#primary:disabled {background:#eef2fa;color:#95a5bf;}
QSlider::groove:horizontal {background:#e0e7f4;border-radius:2px;height:4px;}
QSlider::sub-page:horizontal {background:#5385f7;border-radius:2px;}
QSlider::handle:horizontal {width:11px;background:white;border:3px solid #4377ee;border-radius:8px;margin:-6px 0;}
QScrollBar:vertical {background:transparent;width:8px;}
QScrollBar::handle:vertical {background:#cdd8eb;min-height:33px;border-radius:4px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
QProgressBar {border:none;border-radius:3px;background:#dce6f9;max-height:6px;}
QProgressBar::chunk {background:#356df3;border-radius:3px;}
QFrame#bar {background:#f0f5ff;border-radius:11px;}
QMenu {padding:6px;background:white;border:1px solid #e2e8f2;}
QMenu::item {padding:7px 24px 7px 15px;border-radius:6px;}
QMenu::item:selected {background:#eaf1ff;color:#2257c3;}
QToolTip {background:#203250;color:white;padding:5px;border:none;}
"""

def box(parent=None, vertical=False, margin=0, gap=10):
    layout = (QVBoxLayout if vertical else QHBoxLayout)(parent)
    layout.setContentsMargins(*((margin,)*4 if isinstance(margin,int) else margin))
    layout.setSpacing(gap)
    return layout

def label(text, kind=""):
    obj = QLabel(text)
    obj.setTextFormat(Qt.PlainText)
    obj.setObjectName(kind)
    return obj

def btn(text, slot=None, kind="", glyph=None):
    b = QPushButton(("  " if text and glyph else "")+text)
    b.setObjectName(kind)
    if glyph:
        b.setIcon(icon(glyph, "white" if kind=="primary" else "#647694"))
        b.setIconSize(QSize(19,19))
    if slot:
        b.clicked.connect(lambda checked=False: slot())
    b.setCursor(Qt.PointingHandCursor)
    return b

def frame(name):
    widget = QFrame()
    widget.setObjectName(name)
    return widget

class ScanDialog(QDialog):
    def __init__(self, folder, parent):
        super().__init__(parent)
        self.setWindowTitle("添加照片来源")
        self.setMinimumWidth(458)
        content = box(self,True,26,16)
        content.addWidget(label("选择分类范围","title"))
        path = label(str(folder),"note")
        path.setWordWrap(True)
        content.addWidget(path)
        self.limited = QRadioButton("先试前 500 项（照片和视频，含子文件夹）")
        self.limited.setChecked(True)
        content.addWidget(self.limited)
        content.addWidget(QRadioButton("扫描全部照片和视频，跳过未变化的文件"))
        content.addWidget(label("只读分析，原片留在原处。索引与缩略图保存在 数据盘。","note"))
        buttons = box()
        buttons.addStretch()
        buttons.addWidget(btn("取消",self.reject))
        buttons.addWidget(btn("开始分类",self.accept,"primary","spark"))
        content.addLayout(buttons)
