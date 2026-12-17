"""Second-pass checks on in-memory images and public samples only."""
from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import Mock

import numpy as np
from PIL import Image

from vision import ASSETS, CATEGORIES, Vision


def _engine(tie=False):
    # Controlled similarities make the unrounded top-two margin testable.
    model = Vision.__new__(Vision)
    target = np.zeros(512, dtype=np.float32)
    target[0] = 1.
    scores = np.zeros((len(CATEGORIES), 4, 512), dtype=np.float32)
    scores[0, :, 0] = .42
    scores[1, :, 0] = .42 if tie else .40
    model.labels = scores.reshape(-1, 512)
    model.texts = Mock(return_value=model.labels.copy())
    model._encode_image = Mock(return_value=target)
    return model, target.astype("<f4").tobytes()


class ReviewTests(unittest.TestCase):
    def test_margin_and_budget(self):
        model, vector = _engine()
        image = Image.new("RGB", (512, 320), "teal")
        before = image.tobytes()
        for _ in range(2):
            name, margin = model.review(image, vector)
            self.assertEqual(name, CATEGORIES[0])
            self.assertAlmostEqual(margin, .02, places=6)
        model.texts.assert_called_once()
        self.assertEqual(model._encode_image.call_count, 4)
        self.assertEqual(image.tobytes(), before)
        self.assertEqual(image.size, (512, 320))

    def test_missing_embedding_or_tie(self):
        for vector in (b"", b"bad", b"\0" * 2048, np.full(512, np.nan, dtype="<f4").tobytes()):
            with self.subTest(length=len(vector)):
                model, _ = _engine(tie=True)
                name, margin = model.review(Image.new("RGB", (256, 512)), vector)
                self.assertIn(name, CATEGORIES[:2])
                self.assertEqual(margin, 0.)
                self.assertEqual(model._encode_image.call_count, 2)

    def test_unrelated_detail_cannot_overrule_whole(self):
        model, vector = _engine()
        other = np.zeros(512, dtype=np.float32)
        other[4] = 1.
        model._encode_image.return_value = other
        model.labels[4:8, 4] = 1.
        name, margin = model.review(Image.new("RGB", (400, 320)), vector)
        self.assertEqual(name, CATEGORIES[0])
        self.assertAlmostEqual(margin, .02, places=6)

    def test_public_samples(self):
        samples = Path(__file__).resolve().parent / "qa_samples"
        if not (ASSETS / "image.onnx").is_file() or not (samples / "01.png").is_file():
            self.skipTest("Local model or public QA images unavailable")
        model = Vision()
        expected = {
            "01.png": "人物肖像", "02.png": "宠物动物", "03.png": "美食饮品",
            "04.png": "人物肖像", "05.jpg": "交通出行", "07.jpg": "城市建筑",
            "08.jpg": "花草植物",
        }
        for filename, category in expected.items():
            with self.subTest(filename=filename), Image.open(samples / filename) as source:
                image = source.convert("RGB")
                _, _, vector = model.classify(image)
                image.thumbnail((512, 512), Image.Resampling.LANCZOS)
                with BytesIO() as buffer:
                    image.save(buffer, format="JPEG", quality=87)
                    with Image.open(buffer) as thumb:
                        name, margin = model.review(thumb.convert("RGB"), vector)
                self.assertEqual(name, category)
                self.assertGreaterEqual(margin, 0.)


if __name__ == "__main__":
    unittest.main()
