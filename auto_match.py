"""Conservative local SFace assignments and a bounded, versioned vector cache."""
from hashlib import blake2s
import struct

import numpy as np


# Cosine similarities are not probabilities. Only manual references may be passed in.
_SINGLE = .60
_MULTI = .55
_SUPPORT = .47
_MARGIN = .055
_MIN_SIDE = .04
_MAX_FACES = 512
_DIM = 128
_MAGIC = b"SFC1"
_HEADER = struct.Struct("<4sH")
_BOX = struct.Struct("<4d")
_RECORD_SIZE = _BOX.size + 4 * _DIM
_CHECK = 16


def _box(value):
    try:
        x, y, w, h = map(float, value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("人脸框格式无效") from None
    if not (0 <= x < x+w <= 1.000001 and 0 <= y < y+h <= 1.000001):
        raise ValueError("人脸框超出范围")
    return x, y, w, h


def _unit(value):
    if not isinstance(value, np.ndarray) or value.shape != (_DIM,) or value.dtype.kind != "f":
        raise ValueError("人脸向量格式无效")
    vector = np.asarray(value, dtype="<f4")
    if not .999 <= float(vector @ vector) <= 1.001:
        raise ValueError("人脸向量未归一化")
    return vector


def encode_faces(features) -> bytes:
    """Only boxes and normalized float vectors are stored, never names or image bytes."""
    if features is None:
        features = []
    if len(features) > _MAX_FACES:
        raise ValueError("人脸数量超出限制")
    payload = bytearray(_HEADER.pack(_MAGIC, len(features)))
    for box, vector in features:
        payload += _BOX.pack(*_box(box))
        payload += _unit(vector).tobytes()
    return bytes(payload) + blake2s(payload, digest_size=_CHECK).digest()


def decode_faces(blob):
    """Empty values are supported. Raise ValueError on corrupt data so callers can recompute."""
    if blob is None:
        return []
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        raise ValueError("人脸缓存格式无效")
    size = memoryview(blob).nbytes
    if not size:
        return []
    if not _HEADER.size + _CHECK <= size <= _HEADER.size + _RECORD_SIZE * _MAX_FACES + _CHECK:
        raise ValueError("人脸缓存长度无效")
    data = bytes(blob)
    magic, count = _HEADER.unpack_from(data)
    if (magic != _MAGIC or size != _HEADER.size + _RECORD_SIZE*count + _CHECK
            or data[-_CHECK:] != blake2s(data[:-_CHECK], digest_size=_CHECK).digest()):
        raise ValueError("人脸缓存校验失败")
    result = []
    for i in range(count):
        pos = _HEADER.size + _RECORD_SIZE*i
        box = _box(_BOX.unpack_from(data, pos))
        vector = np.frombuffer(data, "<f4", _DIM, pos + _BOX.size).copy()
        result.append((box, _unit(vector)))
    return result


def _intersection(a, b):
    x, y, w, h = a
    xx, yy, ww, hh = b
    return max(0., min(x+w,xx+ww)-max(x,xx)) * max(0., min(y+h,yy+hh)-max(y,yy))


def _labels(rows):
    return [(row["name"].strip().casefold(), _box(row[k] for k in ("x","y","w","h")))
            for row in rows]


def match_faces(features, refs, manual, rejected, *, verified_large=frozenset()):
    """Require a unique best name per face AND a unique best face per name.

    Input refs must originate only from user-labelled examples. Even a manually
    occupied or vetoed face remains a competitor, so no runner-up gets promoted.
    """
    if not features or not refs:
        return []
    try:
        masks = _labels(manual)
        vetoes = _labels(rejected)
        boxes = [_box(box) for box, _ in features]
        probes = np.stack([_unit(v) for _, v in features])
        names, best, support = [], [], []
        seen = set()
        for name, vectors in refs.items():
            name = name.strip()
            if not name or len(name) > 32:
                continue
            if name.casefold() in seen:
                return []  # Avoid assigning spelling variants of one name twice.
            seen.add(name.casefold())
            # Repeated copies of the same reference provide no extra evidence.
            distinct = {}
            for value in vectors:
                vector = _unit(value)
                distinct[vector.tobytes()] = vector
            if not distinct:
                continue
            scores = np.einsum("ij,kj->ik", probes, np.stack(list(distinct.values())))
            names.append(name)
            best.append(scores.max(axis=1))
            support.append((scores >= _SUPPORT).sum(axis=1) >= 2)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return []  # Missing evidence must never result in a confident automatic label.
    if not names:
        return []
    scores = np.stack(best, axis=1)
    result = []
    for i, box in enumerate(boxes):
        x, y, w, h = box
        if min(w,h) < _MIN_SIDE and i not in verified_large:
            continue
        j = int(scores[i].argmax())
        name = names[j]
        score = float(scores[i,j])
        if score < (_MULTI if support[j][i] else _SINGLE):
            continue
        if (np.count_nonzero(scores[i] > score - _MARGIN) != 1 or
                np.count_nonzero(scores[:,j] > score - _MARGIN) != 1):
            continue
        if any(n == name.casefold() or _intersection(box, b) > 0 for n,b in masks):
            continue
        if any(n == name.casefold() and _intersection(box, b) > 0 for n,b in vetoes):
            continue
        # Two detections covering the same physical face must not receive two names.
        if any(i != k and _intersection(box,b) > .5*min(w*h,b[2]*b[3])
               for k,b in enumerate(boxes)):
            continue
        result.append(dict(name=name, x=x, y=y, w=w, h=h, automatic=True))
    return result
