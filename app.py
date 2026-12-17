"""Family Album. One private local index, with no network listener."""
import os
import sys
import time
import json
from pathlib import Path
from collections import defaultdict
from threading import Event, Lock

from project_paths import PROJECT
DATA = PROJECT / "AlbumData"
# Never fall back to a user-profile database if the data disk is disconnected.
if PROJECT.is_dir():
    for key in ("TEMP","TMP","HF_HOME"):
        os.environ[key] = str(PROJECT / "tmp")
os.environ["HF_HUB_OFFLINE"] = "1"

from PySide6.QtCore import QSize, Qt, QThread, Signal, QTimer, QLockFile, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QSlider, QStackedWidget, QFileDialog, QComboBox,
    QMenu, QMessageBox, QInputDialog, QLineEdit, QProgressBar, QSizePolicy, QDialog,
)
from art import icon, BLUE, render, HERO
from catalog import Catalog
from vision import Vision, CATEGORIES, UNCERTAIN
from search import plan
from faces import FaceEditor
from gallery import Gallery, pixmap
from photomap import PhotoMap
from covers import CoverWorker
from cleanup import ReviewDialog
from autoclass import SecondLook
from auto_faces import AutoFaces
from theme import box, label, frame, btn, ScanDialog, STYLE
from viewer import Viewer


class Worker(QThread):
    progress = Signal(int,int,int)
    paused = Signal(bool)
    counting = Signal(int)

    def __init__(self, job):
        super().__init__()
        self.job = job
        self.stop = Event()
        self.gate = Event()
        self.gate.set()
        self.result = None
        self.error = ""
        self.last = 0
        self.count_time = 0

    def cancelled(self):
        if not self.gate.is_set():
            self.paused.emit(True)
            self.gate.wait()
            self.paused.emit(False)
        return self.stop.is_set()

    def counted(self, found):
        now = time.monotonic()
        if now - self.count_time > .2:
            self.counting.emit(found)
            self.count_time = now

    def update(self, done, total, failed):
        now = time.monotonic()
        if done in (0, total) or now-self.last > .12:
            self.progress.emit(done, total, failed)
            self.last = now

    def run(self):
        try:
            self.result = self.job(self)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


PAGES = {
    "all": ("time","时间轴"), "smart": ("spark","智能相册"),
    "people": ("people","人物"),
    "map": ("map","地图"),
    "videos": ("video","视频"),
    "albums": ("album","我的相册"), "folders": ("folder","文件夹"),
    "uncertain": ("spark","AI 复核"), "manual": ("edit","已手动分类"),
    "duplicate": ("copy","相同文件"), "hidden": ("lock","小黑屋")
}


class Window(QMainWindow):
    def __init__(self, data=DATA):
        super().__init__()
        self.catalog = Catalog(data)
        self.engine = self.worker = None
        self.engine_lock = Lock()
        self.second = None
        self.review_ready=True
        self.page, self.group = "all", None
        self.personal = self.catalog
        self.face_job = self.parallel_search = None
        self.face_pending = True
        self.face_pause_file = Path(data)/"faces.paused"
        self.face_paused = self.face_pause_file.exists()
        self.face_refresh = 0
        self.face_summary = ""
        self.search_hint = ""
        self.search_inferred = False
        self.demo_dir = None
        self.scan_active = False
        self.covers = None
        self.cover_paused = False
        self.closing = False
        self.cover_seen = set()
        self.saved_scan = None
        self.job_file = Path(data)/"scan.json"
        self.progress_cache = {}
        self.last_saved = self.last_loaded = 0
        self.status = ""
        self.setWindowTitle("拾光 · 家庭相册")
        self.setWindowIcon(icon("mark"))
        self.setMinimumSize(970, 635)
        self.resize(1280, 820)
        screen = self.screen().availableGeometry()
        self.resize(min(self.width(),screen.width()-30),min(self.height(),screen.height()-60))
        canvas = QWidget()
        canvas.setObjectName("canvas")
        self.setCentralWidget(canvas)
        entire = box(canvas, True, (22,12,22,20),12)
        head = box(gap=11)
        head.setContentsMargins(4,2,0,2)
        logo = label("")
        logo.setPixmap(icon("mark").pixmap(42,42))
        head.addWidget(logo)
        head.addWidget(label("拾光","brand"))
        head.addWidget(label("家庭相册","note"))
        head.addSpacing(43)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.addAction(icon("search"), QLineEdit.LeadingPosition).triggered.connect(self.find)
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索照片，例如「晓星在2024年吃饭」  ·  回车搜索")
        self.search.setMaxLength(100)
        self.search.returnPressed.connect(self.find)
        self.search.textChanged.connect(self.cleared)
        self.search.setMaximumWidth(530)
        QShortcut(QKeySequence.Find,self,activated=self.search.setFocus)
        head.addWidget(self.search,4)
        head.addStretch(1)
        head.addWidget(btn("手机连接",self.phone))
        self.add = btn("添加文件夹",self.choose,"primary","plus")
        head.addWidget(self.add)
        entire.addLayout(head)
        body = box(gap=14)
        entire.addLayout(body,1)
        rail = frame("side")
        rail.setFixedWidth(190)
        menu = box(rail,True,(12,16,12,12),3)
        self.nav = {}
        for key,(glyph,title) in PAGES.items():
            if key in ("all","uncertain"):
                if key == "uncertain":
                    menu.addSpacing(10)
                menu.addWidget(label("   照片库" if key=="all" else "   整理","section"))
                menu.addSpacing(1)
            b = btn(title,lambda p=key:self.show_page(p),"nav",glyph)
            b.setCheckable(True)
            b.setFixedHeight(33)
            menu.addWidget(b)
            self.nav[key] = b
        self.cleaner=None
        self.clean=btn("相似清理",self.cleanup_dialog,"nav","grid")
        self.clean.setFixedHeight(33)
        menu.addWidget(self.clean)
        menu.addStretch()
        guard = box(gap=7)
        guard.setContentsMargins(11,0,0,0)
        lock = label("")
        lock.setPixmap(icon("lock","#278067").pixmap(17,17))
        guard.addWidget(lock)
        guard.addWidget(label("本机识别 · 扫描只读","good"))
        guard.addStretch()
        menu.addLayout(guard)
        self.foot = label("","note")
        menu.addWidget(self.foot)
        body.addWidget(rail)
        panel = frame("panel")
        content = box(panel,True,(22,18,14,16),10)
        body.addWidget(panel,1)
        toolbar = box(gap=8)
        toolbar.setContentsMargins(0,0,8,0)
        self.back = btn("",self.go_back,"flat","back")
        self.back.setToolTip("返回")
        toolbar.addWidget(self.back)
        self.title = label("","title")
        toolbar.addWidget(self.title)
        self.count = label("","note")
        toolbar.addWidget(self.count)
        toolbar.addStretch()
        self.action = btn("新建相册",lambda:self.add_album([]),"","plus")
        toolbar.addWidget(self.action)
        self.month = QComboBox()
        self.month.activated.connect(self.jump)
        toolbar.addWidget(self.month)
        self.grid_icon = label("")
        self.grid_icon.setPixmap(icon("grid").pixmap(18,18))
        toolbar.addWidget(self.grid_icon)
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(130,325)
        self.zoom.setValue(208)
        self.zoom.setFixedWidth(94)
        self.zoom.setToolTip("缩放照片网格")
        self.zoom.valueChanged.connect(self.resize_grid)
        toolbar.addWidget(self.zoom)
        self.options = btn("", self.options_menu, "flat", "more")
        self.options.setToolTip("更多操作")
        toolbar.addWidget(self.options)
        content.addLayout(toolbar)
        self.note = label("","note")
        self.note.setWordWrap(True)
        content.addWidget(self.note)
        self.alternatives = frame("bar")
        line = box(self.alternatives,False,(10,3,10,3),8)
        line.addWidget(label("调整搜索范围","note"))
        self.relax = []
        for i in range(2):
            button = btn("",lambda k=i:self.retry_search(k),"flat")
            self.relax.append(button)
            line.addWidget(button)
        line.addStretch()
        self.alternatives.hide()
        content.addWidget(self.alternatives)
        self.stack = QStackedWidget()
        content.addWidget(self.stack,1)
        self.grid = Gallery()
        self.grid.opened.connect(self.preview)
        self.grid.groupOpened.connect(self.open_group)
        self.grid.selection.connect(self.selected)
        self.grid.verticalScrollBar().valueChanged.connect(self.prioritize_covers)
        self.stack.addWidget(self.grid)
        self.map_view=PhotoMap()
        self.map_view.picked.connect(self.map_selection)
        self.stack.addWidget(self.map_view)
        self.make_empty()
        self.make_bars(content)
        self.reload()
        self.show_page("all")
        self.restore_scan()
        self.cover_timer=QTimer(self)
        self.cover_timer.setInterval(1500)
        self.cover_timer.timeout.connect(self.start_covers)
        self.cover_timer.start()
        self.second_timer=QTimer(self)
        self.second_timer.setInterval(3600)
        self.second_timer.timeout.connect(self.auto_classify)
        self.second_timer.start()
        self.face_timer = QTimer(self)
        self.face_timer.timeout.connect(self.start_faces)
        self.face_timer.start(1800)

    def start_faces(self):
        if (self.closing or self.demo_dir or self.face_job or not self.face_pending
                or self.scan_active or self.worker or not self.people):
            return
        if self.face_paused:
            self.face_bar.show()
            self.face_status.setText("人物自动标记已暂停，已完成部分保留在本机。")
            self.face_button.setText("继续标记")
            return
        self.face_pending = False
        self.face_job = AutoFaces(self.personal)
        self.face_job.progress.connect(self.face_progress)
        self.face_job.finished.connect(self.face_finished)
        self.face_button.setText("暂停标记")
        self.face_button.setEnabled(True)
        self.face_job.start(QThread.LowPriority)

    def toggle_faces(self):
        if self.face_paused:
            self.face_pause_file.unlink(missing_ok=True)
            self.face_paused = False
            self.face_pending = True
            self.start_faces()
        elif self.face_job:
            self.face_pause_file.touch()
            self.face_paused = True
            self.face_button.setEnabled(False)
            self.face_job.stop.set()
        else:
            self.face_bar.hide()

    def refresh_people(self):
        if self.closing or self.demo_dir:
            return
        self.face_refresh = time.monotonic()
        self.people = self.personal.people()
        if self.page == "people" and not self.grid.chosen and not QApplication.activeModalWidget():
            self.draw(False)

    def face_progress(self,done,total,n,errors):
        if self.demo_dir or self.closing:
            return
        self.face_summary = f"已自动标记 {n:,} 处人脸"
        self.face_bar.setVisible(done<total)
        self.face_status.setText(f"本机人物比对   {done:,} / {total:,} 张   ·   {self.face_summary}"
                                 + (f"   ·   {errors} 张未读取" if errors else ""))
        if time.monotonic()-self.face_refresh>5:
            self.refresh_people()

    def face_finished(self):
        job, self.face_job = self.face_job, None
        job.deleteLater()
        self.face_bar.hide()
        self.face_button.setEnabled(True)
        if self.closing:
            QTimer.singleShot(0,self.close)
            return
        self.refresh_people()
        if job.outcome in ("restart","paused"):
            self.face_pending = True
            self.start_faces()
        elif job.outcome in ("partial","unreadable","error") and not self.demo_dir:
            self.face_status.setText("人物比对未完成，请检查照片或补充清晰正脸。"
                                     if not job.message else "人物比对出错，悬停查看详情。")
            self.face_status.setToolTip(job.message)
            self.face_button.setText("收起")
            self.face_bar.show()

    def auto_classify(self):
        if self.closing or self.second or self.demo_dir or not self.review_ready:
            return
        if self.saved_scan or (self.worker and (not self.worker.gate.is_set() or self.worker.stop.is_set())):
            return
        self.second=SecondLook(self.personal,self.get_engine)
        self.second.changed.connect(self.classified)
        self.second.finished.connect(self.review_done)
        self.review_ready=False
        self.second.start()

    def classified(self,pk,category):
        self.review_ready=True
        if self.demo_dir:
            return
        item=self.by_id.get(pk)
        if item and not item["manual"]:
            item.update(predicted=category,category=category,reviewed=True)
            self.grid.viewport().update()

    def review_done(self):
        self.second.deleteLater()
        self.second=None
        if self.closing:
            QTimer.singleShot(0,self.close)
        elif not self.demo_dir and self.page in ("smart","uncertain") and not self.grid.chosen and not QApplication.activeModalWidget():
            self.draw(False)

    def cleanup_dialog(self):
        if not self.cleaner:
            self.cleaner=ReviewDialog(self)
            self.cleaner.activity.connect(self.review_activity)
        dialog=self.cleaner
        if not dialog.isVisible() and not dialog.thread:
            dialog.start()
        dialog.showNormal()
        dialog.raise_()
        dialog.activateWindow()

    def review_activity(self,text):
        self.clean.setText("  相似清理  "+("已完成" if text.endswith(" 组") else text))
        self.clean.setToolTip("相似清理 · "+text+"。点击打开，切换页面不影响比较。")

    def discard_review(self):
        if self.cleaner:
            dialog,self.cleaner=self.cleaner,None
            dialog.activity.disconnect(self.review_activity)
            dialog.shutdown()
            dialog.deleteLater()
            self.clean.setText("  相似清理")
            self.clean.setToolTip("")

    def make_empty(self):
        self.blank = QWidget()
        empty = box(self.blank,True,6,11)
        empty.setAlignment(Qt.AlignCenter)
        art = label("")
        art.setPixmap(render(HERO,258,145))
        empty.addWidget(art,0,Qt.AlignCenter)
        self.blank_head = label("","title")
        empty.addWidget(self.blank_head,0,Qt.AlignCenter)
        self.hint = label("","note")
        self.hint.setMinimumWidth(440)
        self.hint.setWordWrap(True)
        self.hint.setAlignment(Qt.AlignCenter)
        empty.addWidget(self.hint,0,Qt.AlignCenter)
        empty.addSpacing(9)
        self.first = btn("选择照片文件夹",self.choose,"primary","folder")
        empty.addWidget(self.first,0,Qt.AlignCenter)
        self.test = btn("用 7 张公开样图试一试",self.demo,"flat")
        empty.addWidget(self.test,0,Qt.AlignCenter)
        self.stack.addWidget(self.blank)

    def make_bars(self, content):
        self.batch = frame("bar")
        controls = box(self.batch,False,8,5)
        self.batch.setStyleSheet("""
            QPushButton {padding:7px 9px;}
            QPushButton#remove {background:#fff0ef; color:#bb3634;}
            QPushButton#remove:hover {background:#ffdfdb;}
        """)
        self.selected_count = label("")
        controls.addWidget(self.selected_count)
        controls.addStretch()
        self.category = QComboBox()
        self.category.addItems(["选择分类", *CATEGORIES, "恢复自动分类"])
        controls.addWidget(self.category)
        self.apply_category = btn("应用",self.recategorize,"primary")
        controls.addWidget(self.apply_category)
        self.add_to=btn("加入相册",self.album_menu)
        controls.addWidget(self.add_to)
        self.detach = btn("移出相册",self.remove_selected,"flat")
        controls.addWidget(self.detach)
        self.conceal=btn("放入小黑屋",self.toggle_hidden)
        controls.addWidget(self.conceal)
        self.trash=btn("删除",self.delete_selected,"remove")
        self.trash.setToolTip("确认后将所选原片移入 Windows 回收站")
        controls.addWidget(self.trash)
        controls.addWidget(btn("取消",self.grid.clear,"flat"))
        content.addWidget(self.batch)
        self.face_bar=frame("bar")
        line=box(self.face_bar,False,(12,2,12,2))
        self.face_status=label("","note")
        line.addWidget(self.face_status,1)
        self.face_button=btn("暂停标记",self.toggle_faces,"flat")
        line.addWidget(self.face_button)
        self.face_bar.hide()
        content.addWidget(self.face_bar)
        self.cover_bar=frame("bar")
        line=box(self.cover_bar,False,(12,2,12,2))
        self.cover_status=label("生成视频封面","note")
        line.addWidget(self.cover_status,1)
        self.cover_button=btn("暂停封面",self.toggle_covers,"flat")
        line.addWidget(self.cover_button)
        self.cover_bar.hide()
        content.addWidget(self.cover_bar)
        self.busy = frame("bar")
        pane = box(self.busy,True,(12,7,12,10),4)
        progress = box(gap=7)
        pane.addLayout(progress)
        self.message = label("")
        self.message.setStyleSheet("font-size:13px;")
        progress.addWidget(self.message,1)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        pane.addWidget(self.progress)
        self.latest = btn("刷新图库",self.refresh_scan,"flat")
        self.pause = btn("暂停",self.toggle_pause)
        progress.addWidget(self.latest)
        progress.addWidget(self.pause)
        self.cancel = btn("停止",self.request_stop)
        progress.addWidget(self.cancel)
        content.addWidget(self.busy)
        self.busy.hide()

    def start_covers(self):
        if (self.closing or self.demo_dir or self.saved_scan or self.covers or
                self.cover_paused or not self.videos):
            return
        if self.worker and (self.worker.stop.is_set() or not self.worker.gate.is_set()):
            return
        pending=[v for v in self.videos if v["sha256"] not in self.cover_seen]
        if not pending:
            return
        self.cover_seen.update(v["sha256"] for v in pending)
        self.covers=CoverWorker(self.catalog.data_dir,pending)
        self.covers.updated.connect(self.cover_updated)
        self.covers.progress.connect(self.cover_progress)
        self.covers.finished.connect(self.cover_done)
        self.covers.start()
        self.prioritize_covers()

    def cover_progress(self,done,total,failed):
        if not self.demo_dir and self.progress_cache:
            self.progress_cache.update(covers_done=done,covers_total=total,covers_failed=failed)
            self.write_progress(force=done==total)
        self.cover_bar.setVisible(bool(total))
        self.cover_status.setText(f"视频封面    {done:,} / {total:,}    ·    取帧失败 {failed:,} 项    ·    每段只取一帧")

    def prioritize_covers(self):
        if self.page=="videos" and self.covers:
            top=self.grid.verticalScrollBar().value()
            bottom=top+self.grid.viewport().height()+self.grid.pitch
            paths=[]
            for y,i,n in self.grid.rows:
                if y>bottom:
                    break
                if isinstance(i,int) and y+self.grid.pitch>top:
                    paths.extend(x["path"] for x in self.grid.items[i:i+n])
            self.covers.prioritize(paths)

    def cover_updated(self,path):
        if self.page in ("videos","folders","albums"):
            if self.page!="videos":
                pixmap.cache_clear()
            self.grid.viewport().update()

    def cover_done(self):
        self.covers.deleteLater()
        self.covers=None
        self.cover_bar.hide()
        if self.closing and not self.worker:
            QTimer.singleShot(0,self.close)

    def toggle_covers(self):
        self.cover_paused=not self.cover_paused
        self.cover_button.setText("继续封面" if self.cover_paused else "暂停封面")
        if self.covers:
            if self.cover_paused:
                self.covers.pause()
            elif not self.worker or self.worker.gate.is_set():
                self.covers.resume()

    def reload(self):
        self.data = self.catalog.items()
        self.by_id = {p["id"]:p for p in self.data}
        self.photos = [x for x in self.data if x.get("kind")!="video"]
        self.videos = [x for x in self.data if x.get("kind")=="video"]
        self.video_ids = {x["id"] for x in self.videos}
        self.albums = self.catalog.albums()
        self.people = self.catalog.people()
        if not self.demo_dir:
            self.face_pending = True
        if self.demo_dir or not self.people:
            self.face_bar.hide()
        self.roots = self.catalog.roots()
        if self.cleaner and self.cleaner.isVisible() and self.cleaner.catalog is self.catalog:
            self.cleaner.refresh()
        self.foot.setText(f"   照片 {len(self.photos):,}  ·  视频 {len(self.videos):,}")
        if self.page == "search":
            items = {item["id"]:item for item in self.data}
            self.matches = [items[item["id"]] for item in self.matches if item["id"] in items]

    def show_page(self, page, group=None, reset=True):
        self.page, self.group = page, group
        if page != "search":
            self.search.clear()
        for key,b in self.nav.items():
            b.setChecked(page==key)
            b.setIcon(icon(PAGES[key][0], BLUE if page==key else "#70819c"))
        self.back.setVisible(group is not None or page=="search")
        self.action.setVisible(page=="albums" and group is None)
        self.options.setVisible((page=="albums" or (page=="folders" and not self.demo_dir)) and group is not None)
        self.detach.setVisible(page=="albums" and group is not None)
        self.draw(reset)

    def draw(self, reset=True):
        page, key = self.page, self.group
        self.alternatives.setVisible(page=="search" and bool(getattr(self,"adjustments",())))
        self.map_view.setVisible(False)
        items = self.data if page in ("albums","folders") else self.photos
        name = PAGES[page][1] if page in PAGES else "搜索结果"
        note, mode = "", "month"
        if page in ("smart","folders","albums","people"):
            groups = defaultdict(list)
            if page in ("albums","people"):
                by_id = {x["id"]:x for x in items}
                for album, ids in (self.people if page=="people" else self.albums).items():
                    groups[album] = sorted([by_id[i] for i in ids if i in by_id],
                                            key=lambda x:x["taken"],reverse=True)
                if page=="people":
                    note = "用手动标记的脸在本机查找同一人。自动标记可能有误，可在「标记人物」中确认、改名或移除。"
                    if self.face_summary and not self.demo_dir:
                        note += "   " + self.face_summary
            elif page == "folders":
                for root in self.roots:
                    groups[root] = []
                for item in items:
                    groups[item["root"]].append(item)
            else:
                for item in items:
                    groups[item["category"]].append(item)
                note = "根据画面内容自动分类，打开照片可以修改分类。"
            if key is None:
                mode = "cover"
                items = [dict(title=k, count=len(g), thumb=g[0]["thumb"] if g else "")
                         for k,g in groups.items()]
                if page == "smart":
                    items.sort(key=lambda x:-x["count"])
                if page == "people":
                    for cover in items:
                        first = groups[cover["title"]][0]
                        cover["face"] = next((f for f in self.catalog.faces(first["id"])
                                              if f["name"]==cover["title"]),None)
                if page == "folders" and not self.demo_dir:
                    note = "打开来源文件夹，点右上角的 ··· 重新扫描或移除索引。"
            else:
                items = groups[key]
                name = (Path(key).name or key) if page=="folders" else key
                if page=="folders":
                    note = key
                elif page=="albums":
                    note = "从时间轴勾选照片，点击「加入相册」即可添加。"
        elif page=="map":
            places=[photo for photo in self.photos if photo.get("latitude") is not None
                    and photo.get("longitude") is not None]
            if key is None:
                self.title.setText("照片地图")
                self.title.setToolTip("按拍摄坐标显示")
                self.count.setText(f"  {len(places):,} 张有定位   ·   {len(self.photos)-len(places):,} 张无定位")
                self.note.setText("滚轮缩放，拖动平移，点击标记查看照片。地图只显示含 GPS 的照片。" if places
                                  else "目前没有带 GPS 的照片。拍摄时保留位置信息的原片会在这里显示。")
                self.note.show()
                self.zoom.hide()
                self.grid_icon.hide()
                self.month.hide()
                self.grid.clear()
                self.stack.setCurrentWidget(self.map_view)
                self.map_view.show()
                self.map_view.load(places,reset)
                return
            items=[p for p in places if p["id"] in key]
            name="此处的照片"
            note="根据地图上选中的标记聚合，点击左侧箭头返回地图。"
        elif page == "videos":
            items = self.videos
            note = "按文件修改时间排列。每段视频只取一帧作为封面，点击视频可播放原文件。"
        elif page == "hidden":
            items = self.catalog.hidden()
            note = "仅在这里显示。移出后恢复分类、人物和相册关联。原文件仍在原处，未加密。"
        elif page == "uncertain":
            items = [x for x in items if not x["manual"] and x["score"] < UNCERTAIN]
            n=sum(bool(x.get("reviewed")) for x in items)
            note = f"已自动复核 {n:,} 张。各张照片已归类，无需操作。复核会结合全图和局部画面，手动分类优先。"
        elif page == "duplicate":
            items = sorted([x for x in items if x["duplicate"]], key=lambda x:x["sha256"])
            mode = "hash"
            note = "按文件内容的 SHA-256 摘要分组，仅显示未隐藏的副本，不会自动删除。"
        elif page == "manual":
            items = [x for x in items if x["manual"]]
        elif page == "search":
            name = "相似人脸 · 待核对" if self.search_inferred else "搜索结果"
            items = self.matches
            mode = "rank"
            note = self.search_note
        elif self.status:
            note = self.status

        self.grid.load(items, mode, reset)
        self.prioritize_covers()
        self.title.setText(self.title.fontMetrics().elidedText(name,Qt.ElideMiddle,255))
        self.title.setToolTip(name)
        self.count.setText(f"  {len(items):,} " + ("个" if mode=="cover" else "项" if page in ("albums","folders","videos") else "张"))
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.month.clear()
        self.month.addItem("跳至月份")
        self.month.addItems(list(self.grid.months))
        self.month.setVisible(len(self.grid.months)>1)
        self.zoom.setVisible(bool(items))
        self.grid_icon.setVisible(bool(items))
        self.stack.setCurrentWidget(self.grid if items else self.blank)
        if not items:
            initial = not self.data and page in {"all","smart","folders"} and key is None and not self.demo_dir
            empty = {
                "videos": ("暂无视频","扫描后的视频将单独显示在这里。"),
                "people": ("给照片里的人取个名字","打开照片，点「标记人物」，选中人脸框并输入姓名。\n保存后就可以搜索「晓星在2024年吃饭」。"),
                "hidden": ("小黑屋里还没有照片","选中照片后点「放入小黑屋」。\n想重新展示时，在这里勾选并点「移出小黑屋」。"),
                "all": ("让照片自动归类","选择一个文件夹，按人物、风景、美食等 12 类整理。\n原片留在原位，分类结果可随时修改。"),
                "albums": ("相册里还没有照片" if key else "把喜欢的照片放在一起","在时间轴勾选照片，再点击「加入相册」。"),
                "uncertain": ("暂无复核记录","首次判断接近的照片会自动再分析，无需逐张确认。"),
                "duplicate": ("暂无相同文件","文件内容完全相同时，会在这里分组显示。"),
                "manual": ("暂无手动分类","你改过分类的照片会显示在这里。"),
                "search": ("未找到匹配照片",self.search_hint or "请检查人物、日期和场景。"),
            }
            text = empty["all"] if initial else empty.get(page,("这里还没有照片","试试其他分类或添加照片文件夹。"))
            if self.scan_active and not self.data and page!="hidden":
                initial = False
                text = ("正在整理照片与视频","已处理的内容会分批显示，在下方可以暂停或继续。")
            elif page=="all" and self.videos and not self.photos:
                text = ("暂时只有视频","请点击左侧「视频」查看。")
            self.blank_head.setText(text[0])
            self.hint.setText(text[1])
            self.first.setVisible(initial)
            self.test.setVisible(initial and (PROJECT/"qa_samples").is_dir())

    def resize_grid(self,value):
        self.grid.target = value
        self.grid.reflow()

    def jump(self, index):
        if index > 0:
            self.grid.verticalScrollBar().setValue(self.grid.months[self.month.currentText()])
            self.month.setCurrentIndex(0)

    def go_back(self):
        self.show_page("all" if self.page=="search" else self.page,reset=self.page!="map")

    def map_selection(self,items):
        self.show_page("map",{item["id"] for item in items})

    def open_group(self, name):
        self.show_page(self.page, name)

    def selected(self):
        total = len(self.grid.chosen)
        only_photos = self.grid.chosen.isdisjoint(self.video_ids)
        hidden = self.page=="hidden"
        self.apply_category.setVisible(only_photos and not hidden)
        self.category.setVisible(only_photos and not hidden)
        self.add_to.setVisible(not hidden)
        self.conceal.setVisible(only_photos)
        self.conceal.setText("移出小黑屋" if hidden else "放入小黑屋")
        self.conceal.setToolTip("恢复到原相册" if hidden else "从图库、搜索和手机浏览中隐藏，原片不动")
        self.trash.setVisible(only_photos and not self.demo_dir)
        self.batch.setVisible(total > 0)
        self.selected_count.setText(f"  已选 {total:,} 项")
        self.category.setCurrentIndex(0)

    def preview(self, index):
        item = self.grid.items[index]
        if item["id"] in self.video_ids:
            from catalog import VIDEO_EXTENSIONS
            path = Path(item["path"])
            if (path.suffix.lower() not in VIDEO_EXTENSIONS or not path.is_file()
                    or path.resolve()!=path or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))):
                QMessageBox.warning(self,"无法播放","请检查文件位置或 Windows 默认视频播放器。")
            return
        photos = [x for x in self.grid.items if x["id"] not in self.video_ids]
        dialog = Viewer(photos,photos.index(item),self)
        dirty = []
        def changed(item_id, category):
            try:
                self.catalog.set_category(item_id, category)
                dirty.append(item_id)
            except Exception as exc:
                QMessageBox.warning(dialog, "保存失败",str(exc))
        dialog.changed.connect(changed)
        def tag(photo_id, image):
            editor = FaceEditor(image,self.catalog.faces(photo_id),self.catalog.people(),self)
            if editor.exec():
                try:
                    self.catalog.set_faces(photo_id,editor.annotations())
                    if not self.demo_dir:
                        self.face_pending = True
                        self.people = self.catalog.people()
                        self.start_faces()
                    dirty.append(photo_id)
                except Exception as exc:
                    QMessageBox.warning(dialog, "保存标记失败",str(exc))
            editor.deleteLater()
        dialog.tagRequested.connect(tag)
        dialog.exec()
        dialog.deleteLater()
        if dirty:
            self.reload()
            if self.page=="search":
                self.find()
            elif self.page=="people" and self.group not in self.people:
                self.show_page("people")
            else:
                self.draw(False)

    def mutate(self, op, page=None):
        try:
            op()
            self.reload()
            if page:
                self.show_page(page)
            else:
                self.draw(False)
        except Exception as exc:
            QMessageBox.warning(self, "无法更新相册",str(exc))

    def recategorize(self):
        i = self.category.currentIndex()
        if not i:
            self.category.showPopup()
            return
        value = CATEGORIES[i-1] if i<=len(CATEGORIES) else None
        self.mutate(lambda:self.catalog.set_categories(list(self.grid.chosen),value))

    def add_album(self, ids):
        name, ok = QInputDialog.getText(self,"新建相册","相册名称")
        if ok and name.strip():
            self.mutate(lambda:self.catalog.add_to_album(name.strip(),ids))

    def album_menu(self):
        menu = QMenu(self)
        ids = list(self.grid.chosen)
        create = menu.addAction(icon("plus"),"新建相册")
        menu.addSeparator()
        targets = {menu.addAction(name.replace("&","&&")):name for name in self.albums}
        hit = menu.exec(self.cursor().pos())
        if hit == create:
            self.add_album(ids)
        elif hit in targets:
            self.mutate(lambda:self.catalog.add_to_album(targets[hit],ids))
        menu.deleteLater()

    def remove_selected(self):
        self.mutate(lambda:self.catalog.remove_from_album(self.group,list(self.grid.chosen)))

    def toggle_hidden(self):
        ids = list(self.grid.chosen)
        if ids and self.grid.chosen.isdisjoint(self.video_ids):
            hide = self.page!="hidden"
            self.mutate(lambda:self.catalog.set_hidden(ids,hide))
            self.review_ready=True

    def delete_selected(self):
        if self.demo_dir or not self.grid.chosen or not self.grid.chosen.isdisjoint(self.video_ids):
            return
        items=[i for i in self.grid.items if i["id"] in self.grid.chosen]
        if len(items)!=len(self.grid.chosen):
            return
        self.send_to_bin(items,hidden=self.page=="hidden")

    def send_to_bin(self,items,*,hidden=False,keepers=None,owner=None):
        if self.demo_dir or not items:
            return False
        owner=owner or self
        ids={p["id"] for p in items}
        if len(ids)!=len(items):
            return False
        group_count=0
        if keepers is not None:
            protected={row["id"] for row in keepers.values()}
            group_count=len(protected)
            if (self.scan_active or hidden or set(keepers)!=ids or not ids.isdisjoint(protected)
                    or not 1<=group_count<=10):
                return False
        prompt=QMessageBox(owner)
        prompt.setIcon(QMessageBox.Warning)
        prompt.setWindowTitle("删除照片")
        prompt.setTextFormat(Qt.PlainText)
        scope=f"本次 {group_count} 组中" if group_count else ""
        prompt.setText(f"将{scope}选中的 {len(items):,} 张原片移入 Windows 回收站？")
        prompt.setInformativeText("这些文件会从原文件夹移出，相册标记也会移除。可以在系统回收站还原原片，再重新扫描。无法回收时跳过，不永久删除。")
        details=[]
        for p in items:
            details.append("移入回收站  "+p["path"])
            if keepers is not None:
                details.append("对应保留项  "+keepers[p["id"]]["path"]+"\n")
        prompt.setDetailedText("\n".join(details))
        move=prompt.addButton("移入回收站",QMessageBox.DestructiveRole)
        cancel=prompt.addButton("取消",QMessageBox.RejectRole)
        prompt.setDefaultButton(cancel)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        accepted=prompt.clickedButton()==move
        prompt.deleteLater()
        if not accepted:
            return False
        dialog=QDialog(owner)
        dialog.setWindowTitle("移入 Windows 回收站")
        dialog.setMinimumWidth(390)
        layout=box(dialog,True,20,12)
        reading=label("正在校验原片…")
        layout.addWidget(reading)
        bar=QProgressBar()
        bar.setRange(0,len(items))
        layout.addWidget(bar)
        errors=[]
        def job(worker):
            for index,item in enumerate(items,1):
                if worker.stop.is_set():
                    break
                try:
                    self.catalog.recycle_one(item,hidden=hidden,
                        keeper=keepers[item["id"]] if keepers is not None else None)
                except Exception as exc:
                    errors.append(f'{Path(item["path"]).name} · {exc}')
                worker.update(index,len(items),len(errors))
        worker=Worker(job)
        stop=btn("停止后续操作",worker.stop.set)
        layout.addWidget(stop)
        def update(done,total,failed):
            reading.setText(f"已处理 {done:,} / {total:,} 张，未确认回收 {failed:,} 张")
            bar.setValue(done)
        worker.progress.connect(update)
        worker.finished.connect(dialog.accept)
        dialog.rejected.connect(worker.stop.set)
        worker.start()
        dialog.exec()
        worker.stop.set()
        worker.wait()
        message=worker.error
        worker.deleteLater()
        dialog.deleteLater()
        pixmap.cache_clear()
        self.reload()
        self.draw(False)
        if message or errors:
            failure=QMessageBox(owner)
            failure.setWindowTitle("部分照片未确认回收")
            failure.setText("未确认的记录已保留。请检查文件和 Windows 回收站。")
            failure.setDetailedText(message or "\n".join(errors[:20]))
            failure.exec()
        return True

    def options_menu(self):
        if self.worker:
            return
        menu = QMenu(self)
        folder = self.page=="folders"
        if folder:
            scan = menu.addAction(icon("refresh"),"重新扫描…")
        delete = menu.addAction("移除来源…" if folder else "删除相册…")
        hit = menu.exec(self.options.mapToGlobal(self.options.rect().bottomLeft()))
        if folder and hit==scan:
            self.ask_scan(Path(self.group))
        if hit==delete:
            description = ("会清除此来源的索引、分类修正和相册关联。" if folder else "会删除这个相册和其中的关联。")
            if QMessageBox.question(self,"确认移除",description+"原片保持不变。继续吗？",
                QMessageBox.Yes | QMessageBox.No,QMessageBox.No) == QMessageBox.Yes:
                op = self.catalog.forget if folder else self.catalog.delete_album
                self.mutate(lambda:op(self.group),self.page)
                pixmap.cache_clear()
                self.status = ""
        menu.deleteLater()

    def phone(self):
        import subprocess
        companion=PROJECT/"Windows"/"拾光手机连接"/"拾光手机连接.exe"
        if not companion.exists():
            QMessageBox.information(self,"手机连接","请确认 数据盘的拾光手机连接组件已就绪。")
            return
        try:
            subprocess.Popen([str(companion)],cwd=str(companion.parent))
        except OSError as exc:
            QMessageBox.warning(self,"无法打开手机连接",str(exc))

    def choose(self):
        if self.demo_dir:
            self.leave_demo()
            return
        path = QFileDialog.getExistingDirectory(self, "选择照片文件夹", str(PROJECT.parent))
        if path:
            self.ask_scan(Path(path))

    def ask_scan(self, folder):
        if folder == Path(folder.anchor):
            QMessageBox.information(self,"选择照片目录","请在该盘选择具体文件夹。")
            return
        if folder.is_relative_to(PROJECT) and folder != PROJECT/"qa_samples" and not folder.is_relative_to(PROJECT/"PhoneBackup"):
            QMessageBox.information(self,"程序目录","请从程序目录外或 PhoneBackup 选择照片来源。")
            return
        dialog = ScanDialog(folder, self)
        if dialog.exec():
            self.start_scan(folder,500 if dialog.limited.isChecked() else None)
        dialog.deleteLater()

    def demo(self):
        if self.worker:
            return
        if self.demo_dir is None:
            self.discard_review()
            from tempfile import TemporaryDirectory
            self.demo_dir = TemporaryDirectory(dir=PROJECT/"tmp")
            self.catalog = Catalog(Path(self.demo_dir.name))
            self.add.setText("  退出示例")
            self.add.setIcon(icon("back","white"))
            self.setWindowTitle("拾光 · 示例体验（退出后不保留）")
            self.reload()
        self.start_scan(PROJECT/"qa_samples",7)

    def leave_demo(self):
        self.discard_review()
        self.catalog = self.personal
        self.status = ""
        self.add.setText("  添加文件夹")
        self.add.setIcon(icon("plus","white"))
        self.setWindowTitle("拾光 · 家庭相册")
        self.show_page("all")
        self.reload()
        self.draw()
        pixmap.cache_clear()
        self.demo_dir.cleanup()
        self.demo_dir = None
        self.draw()

    def get_engine(self):
        with self.engine_lock:
            if self.engine is None:
                self.engine = Vision()
        return self.engine

    def start_scan(self, folder, limit):
        if self.worker:
            return
        self.review_ready=True
        if not self.demo_dir:
            self.cover_button.setEnabled(True)
            if not self.covers:
                self.cover_seen.clear()
        self.scan_active = True
        if self.cleaner and self.cleaner.cards and self.cleaner.isVisible():
            self.cleaner.update_choices()
        self.saved_scan = None
        self.last_loaded = 0
        self.last_saved = 0
        self.progress_cache = dict(root=str(folder),limit=limit,state="counting",
                                   found=0,done=0,total=0,failed=0)
        self.write_progress(force=True)
        self.status = ""
        self.show_page("all")
        def job(worker):
            engine = self.get_engine()
            return self.catalog.scan(folder,engine.classify,worker.update,worker.cancelled,
                                     limit,counting=worker.counted,prefetch=limit is None)
        self.start_worker(job, lambda result:self.scanned(result,limit),True)

    def write_progress(self,force=False):
        if self.demo_dir or not self.progress_cache:
            return
        now = time.monotonic()
        if not force and now-self.last_saved < 1.5:
            return
        self.last_saved=now
        try:
            temp=self.job_file.with_suffix(".tmp")
            temp.write_text(json.dumps(self.progress_cache,ensure_ascii=False),encoding="utf8")
            temp.replace(self.job_file)
        except OSError:
            self.message.setToolTip("无法保存扫描进度，请检查 数据盘空间。")

    def restore_scan(self):
        if not self.job_file.is_file():
            return
        try:
            last=json.loads(self.job_file.read_text(encoding="utf8"))
            if last["state"]=="complete":
                self.status=f"上次扫描已完成    ·    已处理 {last['done']:,} 项    ·    失败 {last['failed']:,} 项"
                self.draw()
                return
            folder=Path(last["root"])
            if not folder.is_absolute() or str(folder).startswith(chr(92)*2):
                return
            self.saved_scan=(folder,last.get("limit"))
            self.message.setText(f"上次已处理 {last['done']:,} / {last['total']:,} 项，继续时跳过已完成的文件。")
            self.message.setToolTip(str(folder))
            self.pause.setText("继续扫描")
            self.pause.setEnabled(True)
            self.cancel.setText("收起")
            self.cancel.setEnabled(True)
            self.latest.hide()
            self.progress.setRange(0,max(1,last["total"]))
            self.progress.setValue(last["done"])
            self.busy.show()
        except (KeyError,ValueError,TypeError,OSError):
            self.saved_scan=None

    def refresh_scan(self):
        if self.grid.chosen or QApplication.activeModalWidget():
            return
        self.last_loaded=self.progress_cache.get("done",0)
        self.reload()
        self.draw(False)

    def on_counted(self,found):
        self.progress_cache.update(found=found)
        if self.progress_cache.get("state")=="counting":
            self.message.setText(f"统计照片和视频中    ·    已找到 {found:,} 项")
        self.write_progress()

    def toggle_pause(self):
        if self.saved_scan and not self.worker:
            self.start_scan(*self.saved_scan)
        elif self.worker and self.scan_active:
            if self.worker.gate.is_set():
                if self.second:
                    self.second.stop.set()
                self.review_ready=True
                if self.covers:
                    self.covers.pause()
                    self.cover_button.setEnabled(False)
                self.worker.gate.clear()
                self.pause.setText("暂停中…")
                self.pause.setEnabled(False)
            else:
                self.worker.gate.set()
                self.cover_button.setEnabled(True)
                if self.covers and not self.cover_paused:
                    self.covers.resume()
                self.pause.setEnabled(False)

    def on_paused(self,paused):
        if not self.worker or self.worker.stop.is_set():
            return
        state=self.progress_cache
        state["state"]="paused" if paused else ("running" if state["total"] else "counting")
        self.pause.setText("继续" if paused else "暂停")
        self.pause.setEnabled(True)
        if state["total"]:
            self.update_status(state["done"],state["total"],state["failed"])
        else:
            self.message.setText(("已暂停" if paused else "统计中")+f"    ·    已找到 {state['found']:,} 项")
        self.write_progress(force=True)

    def start_worker(self,job,callback,scan):
        if self.worker:
            return
        self.worker = Worker(job)
        for widget in (self.first,self.test,self.add,self.search,self.options):
            widget.setEnabled(False)
        self.busy.show()
        self.message.setToolTip("")
        self.pause.setVisible(scan)
        self.pause.setEnabled(True)
        self.pause.setText("暂停")
        self.latest.setVisible(scan)
        self.cancel.setText("停止")
        self.cancel.setVisible(True)
        self.cancel.setEnabled(True)
        self.message.setText("正在准备本地模型与照片…" if scan else "正在按画面内容检索…")
        self.progress.setRange(0,0)
        self.worker.progress.connect(self.update_status)
        self.worker.counting.connect(self.on_counted)
        self.worker.paused.connect(self.on_paused)
        self.callback = callback
        self.worker.finished.connect(self.finished)
        self.worker.start()

    def finished(self):
        worker, self.worker = self.worker, None
        if self.scan_active:
            state="error" if worker.error else ("stopped" if worker.result["cancelled"] else "complete")
            self.progress_cache["state"]=state
            if worker.result:
                for key in ("done","total","failed","added","skipped","removed"):
                    self.progress_cache[key]=worker.result[key]
            self.write_progress(force=True)
            self.scan_active=False
        self.busy.hide()
        for widget in (self.first,self.test,self.add,self.search,self.options):
            widget.setEnabled(True)
        callback,self.callback = self.callback,None
        if worker.error:
            self.reload()
            self.draw(False)
            QMessageBox.warning(self,"处理未完成",worker.error)
        else:
            callback(worker.result)
        if not self.demo_dir and self.progress_cache.get("state") in ("stopped","error"):
            self.restore_scan()
        worker.deleteLater()

    def update_status(self, done,total,failed):
        if not self.scan_active:
            return
        if done and done%15<=1:
            self.review_ready=True
        paused=self.progress_cache.get("state")=="paused"
        self.progress_cache.update(state="paused" if paused else "running",done=done,total=total,failed=failed)
        percent=100*done/max(1,total)
        prefix="已暂停" if paused else "已处理"
        self.message.setText(f"{prefix}  {done:,} / {total:,}  ({percent:.1f}%)    剩余 {total-done:,}    失败 {failed:,}")
        self.progress.setRange(0,max(1,total))
        self.progress.setValue(done)
        self.write_progress(force=(done==0))
        if self.engine and not self.parallel_search:
            self.search.setEnabled(True)
        step=12 if self.last_loaded==0 else min(1000,max(60,self.last_loaded//3))
        if (not self.demo_dir and done-self.last_loaded>=step and self.page in ("all","videos")
                and not self.grid.verticalScrollBar().value() and not self.grid.chosen):
            self.refresh_scan()

    def request_stop(self):
        if self.worker:
            if self.second:
                self.second.stop.set()
            if self.covers and self.scan_active:
                self.covers.stop()
                self.cover_seen.clear()
                self.cover_button.setEnabled(True)
            self.worker.stop.set()
            self.worker.gate.set()
            self.pause.setEnabled(False)
            self.cancel.setEnabled(False)
            self.message.setText("正在停止，已完成的结果将保留…")
        else:
            self.busy.hide()

    def scanned(self,r,limit):
        self.review_ready=True
        self.reload()
        title = "已停止" if r["cancelled"] else ("试扫完成" if limit==500 else "分类完成")
        self.status = f"{title}    ·    已处理 {r['done']:,} 项    ·    新增或更新 {r['added']:,} 项    ·    跳过 {r['skipped']} 项    ·    失败 {r['failed']} 项"
        if limit==500 and r["done"]==500:
            self.status += "    ·    可在「文件夹」里重新扫描全部。"
        if not r["total"] and not r["cancelled"]:
            self.status = "没有找到支持的照片或视频。请检查所选文件夹或文件格式。"
        self.show_page("all")
        if r["errors"]:
            dialog = QMessageBox(self)
            dialog.setTextFormat(Qt.PlainText)
            dialog.setWindowTitle("部分文件未能处理")
            dialog.setText(f"有 {r['failed']} 项未能读取或分类，详情最多列出 20 项。")
            dialog.setDetailedText("\n".join(r["errors"]))
            dialog.exec()

    def cleared(self, text):
        if not text and self.page=="search":
            self.show_page("all")

    def find(self, checked=False):
        term = self.search.text().strip()
        if not term or (self.worker and not self.scan_active) or not self.photos:
            return
        if self.parallel_search:
            return
        cat = self.catalog
        self.people = cat.people()
        query = plan(term,self.photos,self.people)
        def evaluate(w):
            result = query.evaluate(self.get_engine(), cat, w.stop.is_set)
            return None if w.stop.is_set() else result
        if not query.scene or not query.scope:
            self.found(query.evaluate(None,cat),term,cat)
        elif self.scan_active:
            self.parallel_search = Worker(evaluate)
            self.search.setEnabled(False)
            def done():
                w, self.parallel_search = self.parallel_search, None
                self.search.setEnabled(True)
                if w.error and not self.closing:
                    QMessageBox.warning(self,"搜索未完成",w.error)
                else:
                    self.found(w.result,term,cat)
                w.deleteLater()
                if self.closing:
                    QTimer.singleShot(0,self.close)
            self.parallel_search.finished.connect(done)
            self.parallel_search.start()
        else:
            self.start_worker(evaluate,lambda r:self.found(r,term,cat),False)
            if query.names:
                self.message.setText("正在本机核对人物和场景…")

    def retry_search(self, index):
        if not self.worker or self.scan_active:
            self.search.setText(self.adjustments[index][1])
            self.find()

    def found(self, result, term, cat):
        if not result or self.closing or self.catalog is not cat or self.search.text().strip()!=term:
            return
        self.search_note = result.note
        self.search_hint = result.hint
        self.search_inferred = result.inferred
        self.adjustments = result.alternatives
        for i, button in enumerate(self.relax):
            button.setVisible(i<len(self.adjustments))
            if i<len(self.adjustments):
                title, phrase = self.adjustments[i]
                button.setText(title)
                button.setToolTip(phrase)
        self.matches = [self.by_id[r["id"]] for r in result.items if r["id"] in self.by_id]
        self.show_page("search")

    def closeEvent(self,event):
        self.closing=True
        self.discard_review()
        if self.face_job:
            self.face_job.stop.set()
        if self.parallel_search:
            self.parallel_search.stop.set()
        if self.second:
            self.second.stop.set()
        if self.covers:
            self.covers.stop()
        if self.worker:
            self.request_stop()
            event.ignore()
            self.worker.finished.connect(lambda:QTimer.singleShot(0,self.close))
        elif self.covers or self.second or self.face_job or self.parallel_search:
            event.ignore()
        else:
            if self.demo_dir:
                self.demo_dir.cleanup()
                self.demo_dir = None
            super().closeEvent(event)


def main():
    check = sys.argv[1:] == ["--self-test"]
    if check:
        os.environ["QT_QPA_PLATFORM"]="offscreen"
    app = QApplication([sys.argv[0]])
    if check:
        from PySide6.QtGui import QFontDatabase
        for file in ("msyh.ttc","msyhbd.ttc"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"])/"Fonts"/file))
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setWindowIcon(icon("mark"))
    if not PROJECT.is_dir():
        QMessageBox.critical(None,"无法启动","请检查相册目录及写入权限。")
        return 1
    (PROJECT/"tmp").mkdir(exist_ok=True)
    if check:
        from smoke import exercise
        return exercise(app, Window)
    try:
        DATA.mkdir(exist_ok=True)
        lock = QLockFile(str(DATA/"running.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            QMessageBox.information(None,"拾光","相册已打开或 数据盘数据目录不可写。")
            return 1
        window = Window()
        window.show()
        return app.exec()
    except Exception as exc:
        QMessageBox.critical(None,"无法启动相册",str(exc))
        return 1


if __name__=="__main__":
    sys.exit(main())
