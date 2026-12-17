"""Private, explicitly started HTTPS session for the paired phone."""
from collections import deque
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
from socketserver import TCPServer
import sqlite3
import ssl
import stat
from tempfile import NamedTemporaryFile, TemporaryDirectory
import threading
import time
from urllib.parse import parse_qsl, unquote_plus, urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from PIL import Image

from catalog import SUPPORTED_EXTENSIONS, VIDEO_EXTENSIONS, _FAMILY_ROOTS, _SYSTEM_DIRS
import phone_views
from phone_search import PersonalSearch, SearchBusy


MAX_UPLOAD = 64 * 1024 * 1024
MAX_PIXELS = 50_000_000
_PRIVATE = tuple(ipaddress.ip_network(net) for net in
                 ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_FORMATS = {
    "JPEG": (".jpg", ".jpeg", ".jpe", ".jfif"),
    "PNG": (".png",), "WEBP": (".webp",), "GIF": (".gif",),
    "HEIF": (".heic", ".heif", ".hif"), "AVIF": (".avif",),
    "BMP": (".bmp",), "TIFF": (".tif", ".tiff"),
}
_DIGEST = re.compile(r"[0-9a-f]{64}")
_VIDEO_TYPES = {
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".m4v": "video/mp4",
    ".avi": "video/x-msvideo", ".mkv": "video/x-matroska", ".3gp": "video/3gpp",
    ".webm": "video/webm", ".mts": "video/mp2t", ".m2ts": "video/mp2t",
    ".mpg": "video/mpeg", ".mpeg": "video/mpeg", ".wmv": "video/x-ms-wmv", ".flv": "video/x-flv",
}


class _Reject(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def _private(ip):
    return any(ip in network for network in _PRIVATE)


def _tls_context(data_dir, ip):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "FamilyAlbum")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip)]), critical=False)
            .sign(key, hashes.SHA256()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    # ssl.load_cert_chain takes paths. Encrypt the short-lived key even on disk.
    password = secrets.token_bytes(32).hex().encode()
    with TemporaryDirectory(dir=data_dir) as tmp:
        chain = Path(tmp) / "session.pem"
        chain.write_bytes(cert.public_bytes(serialization.Encoding.PEM) +
                          key.private_bytes(serialization.Encoding.PEM,
                                            serialization.PrivateFormat.PKCS8,
                                            serialization.BestAvailableEncryption(password)))
        ctx.load_cert_chain(chain, password=password)
    return ctx, cert.fingerprint(hashes.SHA256()).hex()


def _check_path(path, *, creating=False):
    """Reject device names, alternate streams, links and offline placeholders."""
    if (not path.is_absolute() or ".." in path.parts or
            (os.name == "nt" and not re.fullmatch("[A-Za-z]:", path.drive))):
        raise _Reject(404, "文件不可用")
    current = Path(path.anchor)
    if os.name == "nt":
        import ctypes
        # Reject mapped network drives before examining any file on the volume.
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 5, 6):
            raise _Reject(404, "仅支持本地磁盘")
    for part in path.parts[1:]:
        if ":" in part or part.endswith((" ", ".")) or Path(part).is_reserved():
            raise _Reject(404, "文件不可用")
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            if creating:
                continue
            raise
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) &
                (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE)):
            raise _Reject(404, "文件不可用")


def _open_stream(path):
    """For a video request hold read sharing only, preventing replacement while streaming."""
    if os.name != "nt":
        return path.open("rb")
    import ctypes
    from ctypes import wintypes
    import msvcrt
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    handle = create(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise _Reject(409, "视频正被占用或已变更")
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        raise
    return os.fdopen(fd, "rb")


@contextmanager
def _read_file(path, *, stream=False):
    _check_path(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise _Reject(404, "文件不可用")
    with (_open_stream(path) if stream else path.open("rb")) as file:
        opened = os.fstat(file.fileno())
        if not os.path.samestat(before, opened) or not os.path.samestat(opened, path.lstat()):
            raise _Reject(409, "文件已变更")
        _check_path(path)
        yield file, opened


def _format(file, suffix, *, upload=False):
    try:
        with Image.open(file, formats=list(_FORMATS)) as image:
            fmt = image.format
            if suffix not in _FORMATS.get(fmt, ()):
                raise _Reject(415, "图片格式与扩展名不符")
            if upload:
                if image.width * image.height > MAX_PIXELS:
                    raise _Reject(413, "图片像素超出限制")
                image.verify()
        file.seek(0)
        if upload:
            with Image.open(file, formats=[fmt]) as image:
                image.load()
        return fmt
    except _Reject:
        raise
    except Exception:
        raise _Reject(415, "无法读取图片") from None


def _sha(file):
    file.seek(0)
    return hashlib.file_digest(file, "sha256").hexdigest()


class _Handler(BaseHTTPRequestHandler):
    # One operation per connection. Never log a request, its URL or credentials.
    protocol_version = "HTTP/1.1"
    views = phone_views.PERSONAL_VIEWS

    def log_message(self, *args):
        pass

    def handle_expect_100(self):
        # Defer 100 Continue until authentication and upload checks are complete.
        return True

    def send_error(self, code, message=None, explain=None):
        self._json(code, {"error": "请求格式或方法不受支持"})

    def _headers(self, status, content_type, size, extra=()):
        self.close_connection = True
        self._sent = True
        self.send_response_only(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()

    def _json(self, status, payload):
        if getattr(self, "_sent", False):
            return
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)
        if status >= 400 and getattr(self, "command", None) == "POST":
            # A client can already be sending its body when a header is rejected.
            # Avoid a TCP reset discarding our response, without waiting for a full upload.
            self.connection.settimeout(0.15)
            try:
                for _ in range(8):
                    if not self.rfile.read1(128 * 1024):
                        break
            except OSError:
                pass

    def _single(self, key, default=None):
        values = self.headers.get_all(key, [])
        if len(values) > 1:
            raise _Reject(400, "请求头重复")
        return values[0] if values else default

    def _authorize(self, auth):
        if not hmac.compare_digest(auth, self.server.auth) or self.server.stopped.is_set():
            raise _Reject(401, "请重新配对")

    def _dispatch(self):
        self.close_connection = True
        try:
            if not self.server.allow_request():
                raise _Reject(429, "请求过于频繁，请稍后重试")
            auth = self._single("Authorization", "").encode("latin-1")
            self._authorize(auth)
            if "Transfer-Encoding" in self.headers:
                raise _Reject(400, "不支持分块传输")
            if not self.path.startswith("/") or len(self.path) > 4096 or re.search(r"%(?![0-9a-fA-F]{2})", self.path):
                raise _Reject(400, "请求路径无效")
            url = urlsplit(self.path)
            if url.netloc or url.fragment or url.scheme:
                raise _Reject(400, "请求路径无效")
            if self.command == "POST":
                if self.path == "/v1/backup":
                    return self._backup()
            elif self.path == "/v1/status":
                info = {"name": "拾光相册", "version": 1, "views": self.views}
                if self.server.personal_search is not None and self._single("X-Shiguang-Search") == "1":
                    info["naturalSearch"] = 1
                return self._json(200, info)
            elif url.path == "/v1/groups":
                pairs = parse_qsl(url.query, strict_parsing=True, keep_blank_values=True, max_num_fields=1)
                if not pairs or pairs[0][0] != "view" or pairs[0][1] not in phone_views.GROUPS:
                    raise _Reject(400, "分组参数无效")
                view = pairs[0][1]
                if view not in self.views:
                    raise _Reject(404, "不支持该分组")
                return self._groups(view)
            elif self.path == "/v1/map" and "map" in self.views:
                return self._map()
            elif url.path == "/v1/photos":
                return self._photos(url.query)
            elif match := re.fullmatch(r"/v1/(thumb|photo|video)/([1-9][0-9]{0,18})", self.path):
                if match[1] == "video" and "videos" not in self.views:
                    raise _Reject(404, "不支持视频")
                return self._download(match[1], int(match[2]))
            raise _Reject(404, "请求路径不存在")
        except _Reject as exc:
            self._json(exc.status, {"error": exc.message})
        except (TimeoutError, ConnectionError):
            self._json(408, {"error": "连接已超时"})
        except FileNotFoundError:
            self._json(404, {"error": "文件不存在"})
        except (ValueError, OverflowError):
            self._json(400, {"error": "参数无效"})
        except Exception:
            self._json(503, {"error": "相册暂时不可用"})

    do_GET = do_POST = _dispatch

    def _db(self):
        path = self.server.data_dir / "catalog.sqlite3"
        _check_path(path)
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        return db

    def _groups(self, view):
        with closing(self._db()) as db:
            db.execute("BEGIN")
            items = phone_views.groups(db, view, auto=self._single("X-Shiguang-Search") == "1")
        self._json(200, {"items": items})

    def _map(self):
        with closing(self._db()) as db:
            db.execute("BEGIN")
            items = phone_views.points(db)
        self._json(200, {"items": items})

    def _page(self, query, *, original=False):
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True, max_num_fields=5, errors="strict")
        args = dict(pairs)
        if len(args)!=len(pairs):
            raise _Reject(400, "分页参数重复")
        view = args.pop("view", "all")
        group = args.pop("group", "")
        if view not in self.views:
            raise _Reject(404, "不支持该视图")
        if (len(group) > 320 or bool(group) != (view not in ("all", "videos")) or
                (view == "months" and not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", group))):
            raise _Reject(400, "分组参数无效")
        raw = term = args.pop("q","").strip()
        if (len(term)>80 or set(args) - {"offset", "limit"} or
                any(not re.fullmatch("[0-9]{1,9}", v) for v in args.values())):
            raise _Reject(400, "分页参数无效")
        offset, limit = int(args.get("offset", 0)), int(args.get("limit", 40))
        if not 1 <= limit <= 100:
            raise _Reject(400, "每页应为 1 至 100 张")
        match=re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)(?:\s*(?:年|[./-])\s*(\d{1,2})(?:\s*(?:月|[./-])\s*(\d{1,2})[号日]?|月)?|年)?",term)
        prefix = ""
        if match:
            prefix = "-".join(f"{int(s):02d}" for s in match.groups() if s)
            term = (term[:match.start()] + " " + term[match.end():]).strip()
        args = (view, group, offset, limit, prefix, term.removesuffix("的照片").rstrip(" 在"))
        return (args, raw) if original else args

    def _photos(self, query):
        args, raw = self._page(query, original=True)
        view, group, offset, limit, prefix, term = args
        # Older clients have no UI to distinguish a possible face match from a tag.
        capable = self.server.personal_search is not None and self._single("X-Shiguang-Search") == "1"
        natural = capable and view != "videos" and term
        with closing(self._db()) as db:
            db.execute("BEGIN")
            if not natural or phone_views.is_person(db, term):
                payload = phone_views.page(db, *args, auto=capable)
                if capable and (term or view == "people"):
                    payload["automatic"] = phone_views.automatic_page(db, payload, raw, view, group)
            else:
                payload = None
        if payload is None:
            try:
                ranked, note, inferred = self.server.personal_search.run(raw, self._db)
            except SearchBusy:
                raise _Reject(429, "电脑正在搜索，请稍后再试")
            if self.server.stopped.is_set():
                return
            with closing(self._db()) as db:
                db.execute("BEGIN")
                payload = phone_views.page(db, view, group, offset, limit, "", "", ranked=ranked, auto=True)
                payload["automatic"] = phone_views.automatic_page(db, payload, raw, view, group)
            if ranked and not payload["total"]:
                note = "当前范围内没有匹配的照片，请换个范围或刷新后重试。"
            payload.update(note=note, inferred=bool(inferred and payload["total"]))
        self._json(200, payload)

    def _video(self, file, length, suffix):
        """One bounded byte range per authenticated request. Never decode the video."""
        header = self._single("Range")
        extra = [("Accept-Ranges", "bytes")]
        start, end = 0, length - 1
        if header is not None:
            match = re.fullmatch(r"bytes=([0-9]{0,19})-([0-9]{0,19})", header.strip(), re.I)
            if match and match[1]:
                start = int(match[1])
                if match[2]:
                    end = min(end, int(match[2]))
            elif match and match[2]:
                start = max(0, length - int(match[2]))
            else:
                start = length
            if start > end:
                extra.append(("Content-Range", f"bytes */{length}"))
                return self._headers(416, "application/octet-stream", 0, extra)
            extra.append(("Content-Range", f"bytes {start}-{end}/{length}"))
        remaining = end - start + 1
        file.seek(start)
        self._headers(206 if header is not None else 200, _VIDEO_TYPES[suffix], remaining, extra)
        while remaining and not self.server.stopped.is_set():
            block = file.read(min(remaining, 128 * 1024))
            if not block:
                break
            self.wfile.write(block)
            remaining -= len(block)

    def _download(self, kind, photo_id):
        with closing(self._db()) as db:
            db.execute("BEGIN")
            row = db.execute("""
                SELECT p.path, p.root, p.sha256, p.size, p.mtime_ns, p.kind FROM photos p
                JOIN sources s ON s.root=p.root WHERE p.id=? AND
            """ + phone_views.visible(db), (photo_id,)).fetchone()
        if (not row or not _DIGEST.fullmatch(row["sha256"])
                or kind not in ("thumb", row["kind"])):
            raise _Reject(404, "找不到该文件")
        path, root = Path(row["path"]), Path(row["root"])
        suffix = path.suffix.lower()
        video = row["kind"] == "video"
        if (suffix not in (VIDEO_EXTENSIONS if video else SUPPORTED_EXTENSIONS)
                or not path.is_relative_to(root) or path.is_relative_to(self.server.data_dir)
                or any(path.is_relative_to(private) for private in _FAMILY_ROOTS)
                or any(part.casefold() in _SYSTEM_DIRS for part in path.parts)):
            raise _Reject(404, "文件路径无效")
        _check_path(path)
        info = path.lstat()
        expected = (row["size"], row["mtime_ns"])
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                (info.st_size, info.st_mtime_ns) != expected):
            raise _Reject(409, "文件已变更，请重新扫描")
        if video:
            # The catalog indexes only the local path, size and mtime of a video.
            key = f"video:{path}:{info.st_size}:{info.st_mtime_ns}"
            if hashlib.sha256(key.encode("utf8", "surrogatepass")).hexdigest() != row["sha256"]:
                raise _Reject(409, "视频索引不匹配")
        if kind == "thumb":
            path = self.server.data_dir / "thumbs" / (row["sha256"] + ".jpg")
            suffix = ".jpg"
        with _read_file(path, stream=kind == "video") as (file, opened):
            if kind == "video":
                if (not os.path.samestat(info, opened) or
                        (opened.st_size, opened.st_mtime_ns) != expected):
                    raise _Reject(409, "视频已变更，请重新扫描")
                return self._video(file, opened.st_size, suffix)
            fmt = _format(file, suffix)
            if kind == "photo" and _sha(file) != row["sha256"]:
                raise _Reject(409, "照片已变更，请重新扫描")
            file.seek(0)
            self._headers(200, Image.MIME.get(fmt, "application/octet-stream"), opened.st_size)
            while not self.server.stopped.is_set() and (block := file.read(128 * 1024)):
                self.wfile.write(block)

    def _backup(self):
        length = self._single("Content-Length")
        if length is None:
            raise _Reject(411, "请提供图片大小")
        if not re.fullmatch("[0-9]{1,12}", length) or int(length) == 0:
            raise _Reject(400, "图片大小无效")
        size = int(length)
        if size > MAX_UPLOAD:
            raise _Reject(413, "每张照片最大 64 MiB")
        expected = self._single("X-SHA256")
        if expected is not None and not _DIGEST.fullmatch(expected.lower()):
            raise _Reject(400, "摘要格式无效")
        raw = self._single("X-File-Name", "")
        if not raw.isascii() or len(raw) > 2048 or re.search(r"%(?![0-9a-fA-F]{2})", raw):
            raise _Reject(400, "文件名编码无效")
        name = unquote_plus(raw, errors="strict")
        if not 1 <= len(name) <= 255 or re.search(r'[\\/:*?"<>|\x00-\x1f]', name):
            raise _Reject(400, "文件名无效")
        suffix = Path(name).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            raise _Reject(415, "仅支持照片备份")
        folder = self._upload_folder(size)
        _check_path(folder)
        if self._single("Expect", "").lower() == "100-continue":
            self.send_response_only(100)
            self.end_headers()
        digest = hashlib.sha256()
        deadline = time.monotonic() + 180
        tmp = NamedTemporaryFile(dir=folder, prefix=".upload-", suffix=".part", delete=False)
        temporary = Path(tmp.name)
        try:
            with tmp as file:
                while size:
                    if self.server.stopped.is_set() or time.monotonic() > deadline:
                        raise _Reject(408, "上传已超时")
                    block = self.rfile.read1(min(size, 128 * 1024))
                    if not block:
                        raise _Reject(400, "图片数据不完整")
                    file.write(block)
                    digest.update(block)
                    size -= len(block)
                sha = digest.hexdigest()
                if expected is not None and not hmac.compare_digest(expected.lower(), sha):
                    raise _Reject(422, "图片摘要不匹配")
                file.flush()
                os.fsync(file.fileno())
                file.seek(0)
                with self.server.decoder:
                    fmt = _format(file, suffix, upload=True)
            duplicate = self._store(temporary, sha, fmt, name)
        finally:
            temporary.unlink(missing_ok=True)
        self._json(200 if duplicate else 201, {"duplicate": duplicate, "sha256": sha})

    def _upload_folder(self, size):
        return self.server.backup_dir

    def _store(self, temporary, sha, fmt, name):
        target = temporary.parent / (sha + _FORMATS[fmt][0])
        _check_path(temporary.parent)
        try:
            with self.server.guard:
                if self.server.stopped.is_set():
                    raise _Reject(503, "服务已停止")
                # Windows rename and POSIX link both fail if the target already exists.
                if os.name == "nt":
                    temporary.rename(target)
                else:
                    os.link(temporary, target)
            return False
        except FileExistsError:
            with _read_file(target) as (old, _):
                if _sha(old) != sha:
                    raise _Reject(409, "已有备份校验不一致，已保留原文件")
            return True


class _Session(ThreadingHTTPServer):
    handler = _Handler
    allow_reuse_address = False
    request_queue_size = 12

    def __init__(self, owner, context, token):
        self.data_dir, self.backup_dir = owner.data_dir, owner.backup_dir
        self.context = context
        self.auth = ("Bearer " + token).encode("ascii")
        self.loopback = owner.ip.is_loopback
        self.stopped = threading.Event()
        self.guard = threading.Lock()
        self.decoder = threading.Lock()
        self.personal_search = PersonalSearch(self.data_dir) if self.handler is _Handler else None
        self.slots = threading.BoundedSemaphore(8)
        self.active = set()
        self.recent = deque()
        super().__init__((str(owner.ip), owner.port), self.handler)

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        TCPServer.server_bind(self)

    def verify_request(self, request, client_address):
        ip = ipaddress.IPv4Address(client_address[0])
        return ip.is_loopback if self.loopback else _private(ip)

    def allow_request(self):
        with self.guard:
            now = time.monotonic()
            while self.recent and self.recent[0] <= now - 10:
                self.recent.popleft()
            if len(self.recent) >= 300:
                return False
            self.recent.append(now)
            return True

    def process_request(self, request, client_address):
        if self.stopped.is_set() or not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(15)
            with self.context.wrap_socket(request, server_side=True, do_handshake_on_connect=False) as tls:
                with self.guard:
                    if self.stopped.is_set():
                        return
                    self.active.add(tls)
                try:
                    tls.do_handshake()
                    self.finish_request(tls, client_address)
                finally:
                    with self.guard:
                        self.active.discard(tls)
        except (OSError, ValueError):
            pass
        finally:
            request.close()
            self.slots.release()

    def handle_error(self, request, client_address):
        pass

    def halt(self):
        with self.guard:
            self.stopped.set()
            self.auth = b""
            active = list(self.active)
        for tls in active:
            try:
                tls.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            tls.close()
        self.shutdown()
        self.server_close()


class PhoneServer:
    def __init__(self, data_dir: Path, backup_dir: Path, address: str, port: int = 48629):
        self.ip = ipaddress.IPv4Address(address)
        if not (_private(self.ip) or self.ip.is_loopback):
            raise ValueError("请选择家庭局域网的 IPv4 地址")
        if not 0 <= port <= 65535:
            raise ValueError("端口无效")
        self.data_dir, self.backup_dir = Path(data_dir).absolute(), Path(backup_dir).absolute()
        if self.data_dir.is_relative_to(self.backup_dir) or self.backup_dir.is_relative_to(self.data_dir):
            raise ValueError("手机备份文件夹与相册数据目录须分开")
        self.port = port
        self._lock = threading.Lock()
        self._pairing = ""
        self._server = None

    @property
    def pairing(self):
        with self._lock:
            return self._pairing

    def start(self):
        with self._lock:
            if self._server is not None:
                return
            for folder in (self.data_dir, self.backup_dir):
                _check_path(folder, creating=True)
                folder.mkdir(parents=True, exist_ok=True)
                _check_path(folder)
            context, fingerprint = _tls_context(self.data_dir, self.ip)
            token = secrets.token_hex(32)
            server = _Session(self, context, token)
            try:
                threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
            except Exception:
                server.server_close()
                raise
            self._server = server
            self._pairing = f"FA1|{self.ip}|{server.server_address[1]}|{fingerprint}|{token}"

    def stop(self):
        with self._lock:
            self._pairing = ""
            if self._server is not None:
                self._server.halt()
                self._server = None
