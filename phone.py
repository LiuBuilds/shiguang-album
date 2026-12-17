"""Personal LAN pairing and opt-in independent family spaces."""
from pathlib import Path
import ipaddress
import os
import sys
import time
import tempfile
from PySide6.QtCore import Qt, QTimer, QUrl, QLockFile
from PySide6.QtGui import QImage, QPixmap, QDesktopServices
from PySide6.QtNetwork import QNetworkInterface, QHostAddress
from PySide6.QtWidgets import QApplication, QWidget, QComboBox, QMessageBox, QLineEdit, QCheckBox
from family_ui import FamilyWindow
import qrcode
from phone_server import PhoneServer
from theme import box, label, frame, btn, STYLE
from art import icon

from project_paths import PROJECT as BASE
BACKUP=BASE/"PhoneBackup"
DATA=BASE/"AlbumData"
PRIVATE=tuple(map(ipaddress.ip_network,["10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"]))
RUN_KEY=r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME="ShiguangFamilyConnect"


def login_launch(value=None):
    """Manage only this installation's login option, on explicit user click."""
    import winreg
    if not getattr(sys,"frozen",False):
        return False
    command=f'"{sys.executable}" --login'
    access=winreg.KEY_QUERY_VALUE | (winreg.KEY_SET_VALUE if value is not None else 0)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,RUN_KEY,0,access) as key:
        try:
            current=winreg.QueryValueEx(key,RUN_NAME)[0]
        except FileNotFoundError:
            current=None
        if value is None:
            return current==command
        if current is not None and current!=command:
            raise OSError("登录项名称已被其他程序使用")
        if value:
            winreg.SetValueEx(key,RUN_NAME,0,winreg.REG_SZ,command)
        elif current==command:
            winreg.DeleteValue(key,RUN_NAME)
        return bool(value)


def addresses():
    entries=[]
    flags = QNetworkInterface.InterfaceFlag
    for network in QNetworkInterface.allInterfaces():
        bits = network.flags()
        if not bits & flags.IsUp or not bits & flags.IsRunning or bits & flags.IsLoopBack:
            continue
        for entry in network.addressEntries():
            try:
                ip=ipaddress.IPv4Address(entry.ip().toString())
            except ValueError:
                continue
            if any(ip in net for net in PRIVATE):
                priority = network.type()!=QNetworkInterface.InterfaceType.Wifi
                entries.append((priority,network.humanReadableName(),str(ip)))
    return sorted(entries)


def render_qr(value):
    qr=qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,box_size=4,border=4)
    qr.add_data(value)
    img=qr.make_image().convert("RGB")
    return QPixmap.fromImage(QImage(img.tobytes(),img.width,img.height,img.width*3,
                                     QImage.Format_RGB888).copy())


class PairWindow(QWidget):
    def __init__(self,testing=False):
        super().__init__()
        self.testing=testing
        self.session=None
        self.family=None
        self.setWindowIcon(icon("mark"))
        self.setWindowTitle("拾光 · 手机连接")
        self.setObjectName("canvas")
        self.setMinimumWidth(555)
        self.resize(570,705)
        outer=box(self,True,20,12)
        panel=frame("panel")
        outer.addWidget(panel)
        layout=box(panel,True,(24,20,24,20),11)
        header=box()
        header.addWidget(label("个人图库","title"))
        header.addStretch()
        self.state=label("未开启","note")
        header.addWidget(self.state)
        self.family_button=btn("家庭空间 · 远程备份",self.open_family,"","people")
        header.addWidget(self.family_button)
        layout.addLayout(header)
        intro=label("个人码可访问电脑图库、原图、视频、人物和拍摄位置。仅在可信家庭网络使用。家人独立账号请用右上角的「家庭空间」。","note")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        options=box()
        self.address=QComboBox()
        options.addWidget(self.address,1)
        self.refresh=btn("刷新",self.populate,"flat","refresh")
        options.addWidget(self.refresh)
        layout.addLayout(options)
        self.zone=frame("bar")
        content=box(self.zone,True,10,7)
        self.code=label("")
        self.code.setAlignment(Qt.AlignCenter)
        content.addWidget(self.code,1)
        self.tip=label("","note")
        self.tip.setWordWrap(True)
        self.tip.setAlignment(Qt.AlignCenter)
        content.addWidget(self.tip)
        layout.addWidget(self.zone,1)
        self.key=QLineEdit()
        self.key.setReadOnly(True)
        self.key.hide()
        layout.addWidget(self.key)
        self.toggle=btn("开启本次连接",self.switch,"primary","lock")
        layout.addWidget(self.toggle)
        self.reveal=btn("显示文字配对码",self.toggle_key,"flat")
        layout.addWidget(self.reveal)
        footer=box(gap=6)
        footer.addWidget(btn("安卓安装包",lambda:self.explore(BASE/"android"),"flat","folder"))
        footer.addStretch()
        self.backups=btn("打开手机备份目录",lambda:self.explore(BACKUP),"flat","folder")
        footer.addWidget(self.backups)
        layout.addLayout(footer)
        note=label("个人备份保存在 项目目录下的 PhoneBackup。关闭此窗口将停止个人连接及家庭空间。","note")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.login=QCheckBox("登录 Windows 时打开手机连接")
        self.login.setToolTip("个人图库不会自动开放。家庭空间可在自己的窗口内另行开启自动连接。")
        self.login.setEnabled(not testing and bool(getattr(sys,"frozen",False)))
        if not testing:
            try:
                self.login.setChecked(login_launch())
            except OSError:
                self.login.setEnabled(False)
        self.login.clicked.connect(self.set_login)
        layout.addWidget(self.login)
        self.populate()
        self.reset()

    def set_login(self,enabled):
        try:
            self.login.setChecked(login_launch(enabled))
        except OSError:
            self.login.setChecked(not enabled)
            QMessageBox.warning(self,"无法保存登录选项","请检查当前 Windows 用户的登录项设置。")

    def open_family(self,restore=False):
        if self.family is None:
            self.family=FamilyWindow(self)
        if restore and not self.family.serve_saved():
            return
        self.family.showNormal()
        self.family.raise_()
        if not restore:
            self.family.activateWindow()

    def populate(self):
        self.address.clear()
        if self.testing:
            self.address.addItem("本机测试","127.0.0.1")
            return
        for _,name,ip in addresses():
            self.address.addItem(f"{name}   ·   {ip}",ip)
        if not self.address.count():
            self.address.addItem("请连接家庭 Wi-Fi 后刷新",None)

    def explore(self,path):
        if path.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            QMessageBox.information(self,"目录尚未创建","请先开启一次手机连接。")

    def toggle_key(self):
        if not self.session:
            return
        if self.key.isVisible():
            self.key.clear()
            self.key.hide()
            self.reveal.setText("显示文字配对码")
        else:
            self.key.setText(self.session.pairing)
            self.key.show()
            self.key.setFocus()
            self.key.selectAll()
            self.reveal.setText("隐藏文字配对码")

    def reset(self):
        if self.session:
            self.session.stop()
        self.session=None
        self.key.clear()
        self.key.hide()
        self.reveal.hide()
        self.reveal.setText("显示文字配对码")
        self.state.setText("未开启")
        self.address.setEnabled(True)
        self.refresh.setEnabled(True)
        self.code.setPixmap(icon("lock","#799ad5").pixmap(64,64))
        self.tip.setText("打开手机上的「拾光相册」\n在电脑开启连接后，用手机扫描这里的二维码。")
        self.toggle.setText("  开启本次连接")

    def switch(self):
        if self.session:
            self.reset()
            return
        if not self.address.currentData():
            QMessageBox.information(self,"未连接家庭网络","请连接家庭网络后刷新。")
            return
        if not (DATA/"catalog.sqlite3").is_file():
            QMessageBox.warning(self,"相册尚未初始化","请先打开电脑版拾光相册并选择照片目录。")
            return
        try:
            self.session=PhoneServer(DATA,BACKUP,self.address.currentData(),port=0 if self.testing else 48629)
            self.session.start()
            self.code.setPixmap(render_qr(self.session.pairing))
            self.tip.setText("用安卓端扫描配对。不要分享此二维码或配对码。")
            self.reveal.show()
            self.toggle.setText("  停止连接并作废配对码")
            self.address.setEnabled(False)
            self.refresh.setEnabled(False)
            self.state.setText("已开启 · 仅限本次会话")
        except Exception as exc:
            self.reset()
            if self.testing:
                raise
            QMessageBox.warning(self,"无法开启连接",str(exc))

    def closeEvent(self,event):
        if self.family and not self.family.close():
            event.ignore()
            return
        self.reset()
        super().closeEvent(event)

def main():
    global DATA,BACKUP
    check=sys.argv[1:]==["--self-test"]
    if check:
        os.environ["QT_QPA_PLATFORM"]="offscreen"
    app=QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    if check:
        import traceback
        from catalog import Catalog
        from PIL import Image
        import ssl, http.client, hashlib, json
        report=BASE/"tmp"/"phone-test.txt"
        try:
            with tempfile.TemporaryDirectory(dir=BASE/"tmp") as tmp:
                DATA=Path(tmp)/"data"
                BACKUP=Path(tmp)/"backups"
                source=Path(tmp)/"sample"
                source.mkdir()
                jpg=source/"pic.jpg"
                Image.new("RGB",(100,100),"orange").save(jpg)
                clip=source/"sample.mp4"
                clip.write_bytes(b"video protocol test")
                test_catalog=Catalog(DATA)
                test_catalog.scan(source,lambda photo:("示例",.1,b""),
                    lambda *args:None,lambda:False)
                dialog=PairWindow(True)
                dialog.show()
                app.processEvents()
                assert not dialog.session
                dialog.switch()
                app.processEvents()
                assert not dialog.code.pixmap().isNull()
                _,address,port,fingerprint,token=dialog.session.pairing.split("|")
                def request(path,data=None):
                    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    ctx.check_hostname=False
                    ctx.verify_mode=ssl.CERT_NONE
                    conn=http.client.HTTPSConnection(address,int(port),timeout=8,context=ctx)
                    conn.connect()
                    assert hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()==fingerprint
                    headers={"Authorization":"Bearer "+token}
                    if data:
                        headers.update({"X-File-Name":"pic.jpg","X-SHA256":hashlib.sha256(data).hexdigest()})
                    conn.request("POST" if data else "GET",path,body=data,headers=headers)
                    response=conn.getresponse()
                    assert response.status in (200,201),response.status
                    body=response.read()
                    conn.close()
                    return body
                capabilities=json.loads(request("/v1/status"))
                assert capabilities["version"]==1 and "map" in capabilities["views"]
                photo=json.loads(request("/v1/photos?offset=0&limit=40"))["items"][0]
                test_catalog.set_faces(photo["id"],[dict(name="测试", x=0,y=0,w=.3,h=.3)])
                test_catalog.add_to_album("旅行",[photo["id"]])
                for name in ("months","albums","people","smart"):
                    assert json.loads(request("/v1/groups?view="+name))["items"][0]["cover"]==photo["id"]
                assert not json.loads(request("/v1/map"))["items"]
                video=json.loads(request("/v1/photos?view=videos"))["items"][0]
                assert video["kind"]=="video" and request("/v1/video/"+str(video["id"]))==clip.read_bytes()
                assert request("/v1/thumb/"+str(photo["id"])).startswith(bytes.fromhex("ffd8"))
                assert request("/v1/photo/"+str(photo["id"]))==jpg.read_bytes()
                assert not json.loads(request("/v1/backup",jpg.read_bytes()))["duplicate"]
                assert json.loads(request("/v1/backup",jpg.read_bytes()))["duplicate"]
                dialog.reset()
                assert not dialog.session
                assert len(list(BACKUP.glob("*.jpg")))==1
                from family_server import FamilyServer
                server=FamilyServer(Path(tmp)/"members",Path(tmp)/"family-photos")
                dialog.family=FamilyWindow(dialog,server)
                dialog.family_button.click()
                app.processEvents()
                assert dialog.family.isVisible() and not dialog.family.online
                first=server.create("甲",1)
                second=server.create("乙",1)
                server.start("127.0.0.1",port=0)
                dialog.family.online=True
                code=server.pair(first)
                assert not render_qr(code).isNull()
                version,address,port,fingerprint,token=code.split("|")
                assert version=="FAM1"
                assert set(json.loads(request("/v1/status"))["views"])=={"all","months"}
                assert not json.loads(request("/v1/backup",jpg.read_bytes()))["duplicate"]
                photo=json.loads(request("/v1/photos?offset=0&limit=40"))["items"][0]
                assert request("/v1/photo/"+str(photo["id"]))==jpg.read_bytes()
                token=server.pair(second).split("|")[-1]
                assert json.loads(request("/v1/photos?offset=0&limit=40"))["total"]==0
                dialog.close()
                assert not dialog.family.online
                report.write_text("PASS: QR, HTTPS pin, timeline, categories, people, albums, map, video, thumbnail, original, backup, duplicate, disconnect, two independent family accounts",encoding="utf8")
                return 0
        except Exception:
            report.write_text(traceback.format_exc(),encoding="utf8")
            return 1
    lock=QLockFile(str(BASE/"tmp"/"mobile.lock"))
    if not lock.tryLock(0):
        QMessageBox.information(None,"手机连接","手机连接窗口已打开，请从任务栏切换。")
        return 1
    window=PairWindow()
    window.show()
    if (BASE/"FamilyData"/"family-window.json").is_file():
        window.open_family(restore=True)
    return app.exec()


if __name__=="__main__":
    sys.exit(main())
