"""Side-by-side review. No automatic selection, no permanent delete."""
from pathlib import Path
from threading import Event
import time
from PySide6.QtCore import Qt, QThread, Signal, QSize
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QDialog,QWidget,QScrollArea,QMessageBox,QCheckBox,
    QListWidget,QListWidgetItem,QProgressBar,QRadioButton,QButtonGroup,QStackedWidget)
from gallery import pixmap
from theme import box,btn,label,frame
from viewer import Viewer
from review_cache import ReviewCache


class MatchThread(QThread):
    status = Signal(int,int)

    def __init__(self,photos,folder,force):
        super().__init__()
        self.cancel=Event()
        self.photos=photos
        self.cache=ReviewCache(folder)
        self.force=force
        self.error=""
        self.last=0

    def progress(self,n,total):
        now=time.monotonic()
        if n==total or now-self.last>.12:
            self.status.emit(n,total)
            self.last=now

    def run(self):
        try:
            self.cache.compare(self.photos,self.progress,self.cancel.is_set,self.force)
        except Exception as exc:
            self.error=str(exc)


class ReviewDialog(QDialog):
    activity = Signal(str)

    def __init__(self,parent):
        super().__init__(parent)
        self.setModal(False)
        self.setWindowFlag(Qt.WindowMinimizeButtonHint,True)
        self.library=parent
        self.catalog=parent.catalog
        self.groups=[]
        self.cards=[]
        self.thread=None
        self.cache=None
        self.chosen=[]
        self.rows=[]
        self.changed=False
        self.setWindowTitle("相似照片清理 · 拾光")
        screen=self.screen().availableGeometry()
        self.resize(min(1100,screen.width()-45),min(730,screen.height()-75))
        self.setMinimumSize(830,540)
        page=box(self,True,19,11)
        title=box()
        title.addWidget(label("相似照片清理","title"))
        self.summary=label("","note")
        title.addWidget(self.summary)
        title.addStretch()
        self.batch=btn("批量清理 · 10 组",self.open_batch,"primary")
        title.addWidget(self.batch)
        self.again=btn("重新比较",lambda:self.start(force=True),"flat","refresh")
        title.addWidget(self.again)
        self.recover=btn("待恢复区",self.restore_dialog)
        title.addWidget(self.recover)
        page.addLayout(title)
        helptext=label("AI 根据构图、内容和画质给出建议。保留项和勾选会自动保存，只有确认后才会移动本组原片。","note")
        helptext.setWordWrap(True)
        page.addWidget(helptext)
        self.saved=label("","good")
        self.saved.setWordWrap(True)
        info=box()
        info.addWidget(self.saved,1)
        self.drafts=btn("查看已勾选",self.next_draft,"flat")
        self.drafts.setToolTip("依次跳转到勾选过待移走照片的组。")
        info.addWidget(self.drafts)
        page.addLayout(info)
        self.bar=QProgressBar()
        self.bar.setTextVisible(False)
        page.addWidget(self.bar)
        main=box()
        page.addLayout(main,1)
        self.sidebar=QListWidget()
        self.sidebar.setStyleSheet("""
          QListWidget {background:#f4f7fc;border:0;border-radius:10px;padding:5px;outline:none}
          QListWidget::item {padding:8px;border-radius:7px;}
          QListWidget::item:selected {background:#dfeaff;color:#275fdb;}
        """)
        self.sidebar.setIconSize(QSize(50,50))
        self.sidebar.setFixedWidth(188)
        self.sidebar.currentRowChanged.connect(self.show_group)
        main.addWidget(self.sidebar)
        self.strip=QScrollArea()
        self.strip.setWidgetResizable(True)
        self.strip.setStyleSheet("QScrollArea{background:white;border:0;}")
        main.addWidget(self.strip,1)
        foot=box()
        self.tip=label("","note")
        self.tip.setWordWrap(True)
        foot.addWidget(self.tip,1)
        self.move=btn("移入待恢复区",self.confirm,"primary")
        self.move.setEnabled(False)
        foot.addWidget(self.move)
        self.stop=btn("停止比较",self.stop_comparison,"flat")
        foot.addWidget(self.stop)
        self.dismiss=btn("关闭",self.reject)
        foot.addWidget(self.dismiss)
        page.addLayout(foot)

    def start(self,force=False):
        if self.thread:
            return
        self.sidebar.blockSignals(True)
        self.sidebar.clear()
        self.sidebar.blockSignals(False)
        self.batch.setEnabled(False)
        self.cards=[]
        self.groups=[]
        self.rows=[]
        self.chosen=[]
        self.again.setEnabled(False)
        self.recover.setEnabled(False)
        self.move.setEnabled(False)
        self.bar.show()
        self.bar.setRange(0,0)
        self.stop.show()
        self.stop.setEnabled(True)
        self.dismiss.setText("后台运行")
        self.summary.setText("正在重新比较…" if force else "正在读取本地记录…")
        self.saved.setText("比较完成后自动保存到 数据盘。")
        self.drafts.hide()
        self.tip.setText("关闭此窗口后，比较仍会继续。退出整个相册会结束本次任务。")
        waiting=label("可以回到相册继续浏览，稍后从「相似清理」查看结果。","note")
        waiting.setAlignment(Qt.AlignCenter)
        waiting.setWordWrap(True)
        self.strip.setWidget(waiting)
        self.thread=MatchThread(self.library.photos,self.catalog.data_dir,force)
        self.thread.status.connect(self.progress)
        self.thread.finished.connect(self.complete)
        self.activity.emit("处理中")
        self.thread.start(QThread.LowPriority)

    def progress(self,done,total):
        self.bar.setRange(0,max(total,1))
        self.bar.setValue(done)
        percent=min(99,int(100*done/max(1,total)))
        self.summary.setText(f"正在比较    ·    {percent}%")
        self.activity.emit(f"{percent}%")

    def complete(self):
        thread,self.thread=self.thread,None
        self.cache=thread.cache
        thread.deleteLater()
        self.again.setEnabled(True)
        self.recover.setEnabled(True)
        self.bar.hide()
        self.stop.hide()
        self.dismiss.setText("关闭")
        self.tip.clear()
        self.refresh()
        if thread.error:
            self.saved.setText("比较未完成，上次记录已保留。"+thread.error)
            self.activity.emit("请查看")
        elif thread.cancel.is_set():
            self.saved.setText("已停止比较，上次完成的结果和选择仍会保留。")
            self.activity.emit("已停止")

    def refresh(self):
        if self.thread or not self.cache:
            return
        previous=self.sidebar.currentRow()
        self.sidebar.blockSignals(True)
        self.sidebar.clear()
        self.sidebar.blockSignals(False)
        self.move.setEnabled(False)
        self.cards,self.rows,self.chosen=[],[],[]
        try:
            self.groups=self.cache.resolve(self.library.photos)
        except (KeyError,TypeError,ValueError,IndexError):
            self.groups=[]
            self.cache.warning="缓存内容异常，请点击「重新比较」。"
        focus=max(0,min(previous,len(self.groups)-1))
        for i,group in enumerate(self.groups,1):
            if group["items"][0]["id"]==self.cache.focus:
                focus=i-1
            item=QListWidgetItem(self.group_title(i-1))
            self.sidebar.addItem(item)
        self.summary.setText(f"找到 {len(self.groups)} 组")
        self.activity.emit(f"{len(self.groups)} 组")
        self.batch.setEnabled(bool(self.groups))
        self.tip.clear()
        self.update_drafts()
        self.cache_note()
        if self.groups:
            self.sidebar.setCurrentRow(focus)
        else:
            empty=label("暂无可查看的相似组。点「重新比较」可更新结果。","note")
            empty.setAlignment(Qt.AlignCenter)
            empty.setWordWrap(True)
            self.strip.setWidget(empty)

    def group_title(self,index):
        group=self.groups[index]
        n=len(group["selected"])
        return f"第 {index+1} 组\n{len(group['items'])} 张" + (f"  ·  已选 {n}" if n else "")

    def update_drafts(self):
        self.pending=[i for i,g in enumerate(self.groups) if g["selected"]]
        self.drafts.setText(f"查看已勾选  ·  {len(self.pending)} 组  ›")
        self.drafts.setVisible(bool(self.pending))

    def next_draft(self):
        if self.pending:
            current=self.sidebar.currentRow()
            target=next((i for i in self.pending if i>current),self.pending[0])
            self.sidebar.setCurrentRow(target)
            self.sidebar.scrollToItem(self.sidebar.item(target))

    def open_batch(self):
        if self.thread or not self.groups:
            return
        from batch_review import BatchReview
        overview=BatchReview(self)
        overview.exec()
        overview.deleteLater()
        self.refresh()

    def cache_note(self):
        prefix="上次比较" if self.cache.reused else "已保存"
        note=f"{prefix}    {self.cache.stamp}" if self.cache.stamp else ""
        if self.cache.changed and note:
            note+="    ·    图库有变化，已过滤不可见项。点「重新比较」可更新分组。"
        self.saved.setText(self.cache.warning or note)

    def show_group(self,index):
        if index<0 or index>=len(self.groups):
            return
        group=self.groups[index]
        self.rows=group["items"]
        self.summary.setText(f"共 {len(self.groups)} 组    ·    {'完全相同' if group['confidence']==1 else '相似度 '+format(group['confidence'],'.1%')}")
        holder=QWidget()
        holder.setStyleSheet("QWidget#comparison {background:#f3f6fb;border-radius:12px;}")
        layout=box(holder,False,(2,4,2,7),12)
        self.cards=[]
        self.keepers=QButtonGroup(holder)
        for i,item in enumerate(self.rows):
            card=frame("comparison")
            card.setMinimumWidth(272)
            card.setMaximumWidth(394)
            column=box(card,True,13,9)
            title=label("建议保留" if i==0 else "可考虑移走","good" if i==0 else "section")
            column.addWidget(title)
            photo=btn("",lambda j=i:self.preview(j),"flat")
            photo.setIcon(QIcon(pixmap(item["thumb"])))
            photo.setIconSize(QSize(240,213))
            photo.setToolTip("打开大图")
            column.addWidget(photo)
            path=Path(item["path"])
            name=label("")
            name.setText(name.fontMetrics().elidedText(path.name,Qt.ElideMiddle,240))
            name.setToolTip(str(path))
            column.addWidget(name)
            place=label("","note")
            place.setText(place.fontMetrics().elidedText(str(path.parent),Qt.ElideMiddle,245))
            place.setToolTip(str(path))
            column.addWidget(place)
            column.addWidget(label(f"{item['taken']}    ·    {item['size']/1048576:.1f} MB","note"))
            reason=label(group["reasons"][item["id"]],"note")
            reason.setWordWrap(True)
            column.addWidget(reason)
            column.addStretch()
            keep=QRadioButton("指定保留这张")
            self.keepers.addButton(keep,i)
            choose=QCheckBox("勾选待清理")
            keep.setChecked(item["id"]==group["keeper"])
            choose.setChecked(item["id"] in group["selected"])
            column.addWidget(keep)
            column.addWidget(choose)
            layout.addWidget(card,1)
            self.cards.append((keep,choose))
            choose.clicked.connect(self.update_choices)
        self.strip.setWidget(holder)
        self.keepers.idClicked.connect(self.update_choices)
        if self.cache.focus!=self.rows[0]["id"]:
            self.cache.save(group,focus_only=True)
        self.update_choices()

    def update_choices(self):
        self.chosen=[]
        for item,(keep,choose) in zip(self.rows,self.cards):
            choose.setEnabled(not keep.isChecked())
            if keep.isChecked():
                choose.setChecked(False)
            if choose.isChecked():
                self.chosen.append(item["id"])
        index=self.sidebar.currentRow()
        group=self.groups[index]
        keeper=self.rows[self.keepers.checkedId()]["id"]
        if keeper!=group["keeper"] or group["selected"]!=self.chosen:
            group.update(keeper=keeper,selected=self.chosen.copy())
            self.cache.save(group)
            self.sidebar.item(index).setText(self.group_title(index))
            self.update_drafts()
        self.cache_note()
        busy=self.library.scan_active
        self.move.setEnabled(bool(self.chosen) and not busy)
        self.tip.setText("图库扫描中，可先勾选并保存。等扫描完成或停止后再移动和恢复。" if busy
                         else f"本组已选 {len(self.chosen)} 张。移入待恢复区不会释放磁盘空间。")

    def preview(self,i):
        dialog=Viewer(self.rows,i,self)
        dialog.tag.hide()
        dialog.category.hide()
        dialog.exec()
        dialog.deleteLater()

    def confirm(self):
        if not self.chosen or self.library.scan_active:
            return
        keeper=self.rows[self.keepers.checkedId()]
        chosen=self.chosen.copy()
        group=self.groups[self.sidebar.currentRow()]
        if QMessageBox.question(self,"确认移走原文件",
            f"将勾选的 {len(self.chosen)} 张原片移到来源目录中的待恢复区。其他照片保持原位。\n指定保留 {Path(keeper['path']).name}\n\n是否继续？",
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        if self.library.scan_active or self.catalog is not self.library.catalog:
            return
        self.execute(lambda:self.catalog.quarantine(chosen,keeper["id"]),group)

    def execute(self,op,group=None):
        try:
            count=op()
            if group:
                group["selected"]=[]
                self.cache.save(group)
            QMessageBox.information(self,"完成",f"已处理 {count} 张。")
        except Exception as exc:
            QMessageBox.warning(self,"未能全部处理",str(exc)+"\n请在待恢复区核对状态。")
        finally:
            self.changed=True
            self.library.reload()
            self.library.draw(False)
            self.refresh()

    def restore_dialog(self):
        dialog=QDialog(self)
        dialog.setWindowTitle("待恢复区")
        dialog.resize(690,470)
        layout=box(dialog,True,18,11)
        text="选择要恢复的照片，原位置如有同名文件会停止恢复，不覆盖。"
        if self.library.scan_active:
            text="扫描进行中，仅供查看。停止或完成扫描后再恢复。"
        layout.addWidget(label(text,"note"))
        rows=QListWidget()
        rows.setIconSize(QSize(72,72))
        entries=self.catalog.quarantined()
        for item in entries:
            control=QListWidgetItem(QIcon(pixmap(item["thumb"])),item["path"])
            control.setCheckState(Qt.Unchecked)
            control.setToolTip(item["path"])
            rows.addItem(control)
        layout.addWidget(rows)
        line=box()
        line.addWidget(label(f"共 {len(entries)} 张"))
        line.addStretch()
        line.addWidget(btn("返回",dialog.reject))
        restore=btn("恢复所选",dialog.accept,"primary")
        restore.setEnabled(bool(entries) and not self.library.scan_active)
        line.addWidget(restore)
        layout.addLayout(line)
        if dialog.exec():
            selection=[entry["id"] for i,entry in enumerate(entries)
                       if rows.item(i).checkState()==Qt.Checked]
            if selection and not self.library.scan_active:
                self.execute(lambda:self.catalog.restore(selection))
        dialog.deleteLater()

    def stop_comparison(self):
        if self.thread:
            self.thread.cancel.set()
            self.stop.setEnabled(False)
            self.summary.setText("正在停止…")

    def shutdown(self):
        if self.thread:
            self.thread.cancel.set()
            self.thread.wait()
        self.hide()
