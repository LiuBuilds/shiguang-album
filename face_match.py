"""Offline SFace comparisons. No name prediction, labels or storage.

Model and license (Apache 2.0, see assets/sface-LICENSE.txt):
https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_recognition_sface
Upstream model: face_recognition_sface_2021dec.onnx, SHA-256 from its Git LFS pointer.
Alignment and input convention:
https://github.com/opencv/opencv/blob/4.x/modules/objdetect/src/face_recognize.cpp
"""
from collections.abc import Mapping
from functools import lru_cache
from hashlib import sha256
import math

import numpy as np
import onnxruntime as ort
from PIL import Image

from detect import detect_landmarks
from model_assets import ASSETS


_SHA256 = "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"
_TEMPLATE = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                      [41.5493, 92.3655], [70.7299, 92.2041]], dtype=np.float64)
_CENTER = _TEMPLATE.mean(axis=0)
_TARGET = _TEMPLATE - _CENTER
Box = tuple[float, float, float, float]


@lru_cache(maxsize=1)
def _session():
    model = (ASSETS / "sface.onnx").read_bytes()
    if len(model) != 38696353 or sha256(model).hexdigest() != _SHA256:
        raise ValueError("人脸比对模型校验失败，请检查 assets/sface.onnx")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    # The upstream ONNX file exposes initializers as graph inputs.
    options.log_severity_level = 3
    return ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])


def _aligned(image, landmarks):
    """Fit rotation, uniform scale and translation, then resample the 112x112 face."""
    points = np.asarray(landmarks, dtype=np.float64)
    if points.shape != (5, 2) or not np.isfinite(points).all():
        return None
    if np.linalg.norm(points[1] - points[0]) < 5:
        return None
    center = points.mean(axis=0)
    src = points - center
    # Solve the orientation-preserving similarity transform in closed form.
    denom = float((src * src).sum())
    a = float((src * _TARGET).sum()) / denom
    b = float(src[:, 0] @ _TARGET[:, 1] - src[:, 1] @ _TARGET[:, 0]) / denom
    if a*a + b*b < 1e-12:
        return None
    forward = np.array([[a, -b], [b, a]])
    if np.mean(np.sum((src @ forward.T - _TARGET)**2, axis=1)) > 12**2:
        return None
    inverse = forward.T / (a*a + b*b)
    # PIL maps output to source with pixel centers at 0.5, OpenCV uses 0.
    shift = center + .5 - inverse @ (_CENTER + .5)
    coeffs = np.column_stack((inverse, shift)).ravel()
    return image.transform((112,112), Image.Transform.AFFINE, coeffs,
                           resample=Image.Resampling.BILINEAR, fillcolor=(0,0,0))


def embeddings(image: Image.Image) -> list[tuple[Box, np.ndarray]]:
    """Return normalized relative boxes and unit 128-vectors for an EXIF-oriented image."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    result = []
    for box, landmarks in detect_landmarks(rgb):
        face = _aligned(rgb, landmarks)
        if face is None:
            continue
        # SFace's graph applies its own centering and scaling to raw RGB values.
        data = np.ascontiguousarray(np.asarray(face).transpose(2,0,1)[None], dtype=np.float32)
        vector = _session().run(["fc1"], {"data": data})[0].reshape(-1)
        norm = float(np.linalg.norm(vector))
        if vector.shape == (128,) and math.isfinite(norm) and norm > 1e-8:
            result.append((box, vector / norm))
    return result


def _bounds(box):
    if isinstance(box, Mapping):
        fields = ("x","y","w","h") if "x" in box else ("left","top","width","height")
        box = [box[k] for k in fields]
    x, y, w, h = map(float, box)
    if not (0 <= x < x+w <= 1.000001 and 0 <= y < y+h <= 1.000001):
        raise ValueError("无效的人脸框")
    return x, y, x+w, y+h


def select_reference(embeddings, box) -> np.ndarray | None:
    """Bind a manual rectangle only to a single clearly overlapping face."""
    try:
        x, y, r, b = _bounds(box)
        selected = None
        for face_box, vector in embeddings:
            l, t, right, bottom = _bounds(face_box)
            width, height = min(r, right) - max(x, l), min(b, bottom) - max(y, t)
            if width <= 0 or height <= 0:
                continue
            if selected is not None:
                return None
            common = width * height
            union = (r-x)*(b-y) + (right-l)*(bottom-t) - common
            if common / union < .35:
                return None
            if (not isinstance(vector, np.ndarray) or vector.shape != (128,)
                    or not .999 <= float(np.linalg.norm(vector)) <= 1.001):
                return None
            selected = vector
        return selected
    except (TypeError, ValueError, KeyError, OverflowError):
        return None
