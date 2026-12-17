"""Review ten complete groups per page. Only this page can submit a recycle request."""
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QRadioButton, QScrollArea,
                              QWidget)
from theme import box, btn, frame, label
from viewer import Viewer


@lru_cache(maxsize=600)
def _small(path):
    # Thumbnails have content-addressed names. Cache only display-sized pixels.
    reader=QImageReader(path)
    size=reader.size()
    if size.isValid():
        reader.setScaledSize(size.scaled(QSize(220,154),Qt.KeepAspectRatio))
    return QPixmap.fromImage(reader.read())


class BatchReview(QDialog):
    page_size=10

    def __init__(self,review):
        super().__init__(review)
        self.review=review
        self.library=review.library
        self.setWindowTitle("批量清理相似照片 · 拾光")
        area=self.screen().availableGeometry()
        self.resize(min(1160,area.width()-50),min(855,area.height()-65))
        self.setMinimumSize(805,525)
        self.setStyleSheet("""
            QFrame#group {background:#f5f7fc; border:1px solid #e7edf7; border-radius:14px}
            QFrame#keeper {background:#e1f5ed; border-radius:10px}
            QFrame#choice {background:#fff; border-radius:10px}
            QFrame#chosen {background:#ffe8e5; border-radius:10px}
            QPushButton#thumb {background:transparent;padding:0}
            QPushButton#trash {background:#c83b37;color:white;padding:10px 19px}
            QPushButton#trash:hover {background:#ad2c29}
            QPushButton#trash:disabled {background:#e9edf5;color:#8899b4}
            QScrollArea {background:transparent;border:0}
            QScrollBar:horizontal {background:#e8ecf4;height:9px}
            QScrollBar::handle:horizontal {background:#aebcd2;border-radius:4px;min-width:20px}
            QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {width:0}
            QRadioButton,QCheckBox {font-size:13px;spacing:4px}
        """)
        layout=box(self,True,18,10)
        top=box()
        top.addWidget(label("批量清理","title"))
        self.range=label("","note")
        top.addWidget(self.range)
        top.addStretch()
        self.previous=btn("上一页",lambda:self.show_page(self.page-1))
        self.next=btn("下一页",lambda:self.show_page(self.page+1))
        self.position=label("")
        for control in (self.previous,self.position,self.next):
            top.addWidget(control)
        layout.addLayout(top)
        toolbar=box()
        toolbar.addWidget(label("每组至少保留一张。点击照片看大图，翻页保留勾选。","note"),1)
        self.choose_page=btn("勾选本页其余照片",lambda:self.set_page_checks(True),"flat")
        self.choose_page.setToolTip("勾选本页每组中除指定保留项以外的照片。仍须确认才会删除。")
        self.clear_page=btn("清空本页勾选",lambda:self.set_page_checks(False),"flat")
        toolbar.addWidget(self.choose_page)
        toolbar.addWidget(self.clear_page)
        layout.addLayout(toolbar)
        self.scroll=QScrollArea()
        self.scroll.setWidgetResizable(True)
        layout.addWidget(self.scroll,1)
        bottom=box()
        self.total=label("")
        self.total.setWordWrap(True)
        bottom.addWidget(self.total,1)
        bottom.addWidget(btn("返回逐组查看",self.reject))
        self.delete=btn("删除本页所选",self.submit,"trash")
        self.delete.setAutoDefault(False)
        self.delete.setDefault(False)
        bottom.addWidget(self.delete)
        layout.addLayout(bottom)
        self.preload=QTimer(self,interval=32)
        self.preload.timeout.connect(self.warm_thumbnail)
        self.show_page(max(review.sidebar.currentRow(),0)//self.page_size)

    def show_page(self,page):
        self.preload.stop()
        groups=self.review.groups
        if not groups:
            self.accept()
            return
        pages=(len(groups)+self.page_size-1)//self.page_size
        self.page=min(max(page,0),pages-1)
        offset=self.page*self.page_size
        self.groups=groups[offset:offset+self.page_size]
        self.range.setText(f"第 {offset+1:,} – {offset+len(self.groups):,} 组    ·    共 {len(groups):,} 组")
        self.previous.setEnabled(self.page>0)
        self.next.setEnabled(self.page+1<pages)
        self.position.setText(f" {self.page+1} / {pages} ")
        holder=QWidget()
        holder.setObjectName("batchList")
        holder.setStyleSheet("QWidget#batchList {background:white;}")
        body=box(holder,True,(0,0,9,2),12)
        self.cards=[]
        self.labels=[]
        self.frames=[]
        self.keepers=[]
        for index,group in enumerate(self.groups):
            panel=frame("group")
            column=box(panel,True,(13,9,13,9),5)
            top=box()
            top.addWidget(label(f"第 {offset+index+1:,} 组"))
            score="完全相同" if group["confidence"]==1 else f"相似度 {group['confidence']:.1%}"
            top.addWidget(label(f"{score}    ·    {len(group['items'])} 张","note"))
            top.addStretch()
            count=label("","note")
            self.labels.append(count)
            top.addWidget(count)
            top.addWidget(btn("勾选其余",lambda i=index:self.check_group(i,True),"flat"))
            top.addWidget(btn("清空",lambda i=index:self.check_group(i,False),"flat"))
            column.addLayout(top)
            strip=QScrollArea()
            strip.setWidgetResizable(True)
            strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            strip.setFixedHeight(210)
            content=QWidget()
            line=box(content,False,(0,0,0,0),10)
            buttons=QButtonGroup(panel)
            self.keepers.append(buttons)
            cards=[]
            boxes=[]
            for j,item in enumerate(group["items"]):
                tile=frame("choice")
                tile.setFixedSize(212,194)
                boxes.append(tile)
                stack=box(tile,True,(8,6,8,6),3)
                photo=btn("",lambda g=group,k=j:self.preview(g,k),"thumb")
                photo.setAutoDefault(False)
                photo.setIcon(QIcon(_small(item["thumb"])))
                photo.setIconSize(QSize(196,119))
                photo.setFixedSize(196,119)
                photo.setToolTip(item["path"]+"\n"+group["reasons"][item["id"]])
                stack.addWidget(photo)
                desc=label("","good" if j==0 else "note")
                desc.setText(("推荐  " if j==0 else "")+desc.fontMetrics().elidedText(
                    Path(item["path"]).name,Qt.ElideMiddle,150 if j==0 else 192))
                desc.setToolTip(photo.toolTip())
                stack.addWidget(desc)
                actions=box(gap=4)
                keep=QRadioButton("保留")
                buttons.addButton(keep,j)
                choose=QCheckBox("勾选删除")
                keep.setChecked(item["id"]==group["keeper"])
                choose.setChecked(item["id"] in group["selected"])
                choose.clicked.connect(lambda _,i=index:self.edited(i))
                actions.addWidget(keep)
                actions.addStretch()
                actions.addWidget(choose)
                stack.addLayout(actions)
                cards.append((keep,choose))
                line.addWidget(tile)
            line.addStretch()
            self.cards.append(cards)
            self.frames.append(boxes)
            buttons.idClicked.connect(lambda _,i=index:self.edited(i))
            strip.setWidget(content)
            column.addWidget(strip)
            body.addWidget(panel)
            self.paint_choices(index)
        body.addStretch()
        self.scroll.setWidget(holder)
        self.scroll.verticalScrollBar().setValue(0)
        if not any(self.review.cache.focus==g["items"][0]["id"] for g in self.groups):
            self.review.cache.save(self.groups[0],focus_only=True)
        self.update_total()
        self.queue=iter(row["thumb"] for g in groups[offset+self.page_size:offset+2*self.page_size]
                        for row in g["items"])
        self.preload.start()

    def warm_thumbnail(self):
        path=next(self.queue,None)
        if path and self.isVisible():
            _small(path)
        else:
            self.preload.stop()

    def preview(self,group,index):
        dialog=Viewer(group["items"],index,self)
        dialog.tag.hide()
        dialog.category.hide()
        dialog.exec()
        dialog.deleteLater()

    def paint_choices(self,index):
        for tile,(keep,choose) in zip(self.frames[index],self.cards[index]):
            choose.setEnabled(not keep.isChecked())
            if keep.isChecked():
                choose.setChecked(False)
            name="keeper" if keep.isChecked() else "chosen" if choose.isChecked() else "choice"
            if tile.objectName()!=name:
                tile.setObjectName(name)
                tile.style().unpolish(tile)
                tile.style().polish(tile)
                tile.update()
        n=len(self.groups[index]["selected"])
        self.labels[index].setText(f"已选 {n} 张" if n else "")

    def edited(self,i):
        group=self.groups[i]
        keeper=group["items"][self.keepers[i].checkedId()]["id"]
        chosen=[row["id"] for row,(_,check) in zip(group["items"],self.cards[i])
                if check.isChecked() and row["id"]!=keeper]
        if (group["keeper"],group["selected"])!=(keeper,chosen):
            group.update(keeper=keeper,selected=chosen)
            self.review.cache.save(group)
        self.paint_choices(i)
        self.update_total()

    def check_group(self,i,value):
        for keep,choose in self.cards[i]:
            choose.setChecked(value and not keep.isChecked())
        self.edited(i)

    def set_page_checks(self,value):
        for i in range(len(self.groups)):
            self.check_group(i,value)

    def update_total(self):
        groups=[g for g in self.groups if g["selected"]]
        count=sum(len(g["selected"]) for g in groups)
        message=f"本页已选 {len(groups)} 组，共 {count} 张    ·    仅处理本页"
        if self.library.scan_active:
            message="图库扫描期间可暂存选择，完成或停止后再删除。"
        elif self.library.demo_dir:
            message="示例图库只支持预览。"
        self.total.setText(self.review.cache.warning or message)
        self.delete.setEnabled(bool(count) and not self.library.scan_active and not self.library.demo_dir)

    def submit(self):
        if self.library.scan_active or self.library.demo_dir or self.review.catalog is not self.library.catalog:
            return
        chosen,keepers=[],{}
        for group in self.groups:
            keep=next(p for p in group["items"] if p["id"]==group["keeper"])
            for row in group["items"]:
                if row["id"] in group["selected"] and row["id"]!=keep["id"]:
                    chosen.append(row)
                    keepers[row["id"]]=keep
        if chosen and self.library.send_to_bin(chosen,keepers=keepers,owner=self):
            self.review.refresh()
            self.show_page(self.page)
