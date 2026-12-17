"""Offline EXIF WGS84 coordinates against the Shenzhen municipal boundary.

The OSM extract, including enclaves and holes, is documented in
assets/SHENZHEN-SOURCES.txt. No address lookup or network request is involved.
"""
from functools import lru_cache
import json
from math import floor

from model_assets import ASSETS


@lru_cache(maxsize=1)
def _latitude_bands():
    # Build a small in-memory edge index once, rather than testing all 5,880
    # segments for each photo. Keep both endpoints for points on a boundary.
    data = json.loads((ASSETS / "shenzhen.json").read_bytes())
    if data["relation"] != 3464353 or data["crs"] != "WGS84":
        raise ValueError("深圳市边界数据不匹配")
    bands = {}
    for ring in data["outer"] + data["inner"]:
        if len(ring) < 4 or ring[0] != ring[-1]:
            raise ValueError("深圳市边界数据不完整")
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            if y1 > y2:
                x1, y1, x2, y2 = x2, y2, x1, y1
            edge = x1, y1, x2, y2
            for band in range(floor(y1 * 256), floor(y2 * 256) + 1):
                bands.setdefault(band, []).append(edge)
    return bands


def in_shenzhen(latitude, longitude) -> bool:
    """True for a point inside or on the municipal boundary, including Shenshan."""
    y, x = latitude, longitude
    if not (isinstance(y, (int, float)) and isinstance(x, (int, float))
            and 21 < y < 24 and 113 < x < 116):
        return False
    inside = False
    # Even-odd fill supports disconnected polygons, holes and nested islands.
    # Half-open y intervals avoid counting the same vertex twice.
    for x1, y1, x2, y2 in _latitude_bands().get(floor(y * 256), ()):
        if y < y1 or y > y2 or (x > x1 and x > x2):
            continue
        cross = (x2 - x1) * (y - y1) - (x - x1) * (y2 - y1)
        if min(x1, x2) <= x and abs(cross) <= 1e-11 * max(abs(x2 - x1), y2 - y1):
            return True
        if y < y2 and cross > 0:
            inside = not inside
    return inside
