from bisect import bisect_right
from functools import lru_cache
from math import ceil
from pathlib import Path

from PySide6.QtCore import Qt, QRect, QPoint, Signal
from PySide6.QtGui import (QPainter, QPainterPath, QLinearGradient, QColor, QPixmap, QFont)
from PySide6.QtWidgets import QAbstractScrollArea, QFrame
from art import BLUE, INK, icon
from vision import UNCERTAIN


def font(px, bold=False):
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(px)
    if bold:
        f.setWeight(QFont.DemiBold)
    return f


@lru_cache(maxsize=100)
def pixmap(path):
    return QPixmap(path)


class Gallery(QAbstractScrollArea):
    selection = Signal()
    opened = Signal(int)
    groupOpened = Signal(str)
    monthChanged = Signal(str)

    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.items, self.groups, self.rows, self.starts = [], [], [], []
        self.style_mode = "month"
        self.months = {}
        self.hover = self.anchor = -1
        self.chosen = set()
        self.target = 208

    def load(self, items, mode="month", reset=True):
        self.items = items
        self.style_mode = mode
        self.hover = self.anchor = -1
        self.chosen.clear()
        self.groups = []
        for i, item in enumerate(items):
            if mode == "month":
                key = item['taken'][:7]
            elif mode == "hash":
                key = item['sha256']
            else:
                key = ""
            if not self.groups or key != self.groups[-1][0]:
                self.groups.append([key, i, 1])
            else:
                self.groups[-1][2] += 1
        self.reflow()
        if reset:
            self.verticalScrollBar().setValue(0)
        self.selection.emit()

    def reflow(self):
        width = max(100, self.viewport().width()-10)
        gap = 10
        self.cols = max(1, round((width+gap)/(self.target+gap)))
        self.side = (width + gap) // self.cols - gap
        self.pitch = self.side + gap
        self.rows, self.starts, self.months = [], [], {}
        y = 0
        for num, (key, start, n) in enumerate(self.groups, 1):
            if key:
                if self.style_mode == 'month':
                    self.months[key] = y
                    text = f"{key[:4]} 年 {int(key[5:])} 月"
                else:
                    text = f"相同文件  ·  第 {num} 组"
                self.rows.append((y, text, n))
                self.starts.append(y)
                y += 39
            for offset in range(0, n, self.cols):
                self.rows.append((y, start + offset, min(self.cols, n - offset)))
                self.starts.append(y)
                y += self.pitch
            y += 9
        scroll = self.verticalScrollBar()
        scroll.setPageStep(self.viewport().height())
        scroll.setSingleStep(max(30, self.pitch // 5))
        scroll.setRange(0, max(0, y-self.viewport().height()))
        self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow()

    def scrollContentsBy(self, dx, dy):
        self.hover = -1
        self.viewport().update()

    def locate(self, point):
        y = point.y() + self.verticalScrollBar().value()
        row = bisect_right(self.starts, y)-1
        if row < 0:
            return -1, False
        top, first, n = self.rows[row]
        col, x = divmod(point.x(), self.pitch)
        if isinstance(first, str) or not 0 <= col < n or x >= self.side or y-top >= self.side:
            return -1, False
        return first+col, x > self.side-45 and y-top < 45

    def mouseMoveEvent(self, event):
        self.hover = self.locate(event.position().toPoint())[0]
        self.viewport().setCursor(Qt.PointingHandCursor if self.hover >= 0 else Qt.ArrowCursor)
        self.viewport().update()

    def leaveEvent(self, event):
        self.hover = -1
        self.viewport().update()
        super().leaveEvent(event)

    def clear(self):
        self.chosen.clear()
        self.anchor = -1
        self.selection.emit()
        self.viewport().update()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.clear()
        elif (event.key() == Qt.Key_A and event.modifiers() & Qt.ControlModifier
              and self.style_mode != "cover"):
            self.chosen = {x["id"] for x in self.items}
            self.selection.emit()
            self.viewport().update()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        index, box = self.locate(event.position().toPoint())
        if index < 0:
            return
        if self.style_mode == "cover":
            self.groupOpened.emit(self.items[index]["title"])
        elif box or self.chosen or event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            if event.modifiers() & Qt.ShiftModifier and self.anchor >= 0:
                lo, hi = sorted([self.anchor, index])
                self.chosen.update(x["id"] for x in self.items[lo:hi+1])
            else:
                self.chosen.symmetric_difference_update([self.items[index]["id"]])
            self.anchor = index
            self.selection.emit()
            self.viewport().update()
        else:
            self.opened.emit(index)

    def paintEvent(self, event):
        view = self.viewport()
        p = QPainter(view)
        p.fillRect(view.rect(), QColor("white"))
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        pos = self.verticalScrollBar().value()
        row = max(0, bisect_right(self.starts, pos)-1)
        for i in range(row, len(self.rows)):
            y, start, count = self.rows[i]
            y -= pos
            if y >= view.height():
                break
            if isinstance(start, str):
                p.setFont(font(15, True))
                p.setPen(QColor(INK))
                p.drawText(1, y+24, start)
                x = p.fontMetrics().horizontalAdvance(start) + 15
                p.setPen(QColor("#8694ac"))
                p.setFont(font(12))
                p.drawText(x, y+24, f"{count} 张")
            else:
                for j in range(count):
                    self.tile(p, QRect(j*self.pitch, y, self.side, self.side), start+j)
        p.end()

    def tile(self, p, rect, i):
        data = self.items[i]
        cover = self.style_mode == "cover"
        selected = not cover and data["id"] in self.chosen
        highlighted = self.hover == i
        p.save()
        shape = QPainterPath()
        shape.addRoundedRect(rect.toRectF(), 12, 12)
        p.setClipPath(shape)
        p.fillRect(rect, QColor("#e3edf9"))
        video = data.get("kind")=="video"
        image = (pixmap(data["thumb"]) if data.get("thumb") and
                 (not video or Path(data["thumb"]).is_file()) else None)
        if image and not image.isNull():
            w, h = image.width(), image.height()
            dim = min(w, h)
            crop = QRect((w-dim)//2, (h-dim)//2, dim, dim)
            if cover and data.get("face"):
                f = data["face"]
                cx = int((f["x"]+f["w"]/2)*w)
                cy = int((f["y"]+f["h"]/2)*h)
                length = min(dim,max(10,int(max(f["w"]*w,f["h"]*h)*2.0)))
                crop = QRect(max(0,min(cx-length//2,w-length)),max(0,min(cy-length//2,h-length)),length,length)
            p.drawPixmap(rect, image, crop)
        elif video:
            p.fillRect(rect,QColor("#283d61"))
            icon("video","#b9d7ff").paint(p,QRect(rect.center()-QPoint(22,34),rect.size().scaled(44,44,Qt.KeepAspectRatio)))
            p.setPen(QColor("#c9deff"))
            p.setFont(font(12))
            metadata = f"{Path(data['path']).suffix[1:].upper()}   ·   {data['size']/1048576:.1f} MB"
            p.drawText(rect.adjusted(3,47,-3,0),Qt.AlignCenter,metadata)
        else:
            icon("album", "#91a3c1").paint(p, QRect(rect.center()-QPoint(19,25),rect.size().scaled(38,38,Qt.KeepAspectRatio)))
        if selected or highlighted:
            p.fillRect(rect, QColor(15, 34, 76, 90 if selected else 24))
        x, y, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
        grad = QLinearGradient(x, bottom, x, bottom - (92 if cover else 54))
        grad.setColorAt(0, QColor(9, 18, 40, 184 if cover else 146))
        grad.setColorAt(1, QColor(9, 18, 40, 0))
        p.fillRect(rect, grad)
        p.setPen(Qt.white)
        if cover:
            p.setFont(font(17, True))
            p.drawText(x+13, bottom-34, p.fontMetrics().elidedText(data["title"], Qt.ElideRight, rect.width()-28))
            p.setFont(font(13))
            p.drawText(x+13, bottom-13, f"{data['count']} 张")
        else:
            p.setFont(font(13, True))
            label = data["category"]
            if data.get("kind")=="video":
                label = Path(data["path"]).name
            elif data["manual"]:
                label += "  ·  手动"
            elif data.get("reviewed"):
                label += "  ·  复核"
            p.drawText(x+11, bottom-12, p.fontMetrics().elidedText(label, Qt.ElideRight, rect.width()-19))
            if highlighted or self.chosen:
                tick = QRect(right-34, y+10, 24, 24)
                p.setBrush(QColor(BLUE) if selected else QColor(9, 18, 40, 65))
                p.setPen(Qt.white)
                p.drawEllipse(tick)
                if selected:
                    icon("check","white").paint(p, tick.adjusted(2,2,-2,-2))
            if highlighted and rect.width() > 152:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(8, 23, 45, 132))
                date = QRect(x+9, y+10, 93, 24)
                p.drawRoundedRect(date, 7,7)
                p.setPen(Qt.white)
                p.setFont(font(12))
                p.drawText(date, Qt.AlignCenter, data["taken"][:10])
        p.restore()
