"""Read-only phone views. All personal lists, counters and covers use the same visibility rules."""
from pathlib import Path
import re


PERSONAL_VIEWS = ("all", "months", "smart", "people", "albums", "map", "videos")
GROUPS = ("months", "smart", "people", "albums")

# A shared SQL expression guarantees that clicking a rounded point addresses the same photos.
_GRID = "printf('%d:%d',round(p.latitude*1000),round(p.longitude*1000))"
_COORDS = "(p.latitude BETWEEN -90 AND 90 AND p.longitude BETWEEN -180 AND 180)"


def visible(db):
    # Resolve optional tables per transaction so even old URLs honor subsequent moves.
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('quarantine','hidden_photos')")}
    filters = ["p.kind IN ('photo','video')"]
    for table in ("quarantine", "hidden_photos"):
        if table in tables:
            filters.append(f"NOT EXISTS (SELECT 1 FROM {table} excluded WHERE excluded.photo_id=p.id)")
    return " AND ".join(filters)


def _category(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_decisions'").fetchone():
        return "COALESCE(p.correction,(SELECT predicted FROM ai_decisions WHERE photo_id=p.id),p.predicted)"
    return "COALESCE(p.correction,p.predicted)"


def grouped(rows):
    """Rows ordered newest first. Keep only the cover and count per distinct group."""
    result = {}
    for photo_id, name in rows:
        if name not in result:
            result[name] = dict(name=name, count=0, cover=photo_id)
        result[name]["count"] += 1
    return result


def has_automatic(db):
    return any(row[1] == "automatic" for row in db.execute("PRAGMA table_info(faces)"))


def groups(db, view, *, auto=False):
    source = " FROM photos p"
    filters = [visible(db)]
    if view != "albums":
        filters.append("p.kind='photo'")
    if view == "people":
        # A face can be tagged more than once on the same photo.
        guard = " WHERE automatic=0" if not auto and has_automatic(db) else ""
        source += f" JOIN (SELECT DISTINCT photo_id,name FROM faces{guard}) f ON f.photo_id=p.id"
        label = "f.name"
    elif view == "smart":
        label = _category(db)
    elif view == "albums":
        source += " JOIN album_photos a ON a.photo_id=p.id"
        label = "a.name"
    elif view == "months":
        label = "substr(p.taken,1,7)"
    else:
        raise ValueError("未知分组")
    rows = db.execute("SELECT p.id," + label + source + " WHERE " + " AND ".join(filters) +
                      " ORDER BY p.taken DESC,p.id DESC")
    result = grouped(rows)
    if view == "people" and auto and has_automatic(db):
        for name, in db.execute("SELECT DISTINCT f.name FROM faces f JOIN photos p ON f.photo_id=p.id "
                                "WHERE f.automatic=1 AND p.kind='photo' AND "+visible(db)):
            if name in result:
                result[name]["automatic"] = True
    if view == "albums":
        for (name,) in db.execute("SELECT name FROM albums"):
            result.setdefault(name, dict(name=name, count=0, cover=0))
    if view == "months":
        return list(result.values())
    if view == "smart":
        return sorted(result.values(), key=lambda item: -item["count"])
    return [result[key] for key in sorted(result)]


def points(db):
    rows = db.execute("SELECT p.id," + _GRID + " FROM photos p WHERE p.kind='photo' AND " +
                      _COORDS + " AND " + visible(db) + " ORDER BY p.taken DESC,p.id DESC")
    result = []
    for key, group in grouped(rows).items():
        lat, lon = map(int, key.split(":"))
        result.append(dict(key=key, lat=lat/1000, lon=lon/1000,
                           count=group["count"], cover=group["cover"]))
    return result


def is_person(db, term):
    return db.execute("SELECT 1 FROM faces f JOIN photos p ON f.photo_id=p.id "
                      "WHERE f.name=? COLLATE NOCASE AND p.kind='photo' AND " +
                      visible(db) + " LIMIT 1", (term,)).fetchone() is not None


def automatic_page(db, page, raw, view, group):
    if not page["items"] or not has_automatic(db):
        return False
    ids = [i["id"] for i in page["items"]]
    slots = ",".join("?" for _ in ids)
    names = db.execute(f"SELECT DISTINCT name FROM faces WHERE automatic=1 AND photo_id IN ({slots})", ids)
    return any((view == "people" and name == group) or name.casefold() in raw.casefold() for name, in names)


def page(db, view, group, offset, limit, prefix, term, *, ranked=None, auto=False):
    filters = [visible(db)]
    params = []
    guard = " AND f.automatic=0" if (term or view == "people") and not auto and has_automatic(db) else ""
    if view == "albums":
        filters.append("EXISTS(SELECT 1 FROM album_photos a WHERE a.photo_id=p.id AND a.name=?)")
        params.append(group)
    elif view == "videos":
        filters.append("p.kind='video'")
    else:
        filters.append("p.kind='photo'")
        if view == "people":
            filters.append(f"EXISTS(SELECT 1 FROM faces f WHERE f.photo_id=p.id AND f.name=?{guard})")
            params.append(group)
        elif view == "smart":
            filters.append(_category(db) + "=?")
            params.append(group)
        elif view == "map":
            if not re.fullmatch(r"-?[0-9]{1,5}:-?[0-9]{1,6}", group):
                raise ValueError("无效的地图位置")
            filters.extend((_COORDS, _GRID + "=?"))
            params.append(group)
        elif view == "months":
            filters.append("substr(p.taken,1,7)=?")
            params.append(group)
    if prefix:
        filters.append("p.taken LIKE ?")
        params.append(prefix + "%")
    if term:
        filters.append(f"EXISTS(SELECT 1 FROM faces f WHERE f.photo_id=p.id AND f.name=? COLLATE NOCASE{guard})")
        params.append(term)
    where = " FROM photos p WHERE " + " AND ".join(filters)
    if ranked is not None:
        # The model can only propose IDs. Read visible metadata again after inference.
        # Intersect with the requested view BEFORE slicing and retain model order.
        ids = list(dict.fromkeys(ranked))
        matched = {}
        for start in range(0, len(ids), 500):
            block = ids[start:start+500]
            slots = ",".join("?" for _ in block)
            rows = db.execute("SELECT p.id,p.path,p.taken,p.size,p.kind" + where +
                              f" AND p.kind='photo' AND p.id IN ({slots})", [*params, *block])
            matched.update((r["id"], r) for r in rows)
        visible_ids = [pk for pk in ids if pk in matched]
        rows = [matched[pk] for pk in visible_ids[offset:offset+limit]]
        return dict(total=len(visible_ids), items=_public(rows))
    total = db.execute("SELECT count(*)" + where, params).fetchone()[0]
    rows = db.execute("SELECT p.id,p.path,p.taken,p.size,p.kind" + where +
                      " ORDER BY p.taken DESC,p.id DESC LIMIT ? OFFSET ?", [*params, limit, offset])
    return dict(total=total, items=_public(rows))


def _public(rows):
    return [dict(id=r["id"], name=Path(r["path"]).name, taken=r["taken"], size=r["size"],
                 kind=r["kind"]) for r in rows]
