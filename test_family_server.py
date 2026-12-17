"""Synthetic, loopback-only family service tests."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
from io import BytesIO
import json
from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote

from PIL import Image

from family_server import FamilyServer


def photo(color="blue"):
    out = BytesIO()
    exif = Image.Exif()
    exif[36867] = "2024:05:12 12:34:56"
    Image.new("RGB", (40, 36), color).save(out, "JPEG", exif=exif)
    return out.getvalue()


class FamilyTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=Path(__file__).parent / "tmp")
        self.addCleanup(scratch.cleanup)
        self.data = Path(scratch.name) / "临时数据"
        self.backup = Path(scratch.name) / "合成备份"
        self.server = FamilyServer(self.data, self.backup)
        self.addCleanup(lambda: self.server.stop())
        self.a = self.server.create("成员甲", 1)
        self.b = self.server.create("成员乙", 3)
        with self.assertRaises(ValueError):
            self.server.pair(self.a)
        self.server.start("127.0.0.1", 0)
        _, host, port, self.pin, self.ta = self.server.pair(self.a).split("|")
        self.assertEqual(host, "127.0.0.1")
        self.port = int(port)
        self.tb = self.server.pair(self.b).split("|")[-1]

    def request(self, token, url="/v1/status", body=None, name="春天.jpg", **extra):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        conn = http.client.HTTPSConnection("127.0.0.1", self.port, context=ctx, timeout=5)
        try:
            conn.connect()
            der = conn.sock.getpeercert(binary_form=True)
            self.assertTrue(hashlib.sha256(der).hexdigest() == self.pin)
            headers = {"Authorization": "Bearer " + token, **extra}
            if body is not None:
                headers["X-File-Name"] = quote(name, safe="")
                headers["X-SHA256"] = hashlib.sha256(body).hexdigest()
            conn.request("POST" if body is not None else "GET", url, body=body, headers=headers)
            result = conn.getresponse()
            data = result.read()
            if result.getheader("Content-Type", "").startswith("application/json"):
                data = json.loads(data)
            return result.status, data
        finally:
            conn.close()

    def test_independent_accounts_photos_dates_and_no_desktop_access(self):
        (self.data / "catalog.sqlite3").write_bytes(b"not a real catalog")
        data = photo()
        status, result = self.request(self.ta, "/v1/backup", data)
        self.assertEqual((status, result["duplicate"]), (201, False))
        self.assertEqual(self.request(self.ta, "/v1/backup", data)[0], 200)
        self.assertEqual(self.request(self.tb, "/v1/photos")[1], {"total": 0, "items": []})
        page = self.request(self.ta, "/v1/photos?offset=0&limit=40&q=" + quote("2024年5月"))[1]
        self.assertEqual(page["total"], 1)
        row, = page["items"]
        self.assertEqual(row["name"], "春天.jpg")
        self.assertEqual(row["taken"], "2024-05-12 12:34:56")
        self.assertEqual(self.request(self.ta, "/v1/photos?q=2023")[1]["total"], 0)
        self.assertEqual(self.request(self.ta, "/v1/photos?user=other")[0], 400)
        link = "/v1/photo/" + str(row["id"])
        thumb = "/v1/thumb/" + str(row["id"])
        self.assertEqual(self.request(self.tb, link)[0], 404)
        self.assertEqual(self.request(self.tb, thumb)[0], 404)
        self.assertEqual(self.request(self.ta, link), (200, data))
        self.assertTrue(self.request(self.ta, thumb)[1].startswith(b"\xff\xd8"))
        self.assertEqual(self.request(self.tb, "/v1/backup", data)[0], 201)
        saved = list(self.backup.rglob("*.jpg"))
        self.assertEqual(len(saved), 2)
        self.assertNotEqual(saved[0].parent, saved[1].parent)
        self.assertTrue(all(p.read_bytes() == data for p in saved))
        for account in self.server.accounts():
            self.assertEqual((account["used"], account["count"]), (len(data), 1))
            self.assertEqual(set(account), {"name", "id", "enabled", "quota_gb", "count", "used"})

    def test_family_cannot_opt_into_desktop_search(self):
        from urllib.parse import quote
        headers={"X-Shiguang-Search":"1"}
        self.assertNotIn("naturalSearch",self.request(self.ta,**headers)[1])
        url="/v1/photos?q="+quote("晓星在2023年在深圳吃饭的照片")
        self.assertEqual(self.request(self.ta,url,**headers),(200,{"total":0,"items":[]}))

    def test_member_views_are_only_own_photos_and_months(self):
        self.assertEqual(self.request(self.ta)[1]["views"], ["all","months"])
        self.assertEqual(self.request(self.ta,"/v1/backup",photo())[0],201)
        status, page = self.request(self.ta,"/v1/photos?view=months&group=2024-05&q=2024&limit=1&offset=0")
        self.assertEqual((status,page["total"]),(200,1))
        item, = page["items"]
        self.assertEqual(item["kind"], "photo")
        month = "/v1/groups?view=months"
        self.assertEqual(self.request(self.ta,month)[1],{"items":[{"name":"2024-05","count":1,"cover":item["id"]}]})
        self.assertEqual(self.request(self.tb,month)[1],{"items":[]})
        self.assertEqual(self.request(self.tb,"/v1/photos?view=months&group=2024-05")[1]["total"],0)
        self.assertEqual(self.request(self.ta,"/v1/photos?view=months&group=2024-05&q=2023")[1]["total"],0)
        for url in ("/v1/groups?view=albums","/v1/groups?view=people","/v1/groups?view=smart",
                    "/v1/map","/v1/video/"+str(item["id"]),"/v1/photos?view=videos",
                    "/v1/photos?view=people&group=abc","/v1/photos?view=albums&group=abc",
                    "/v1/photos?view=map&group=0:0","/v1/photos?view=smart&group=abc"):
            self.assertEqual(self.request(self.ta,url)[0],404,url)

    def test_rotation_disable_and_restart(self):
        self.assertEqual(self.request(self.ta)[0], 200)
        new = self.server.pair(self.a)
        self.assertTrue(new.startswith("FAM1|127.0.0.1|"))
        updated = new.split("|")[-1]
        self.assertEqual(self.request(self.ta)[0], 401)
        self.assertEqual(self.request(updated)[0], 200)
        self.server.set_enabled(self.a, False)
        with self.assertRaises(ValueError):
            self.server.pair(self.a)
        self.assertEqual(self.request(updated)[0], 401)
        self.assertEqual(self.request(self.tb, "/v1/backup", photo())[0], 201)
        self.server.stop()
        self.server = FamilyServer(self.data, self.backup)
        self.assertFalse(self.server.accounts()[0]["enabled"])
        self.server.set_enabled(self.a, True)
        self.server.start("127.0.0.1", 0)
        self.port = self.server._server.server_address[1]
        self.assertEqual(self.request(updated)[0], 401)
        self.assertEqual(self.request(self.tb, "/v1/photos")[1]["total"], 1)
        saved = (self.data / "family-v1" / "accounts.sqlite3").read_bytes()
        self.assertFalse(self.tb.encode("ascii") in saved)
        self.assertFalse(b"BEGIN PRIVATE KEY" in saved)

    def test_quota_disk_limit_dedup_and_input_validation(self):
        data = photo()
        with patch("family_server._RESERVE", 2**63):
            self.assertEqual(self.request(self.ta, "/v1/backup", data)[0], 507)
        with patch("family_server._GB", len(data)):
            with ThreadPoolExecutor(3) as pool:
                statuses = sorted(pool.map(lambda _: self.request(self.ta, "/v1/backup", data)[0], range(3)))
            self.assertEqual(statuses, [200, 200, 201])
            self.assertEqual(self.request(self.ta, "/v1/backup", photo("red"))[0], 507)
        self.assertEqual(self.request(self.ta, "/v1/backup", data, "../escape.jpg")[0], 400)
        self.assertEqual(self.request(self.ta, "/v1/backup", b"broken")[0], 415)
        self.assertEqual(len(list(self.backup.rglob("*.jpg"))), 1)
        self.assertEqual(list(self.backup.rglob("*.part")), [])
        self.assertEqual(self.server.accounts()[0]["count"], 1)

    def test_rejected_config(self):
        self.server.stop()
        for name, quota in [("", 1), ("成员甲", 1), ("x", 0), ("x", -1), ("x", True)]:
            with self.assertRaises(ValueError):
                self.server.create(name, quota)
        for host in ("0.0.0.0", "192.0.2.1", "100.63.0.1", "100.128.0.1", "::1"):
            with self.assertRaises(ValueError):
                self.server.start(host)


if __name__ == "__main__":
    unittest.main()
