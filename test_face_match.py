"""Offline alignment and similarity checks using public qa_samples only."""
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

import detect
import face_match as fm


SAMPLES = Path(__file__).resolve().parent / "qa_samples"


class FaceMatchTest(unittest.TestCase):
    def test_yunet_boxes_and_landmarks_remain_consistent(self):
        with Image.open(SAMPLES / "01.png") as image:
            boxes = detect.detect_faces(image)
            (box, landmarks), = detect.detect_landmarks(image)
            self.assertEqual(boxes, [box])
            self.assertEqual(landmarks.shape, (5,2))
            self.assertLess(landmarks[0,0], landmarks[1,0])
            self.assertLess(landmarks[1,1], landmarks[2,1])
            self.assertLess(landmarks[2,1], landmarks[3,1])
            x,y,w,h = box
            self.assertTrue(all(x <= u/image.width <= x+w and y <= v/image.height <= y+h
                                for u,v in landmarks))

    def test_original_resized_rotated_and_cropped(self):
        with Image.open(SAMPLES / "01.png") as image:
            before = image.tobytes()
            (box, vector), = fm.embeddings(image)
            self.assertEqual(vector.shape, (128,))
            self.assertEqual(vector.dtype, np.float32)
            self.assertAlmostEqual(float(vector @ vector), 1, places=5)
            self.assertIs(fm.select_reference([(box,vector)], dict(zip("xywh",box))), vector)
            for variant in (image.resize((256,256)), image.rotate(12), image.crop((130,30,320,220))):
                (_, candidate), = fm.embeddings(variant)
                self.assertGreater(float(candidate @ vector), .85)
            self.assertEqual(image.tobytes(), before)
        with Image.open(SAMPLES / "03.png") as image:
            self.assertEqual(fm.embeddings(image), [])

    def test_reference_must_be_unambiguous(self):
        v = np.eye(1,128,dtype=np.float32)[0]
        box = (.1,.1,.3,.3)
        features = [(box, v), ((.49,.1,.22,.3), -v)]
        self.assertIs(fm.select_reference(features, (.12,.11,.3,.3)), v)
        for target in ((.1,.1,.4,.3), (0,0,1,1), (.38,.1,.1,.15), (0,.6,.5,.1),
                       (0,0,0,0), (.1,.1,float("nan"),.3), {}, None):
            self.assertIsNone(fm.select_reference(features, target))
        self.assertIsNone(fm.select_reference([(box, v*0)], box))
        self.assertIsNone(fm.select_reference([], box))

    def test_alignment_geometry_and_input_preprocessing(self):
        with Image.open(SAMPLES / "01.png") as image:
            patch_image = image.convert("RGB").crop((142, 43, 254, 155))
        aligned = fm._aligned(patch_image, fm._TEMPLATE)
        self.assertEqual(aligned.size, (112,112))
        np.testing.assert_allclose(np.asarray(aligned), np.asarray(patch_image), atol=1)
        self.assertIsNone(fm._aligned(patch_image, np.zeros((5,2))))
        mirrored = fm._TEMPLATE * [-1, 1] + [112, 0]
        self.assertIsNone(fm._aligned(patch_image, mirrored))
        with patch.object(fm, "detect_landmarks", return_value=[((0,0,1,1),fm._TEMPLATE)]), \
             patch.object(fm, "_session") as model:
            model.return_value.run.return_value = [np.zeros((1,128), np.float32)]
            self.assertEqual(fm.embeddings(patch_image), [])
            pixels = model.return_value.run.call_args[0][1]["data"]
            self.assertEqual(pixels.dtype, np.float32)
            self.assertEqual(pixels.shape, (1,3,112,112))
            np.testing.assert_allclose(pixels[0].transpose(1,2,0), np.asarray(patch_image), atol=1)

    def test_tampered_model_rejected_before_inference(self):
        with patch.object(Path, "read_bytes", return_value=b"invalid"), \
                patch.object(fm.ort, "InferenceSession") as session:
            with self.assertRaises(ValueError):
                fm._session.__wrapped__()
            session.assert_not_called()


if __name__ == "__main__":
    unittest.main()
