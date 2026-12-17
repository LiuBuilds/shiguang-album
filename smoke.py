"""Offline smoke test using an isolated disposable catalog and public samples."""
from pathlib import Path
import tempfile
import time
from traceback import format_exc
from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtWidgets import QMessageBox
from PySide6.QtTest import QTest
from PIL import Image
import hashlib

from project_paths import PROJECT
TMP = PROJECT / "tmp"

def check_auto_faces(root, sample):
    """Use a public test portrait and two differently encoded copies, never live media."""
    from auto_faces import run_pass
    from catalog import Catalog
    from detect import detect_faces
    from search import plan
    from unittest.mock import patch
    folder = root/"face-test"
    folder.mkdir()
    with Image.open(sample) as image:
        box = detect_faces(image)[0]
        for i in range(3):
            image.convert("RGB").save(folder/f"{i}.jpg", quality=93-i*5)
    cat = Catalog(root/"tag-index")
    cat.scan(folder, lambda image: ("人物肖像",.9,b""), lambda *_: None, lambda: False)
    items = cat.items()
    a,b,c = [row["id"] for row in items]
    cat.set_faces(a,[dict(zip("xywh",box), name="小禾")])
    cat.set_hidden([c],True)
    progress = []
    def report(*args):
        progress.append(args)
    with patch("auto_faces.BATCH",1):
        assert run_pass(cat,lambda:len(progress)>1,report)=="paused"
        assert progress[-1][0]==1
    assert run_pass(cat,lambda:False,report)=="done"
    assert cat.manual_people()=={"小禾":{a}}
    assert cat.people()=={"小禾":{a,b}} and cat.faces(b)[0]["automatic"]
    assert not cat.faces(c)
    cat.set_hidden([c],False)
    assert run_pass(cat,lambda:False,report)=="done"
    assert {p["id"] for p in plan("小禾",cat.items(),cat.people()).items}=={a,b,c}
    cat.set_faces(b,[])
    with patch("auto_faces.embeddings", side_effect=AssertionError("cache miss")):
        assert run_pass(cat,lambda:False,report)=="done"
        assert not cat.faces(b) and cat.rejections(b)
        cat.set_faces(a,[dict(zip("xywh",box),name="新名字")])
        assert "小禾" not in cat.people()
        assert run_pass(cat,lambda:False,report)=="done"
        assert cat.people()=={"新名字":{a,b,c}}
        cat.set_faces(a,[])
        assert cat.people()=={}
    assert not any(f.suffix!=".jpg" for f in folder.iterdir())


def exercise(app, Window):
    output = TMP / "smoke.txt"
    log = []
    try:
        with tempfile.TemporaryDirectory(dir=TMP) as tmp:
            folder = PROJECT / "qa_samples"
            check_auto_faces(Path(tmp),folder/"01.png")
            log.append("Automatic faces, pause, resume, cache, veto, rename and hidden exclusion OK")
            def hashes():
                return {f.name:hashlib.sha256(f.read_bytes()).hexdigest()
                        for f in folder.iterdir() if f.is_file()}
            originals = hashes()
            ui = Window(Path(tmp))
            ui.resize(1240,780)
            ui.show()
            def snap(name):
                app.processEvents()
                QTest.qWait(100)
                assert ui.grab().save(str(TMP / (name+".png")))
            snap("welcome")
            assert ui.data == []
            def wait():
                deadline = time.monotonic()+60
                while ui.worker and time.monotonic()<deadline:
                    app.processEvents()
                    time.sleep(.015)
                assert not ui.worker
                app.processEvents()
            ui.demo()
            wait()
            log.append(ui.status)
            assert len(ui.data)==7, len(ui.data)
            for item in ui.data:
                assert len(item["vector"])==2048
                log.append(Path(item["path"]).name+" "+item["predicted"])
            snap("timeline")
            for item,(lon,lat) in zip(ui.photos,[(121.5,31.2),(116.4,39.9),(121.5,31.2)]):
                item.update(latitude=lat,longitude=lon)
            ui.nav["map"].click()
            snap("map-app")
            assert len(ui.map_view.hits)==2
            rect,hits=max(ui.map_view.hits,key=lambda pair:len(pair[1]))
            assert len(hits)==2
            QTest.mouseClick(ui.map_view,Qt.LeftButton,Qt.NoModifier,rect.center().toPoint())
            assert len(ui.grid.items)==2 and ui.group
            ui.back.click()
            assert ui.stack.currentWidget()==ui.map_view
            ui.map_view.adjust(1)
            ui.map_view.fit()
            log.append("Offline map, clusters, zoom, drill down and return OK")
            ui.nav["smart"].click()
            snap("smart")
            assert ui.grid.style_mode=="cover" and len(ui.grid.items)>=5
            QTest.mouseClick(ui.grid.viewport(),Qt.LeftButton,Qt.NoModifier,QPoint(45,50))
            assert ui.group and ui.grid.items
            ui.nav["all"].click()
            ui.search.setText("一杯咖啡")
            ui.find()
            wait()
            assert Path(ui.grid.items[0]["path"]).name=="03.png"
            log.append("Search OK")
            ui.search.clear()
            assert ui.page == "all"
            from faces import FaceEditor
            from viewer import _preview
            from PySide6.QtCore import QRectF
            person = next(item for item in ui.data if Path(item["path"]).name=="01.png")
            tag = FaceEditor(_preview(person["path"]),[],[],ui)
            tag.resize(1050,650)
            tag.show()
            deadline = time.monotonic()+15
            while tag.task is not None and time.monotonic()<deadline:
                app.processEvents()
                time.sleep(.02)
            assert len(tag.faces)==1, "face detection failed"
            tag.name.setEditText("小禾")
            app.processEvents()
            assert tag.grab().save(str(TMP / "face.png"))
            labels = tag.annotations()
            assert labels[0]["name"]=="小禾"
            ui.catalog.set_faces(person["id"],labels)
            tag.new_face(QRectF(.4,.4,.1,.1))
            tag.name.setEditText("第二人")
            assert len(tag.annotations())==2
            tag.remove_box()
            assert len(tag.annotations())==1
            tag.close()
            ui.reload()
            ui.show_page("people")
            assert ui.grid.items[0]["title"]=="小禾"
            ui.search.setText("小禾在"+person["taken"][:4]+"年吃饭的照片")
            ui.find()
            wait()
            assert ui.matches==[]  # a portrait is not a meal
            assert "吃饭" in ui.search_note
            ui.search.setText("小禾在"+person["taken"][:4]+"年穿宇航服的照片")
            ui.find()
            wait()
            assert [i["id"] for i in ui.matches]==[person["id"]]
            ui.search.setText("小禾在1999年吃饭的照片")
            ui.find()
            wait()
            assert ui.matches==[]
            ui.search.setText("小禾在1999年在深圳吃饭的照片")
            ui.find()
            wait()
            assert ui.matches==[] and "深圳" in ui.search_note
            assert ui.alternatives.isVisible() and ui.relax[0].isVisible()
            ui.relax[0].click()
            wait()
            assert "小禾" not in ui.search.text() and "深圳" in ui.search.text()
            ui.search.clear()
            log.append("Face detection, labeling, manual box and person+date+scene filtering OK")
            ui.search.setText("金色的沙滩")
            ui.find()
            wait()
            assert not ui.matches
            ui.search.clear()
            from autoclass import SecondLook
            review=SecondLook(ui.catalog,ui.get_engine)
            review.run()
            ui.reload()
            assert any(row["reviewed"] for row in ui.data)
            ui.show_page("all")
            log.append("AI review and low-relevance suppression OK")
            QTest.mouseClick(ui.grid.viewport(),Qt.LeftButton,Qt.ControlModifier,QPoint(44,70))
            assert len(ui.grid.chosen)==1
            pk = next(iter(ui.grid.chosen))
            ui.category.setCurrentIndex(1)
            ui.recategorize()
            assert next(i for i in ui.data if i["id"]==pk)["manual"]
            ui.catalog.add_to_album("演示",[pk])
            ui.reload()
            ui.show_page("albums","演示")
            assert len(ui.grid.items)==1
            assert "晓星在2024年吃饭" in ui.search.placeholderText()
            QTest.mouseClick(ui.grid.viewport(),Qt.LeftButton,Qt.ControlModifier,QPoint(44,70))
            assert ui.grid.chosen=={pk}
            assert ui.conceal.isVisible() and not ui.trash.isVisible()
            ui.conceal.click()
            assert not ui.grid.items and pk not in ui.by_id and not ui.albums["演示"]
            ui.nav["hidden"].click()
            assert [i["id"] for i in ui.grid.items]==[pk]
            QTest.mouseClick(ui.grid.viewport(),Qt.LeftButton,Qt.ControlModifier,QPoint(44,70))
            assert ui.conceal.text()=="移出小黑屋"
            ui.conceal.click()
            assert not ui.grid.items and pk in ui.by_id and ui.albums["演示"]=={pk}
            log.append("Hidden photos, restored tags and albums OK")
            ui.show_page("all")
            ui.demo()
            wait()
            assert "跳过 7 项" in ui.status
            assert ui.catalog.albums()["演示"]=={pk}
            assert originals==hashes()
            ui.leave_demo()
            assert not ui.data and not ui.catalog.roots() and not ui.catalog.albums()
            with tempfile.TemporaryDirectory(dir=TMP) as media:
                mixed=Path(media)
                clip=mixed/"测试视频.mp4"
                from video import FFMPEG, _WINDOW
                import subprocess
                subprocess.run([str(FFMPEG),"-nostdin","-v","error","-f","lavfi","-i",
                    "color=c=blue:s=320x180:d=1.2","-c:v","mpeg4",str(clip)],
                    creationflags=_WINDOW,check=True,timeout=15)
                for i in range(14):
                    Image.new("RGB",(160,160),(23+i,40,130)).save(mixed/f"{i:02}.png")
                ui.start_scan(mixed,None)
                ui.pause.click()
                deadline=time.monotonic()+8
                while time.monotonic()<deadline and ui.progress_cache["state"]!="paused":
                    app.processEvents()
                    time.sleep(.01)
                assert ui.progress_cache["state"]=="paused" and ui.pause.isEnabled()
                snap("paused")
                ui.pause.click()
                wait()
                assert ui.progress_cache["done"]==15 and ui.progress_cache["failed"]==0
                assert len(ui.photos)==14 and len(ui.videos)==1
                ui.show_page("all")
                QTest.mouseClick(ui.grid.viewport(),Qt.LeftButton,Qt.ControlModifier,QPoint(44,70))
                assert ui.trash.isVisible()
                snap("selected")
                def cancel_delete():
                    prompt=app.activeModalWidget()
                    assert isinstance(prompt,QMessageBox) and "取消" in prompt.defaultButton().text()
                    prompt.defaultButton().click()
                QTimer.singleShot(60,cancel_delete)
                ui.trash.click()
                assert len(ui.catalog.items())==15 and len(list(mixed.glob("*.png")))==14
                log.append("Delete confirmation defaults to cancel OK")
                ui.show_page("videos")
                assert len(ui.grid.items)==1 and ui.videos[0]["duration"]==0
                ui.start_covers()
                deadline=time.monotonic()+14
                while ui.covers and time.monotonic()<deadline:
                    app.processEvents()
                    time.sleep(.02)
                assert not ui.covers and Path(ui.videos[0]["thumb"]).exists()
                with Image.open(ui.videos[0]["thumb"]) as cover:
                    assert cover.getpixel((15,20))[2]>200
                snap("videos")
                ui.show_page("all")
                assert len(ui.grid.items)==14
                ui.start_scan(mixed,None)
                ui.request_stop()
                wait()
                assert ui.saved_scan and ui.pause.isVisible()
                ui.pause.click()
                wait()
                assert ui.progress_cache["skipped"]==15
                log.append("Scan pause/resume, stop/restart, single-frame video covers & distinct pages OK")
                import shutil
                shutil.copyfile(mixed/"00.png",mixed/"副本.png")
                ui.start_scan(mixed,None)
                wait()
                ui.clean.click()
                cleaner=ui.cleaner
                assert cleaner.thread and not cleaner.isModal()
                cleaner.dismiss.click()
                assert not cleaner.isVisible() and not cleaner.thread.cancel.is_set()
                ui.nav["videos"].click()
                assert ui.page=="videos"
                ui.clean.click()
                assert ui.cleaner is cleaner and cleaner.isVisible()
                deadline=time.monotonic()+6
                while cleaner.thread and time.monotonic()<deadline:
                    app.processEvents()
                    time.sleep(.02)
                assert cleaner.groups and len(cleaner.cards)>=2
                assert not cleaner.move.isEnabled() and not cleaner.chosen
                assert not cleaner.cards[0][1].isEnabled()
                cleaner.cards[1][1].click()
                assert len(cleaner.chosen)==1 and cleaner.move.isEnabled()
                pk=cleaner.chosen[0]
                keep=cleaner.rows[0]["id"]
                cleaner.close()
                ui.discard_review()
                ui.clean.click()
                cleaner=ui.cleaner
                deadline=time.monotonic()+6
                while cleaner.thread and time.monotonic()<deadline:
                    app.processEvents()
                    time.sleep(.02)
                assert cleaner.cache.reused and cleaner.chosen==[pk]
                assert cleaner.move.isEnabled()
                snap("similar-background")
                assert cleaner.grab().save(str(TMP/"similar-review.png"))
                from batch_review import BatchReview
                bulk=BatchReview(cleaner)
                bulk.show()
                app.processEvents()
                assert bulk.delete.isEnabled() and 1<=len(bulk.groups)<=10
                assert bulk.grab().save(str(TMP/"similar-batch.png"))
                QTimer.singleShot(60,cancel_delete)
                bulk.delete.click()
                assert Path(mixed/"副本.png").is_file() and len(ui.catalog.items())==16
                bulk.close()
                log.append("Batch selection, keeper protection and recycle cancellation OK")
                cleaner.close()
                log.append("Background match, reopen snapshot and draft OK")
                assert ui.catalog.quarantine([pk],keep)==1
                assert ui.catalog.quarantined()[0]["id"]==pk
                assert ui.catalog.restore([pk])==1
                assert (mixed/"副本.png").read_bytes()==(mixed/"00.png").read_bytes()
                log.append("Opt-in cleanup and reversible move on generated test files OK")
            ui.close()
            # Window.closeEvent() may defer closure until an in-flight local
            # recognition job releases its SQLite connection.
            deadline = time.monotonic()+30
            while (ui.isVisible() or ui.second or ui.face_job or ui.worker or ui.covers
                   or ui.parallel_search) and time.monotonic()<deadline:
                app.processEvents()
                time.sleep(.02)
            assert not ui.isVisible() and not (ui.second or ui.face_job or ui.worker or ui.covers or ui.parallel_search)
            log.append("Selection, edits, albums, rescan, read-only check OK")
        log.append("PASS")
        return 0
    except Exception:
        log.append(format_exc())
        return 1
    finally:
        output.write_text("\n".join(log),encoding="utf-8")
