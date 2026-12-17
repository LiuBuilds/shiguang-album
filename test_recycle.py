"""No real delete operation is queued or performed, including on disposable files."""
from contextlib import nullcontext
import ctypes as C
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image

import recycle


class RecycleTest(unittest.TestCase):
    def setUp(self):
        workspace = Path(__file__).parent / "tmp"
        temporary = tempfile.TemporaryDirectory(dir=workspace)
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "合成照片.jpg"
        Image.new("RGB", (22, 33), "gold").save(self.path)
        self.key = recycle._identity(self.path)

    def test_paths_reject_nonlocal_nonregular_and_linked(self):
        for path in (Path(r"\\example.invalid\share\photo.jpg"), self.path.parent,
                     Path("relative.jpg"), self.path.with_name("bad.jpg:stream")):
            with self.assertRaises(ValueError):
                recycle._identity(path)
        os.link(self.path, self.path.with_name("linked.jpg"))
        with self.assertRaises(ValueError):
            recycle._identity(self.path)

    def test_real_com_object_and_predelete_vtable_only(self):
        # We only create a shell item and set flags on an EMPTY operation.
        # The callback is invoked directly and never registered with the Shell.
        with recycle._shell(self.path) as (_, item):
            self.assertEqual(recycle._item_path(item), self.path)
            sink = recycle._Sink(self.path, self.key)
            out = C.c_void_p()
            self.assertEqual(recycle._call(sink.pointer, 0,
                             (C.c_void_p, C.POINTER(C.c_void_p)),
                             recycle._IID_SINK, C.byref(out)), 0)
            self.assertEqual(recycle._call(out, 2), 1)
            self.assertEqual(recycle._call(sink.pointer, 11,
                             (recycle.DWORD, C.c_void_p), 0x80, item), 0)
            self.assertTrue(sink.started)
            self.assertNotEqual(sink._post(None, 0x80, item, 0, None), 0)
            self.assertFalse(sink.confirmed)
        self.assertTrue(self.path.is_file())

    def test_predelete_blocks_bad_flags_and_replacement(self):
        with patch("recycle._item_path", return_value=self.path):
            for flags in (0, 0x80000, 0x480):
                sink = recycle._Sink(self.path, self.key)
                self.assertLess(sink._pre(None, flags, 1), 0)
            sink = recycle._Sink(self.path, self.key)
            self.path.rename(self.path.with_name("first.jpg"))
            Image.new("RGB", (22, 33), "gold").save(self.path)
            os.utime(self.path, ns=(self.key[3], self.key[3]))
            self.assertLess(sink._pre(None, 0x80, 1), 0)
            self.assertFalse(sink.started)

    def test_callback_accepts_only_one_positive_confirmation(self):
        sink = recycle._Sink(self.path, self.key)
        with patch("recycle._item_path", return_value=self.path):
            self.assertEqual(sink._pre(None, 0x80, 1), 0)
            self.assertEqual(sink._post(None, 0x80, 1, 0, 2), 0)
            self.assertTrue(sink.confirmed)
            self.assertLess(sink._pre(None, 0x80, 1), 0)

    def test_unconfirmed_or_failed_operation_has_no_fallback(self):
        before = self.path.read_bytes()
        calls = []
        caller = threading.get_ident()

        def fake_call(obj, slot, *args):
            calls.append((slot, threading.get_ident()))
            return 0

        with patch("recycle._shell", return_value=nullcontext((object(), object()))), \
                patch("recycle._item_path", return_value=self.path), \
                patch("recycle._call", side_effect=fake_call):
            with self.assertRaises(OSError):
                recycle.recycle_photo(self.path)
        self.assertEqual([slot for slot, _ in calls], [18, 21, 22])
        self.assertTrue(all(thread != caller for _, thread in calls))
        self.assertEqual(before, self.path.read_bytes())

    def test_windows_file_recycle_success_still_needs_shell_item(self):
        for code,returned,expected in ((0x270008,2,True),(0x270008,None,False),
                                       (1,2,False),(-1,2,False)):
            sink=recycle._Sink(self.path,self.key)
            sink.started=True
            sink._post(None,0x280,1,code,returned)
            self.assertIs(sink.confirmed,expected)


if __name__ == "__main__":
    unittest.main()
