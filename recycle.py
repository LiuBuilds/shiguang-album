"""Recycle one verified local photo through Windows Shell. No deletion fallback."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import ctypes as C
from ctypes.wintypes import BOOL, DWORD, ULONG
import os
from pathlib import Path
import stat
import sys
from uuid import UUID


_PTR = C.c_void_p
HRESULT = C.c_long
_SHELL_ITEM = UUID("43826d1e-e718-42ee-bc55-a1e261c37bfe").bytes_le
_OPERATION = UUID("3ad05575-8857-4850-9277-11b85bdb8e09").bytes_le
_IID_OPERATION = UUID("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8").bytes_le
_IID_SINK = UUID("04b0f1a7-9490-44bc-96e1-4296a31252e2").bytes_le
_UNKNOWN = UUID("00000000-0000-0000-c000-000000000046").bytes_le
_ABORT = -2147467260  # E_ABORT
_NO_INTERFACE = -2147467262
_RECYCLE = 0x80  # TSF_DELETE_RECYCLE_IF_POSSIBLE, not an FOF flag
_MOVE_BY_COPY = 0x400
_FLAGS = (
    0x00080000  # FOFX_RECYCLEONDELETE
    | 0x00100000  # FOFX_EARLYFAILURE
    | 0x0400  # FOF_NOERRORUI
    | 0x1000  # FOF_NORECURSION
    | 0x2000  # FOF_NO_CONNECTED_ELEMENTS
    | 0x0004  # FOF_SILENT
)


def _identity(path):
    if (not path.is_absolute() or len(path.drive) != 2 or not path.drive[0].isalpha()
            or path.drive[1] != ":" or not path.drive.isascii() or len(path.parts) < 2):
        raise ValueError("仅可回收本机固定磁盘上的照片")
    if C.windll.kernel32.GetDriveTypeW(path.anchor) != 3:  # DRIVE_FIXED
        raise ValueError("不支持网络磁盘、可移动磁盘或未知磁盘")
    current = Path(path.anchor)
    for part in path.parts[1:]:
        if (part in (".", "..") or any(ch in part for ch in ':*?"<>|') or
                part.endswith((" ", ".")) or Path(part).is_reserved() or
                part.casefold() in {"$recycle.bin", "recycler", "system volume information"}):
            raise ValueError("照片路径不安全")
        current /= part
        info = current.lstat()
        if info.st_file_attributes & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE):
            raise ValueError("不支持链接、重解析点或离线文件")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_ino:
        raise ValueError("仅可回收无硬链接的常规照片")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _ok(hr):
    if hr != 0:
        raise OSError(f"Windows 未确认回收操作（0x{hr & 0xffffffff:08X}）")


def _call(obj, slot, types=(), *args):
    """Invoke a Windows SDK COM vtable slot, including the IUnknown prefix."""
    table = C.cast(obj, C.POINTER(C.POINTER(_PTR)))[0]
    return C.WINFUNCTYPE(HRESULT, _PTR, *types)(table[slot])(obj, *args)


def _item_path(item):
    name = _PTR()
    _ok(_call(item, 5, (DWORD, C.POINTER(_PTR)), 0x80058000, C.byref(name)))  # SIGDN_FILESYSPATH
    if not name:
        raise ValueError("无法核对回收目标")
    try:
        return Path(C.wstring_at(name))
    finally:
        C.windll.ole32.CoTaskMemFree(name)


class _Sink:
    """Per-item IFileOperationProgressSink. Keep all callbacks alive until COM release."""

    def __init__(self, path, identity):
        self.path = path
        self.identity = identity
        self.refs = 1
        self.started = self.confirmed = self.rejected = False
        # The names and order below follow IFileOperationProgressSink in ShObjIdl_core.h.
        def cb(fn, *types, result=HRESULT):
            return C.WINFUNCTYPE(result, _PTR, *types)(fn)

        def reject(*args):
            self.rejected = True
            return _ABORT

        def ok(*args):
            return 0

        self.callbacks = (
            cb(self._query, _PTR, C.POINTER(_PTR)),
            cb(self._addref, result=ULONG), cb(self._release, result=ULONG),
            cb(ok), cb(ok, HRESULT),  # StartOperations, FinishOperations
            cb(reject, DWORD, _PTR, _PTR), cb(reject, DWORD, _PTR, _PTR, HRESULT, _PTR),
            cb(reject, DWORD, _PTR, _PTR, _PTR), cb(reject, DWORD, _PTR, _PTR, _PTR, HRESULT, _PTR),
            cb(reject, DWORD, _PTR, _PTR, _PTR), cb(reject, DWORD, _PTR, _PTR, _PTR, HRESULT, _PTR),
            cb(self._pre, DWORD, _PTR), cb(self._post, DWORD, _PTR, HRESULT, _PTR),
            cb(reject, DWORD, _PTR, _PTR), cb(reject, DWORD, _PTR, _PTR, _PTR, DWORD, HRESULT, _PTR),
            cb(ok, ULONG, ULONG), cb(ok), cb(ok), cb(ok),
        )
        self.table = (_PTR * len(self.callbacks))(*(C.cast(fn, _PTR) for fn in self.callbacks))
        self.instance = C.cast(self.table, _PTR)
        self.pointer = C.cast(C.pointer(self.instance), _PTR)

    def _query(self, this, iid, out):
        if not out:
            return _NO_INTERFACE
        out[0] = None
        if not iid or C.string_at(iid, 16) not in (_UNKNOWN, _IID_SINK):
            return _NO_INTERFACE
        out[0] = this
        self._addref(this)
        return 0

    def _addref(self, this):
        self.refs += 1
        return self.refs

    def _release(self, this):
        self.refs -= 1
        return self.refs

    def _pre(self, this, flags, item):
        try:
            if (not self.started and not self.rejected and item and flags & _RECYCLE
                    and not flags & _MOVE_BY_COPY and _item_path(item) == self.path
                    and _identity(self.path) == self.identity):
                self.started = True
                return 0
        except BaseException:
            pass  # No exception may cross a ctypes callback boundary.
        self.rejected = True
        return _ABORT

    def _post(self, this, flags, item, hr, recycled_item):
        # PostDeleteItem supplies a non-null shell item only for an actual recycle.
        # COPYENGINE_S_DONT_PROCESS_CHILDREN is a successful file recycle on Windows.
        if (self.started and not self.rejected and hr in (0, 0x00270008)
                and recycled_item and not self.confirmed):
            self.confirmed = True
            return 0
        self.rejected = True
        return _ABORT


@contextmanager
def _shell(path):
    ole = C.windll.ole32
    hr = ole.CoInitializeEx(None, 0x2 | 0x4)  # STA, disable legacy OLE1 DDE
    if hr not in (0, 1):
        _ok(hr)
    item, operation = _PTR(), _PTR()
    try:
        _ok(C.windll.shell32.SHCreateItemFromParsingName(
            str(path), None, _SHELL_ITEM, C.byref(item)))
        _ok(ole.CoCreateInstance(_OPERATION, None, 1, _IID_OPERATION, C.byref(operation)))
        _ok(_call(operation, 5, (DWORD,), _FLAGS))  # SetOperationFlags
        yield operation, item
    finally:
        if operation:
            _call(operation, 2)
        if item:
            _call(item, 2)
        ole.CoUninitialize()


def _recycle_sta(path, identity):
    sink = _Sink(path, identity)
    with _shell(path) as (operation, item):
        if _item_path(item) != path or _identity(path) != identity:
            raise ValueError("照片已变更，请重新扫描")
        _ok(_call(operation, 18, (_PTR, _PTR), item, sink.pointer))  # DeleteItem, one item only
        result = _call(operation, 21)  # PerformOperations
        aborted = BOOL(1)
        _ok(_call(operation, 22, (C.POINTER(BOOL),), C.byref(aborted)))
        if aborted.value or sink.rejected or not sink.confirmed:
            raise OSError("Windows 未确认照片进入回收站，请检查原位置和系统回收站")
        _ok(result)
    if os.path.lexists(path):
        raise OSError("原位置仍有文件，请检查系统回收站")


def recycle_photo(path: Path) -> None:
    """Caller validates photo membership and digest. Never retry as a normal delete."""
    if os.name != "nt" or sys.getwindowsversion()[:2] < (6, 2):
        raise OSError("该系统不支持安全回收")
    path = Path(path)
    identity = _identity(path)
    # An existing Qt or Python thread may already belong to a different COM apartment.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="PhotoRecycleSTA") as sta:
        sta.submit(_recycle_sta, path, identity).result()
