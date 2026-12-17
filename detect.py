"""Offline YuNet boxes and landmarks. No identity inference or storage.

assets/face.onnx is OpenCV Zoo's face_detection_yunet_2023mar.onnx (232589 bytes).
https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet
MIT, Copyright (c) 2020 Shiqi Yu. See assets/face-LICENSE.txt.
"""
from functools import lru_cache
from hashlib import sha256

import numpy as np
import onnxruntime as ort
from PIL import Image
from model_assets import ASSETS


_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
_SIDE = 640
_STRIDES = (8, 16, 32)
_OUTPUTS = [f"{k}_{s}" for s in _STRIDES for k in ("cls", "obj", "bbox", "kps")]


@lru_cache(maxsize=1)
def _session():
    data = (ASSETS / "face.onnx").read_bytes()
    if sha256(data).hexdigest() != _SHA256:
        raise ValueError("人脸检测模型校验失败，请检查 assets/face.onnx")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return ort.InferenceSession(data, options, providers=["CPUExecutionProvider"])


def _candidates(image, side):
    scale = side / max(image.size)
    w, h = (max(1, round(value * scale)) for value in image.size)
    x0, y0 = (_SIDE - w) // 2, (_SIDE - h) // 2
    frame = image.resize((w, h), Image.Resampling.BILINEAR, reducing_gap=3.0)
    if frame.mode != "RGB":
        frame = frame.convert("RGB")
    # YuNet expects unscaled BGR values, with channels before height and width.
    pixels = np.zeros((1, 3, _SIDE, _SIDE), dtype=np.float32)
    pixels[0, :, y0:y0+h, x0:x0+w] = np.asarray(frame).transpose(2, 0, 1)[::-1]
    results = _session().run(_OUTPUTS, {"input": pixels})
    for level, stride in enumerate(_STRIDES):
        cls, obj, bounds, keypoints = results[4*level:4*level+4]
        scores = (cls * obj).ravel()
        for idx in np.flatnonzero(scores >= 0.75**2):
            row, col = divmod(int(idx), _SIDE // stride)
            dx, dy, logw, logh = bounds[0, idx]
            cx = (col + float(dx)) * stride - x0
            cy = (row + float(dy)) * stride - y0
            if not (0 <= cx < w and 0 <= cy < h):
                continue
            rx, ry = np.exp([logw, logh]) * (stride / 2)
            left, right = max(0., (cx - float(rx)) / w), min(1., (cx + float(rx)) / w)
            top, bottom = max(0., (cy - float(ry)) / h), min(1., (cy + float(ry)) / h)
            if right > left and bottom > top:
                # YuNet reports offsets from the grid cell in units of stride.
                points = keypoints[0, idx].reshape(5, 2).astype(np.float64)
                points = (points + (col, row)) * stride - (x0, y0)
                points *= (image.width / w, image.height / h)
                yield float(scores[idx]), (left, top, right, bottom), points


def _overlap(a, b):
    width = max(0., min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0., min(a[3], b[3]) - max(a[1], b[1]))
    shared = width * height
    areas = sum((r - l) * (d - t) for l, t, r, d in (a, b))
    return shared / (areas - shared)


def detect_landmarks(image: Image.Image):
    """Return relative boxes and five (x,y) points in the oriented image's pixel coordinates."""
    if not min(image.size):
        return []
    candidates = list(_candidates(image, _SIDE))
    if not candidates:
        # Very close portraits may exceed YuNet's effective range at full size.
        candidates = list(_candidates(image, _SIDE // 2))
    kept = []
    for _, box, points in sorted(candidates, key=lambda hit: hit[:2], reverse=True):
        if all(_overlap(box, other) < 0.3 for other, _ in kept):
            kept.append((box, points))
    return [((l, t, r - l, b - t), points)
            for (l, t, r, b), points in sorted(kept, key=lambda hit: hit[0])]


def detect_faces(image: Image.Image) -> list[tuple[float, float, float, float]]:
    """Return relative (left, top, width, height) for an EXIF-corrected image."""
    return [box for box, _ in detect_landmarks(image)]
