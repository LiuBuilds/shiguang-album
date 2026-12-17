"""On-demand local comparisons against visible, user-labelled faces. No index writes."""
from pathlib import Path

from PIL import Image, ImageOps

from catalog import _open_verified

# Similarity scores are not probabilities. Require a strong match and show it
# separately from labels; never update any person's annotations from a search.
SIMILAR = .48


def _original(item):
    with _open_verified(Path(item["path"]), item, moving=False) as file:
        file.seek(0)
        with Image.open(file) as src:
            src.draft("RGB", (1600, 1600))
            if src.width * src.height > 64_000_000:
                raise ValueError("照片过大")
            return ImageOps.exif_transpose(src).convert("RGB")


def _preview(item):
    with Image.open(item["thumb"]) as src:
        return src.convert("RGB")


def _reference_crop(image, face):
    # A named face may cover only a few percent of a large group photo.
    width, height = image.size
    x, y, w, h = (face[k] * size for k, size in zip("xywh", (width, height)*2))
    margin = max(w, h) * .85
    left, top = max(0, int(x-margin)), max(0, int(y-margin))
    right, bottom = min(width, round(x+w+margin)), min(height, round(y+h+margin))
    crop = image.crop((left, top, right, bottom))
    return crop, ((x-left)/crop.width, (y-top)/crop.height, w/crop.width, h/crop.height)


def reference_vectors(refs, name, catalog, cancelled):
    from face_match import embeddings, select_reference
    result = []
    used = set()
    for item in refs:
        if cancelled() or len(result) >= 5:
            break
        if item["sha256"] in used:
            continue
        boxes = [f for f in catalog.faces(item["id"]) if f["name"] == name and not f.get("automatic")]
        if len(boxes) != 1:
            continue
        for read in (_original, _preview):
            try:
                with read(item) as image:
                    crop, box = _reference_crop(image, boxes[0])
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
            with crop:
                vector = select_reference(embeddings(crop), box)
            if vector is not None:
                result.append(vector)
                used.add(item["sha256"])
                break
    return result


def _already_named(box, tags):
    x, y, w, h = box
    for tag in tags:
        left, top, tw, th = (tag[k] for k in "xywh")
        dx = min(x+w, left+tw) - max(x, left)
        dy = min(y+h, top+th) - max(y, top)
        if dx > 0 and dy > 0 and dx * dy >= .35 * min(w*h, tw*th):
            return True
    return False


def scores(items, references, name, catalog, cancelled):
    from face_match import embeddings
    seen = {}
    for item in items:
        if cancelled():
            return
        digest = item["sha256"]
        if digest not in seen:
            try:
                with _preview(item) as image:
                    seen[digest] = embeddings(image)
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
        tags = list(catalog.faces(item["id"]))
        tags += [f for f in catalog.rejections(item["id"]) if f["name"] == name]
        sims = [float(vec @ ref) for box, vec in seen[digest]
                if not _already_named(box, tags) for ref in references]
        if sims:
            yield item, max(sims)


def candidates(items, refs, name, catalog, cancelled):
    refs = reference_vectors(refs, name, catalog, cancelled)
    if not refs:
        return [], "已标记的参考照片里没能清楚识别人脸。请再标记一张清晰正脸。"
    matches = [(item, score) for item, score in scores(items, refs, name, catalog, cancelled)
               if score >= SIMILAR]
    matches.sort(key=lambda pair: -pair[1])
    return [item for item, _ in matches], (
        "" if matches else "场景相符的照片中没有找到足够相似的人脸。可再标记一张清晰正脸。")
