"""Isolated HTTPS integration tests. No real photo sources or LAN listeners."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import socket
import ssl
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from urllib.parse import quote

from PIL import Image

from catalog import Catalog
from phone_server import MAX_UPLOAD, PhoneServer


def _image(fmt="JPEG", color="gold"):
    stream = io.BytesIO()
    Image.new("RGB", (50, 34), color).save(stream, fmt)
    return stream.getvalue()


class PhoneTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.backup = root / "临时备份"
        self.data = root / "测试图库"
        self.source = root / "合成图片"
        self.source.mkdir()
        self.photo = self.source / "春天.jpg"
        self.photo.write_bytes(_image())
        (self.source / "春天.png").write_bytes(_image("PNG"))
        self.catalog = Catalog(self.data)
        report = self.catalog.scan(self.source, lambda _: ("景色", 0.8, b"v"),
                                   lambda *args: None, lambda: False)
        self.assertEqual(report["added"], 2)
        self.row = next(r for r in self.catalog.items() if r["path"].endswith(".jpg"))
        self.session = PhoneServer(self.data, self.backup, "127.0.0.1", port=0)
        self.addCleanup(self.session.stop)
        self.assertFalse(self.session.pairing)
        self.start()

    def start(self):
        self.session.start()
        protocol, ip, port, self.fingerprint, self.token = self.session.pairing.split("|")
        self.assertEqual((protocol, ip), ("FA1", "127.0.0.1"))
        self.port = int(port)

    def connect(self):
        # The client pins the exact certificate DER before sending any credentials.
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        conn = http.client.HTTPSConnection("127.0.0.1", self.port, context=ctx, timeout=5)
        conn.connect()
        der = conn.sock.getpeercert(binary_form=True)
        self.assertTrue(hashlib.sha256(der).hexdigest() == self.fingerprint)
        return conn

    def request(self, path, method="GET", body=None, **headers):
        conn = self.connect()
        try:
            headers.setdefault("Authorization", "Bearer " + self.token)
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            data = response.read()
            if response.getheader("Content-Type", "").startswith("application/json"):
                data = json.loads(data)
            return response.status, data
        finally:
            conn.close()

    def upload(self, image, filename="设备 01.jpg", **headers):
        headers["X-File-Name"] = quote(filename, safe="")
        return self.request("/v1/backup", "POST", image, **headers)

    def test_lifecycle_and_auth(self):
        for ip in ("0.0.0.0", "::1", "169.254.0.1", "192.0.2.1", "172.32.1.1"):
            with self.assertRaises(ValueError):
                PhoneServer(self.data, self.backup, ip)
        status = "/v1/status"
        self.assertEqual(self.request(status), (200, {"name": "拾光相册", "version": 1, "views":
                         ["all", "months", "smart", "people", "albums", "map", "videos"]}))
        for path in (status, "/v1/photos", "/v1/photo/1", "/v1/thumb/1", "/v1/map",
                     "/v1/groups?view=people", "/v1/video/1"):
            self.assertEqual(self.request(path, Authorization="")[0], 401)
        self.assertEqual(self.upload(_image(), Authorization="Bearer wrong")[0], 401)
        self.assertEqual(list(self.backup.iterdir()), [])
        old = self.token
        with socket.create_connection(("127.0.0.1", self.port), timeout=3):
            self.session.stop()
        self.assertFalse(self.session.pairing)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", self.port), timeout=0.3)
        self.start()
        self.assertTrue(old != self.token)
        self.assertEqual(self.request(status, Authorization="Bearer " + old)[0], 401)

    def test_person_and_date(self):
        self.catalog.set_faces(self.row["id"],[dict(name="小禾",x=.1,y=.1,w=.2,h=.2)])
        for term,total in [("小禾",1),("小禾 "+self.row["taken"][:4],1),("小禾 1990",0),("测试",0)]:
            status, row = self.request("/v1/photos?offset=0&limit=40&q="+quote(term))
            self.assertEqual((status,row["total"]),(200,total))

    def test_opt_in_sentence_scope_and_legacy(self):
        headers={"X-Shiguang-Search":"1"}
        self.assertEqual(self.request("/v1/status",**headers)[1]["naturalSearch"],1)
        first=self.row["id"]
        second=next(r["id"] for r in self.catalog.items() if r["id"]!=first)
        self.catalog.set_faces(first,[dict(name="晓星",x=.1,y=.1,w=.3,h=.2)])
        self.catalog.add_to_album("家人",[second])
        with self.catalog._connect() as db:
            db.execute("UPDATE photos SET taken='2023-05-20 00:00:00'")
        query="晓星在2023年在深圳吃饭的照片"
        path="/v1/photos?q="+quote(query)
        engine=object()
        self.session._server.personal_search.engine=engine
        seen=[]
        def evaluate(raw,snapshot,model):
            seen.append((raw,model,snapshot.people(),snapshot.faces(first),snapshot.items(),
                         snapshot.manual_people(),snapshot.faces(second),snapshot.rejections(second)))
            return SimpleNamespace(items=[{"id":second},{"id":first},{"id":99999}],
                                   note="深圳 · 吃饭",inferred=True)
        with patch("phone_search._run_plan",side_effect=evaluate):
            self.assertEqual(self.request(path)[1]["total"],0)
            self.assertEqual(self.request("/v1/photos?q="+quote("晓星 2023"),**headers)[1]["total"],1)
            self.assertEqual(self.request("/v1/photos?q=2023",**headers)[1]["total"],2)
            self.assertEqual(self.request(path+"&view=videos",**headers)[1]["total"],0)
            self.assertFalse(seen)
            result=self.request(path+"&limit=1",**headers)[1]
            self.assertEqual(result["total"],2)
            self.assertEqual(result["items"][0]["id"],second)
            self.assertTrue(result["inferred"])
            self.assertEqual(result["note"],"深圳 · 吃饭")
            self.assertEqual(seen[0][:3],(query,engine,{"晓星":{first}}))
            self.assertFalse(seen[0][3][0]["automatic"])
            self.assertEqual({row["id"] for row in seen[0][4]},{first,second})
            self.assertNotIn(str(self.source),str(result))
            self.assertEqual(self.request(path+"&limit=1&offset=1",**headers)[1]["items"][0]["id"],first)
            album=self.request(path+"&view=albums&group="+quote("家人"),**headers)[1]
            self.assertEqual((album["total"],album["items"][0]["id"]),(1,second))
            with self.catalog._connect() as db:
                db.execute("INSERT INTO faces(photo_id,position,name,x,y,w,h,automatic) "
                           "VALUES(?,0,'晓星',.1,.1,.2,.2,1)", (second,))
                db.execute("INSERT INTO face_rejections(photo_id,name,x,y,w,h) "
                           "VALUES(?,'乙',.2,.2,.3,.3)", (second,))
            self.request(path,**headers)
            self.assertEqual(seen[-1][5],{"晓星":{first}})
            self.assertTrue(seen[-1][6][0]["automatic"])
            self.assertEqual(seen[-1][7],[dict(name="乙",x=.2,y=.2,w=.3,h=.3)])
            simple="/v1/photos?q="+quote("晓星")
            self.assertEqual(self.request(simple)[1]["total"],1)
            result=self.request(simple,**headers)[1]
            self.assertTrue(result["automatic"])
            self.assertEqual(result["total"],2)
            people="/v1/groups?view=people"
            self.assertEqual(self.request(people)[1]["items"][0]["count"],1)
            self.assertTrue(self.request(people,**headers)[1]["items"][0]["automatic"])
            self.catalog.set_hidden([first],True)
            self.request(path,**headers)
            self.assertEqual(seen[-1][2],{})
            self.assertEqual(seen[-1][3],[])
            self.assertEqual([row["id"] for row in seen[-1][4]],[second])

    def test_shenzhen_sentence_through_desktop_search(self):
        import numpy as np
        vector=np.zeros(512,dtype="<f4")
        vector[0]=1
        headers={"X-Shiguang-Search":"1"}
        self.session._server.personal_search.engine=SimpleNamespace(query=lambda text:vector)
        self.catalog.set_faces(self.row["id"],[dict(name="晓星",x=.1,y=.1,w=.3,h=.2)])
        with self.catalog._connect() as db:
            db.execute("UPDATE photos SET taken='2023-05-21 12:00:00',latitude=22.54,"
                       "longitude=114.06,vector=?",(vector.tobytes(),))
        path="/v1/photos?q="+quote("晓星在2023年在深圳吃饭的照片")
        status,page=self.request(path,**headers)
        self.assertEqual(status,200)
        self.assertEqual([i["id"] for i in page["items"]],[self.row["id"]])
        self.assertFalse(page["inferred"])
        for keyword in ("晓星","2023","深圳","吃饭"):
            self.assertIn(keyword,page["note"])
        with self.catalog._connect() as db:
            db.execute("UPDATE photos SET latitude=NULL, longitude=NULL")
        empty=self.request(path,**headers)[1]
        self.assertEqual(empty["total"],0)
        self.assertIn("无定位",empty["note"])

    def test_search_rechecks_visibility_and_rejects_parallel_work(self):
        self.session._server.personal_search.engine=object()
        headers={"X-Shiguang-Search":"1"}
        query="/v1/photos?q="+quote("深圳吃饭")
        from phone_search import _GATE
        with _GATE:
            self.assertEqual(self.request(query,**headers)[0],429)
        def during_search(raw,snapshot,model):
            self.catalog.set_hidden([self.row["id"]],True)
            return SimpleNamespace(items=snapshot.items(),note=str(self.source),inferred=False)
        with patch("phone_search._run_plan",side_effect=during_search):
            status,out=self.request(query,**headers)
        self.assertEqual(status,200)
        self.assertEqual(out["total"],1)
        self.assertNotEqual(out["items"][0]["id"],self.row["id"])
        self.assertNotIn(str(self.source),str(out))
        self.assertFalse(out["inferred"])

    def test_listing_and_download(self):
        status, page = self.request("/v1/photos?offset=1&limit=1")
        self.assertEqual((status, page["total"], len(page["items"])), (200, 2, 1))
        item, = page["items"]
        self.assertEqual(set(item), {"id", "name", "taken", "size", "kind"})
        self.assertEqual(item["kind"], "photo")
        self.assertTrue(item["name"].startswith("春天."))
        for path in ("/v1/photos?limit=999", "/v1/photos?offset=-2", "/v1/photos?offset=0&offset=1"):
            self.assertEqual(self.request(path)[0], 400)
        photo = "/v1/photo/" + str(self.row["id"])
        thumb = "/v1/thumb/" + str(self.row["id"])
        self.assertEqual(self.request(photo), (200, self.photo.read_bytes()))
        self.assertEqual(self.request(thumb), (200, Path(self.row["thumb"]).read_bytes()))
        self.assertEqual(self.request("/v1/photo/../../test.jpg")[0], 404)
        with self.catalog._connect() as db:
            db.execute("UPDATE photos SET kind='video' WHERE id=?", (self.row["id"],))
        self.assertEqual(self.request("/v1/photos")[1]["total"], 1)
        self.assertEqual(self.request(photo)[0], 404)
        self.assertEqual(self.request(thumb)[0], 404)

    def test_personal_groups_covers_and_hidden_changes(self):
        first = self.row["id"]
        second = next(p["id"] for p in self.catalog.items() if p["id"] != first)
        name = "花 + 雪 & '"
        with self.catalog._connect() as db:
            db.execute("UPDATE photos SET taken='2023-05-20 00:00:00',latitude=30.1232,longitude=-15.7989")
            db.execute("UPDATE photos SET taken='2024-02-05 01:00:00',latitude=30.1233 WHERE id=?", (first,))
            db.execute("INSERT INTO ai_decisions VALUES(?, '花草植物', .5)", (first,))
        self.catalog.add_to_album(name, [first, second])
        self.catalog.add_to_album("空", [])
        self.catalog.set_faces(first, [dict(name="晓星",x=x,y=.1,w=.2,h=.2) for x in (.1, .5)])

        def groups(view):
            code, payload = self.request("/v1/groups?view="+view)
            self.assertEqual(code, 200)
            return {g["name"]: (g["count"],g["cover"]) for g in payload["items"]}

        def ids(view, group, extra=""):
            code, page = self.request(f"/v1/photos?view={view}&group={quote(group)}"+extra)
            self.assertEqual(code, 200)
            return [i["id"] for i in page["items"]]

        self.assertEqual(groups("people"), {"晓星": (1, first)})
        self.assertEqual(ids("people", "晓星"), [first])
        self.assertEqual(groups("months"), {"2024-02": (1, first), "2023-05": (1, second)})
        self.assertEqual(ids("months", "2024-02"), [first])
        self.assertEqual(groups("albums"), {name: (2, first), "空": (0, 0)})
        self.assertEqual(ids("albums", name, "&q="+quote("晓星 2024")+"&offset=0&limit=1"), [first])
        self.assertEqual(ids("albums", name, "&offset=1&limit=1"), [second])
        self.assertEqual(groups("smart"), {"花草植物": (1, first), "景色": (1, second)})
        self.assertEqual(ids("smart", "花草植物"), [first])
        self.catalog.set_category(first, "手动")
        self.assertEqual(groups("smart")["手动"], (1, first))
        self.assertEqual(ids("smart", "花草植物"), [])
        point, = self.request("/v1/map")[1]["items"]
        self.assertEqual((point["lat"],point["lon"],point["count"],point["cover"]), (30.123,-15.799,2,first))
        self.assertEqual(ids("map",point["key"]), [first,second])

        self.catalog.set_hidden([first], True)
        self.assertEqual(groups("people"), {})
        self.assertEqual(groups("albums")[name], (1, second))
        self.assertEqual(groups("smart"), {"景色": (1,second)})
        self.assertEqual(groups("months"), {"2023-05": (1,second)})
        self.assertEqual(ids("map",point["key"]), [second])
        self.assertEqual(self.request("/v1/map")[1]["items"][0]["cover"],second)
        with self.catalog._connect() as db:
            db.execute("INSERT INTO quarantine VALUES(?, 'test', 'key', 'held')", (second,))
        self.assertEqual(groups("albums")[name],(0,0))
        self.assertEqual(groups("smart"), {})
        self.assertEqual(groups("months"), {})
        self.assertEqual(self.request("/v1/map")[1], {"items":[]})
        self.assertEqual(ids("map",point["key"]), [])
        self.assertEqual(ids("albums",name), [])

    def test_group_parameters_and_old_catalog(self):
        for path in ("/v1/groups", "/v1/groups?view=months&view=people", "/v1/groups?view=all",
                     "/v1/photos?view=map&group=bad", "/v1/photos?view=months&group=2024-13",
                     "/v1/photos?view=people", "/v1/photos?view=albums&group=x&group=y",
                     "/v1/photos?view=smart&group=%GG", "/v1/photos?view=videos&group=wrong"):
            self.assertEqual(self.request(path)[0], 400, path)
        with self.catalog._connect() as db:
            db.execute("DROP TABLE ai_decisions")
        self.assertEqual(self.request("/v1/groups?view=smart")[1]["items"][0]["count"], 2)

    def test_video_and_mixed_album_ranges_and_replaced_file(self):
        movie = self.source / "测试.mp4"
        data = bytes(range(256)) * 1400
        movie.write_bytes(data)
        self.catalog.scan(self.source, lambda _: self.fail("video inference"), lambda *_: None, lambda:False)
        video, = [v for v in self.catalog.items() if v["kind"]=="video"]
        vid = video["id"]
        thumb = f"/v1/thumb/{vid}"
        original = f"/v1/video/{vid}"
        self.catalog.add_to_album("合集", [vid,self.row["id"]])
        self.assertEqual(self.request("/v1/photos")[1]["total"], 2)
        self.assertEqual(self.request("/v1/photos?view=videos")[1]["items"][0]["id"],vid)
        album = self.request("/v1/photos?view=albums&group="+quote("合集"))[1]
        self.assertEqual({p["kind"] for p in album["items"]},{"photo","video"})
        self.assertEqual(self.request("/v1/groups?view=albums")[1]["items"][0]["count"],2)
        self.assertEqual(self.request(thumb)[0],404)
        cover = _image()
        Path(video["thumb"]).write_bytes(cover)
        self.assertEqual(self.request(thumb), (200,cover))
        self.assertEqual(self.request(f"/v1/photo/{vid}")[0],404)
        self.assertEqual(self.request("/v1/video/"+str(self.row["id"]))[0],404)
        self.assertEqual(self.request(original), (200,data))
        for byte_range,start,end in (("0-0",0,0),("13-240007",13,240007),("-32",len(data)-32,len(data)-1),
                                     ("32-",32,len(data)-1),("100-999999",100,len(data)-1)):
            conn = self.connect()
            try:
                conn.request("GET", original, headers={"Authorization":"Bearer "+self.token,
                                                       "Range":"bytes="+byte_range})
                result = conn.getresponse()
                self.assertEqual(result.status,206)
                self.assertEqual(result.getheader("Content-Range"), f"bytes {start}-{end}/{len(data)}")
                self.assertEqual(result.getheader("Accept-Ranges"),"bytes")
                self.assertEqual(result.getheader("Content-Type"),"video/mp4")
                self.assertEqual(int(result.getheader("Content-Length")),end-start+1)
                self.assertEqual(result.read(),data[start:end+1])
            finally:
                conn.close()
        for bad in ("bytes=20-1", "bytes=999999-", "bytes=-0", "bytes=1-2,4-6", "invalid"):
            self.assertEqual(self.request(original, Range=bad)[0],416)
        movie.write_bytes(b"replacement")
        self.assertEqual(self.request(original,Range="bytes=0-4")[0],409)
        self.assertEqual(self.request(thumb)[0],409)
        os.link(movie,self.source / "linked.mp4")
        self.assertNotEqual(self.request(original)[0],200)

    def test_hidden_photos_and_quarantine_block_old_urls(self):
        pid = self.row["id"]
        self.catalog.set_faces(pid, [dict(name="小禾", x=.1, y=.1, w=.2, h=.2)])
        search = "/v1/photos?q=" + quote("小禾 " + self.row["taken"][:4])
        links = [f"/v1/{kind}/{pid}" for kind in ("photo", "thumb")]
        with self.catalog._connect() as db:
            db.execute("DROP TABLE IF EXISTS hidden_photos")
        self.assertEqual(self.request(search)[1]["total"], 1)
        for link in links:
            self.assertEqual(self.request(link)[0], 200)
        with self.catalog._connect() as db:
            db.execute("CREATE TABLE hidden_photos(photo_id INTEGER PRIMARY KEY "
                       "REFERENCES photos(id) ON DELETE CASCADE)")
            db.execute("INSERT INTO hidden_photos VALUES(?)", (pid,))
        status, page = self.request("/v1/photos")
        self.assertEqual((status, page["total"], len(page["items"])), (200, 1, 1))
        self.assertNotEqual(page["items"][0]["id"], pid)
        self.assertEqual(self.request(search), (200, {"total": 0, "items": []}))
        for link in links:
            self.assertEqual(self.request(link)[0], 404)
        with self.catalog._connect() as db:
            db.execute("DELETE FROM hidden_photos WHERE photo_id=?", (pid,))
            db.execute("INSERT INTO quarantine(photo_id,quarantine_path,file_key,state) "
                       "VALUES(?, 'test', 'test', 'held')", (pid,))
        self.assertEqual(self.request(search)[1]["total"], 0)
        for link in links:
            self.assertEqual(self.request(link)[0], 404)
        with self.catalog._connect() as db:
            db.execute("DELETE FROM quarantine WHERE photo_id=?", (pid,))
        self.assertEqual(self.request(search)[1]["total"], 1)
        for link in links:
            self.assertEqual(self.request(link)[0], 200)

    def test_moved_changed_and_linked_photos_rejected(self):
        endpoint = "/v1/photo/" + str(self.row["id"])
        original = self.photo.read_bytes()
        saved = self.photo.stat()
        self.photo.write_bytes(original[:-2] + b"xx")
        os.utime(self.photo, ns=(saved.st_atime_ns, saved.st_mtime_ns))
        self.assertEqual(self.request(endpoint)[0], 409)
        outside = self.source.parent / "outside.jpg"
        self.photo.rename(outside)
        self.assertEqual(self.request(endpoint)[0], 404)
        os.link(outside, self.photo)
        self.assertNotEqual(self.request(endpoint)[0], 200)
        self.photo.unlink()
        with self.catalog._connect() as db:
            db.execute("UPDATE photos SET path=? WHERE id=?", (str(outside), self.row["id"]))
        self.assertEqual(self.request(endpoint)[0], 404)

    def test_upload_dedup_and_integrity(self):
        image = _image("PNG", "green")
        sha = hashlib.sha256(image).hexdigest()
        status, result = self.upload(image, "备份.png", **{"X-SHA256": sha})
        self.assertEqual((status, result), (201, {"duplicate": False, "sha256": sha}))
        self.assertEqual(self.upload(image, "另一张.PNG"), (200, {"duplicate": True, "sha256": sha}))
        saved, = self.backup.iterdir()
        self.assertEqual(saved.name, sha + ".png")
        self.assertEqual(saved.read_bytes(), image)
        saved.write_bytes(b"do not overwrite")
        self.assertEqual(self.upload(image, "test.png")[0], 409)
        self.assertEqual(saved.read_bytes(), b"do not overwrite")
        self.assertEqual(len(self.catalog.items()), 2)

    def test_concurrent_upload_and_rejections(self):
        image = _image()
        self.assertEqual(self.upload(image, "../escape.jpg")[0], 400)
        self.assertEqual(self.upload(b"not an image")[0], 415)
        self.assertEqual(self.upload(image, "wrong.png")[0], 415)
        self.assertEqual(self.upload(image, **{"X-SHA256": "0" * 64})[0], 422)
        self.assertEqual(self.upload(b"", **{"Content-Length": str(MAX_UPLOAD + 1)})[0], 413)
        self.assertEqual(list(self.backup.iterdir()), [])
        with ThreadPoolExecutor(3) as pool:
            statuses = [r[0] for r in pool.map(self.upload, [image] * 3)]
        self.assertEqual(sorted(statuses), [200, 200, 201])
        saved, = self.backup.iterdir()
        self.assertEqual(saved.read_bytes(), image)


if __name__ == "__main__":
    unittest.main()
