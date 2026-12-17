"""Offscreen tests for ten-group pages. Every send-to-bin request is cancelled."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from batch_review import BatchReview
from catalog import Catalog
from cleanup import ReviewDialog


class _Library(QWidget):
    def __init__(self, data):
        super().__init__()
        self.catalog = Catalog(data)
        self.scan_active = False
        self.demo_dir = None
        self.photos = self.catalog.items()
        self.requests = []

    def send_to_bin(self, items, keepers=None, owner=None):
        # Snapshot the proposed operation, then simulate cancelling confirmation.
        self.requests.append(([p["id"] for p in items],
                              {pk: item["id"] for pk, item in (keepers or {}).items()}))
        return False


class BatchReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        work = TemporaryDirectory(dir=Path(__file__).resolve().parent / "tmp")
        self.addCleanup(work.cleanup)
        data = Path(work.name) / "catalog"
        self.photos = Path(work.name) / "photos"
        self.photos.mkdir()
        for group in range(12):
            image = Image.new("RGB", (96, 80), (group * 20, 80, 130))
            for copy in range(3):
                image.save(self.photos / f"{group:02d}-{copy}.png")
        self.originals = self.contents()
        result = Catalog(data).scan(self.photos, lambda _: ("测试", .9, b""),
                                    lambda *_: None, lambda: False)
        self.assertEqual((result["added"], result["failed"]), (36, 0))
        self.blockers = []
        for target in ("catalog.Catalog.recycle_one", "catalog.Catalog.quarantine",
                       "recycle.recycle_photo"):
            stub = patch(target, side_effect=AssertionError("unexpected file operation"))
            self.blockers.append(stub.start())
            self.addCleanup(stub.stop)
        self.library = _Library(data)
        self.addCleanup(self.library.deleteLater)
        self.review = ReviewDialog(self.library)
        self.addCleanup(self.review.shutdown)
        self.review.show()
        self.review.start()
        deadline = time.monotonic() + 10
        while self.review.thread is not None and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertIsNone(self.review.thread)
        self.app.processEvents()
        self.assertEqual(len(self.review.groups), 12)
        self.ids = [[item["id"] for item in g["items"]] for g in self.review.groups]
        self.assertTrue(all(len(ids) == 3 for ids in self.ids))

    def contents(self):
        return {p.name: p.read_bytes() for p in self.photos.glob("*.png")}

    def tearDown(self):
        for blocker in self.blockers:
            blocker.assert_not_called()
        self.assertEqual(self.contents(), self.originals)

    def open_page(self, index):
        self.review.sidebar.setCurrentRow(index)
        dialog = BatchReview(self.review)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def click(self, button):
        button.click()
        self.app.processEvents()

    def assert_page(self, dialog, first):
        self.assertEqual(len(dialog.cards), 10 if first else 2)
        self.assertEqual(dialog.previous.isEnabled(), not first)
        self.assertEqual(dialog.next.isEnabled(), first)
        for row in dialog.cards:
            self.assertEqual(len(row), 3)
            self.assertEqual(sum(keep.isChecked() for keep, _ in row), 1)
            for keep, choose in row:
                self.assertEqual(choose.isEnabled(), not keep.isChecked())
                if keep.isChecked():
                    self.assertFalse(choose.isChecked())

    def checked(self, dialog):
        return {(r, c) for r, row in enumerate(dialog.cards)
                for c, (_, choose) in enumerate(row) if choose.isChecked()}

    def test_tenth_and_eleventh_group_open_their_own_pages(self):
        first = self.open_page(9)
        self.assert_page(first, True)
        self.assertFalse(first.delete.isEnabled())
        self.assertFalse(self.checked(first))
        first.close()
        last = self.open_page(10)
        self.assert_page(last, False)
        self.assertFalse(self.checked(last))
        self.click(last.previous)
        self.assert_page(last, True)
        self.click(last.next)
        self.assert_page(last, False)
        self.assertFalse(self.library.requests)

    def test_changing_keeper_and_paging_preserve_manual_choices(self):
        page = self.open_page(0)
        self.click(page.cards[9][1][1])
        self.click(page.cards[9][1][0])  # A newly protected item is unselected.
        self.assertFalse(self.checked(page))
        self.assert_page(page, True)
        self.click(page.cards[9][1][1])  # Disabled checkbox cannot be toggled.
        self.assertFalse(self.checked(page))
        self.click(page.cards[9][0][1])
        self.click(page.next)
        self.assert_page(page, False)
        self.assertFalse(self.checked(page))
        self.click(page.cards[1][2][1])
        self.click(page.previous)
        self.assertTrue(page.cards[9][1][0].isChecked())
        self.assertEqual(self.checked(page), {(9, 0)})
        self.click(page.next)
        self.assertEqual(self.checked(page), {(1, 2)})
        self.assertFalse(self.library.requests)

    def test_select_clear_and_cancel_apply_only_to_the_displayed_page(self):
        page = self.open_page(0)
        self.click(page.cards[0][2][0])
        self.click(page.choose_page)
        self.assert_page(page, True)
        self.assertEqual(len(self.checked(page)), 20)
        self.assertTrue(page.cards[0][2][0].isChecked())
        self.assertTrue(page.delete.isEnabled())
        self.assertFalse(self.library.requests)
        self.click(page.next)
        self.assertFalse(self.checked(page))
        self.assertFalse(page.delete.isEnabled())
        self.click(page.choose_page)
        self.assert_page(page, False)
        self.assertEqual(len(self.checked(page)), 4)
        self.click(page.clear_page)
        self.assertFalse(self.checked(page))
        self.assertFalse(page.delete.isEnabled())
        self.assertFalse(self.library.requests)
        self.click(page.cards[1][2][1])
        self.click(page.delete)
        self.assertEqual(self.library.requests, [
            ([self.ids[11][2]], {self.ids[11][2]: self.ids[11][0]})])
        self.assertEqual(self.checked(page), {(1, 2)})
        self.click(page.previous)
        checked = self.checked(page)
        self.assertEqual(len(checked), 20)
        self.click(page.delete)
        self.assertEqual(len(self.library.requests), 2)
        chosen, keepers = self.library.requests[-1]
        expected = {pk: ids[2 if i == 0 else 0] for i, ids in enumerate(self.ids[:10])
                    for pk in ids if pk != ids[2 if i == 0 else 0]}
        self.assertCountEqual(chosen, expected.keys())
        self.assertEqual(keepers, expected)
        self.assertTrue(set(chosen).isdisjoint(keepers.values()))
        self.assertEqual(self.checked(page), checked)
        self.click(page.clear_page)
        self.assertFalse(self.checked(page))
        self.click(page.next)
        self.assertEqual(self.checked(page), {(1, 2)})


if __name__ == "__main__":
    unittest.main()
