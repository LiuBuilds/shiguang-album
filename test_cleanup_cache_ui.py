"""Offscreen regression tests for deferred similarity review in disposable catalogs."""
import os
import time
from threading import Event
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from catalog import Catalog
from cleanup import ReviewDialog
import similar


class _Library(QWidget):
    def __init__(self, folder, scanning):
        super().__init__()
        self.catalog = Catalog(folder)
        self.scan_active = scanning
        self.demo_dir = None
        self.reload()

    def reload(self):
        self.photos = [r for r in self.catalog.items() if r["kind"] == "photo"]


class ReviewCacheUITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = Path(__file__).resolve().parent / "tmp"
        work = TemporaryDirectory(dir=tmp)
        self.addCleanup(work.cleanup)
        self.data = Path(work.name) / "catalog"
        self.source = Path(work.name) / "photos"
        self.source.mkdir()
        # Two unrelated sets of three exact copies, with no dependency on AI models.
        for color in ("navy", "orange"):
            for number in range(3):
                Image.new("RGB", (96, 80), color).save(self.source / f"{color}{number}.png")
        self.originals = self.contents()
        result = Catalog(self.data).scan(self.source, lambda _: ("测试", .9, b""),
                                         lambda *_: None, lambda: False)
        self.assertEqual((result["added"], result["failed"]), (6, 0))

    def contents(self):
        return {p.name: p.read_bytes() for p in self.source.glob("*.png")}

    def wait_for_groups(self, dialog):
        deadline = time.monotonic() + 10
        while dialog.thread is not None and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertIsNone(dialog.thread)
        self.app.processEvents()

    def review(self, scanning=False):
        # Recreate the catalog and its rows to test disk persistence, not widget state.
        library = _Library(self.data, scanning)
        self.addCleanup(library.deleteLater)
        dialog = ReviewDialog(library)
        self.addCleanup(dialog.close)
        dialog.show()
        dialog.start()
        self.wait_for_groups(dialog)
        return dialog

    def select(self, dialog):
        dialog.cards[1][0].click()
        dialog.cards[0][1].click()
        self.assertEqual(dialog.chosen, [dialog.rows[0]["id"]])
        self.assertFalse(dialog.cards[1][1].isEnabled())
        return dialog.rows[1]["id"], set(dialog.chosen)

    def assert_selection(self, dialog, expected):
        keeper, chosen = expected
        self.assertEqual([row["id"] for row, (keep, _) in zip(dialog.rows, dialog.cards)
                          if keep.isChecked()], [keeper])
        self.assertEqual({row["id"] for row, (_, move) in zip(dialog.rows, dialog.cards)
                          if move.isChecked()}, chosen)
        self.assertEqual(set(dialog.chosen), chosen)
        self.assertNotIn(keeper, chosen)

    def test_switch_and_reopen_restore_decisions_and_position_without_comparing(self):
        ui = self.review()
        self.assertEqual(len(ui.groups), 2)
        self.assertFalse(ui.chosen)
        first = self.select(ui)
        ui.sidebar.setCurrentRow(1)
        self.assertFalse(ui.chosen)
        second = self.select(ui)
        ui.sidebar.setCurrentRow(0)
        self.assert_selection(ui, first)
        ui.sidebar.setCurrentRow(1)
        ui.close()
        with patch.object(similar, "_features", side_effect=AssertionError("unexpected comparison")) as features:
            reopened = self.review()
            features.assert_not_called()
        self.assertEqual(reopened.sidebar.currentRow(), 1)
        self.assert_selection(reopened, second)
        self.assertTrue(reopened.drafts.isVisible())
        reopened.drafts.click()
        self.assertEqual(reopened.sidebar.currentRow(),0)
        self.assert_selection(reopened, first)
        self.assertEqual(self.contents(), self.originals)

    def test_saving_while_scanning_then_cancelling_does_not_move_any_original(self):
        ui = self.review(scanning=True)
        expected = self.select(ui)
        self.assertFalse(ui.move.isEnabled())
        ui.close()
        reopened = self.review()
        self.assert_selection(reopened, expected)
        self.assertTrue(reopened.move.isEnabled())
        with patch.object(reopened.catalog, "quarantine") as move, \
                patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            reopened.move.click()
            ask.assert_called_once()
            move.assert_not_called()
        reopened.close()
        self.assert_selection(self.review(), expected)
        self.assertEqual(Catalog(self.data).quarantined(), [])
        self.assertEqual(self.contents(), self.originals)

    def test_hidden_file_drops_out_and_unchanged_group_survives_refresh(self):
        ui = self.review()
        hidden = ui.rows[0]["id"]
        ui.sidebar.setCurrentRow(1)
        expected = self.select(ui)
        ui.close()
        Catalog(self.data).set_hidden([hidden], True)
        reopened = self.review()
        for refresh in (False, True):
            if refresh:
                reopened.again.click()
                self.wait_for_groups(reopened)
            ids = [{i["id"] for i in group["items"]} for group in reopened.groups]
            self.assertFalse(any(hidden in group for group in ids))
            index = next(i for i, group in enumerate(ids) if expected[0] in group)
            reopened.sidebar.setCurrentRow(index)
            self.assert_selection(reopened, expected)
        self.assertEqual(self.contents(), self.originals)

    def test_close_continues_and_stop_preserves_previous_results(self):
        ui = self.review()
        expected = self.select(ui)
        stamp = ui.cache.generation
        entered, release = Event(), Event()
        def slow(items, progress, cancelled, **kwargs):
            progress(1,10)
            entered.set()
            release.wait(6)
            return []
        with patch.object(similar, "find_groups", side_effect=slow):
            ui.again.click()
            try:
                self.assertTrue(entered.wait(3))
                ui.close()
                self.app.processEvents()
                self.assertFalse(ui.isVisible())
                self.assertTrue(ui.thread.isRunning())
                self.assertFalse(ui.thread.cancel.is_set())
                ui.show()
                ui.stop.click()
                self.assertTrue(ui.thread.cancel.is_set())
            finally:
                release.set()
                self.wait_for_groups(ui)
        self.assertEqual(ui.cache.generation,stamp)
        self.assert_selection(ui,expected)
        ui.close()
        later=self.review()
        self.assertEqual(later.cache.generation,stamp)
        self.assert_selection(later,expected)

    def test_cache_with_no_matches_and_new_files(self):
        catalog=Catalog(self.data)
        catalog.set_hidden([r["id"] for r in catalog.items()[1:]],True)
        ui=self.review()
        self.assertEqual(ui.groups,[])
        ui.close()
        catalog.set_hidden([r["id"] for r in catalog.hidden()],False)
        with patch.object(similar,"find_groups",side_effect=AssertionError("must not rescan")) as match:
            ui=self.review()
            match.assert_not_called()
        self.assertTrue(ui.cache.changed)
        self.assertFalse(ui.groups)
        ui.again.click()
        self.wait_for_groups(ui)
        self.assertEqual(len(ui.groups),2)
        self.assertFalse(ui.cache.changed)

    def test_confirm_then_restore_uses_snapshot_without_replaying_moves(self):
        ui=self.review()
        keep,chosen=self.select(ui)
        first_id=ui.rows[0]["id"]
        with patch.object(similar,"find_groups",side_effect=AssertionError("unexpected scan")) as compare, \
                patch.object(QMessageBox,"question",return_value=QMessageBox.Yes), \
                patch.object(QMessageBox,"information"), \
                patch.object(ui.library,"draw",create=True):
            ui.move.click()
            self.assertEqual({r["id"] for r in ui.catalog.quarantined()},chosen)
            self.assertNotIn(first_id,{r["id"] for g in ui.groups for r in g["items"]})
            ui.execute(lambda:ui.catalog.restore(list(chosen)))
            compare.assert_not_called()
        ui.close()
        after=self.review()
        self.assertFalse(after.pending)
        self.assertFalse(after.move.isEnabled())
        self.assertEqual(self.contents(),self.originals)


if __name__ == "__main__":
    unittest.main()
