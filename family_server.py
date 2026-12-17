"""Private VPN backups. Family credentials never resolve to the desktop catalog."""
from contextlib import contextmanager
import ctypes as C
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from io import BytesIO
import ipaddress
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
from tempfile import TemporaryDirectory
import threading

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from PIL import Image, ImageOps

from catalog import _capture_time
from phone_views import grouped
from phone_server import (_DIGEST, _FORMATS, _Handler, _Reject, _Session,
                          _check_path, _format, _private, _read_file, _sha)


_VPN = ipaddress.ip_network("100.64.0.0/10")
_GB = 1024 ** 3
_RESERVE = 256 * 1024 ** 2
_ACCOUNT = re.compile("[0-9a-f]{32}")


def _dpapi(data, *, decrypt=False):
    """Wrap the TLS key password for this Windows user only, without UI."""
    if os.name != "nt":
        raise OSError("家庭备份需要 Windows 凭据保护")

    class Blob(C.Structure):
        _fields_ = [("size", C.c_uint32), ("ptr", C.c_void_p)]

    api = C.WinDLL("crypt32", use_last_error=True)
    crypt = api.CryptUnprotectData if decrypt else api.CryptProtectData
    crypt.argtypes = [C.POINTER(Blob), C.c_void_p, C.c_void_p, C.c_void_p,
                      C.c_void_p, C.c_uint32, C.POINTER(Blob)]
    raw = C.create_string_buffer(data)
    source, dest = Blob(len(data), C.addressof(raw)), Blob()
    if not crypt(C.byref(source), None, None, None, None, 1, C.byref(dest)):
        raise OSError("无法解锁家庭服务证书，请使用创建证书的 Windows 账户")
    try:
        return C.string_at(dest.ptr, dest.size)
    finally:
        C.memset(dest.ptr, 0, dest.size)
        C.windll.kernel32.LocalFree(C.c_void_p(dest.ptr))


def _tls(db, folder, ip):
    saved = db.execute("SELECT chain,secret FROM tls WHERE ip=?", (str(ip),)).fetchone()
    if saved:
        chain, secret = saved
        password = _dpapi(secret, decrypt=True)
        cert = x509.load_pem_x509_certificate(chain)
    else:
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "FamilyAlbum VPN")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=3650))
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip)]), critical=False)
                .sign(key, hashes.SHA256()))
        password = secrets.token_hex(32).encode("ascii")
        chain = cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(password))
        db.execute("INSERT INTO tls VALUES(?,?,?)", (str(ip), chain, _dpapi(password)))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    with TemporaryDirectory(dir=folder) as temp:
        pem = Path(temp) / "session.pem"
        pem.write_bytes(chain)
        context.load_cert_chain(pem, password=password)
    return context, cert.fingerprint(hashes.SHA256()).hex()


def _directory(path):
    _check_path(path, creating=True)
    path.mkdir(parents=True, exist_ok=True)
    _check_path(path)


@contextmanager
def _database(path, mode="rw"):
    _check_path(path, creating=(mode == "rwc"))
    if path.exists() and path.stat().st_nlink != 1:
        raise ValueError("账户数据库不支持硬链接")
    db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=4)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        with db:
            yield db
    finally:
        db.close()


class FamilyServer:
    def __init__(self, data_dir: Path, backup_dir: Path):
        data, backup = Path(data_dir).absolute(), Path(backup_dir).absolute()
        if data.is_relative_to(backup) or backup.is_relative_to(data):
            raise ValueError("家庭备份与相册数据目录须分开")
        self.data_dir, self.backup_dir = data / "family-v1", backup
        self._lock = threading.RLock()
        self._server = None
        self._db_path = self.data_dir / "accounts.sqlite3"
        _directory(self.data_dir)
        with _database(self._db_path, "rwc") as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS members(
                    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    enabled INTEGER NOT NULL DEFAULT 1, quota_gb INTEGER NOT NULL,
                    token_hash BLOB UNIQUE
                );
                CREATE TABLE IF NOT EXISTS tls(
                    ip TEXT PRIMARY KEY, chain BLOB NOT NULL, secret BLOB NOT NULL
                );
            """)

    def _paths(self, member):
        if not isinstance(member, str) or not _ACCOUNT.fullmatch(member):
            raise ValueError("成员编号无效")
        return self.data_dir / member / "index.sqlite3", self.backup_dir / member

    @contextmanager
    def _index(self, member, mode="ro"):
        index, folder = self._paths(member)
        with _database(index, mode) as db:
            if mode == "rwc":
                db.executescript("""
                    CREATE TABLE space(owner TEXT PRIMARY KEY, location TEXT NOT NULL);
                    CREATE TABLE photos(
                        id INTEGER PRIMARY KEY, name TEXT NOT NULL, taken TEXT NOT NULL,
                        size INTEGER NOT NULL, sha256 TEXT UNIQUE NOT NULL,
                        ext TEXT NOT NULL, thumb BLOB NOT NULL
                    );
                    CREATE INDEX by_time ON photos(taken DESC, id DESC);
                """)
                db.execute("INSERT INTO space VALUES(?,?)", (member, str(folder)))
            owner = db.execute("SELECT owner,location FROM space").fetchone()
            if not owner or owner[0] != member or Path(owner[1]) != folder:
                raise ValueError("成员空间与记录不符，请检查备份目录")
            yield db

    def accounts(self) -> list[dict]:
        with self._lock, _database(self._db_path, "ro") as db:
            result = []
            for row in db.execute("SELECT id,name,enabled,quota_gb FROM members ORDER BY rowid"):
                with self._index(row["id"]) as index:
                    size, count = index.execute("SELECT coalesce(sum(size),0),count(*) FROM photos").fetchone()
                result.append(dict(row, enabled=bool(row["enabled"]), used=size, count=count))
            return result

    def create(self, name, quota_gb) -> str:
        if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 32
                or not name.strip().isprintable()):
            raise ValueError("成员名称需为 1 至 32 个可显示字符")
        if type(quota_gb) is not int or not 1 <= quota_gb <= 100000:
            raise ValueError("空间须为 1 至 100000 GB 的整数")
        member = secrets.token_hex(16)
        index, folder = self._paths(member)
        with self._lock, _database(self._db_path) as db:
            try:
                db.execute("INSERT INTO members(id,name,quota_gb) VALUES(?,?,?)",
                           (member, name.strip(), quota_gb))
            except sqlite3.IntegrityError:
                raise ValueError("成员名称已存在") from None
            for parent in (folder.parent, index.parent.parent):
                _directory(parent)
            folder.mkdir()
            index.parent.mkdir()
            with self._index(member, "rwc"):
                pass
        return member

    def set_enabled(self, id, enabled):
        if type(enabled) is not bool:
            raise ValueError("成员启用状态无效")
        with self._lock:
            with _database(self._db_path) as db:
                if not db.execute("""
                    UPDATE members SET enabled=?, token_hash=CASE WHEN ? THEN token_hash END WHERE id=?
                """, (enabled, enabled, id)).rowcount:
                    raise ValueError("未找到成员")
            if not enabled and self._server:
                self._server.revoke(id)

    def pair(self, id) -> str:
        with self._lock:
            if not self._server:
                raise ValueError("请先开启家庭服务")
            token = secrets.token_hex(32)
            digest = hashlib.sha256(token.encode("ascii")).digest()
            with _database(self._db_path) as db:
                if not db.execute("UPDATE members SET token_hash=? WHERE id=? AND enabled=1",
                                  (digest, id)).rowcount:
                    raise ValueError("成员不存在或已停用")
            self._server.revoke(id)
            port = self._server.server_address[1]
            return f"FAM1|{self.ip}|{port}|{self._fingerprint}|{token}"

    def _member(self, digest):
        with _database(self._db_path, "ro") as db:
            row = db.execute("SELECT id,quota_gb,token_hash FROM members "
                             "WHERE enabled=1 AND token_hash=?", (digest,)).fetchone()
        if not row or not hmac.compare_digest(row["token_hash"], digest):
            raise _Reject(401, "配对已失效，请重新配对")
        return row

    def start(self, address: str, port: int = 48630):
        ip = ipaddress.IPv4Address(address)
        if not (ip in _VPN or _private(ip) or ip.is_loopback):
            raise ValueError("仅可绑定私有 VPN 或局域网 IPv4 地址")
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("端口无效")
        with self._lock:
            if self._server:
                if (ip, port) != (self.ip, self.port):
                    raise ValueError("请先停止家庭服务，再切换地址")
                return
            _directory(self.backup_dir)
            self.ip, self.port = ip, port
            with _database(self._db_path) as db:
                context, self._fingerprint = _tls(db, self.data_dir, ip)
            server = _FamilySession(self, context)
            try:
                threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
            except Exception:
                server.server_close()
                raise
            self._server = server

    def stop(self):
        with self._lock:
            if self._server:
                self._server.halt()
                self._server = None


class _FamilyHandler(_Handler):
    """Each request gets its identity exclusively from a valid family token."""
    views = ("all", "months")

    def _db(self):
        # No family route can fall back to the personal database, including future routes.
        raise _Reject(404, "家庭空间没有个人图库权限")

    def _authorize(self, auth):
        if not re.fullmatch(rb"Bearer [0-9a-f]{64}", auth):
            raise _Reject(401, "请重新配对")
        self.owner = self.server.owner
        self.digest = hashlib.sha256(auth[7:]).digest()
        with self.owner._lock:
            if self.server.stopped.is_set():
                raise _Reject(503, "服务已停止")
            self.member = self.owner._member(self.digest)["id"]
            self.server.clients[self.connection] = self.member

    def _groups(self, view):
        if view != "months":
            raise _Reject(404, "不支持该分组")
        with self.owner._index(self.member) as db:
            rows = db.execute("SELECT id,substr(taken,1,7) FROM photos ORDER BY taken DESC,id DESC")
            items = list(grouped(rows).values())
        self._json(200, {"items": items})

    def _photos(self, query):
        view, group, offset, limit, prefix, term = self._page(query)
        if term:
            return self._json(200, {"total": 0, "items": []})
        filters, params = " WHERE taken LIKE ?", [prefix+"%"]
        if view == "months":
            filters += " AND substr(taken,1,7)=?"
            params.append(group)
        with self.owner._index(self.member) as db:
            db.execute("BEGIN")
            total = db.execute("SELECT count(*) FROM photos" + filters, params).fetchone()[0]
            rows = db.execute("SELECT id,name,taken,size FROM photos" + filters +
                              " ORDER BY taken DESC,id DESC LIMIT ? OFFSET ?", [*params,limit,offset])
            items = [dict(row, kind="photo") for row in rows]
        self._json(200, {"total": total, "items": items})

    def _download(self, kind, photo_id):
        if kind not in ("thumb", "photo"):
            raise _Reject(404, "家庭空间只支持照片")
        with self.owner._index(self.member) as db:
            row = db.execute("SELECT sha256,ext,size,thumb FROM photos WHERE id=?", (photo_id,)).fetchone()
        if (not row or not _DIGEST.fullmatch(row["sha256"]) or
                row["ext"] not in {exts[0] for exts in _FORMATS.values()}):
            raise _Reject(404, "没有这张照片")
        if kind == "thumb":
            self._headers(200, "image/jpeg", len(row["thumb"]))
            return self.wfile.write(row["thumb"])
        _, folder = self.owner._paths(self.member)
        with _read_file(folder / (row["sha256"] + row["ext"])) as (file, info):
            if info.st_size != row["size"] or _sha(file) != row["sha256"]:
                raise _Reject(409, "备份已变更，请在电脑上检查")
            file.seek(0)
            fmt = _format(file, row["ext"])
            file.seek(0)
            self._headers(200, Image.MIME.get(fmt, "application/octet-stream"), info.st_size)
            while not self.server.stopped.is_set() and (chunk := file.read(128 * 1024)):
                self.wfile.write(chunk)

    def _upload_folder(self, size):
        _, folder = self.owner._paths(self.member)
        _check_path(folder)
        with self.owner._lock:
            pending = sum(self.server.reserved.values())
            if (shutil.disk_usage(folder).free < _RESERVE + size + pending or
                    shutil.disk_usage(self.owner.data_dir).free < _RESERVE + 1024 ** 2):
                raise _Reject(507, "电脑磁盘剩余空间不足")
            self.server.reserved[self.connection] = size
        return folder

    def _store(self, temporary, sha, fmt, name):
        size = temporary.stat().st_size
        with self.server.decoder, _read_file(temporary) as (file, _), Image.open(file) as image:
            taken, _ = _capture_time(image.getexif(), temporary.stat().st_mtime)
            image.draft("RGB", (512, 512))
            image.thumbnail((384, 384), Image.Resampling.LANCZOS)
            thumb = BytesIO()
            ImageOps.exif_transpose(image).convert("RGB").save(thumb, "JPEG", quality=84)
        with self.owner._lock:
            # Authorization, quota check, publication and indexing are serialized.
            if self.server.stopped.is_set():
                raise _Reject(503, "服务已停止")
            account = self.owner._member(self.digest)
            if account["id"] != self.member:
                raise _Reject(401, "配对已失效")
            with self.owner._index(self.member, "rw") as db:
                db.execute("BEGIN IMMEDIATE")
                present = db.execute("SELECT 1 FROM photos WHERE sha256=?", (sha,)).fetchone()
                if not present:
                    used = db.execute("SELECT coalesce(sum(size),0) FROM photos").fetchone()[0]
                    if used + size > account["quota_gb"] * _GB:
                        raise _Reject(507, "成员备份空间已满")
                    if min(shutil.disk_usage(p).free for p in (temporary.parent, self.owner.data_dir)) < _RESERVE:
                        raise _Reject(507, "电脑磁盘剩余空间不足")
                    photo_id = secrets.randbelow(2**31 - 1) + 1
                    while db.execute("SELECT 1 FROM photos WHERE id=?", (photo_id,)).fetchone():
                        photo_id = secrets.randbelow(2**31 - 1) + 1
                    db.execute("INSERT INTO photos VALUES(?,?,?,?,?,?,?)",
                               (photo_id, name, taken, size, sha, _FORMATS[fmt][0], thumb.getvalue()))
                # Atomic no-overwrite publication. A retry after a crash can recover
                # an unindexed file only if its full digest matches the new upload.
                return super()._store(temporary, sha, fmt, name)


class _FamilySession(_Session):
    handler = _FamilyHandler

    def __init__(self, owner, context):
        self.owner = owner
        self.clients = {}
        self.reserved = {}
        super().__init__(owner, context, "")

    def verify_request(self, request, client_address):
        peer = ipaddress.IPv4Address(client_address[0])
        if self.loopback:
            return peer.is_loopback
        return peer in _VPN if self.owner.ip in _VPN else _private(peer)

    def finish_request(self, request, client_address):
        try:
            super().finish_request(request, client_address)
        finally:
            with self.owner._lock:
                self.clients.pop(request, None)
                self.reserved.pop(request, None)

    def revoke(self, member):
        for tls, account in list(self.clients.items()):
            if account == member:
                try:
                    tls.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                tls.close()
