"""User-confirmed face labels, normalized to the oriented image, for local searches."""
from PySide6.QtCore import Qt, QThreadPool, QRunnable, QObject, Signal, Slot, QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (QDialog, QWidget, QComboBox, QListWidget, QMessageBox,
                               QListWidgetItem)
from PIL import Image
from theme import btn, box, label, frame
from gallery import font
from art import BLUE


class Result(QObject):
    ready = Signal(list,bool)


class Detect(QRunnable):
    def __init__(self,image):
        super().__init__()
        self.result = Result()
        self.image = image

    def run(self):
        try:
            from detect import detect_faces
            rgb = self.image.convertToFormat(QImage.Format_RGB888)
            pil = Image.frombytes("RGB", (rgb.width(),rgb.height()),
                                  bytes(rgb.bits()),"raw","RGB",rgb.bytesPerLine())
            regions = detect_faces(pil)
        except Exception:
            self.result.ready.emit([],False)
        else:
            self.result.ready.emit(regions,True)


def area(face):
    return QRectF(face["x"],face["y"],face["w"],face["h"])


class FaceCanvas(QWidget):
    select = Signal(int)
    new = Signal(object)

    def __init__(self,image,faces):
        super().__init__()
        self.image = image
        self.faces = faces
        self.index = -1
        self.origin = self.pointer = None
        self.setCursor(Qt.CrossCursor)
        self.setMinimumSize(365,300)

    def image_area(self):
        fit = self.image.size().scaled(self.size(),Qt.KeepAspectRatio)
        return QRectF((self.width()-fit.width())/2,(self.height()-fit.height())/2,
                      fit.width(),fit.height())

    def normalized(self,point):
        frame = self.image_area()
        return QPointF(max(0,min(1,(point.x()-frame.x())/frame.width())),
                       max(0,min(1,(point.y()-frame.y())/frame.height())))

    def bounds(self,r):
        plane = self.image_area()
        return QRectF(plane.x()+r.x()*plane.width(),plane.y()+r.y()*plane.height(),
                      r.width()*plane.width(),r.height()*plane.height())

    def paintEvent(self,event):
        p = QPainter(self)
        p.setRenderHints(QPainter.SmoothPixmapTransform|QPainter.Antialiasing)
        p.fillRect(self.rect(),QColor("#121925"))
        p.drawImage(self.image_area(),self.image)
        p.setFont(font(13,True))
        for i,f in enumerate(self.faces):
            r = self.bounds(area(f))
            color = QColor(BLUE if self.index==i else "#128264" if f["name"] else "#634eb7")
            p.setPen(QPen(QColor("white"),4 if self.index==i else 3))
            p.drawRoundedRect(r,5,5)
            p.setPen(QPen(color,3 if self.index==i else 2))
            p.drawRoundedRect(r,5,5)
            text = p.fontMetrics().elidedText(f["name"] or f"人物 {i+1}",Qt.ElideRight,130)
            w = p.fontMetrics().horizontalAdvance(text)+16
            tag = QRectF(min(r.x(),self.width()-w),max(0,r.y()-25),w,24)
            p.fillRect(tag,color)
            p.setPen(Qt.white)
            p.drawText(tag,Qt.AlignCenter,text)
        if self.origin and self.pointer:
            p.setPen(QPen(Qt.white,2,Qt.DashLine))
            p.drawRect(QRectF(self.origin,self.pointer).normalized())
        p.end()

    def mousePressEvent(self,e):
        if e.button()==Qt.LeftButton and self.image_area().contains(e.position()):
            self.origin = self.pointer = e.position()

    def mouseMoveEvent(self,e):
        if self.origin is not None:
            self.pointer=e.position()
            self.update()

    def mouseReleaseEvent(self,e):
        if self.origin is None:
            return
        start=self.origin
        self.origin=self.pointer=None
        self.update()
        rect=QRectF(self.normalized(start),self.normalized(e.position())).normalized()
        actual=self.bounds(rect)
        if actual.width()>12 and actual.height()>12:
            self.new.emit(rect)
        else:
            for i in reversed(range(len(self.faces))):
                if area(self.faces[i]).contains(self.normalized(start)):
                    self.select.emit(i)
                    break


class FaceEditor(QDialog):
    def __init__(self,image,faces,names,parent=None):
        super().__init__(parent)
        self.setWindowTitle("标记人物")
        self.setWindowModality(Qt.ApplicationModal)
        self.resize(min(1120,self.screen().availableGeometry().width()-50),
                    min(760,self.screen().availableGeometry().height()-80))
        self.faces=[dict(f) for f in faces]
        content=box(self,True,18,14)
        title=box()
        title.addWidget(label("标记人物","title"))
        title.addWidget(label("  选择人脸框后输入姓名，漏掉的人脸可以直接拖动鼠标框选。","note"))
        title.addStretch()
        content.addLayout(title)
        body=box(gap=18)
        content.addLayout(body,1)
        self.canvas=FaceCanvas(image,self.faces)
        body.addWidget(self.canvas,1)
        right=QWidget()
        right.setFixedWidth(230)
        body.addWidget(right)
        side=box(right,True,0,9)
        side.addWidget(label("照片中的人物","section"))
        self.rows=QListWidget()
        self.rows.setStyleSheet("""
            QListWidget {border:1px solid #e2e9f4; border-radius:9px; outline:none; padding:4px;}
            QListWidget::item {padding:9px 5px;border-radius:5px;}
            QListWidget::item:selected {color:#285ecd;background:#e7efff;}
            QListWidget::item:hover:!selected {background:#f4f7fb;}
        """)
        side.addWidget(self.rows,1)
        side.addWidget(label("姓名或昵称","section"))
        self.name=QComboBox()
        self.name.setEditable(True)
        self.name.addItems(sorted(names))
        self.name.setInsertPolicy(QComboBox.NoInsert)
        self.name.lineEdit().setMaxLength(32)
        self.name.lineEdit().setPlaceholderText("输入名字，例如 妈妈")
        self.name.setCurrentIndex(-1)
        side.addWidget(self.name)
        self.confirm = btn("确认为本人",self.confirm_face,"flat")
        side.addWidget(self.confirm)
        self.remove = btn("移除此框",self.remove_box)
        side.addWidget(self.remove)
        self.tip=label("正在本机检测人脸…","note")
        self.tip.setWordWrap(True)
        side.addWidget(self.tip)
        footer=box()
        footer.addWidget(label("保存后在本机自动标记相似度高的人脸，原片不变。","note"))
        footer.addStretch()
        footer.addWidget(btn("取消",self.reject))
        self.save=btn("保存标记",self.accept,"primary","check")
        footer.addWidget(self.save)
        for b in (self.remove,footer.itemAt(2).widget(),self.save):
            b.setAutoDefault(False)
        content.addLayout(footer)
        self.canvas.select.connect(self.focus_face)
        self.canvas.new.connect(self.new_face)
        self.rows.currentRowChanged.connect(self.choose)
        self.name.editTextChanged.connect(self.update_name)
        self.refresh(0 if faces else -1)
        self.task = Detect(image)
        self.task.result.ready.connect(self.detected)
        QThreadPool.globalInstance().start(self.task)

    def refresh(self,index):
        self.rows.blockSignals(True)
        self.rows.clear()
        for i, f in enumerate(self.faces):
            self.rows.addItem((f["name"] + ("  ·  自动" if f.get("automatic") else "")) or f"人物 {i+1}  ·  未命名")
        self.rows.setCurrentRow(index)
        self.rows.blockSignals(False)
        self.choose(index)

    def choose(self, index):
        self.canvas.index=index
        self.canvas.update()
        self.name.blockSignals(True)
        self.name.setCurrentIndex(-1)
        self.name.setEditText(self.faces[index]["name"] if index>=0 else "")
        self.name.blockSignals(False)
        self.name.setEnabled(index>=0)
        self.remove.setEnabled(index>=0)
        self.confirm.setVisible(index>=0 and bool(self.faces[index].get("automatic")))

    def confirm_face(self):
        index = self.rows.currentRow()
        if index>=0:
            self.faces[index]["automatic"] = False
            self.refresh(index)

    def focus_face(self,index):
        self.rows.setCurrentRow(index)
        self.name.setFocus()
        self.name.lineEdit().selectAll()

    def update_name(self,text):
        i=self.rows.currentRow()
        if i>=0:
            if self.faces[i].get("automatic") and self.faces[i]["name"] != text.strip():
                self.faces[i]["automatic"] = False
                self.confirm.hide()
            self.faces[i]["name"]=text.strip()
            self.rows.item(i).setText(text.strip() or f"人物 {i+1}  ·  未命名")
            self.canvas.update()

    def new_face(self,rect):
        self.faces.append(dict(name="",x=rect.x(),y=rect.y(),w=rect.width(),h=rect.height()))
        self.refresh(len(self.faces)-1)
        self.focus_face(len(self.faces)-1)

    def remove_box(self):
        i=self.rows.currentRow()
        if i>=0:
            self.faces.pop(i)
            self.refresh(min(i,len(self.faces)-1))

    @Slot(list,bool)
    def detected(self,regions,ok):
        for x,y,w,h in regions:
            rect=QRectF(x,y,w,h)
            if any(area(f).contains(rect.center()) or rect.contains(area(f).center()) for f in self.faces):
                continue
            self.faces.append(dict(name="",x=x,y=y,w=w,h=h))
            self.rows.addItem(f"人物 {len(self.faces)}  ·  未命名")
        if self.faces and self.rows.currentRow()<0:
            self.rows.setCurrentRow(0)
        self.canvas.update()
        self.tip.setText(("可从下拉列表复用已标过的名字。" if regions else "未发现新的人脸，拖动鼠标可手动框选。")
                         if ok else "检测暂不可用，仍可拖动鼠标手动框选。")
        self.task=None

    def annotations(self):
        return [face.copy() for face in self.faces if face["name"]]
