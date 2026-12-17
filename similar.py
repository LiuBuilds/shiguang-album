"""Read-only near-duplicate review using cached thumbnails and image embeddings.

Scores are comparative heuristics. Thumbnail sharpness can reward noise, and
exposure or resolution cannot establish which expression or moment is preferable.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
import math
from pathlib import Path

import numpy as np
from PIL import Image

from similarity_features import BATCH, FeatureCache, Visual


_DCT = np.cos(np.pi / 32 * np.arange(8)[:, None] * (np.arange(32) + .5)).astype(np.float32)
_DCT[0] /= math.sqrt(2)


@dataclass(slots=True)
class _Photo:
    item: dict
    stamp: float
    ratio: float
    phash: int
    dhash: int
    layout: np.ndarray
    color: np.ndarray
    vector: np.ndarray | None
    quality: float
    focus: float
    brightness: float


def _hash(bits):
    return int.from_bytes(np.packbits(bits).tobytes(), "little")


def _embedding(data):
    if not isinstance(data, (bytes, bytearray, memoryview)) or len(data) != 2048:
        return None
    values = np.frombuffer(data, dtype="<f4")
    # Catalog vectors are already normalized.
    if .998 <= float(values @ values) <= 1.002:
        return values
    return None


def _features(item):
    thumb = Path(item["thumb"])
    if thumb == Path(item["path"]) or thumb.is_symlink():
        return None
    with Image.open(thumb) as image:
        if max(image.size) > 1024 or min(image.size) < 16:
            return None
        rgb = image.convert("RGB")
    gray = rgb.convert("L")
    small = np.asarray(gray.resize((32, 32), Image.Resampling.LANCZOS), dtype=np.float32)
    dct = (_DCT @ small @ _DCT.T).ravel()[1:]
    phash = _hash(dct > np.median(dct))
    grid = np.asarray(gray.resize((9, 8)))
    dhash = _hash(grid[:, 1:] > grid[:, :-1])
    color = np.asarray(rgb.resize((8, 8)), dtype=np.uint8).reshape(64, 3)
    layout = np.array(gray.resize((12, 12)), dtype=np.float32).ravel()
    layout -= layout.mean()
    norm = float(np.sqrt(layout @ layout))
    if norm < 36:  # flat colors and empty frames have unreliable visual hashes
        return None
    layout /= norm

    # Evaluate all thumbnails at a common scale. A logarithm limits the
    # advantage that compression noise or highly textured backgrounds can have.
    lum = np.asarray(gray.resize((192, 192)), dtype=np.float32)
    center = lum[1:-1, 1:-1]
    lap = (4 * center - lum[:-2, 1:-1] - lum[2:, 1:-1]
           - lum[1:-1, :-2] - lum[1:-1, 2:])
    focus = float(np.abs(lap).mean())
    brightness = float(lum.mean())
    clipped = float(((lum < 5) | (lum > 250)).mean())
    exposure = 1 - min(1., abs(brightness - 128) / 110) * .65 - .35 * clipped
    return Visual(phash, dhash, rgb.width / rgb.height, focus, brightness, exposure, layout, color)


def _bind(item, visual):
    # Metadata, content embedding and the resulting ranking always use today's row.
    focus, exposure = visual.focus, visual.exposure
    pixels = max(1, item["width"] * item["height"])
    quality = (.55 * min(1., math.log1p(focus) / 3.8) + .23 * exposure
               + .22 * min(1., math.log1p(pixels / 250_000) / 4.6))
    try:
        stamp = (datetime.fromisoformat(item["taken"]) - datetime(1970, 1, 1)).total_seconds()
    except (TypeError, ValueError, KeyError):
        stamp = math.inf
    return _Photo(item, stamp, visual.ratio, visual.phash, visual.dhash, visual.layout, visual.color,
                  _embedding(item.get("vector")), quality, focus, visual.brightness)


def _compare(a, b):
    # Require agreement on both composition and content. A very similar CLIP
    # scene alone is insufficient, even within a short capture burst.
    time_gap = abs(a.stamp - b.stamp)
    burst = time_gap <= 12 and (time_gap > 0 or
                               all(f.item.get("taken_source") == "exif" for f in (a, b)))
    p = (a.phash ^ b.phash).bit_count()
    d = (a.dhash ^ b.dhash).bit_count()
    if p > (16 if burst else 9) or d > (18 if burst else 12):
        return None
    if abs(a.ratio - b.ratio) > .085 * max(a.ratio, b.ratio):
        return None
    layout = min(1., float(a.layout @ b.layout))
    if layout < (.90 if burst else .964):
        return None
    error = np.abs(np.subtract(a.color, b.color, dtype=np.int16))
    color_delta = float(error.mean())
    if color_delta > (21 if burst else 14) or error.max() > (135 if burst else 92):
        return None
    if a.vector is not None and b.vector is not None:
        semantic = min(1., float(a.vector @ b.vector))
        if semantic < (.86 if burst else .93):
            return None
    elif p <= 4 and d <= 6 and layout >= .991 and color_delta < 6:
        semantic = layout
    else:
        return None
    similarity = (.40 * layout + .30 * semantic + .15 * (1 - color_delta / 255)
                  + .15 * (1 - (p + d) / 127))
    # Reserve a perfect score for byte-identical files.
    return min(.999, similarity), "连拍相似" if burst else "画面相似"


def _bands(phash):
    # Six ten-bit bands, each with a bounded queue of recent group leaders.
    for offset in range(0, 60, 10):
        yield offset, (phash >> offset) & 1023


def _detail(photo):
    item = photo.item
    sharp = "边缘清晰" if photo.focus >= 5 else "细节偏软" if photo.focus < 2 else "清晰度一般"
    light = "偏暗" if photo.brightness < 65 else "偏亮" if photo.brightness > 200 else "亮度适中"
    return f"{sharp} · {light} · {item['width']}×{item['height']}"


def _result(members, photos, copies):
    first = members[0][0]
    exact = len(members) == 1
    rows, reasons = [], {}
    for index, score, label in members:
        photo = photos[index]
        for n, row in enumerate(copies[index]):
            rows.append(row)
            if n:
                reason = "内容完全重复 · SHA-256 一致"
            elif exact:
                reason = "内容完全重复 · 可按所在目录保留一份"
            else:
                reason = ("综合优选" if index == first else label) + " · " + _detail(photo)
            reasons[row["id"]] = reason
    return dict(items=rows, reasons=reasons, confidence=min(m[1] for m in members))


def find_groups(items: list[dict], progress, cancelled, *, cache_dir=None) -> list[dict]:
    """Return disjoint groups with the suggested keeper first. Cancel returns []."""
    copies, by_digest = [], {}
    for row in items:
        if cancelled():
            return []
        if row.get("kind", "photo") != "photo":
            continue
        digest = row.get("sha256")
        if digest and digest in by_digest:
            copies[by_digest[digest]].append(row)
        else:
            by_digest[digest] = len(copies)
            copies.append([row])

    count = len(copies)
    total = 2 * count
    progress(0, total)
    photos = []
    with FeatureCache(cache_dir) as cache:
        for i, rows in enumerate(copies):
            if cancelled():
                return []
            if i % BATCH == 0:
                hits = cache.read(copies[i:i+BATCH])
            feature = None
            digest = rows[0].get("sha256")
            for row in rows:
                try:
                    if digest in hits:
                        visual = hits[digest]
                    else:
                        visual = _features(row)
                        cache.put(digest, visual)
                    feature = _bind(row, visual) if visual is not None else None
                except (OSError, ValueError, SyntaxError, KeyError, TypeError, Image.DecompressionBombError):
                    continue
                break
            photos.append(feature)
            if i % 16 == 0:
                progress(i + 1, total)

    valid = [i for i in range(count) if photos[i] is not None]
    chronological = sorted(valid, key=lambda i: photos[i].stamp)
    positions = {idx: pos for pos, idx in enumerate(chronological)}
    bands = defaultdict(lambda: deque(maxlen=24))
    leaders, groups = {}, {}
    # Visit best candidates first. Every accepted member must match the keeper
    # itself; two weakly related ends of a chain cannot merge groups together.
    valid.sort(key=lambda i: photos[i].quality, reverse=True)
    progress(count, total)
    for step, idx in enumerate(valid):
        if cancelled():
            return []
        photo = photos[idx]
        pos = positions[idx]
        candidates = {leaders[i] for i in chronological[max(0, pos - 12):pos + 13] if i in leaders}
        keys = list(_bands(photo.phash))
        for key in keys:
            candidates.update(bands[key])
        best, score, label = idx, 0., ""
        for other in candidates:
            match = _compare(photo, photos[other])
            if match and match[0] > score:
                best = other
                score, label = match
        leaders[idx] = best
        if best == idx:
            groups[idx] = [(idx, 1., "")]
            for key in keys:
                bands[key].append(idx)
        else:
            groups[best].append((idx, score, label))
        if step % 64 == 0:
            progress(count + step + 1, total)
    results = []
    for i, rows in enumerate(copies):
        if cancelled():
            return []
        if leaders.get(i, i) != i:
            continue
        members = groups.get(i, [(i, 1., "")])
        if len(members) > 1 or len(rows) > 1:
            results.append(_result(members, photos, copies))
    results.sort(key=lambda g: (g["confidence"], g["items"][0].get("taken") or ""), reverse=True)
    progress(total, total)
    return [] if cancelled() else results
