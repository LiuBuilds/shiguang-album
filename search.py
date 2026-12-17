"""Combine verified people + dates with a visual query. Names never go to a remote service."""
from dataclasses import dataclass, field
from pathlib import Path
import re
import unicodedata

import numpy as np
from places import in_shenzhen
from vision import CATEGORIES, rank

DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)(?:\s*(?:年|[-./])\s*(\d{1,2})(?:\s*(?:月|[-./])\s*(\d{1,2})\s*[日号]?|\s*月)?|\s*年)?")
SEPARATORS = " 、，,+&和与跟及在的于"
SHENZHEN = re.compile(r"(?:广东省?)?深圳市?|(?<![a-z])shenzhen(?![a-z])")
MEALS = {"吃饭","用餐","就餐","聚餐","吃东西","吃晚饭","吃午饭","吃早饭"}

def clean(text):
    return unicodedata.normalize("NFKC",text).strip().casefold()


@dataclass
class SearchResult:
    items: list
    note: str
    inferred: bool = False
    hint: str = ""
    alternatives: tuple = ()


def meal_evidence(items, engine):
    """Require two specific dining descriptions before trying a face comparison."""
    if not items:
        return []
    prompts = ("人们正在餐桌旁吃饭", "餐厅里吃饭的人", "大家围着桌子聚餐",
               "餐桌前的人", "人们在餐厅用餐")
    vectors = np.stack([engine.query(prompt) for prompt in prompts], axis=1)
    matrix = np.frombuffer(b"".join(i["vector"] for i in items), "<f4").reshape(-1,512)
    support = np.sort(matrix @ vectors, axis=1)[:, -2]
    return [items[k] for k in (-support).argsort()[:100] if support[k] >= .38]


@dataclass
class Plan:
    items: list
    names: list
    date: str
    scene: str
    note: str
    city: str = ""
    scope: list = field(default_factory=list)
    references: list = field(default_factory=list)
    labelled: set = field(default_factory=set)
    missing_gps: int = 0
    without_name: str = ""
    without_city: str = ""

    def results(self, engine):
        if not self.items or not self.scene:
            return self.items
        # The action is more specific than a food category or a filename match.
        text = self.scene
        if text in MEALS:
            text = "人们正在餐桌旁" + text
        return rank(self.items, engine.query(text))

    def evaluate(self, engine, catalog, cancelled=lambda:False):
        hits = self.results(engine)
        if self.names and self.scene in MEALS and not hits:
            hits = meal_evidence(self.items, engine)
        alternatives = []
        if self.names and self.without_name:
            alternatives.append(("不限人物", self.without_name))
        if self.city and self.without_city:
            alternatives.append(("不限地点", self.without_city))
        note = self.note
        if self.city and self.missing_gps:
            note += f"   ·   已排除 {self.missing_gps:,} 张无定位照片"
        if hits:
            if self.names:
                note += "   ·   含手动或自动标记，可在「标记人物」中更正。"
            if self.date and any(x.get("taken_source")!="exif" for x in hits):
                note += "   ·   部分日期来自文件修改时间。"
            return SearchResult(hits, note)
        hint = "没有达到相关度门槛的照片。"
        if not self.scope:
            hint = "没有符合日期和地点的照片。" if self.city else "该日期范围内没有照片。"
        if len(self.names) == 1:
            name = self.names[0]
            if not self.references:
                hint = f"还没有「{name}」的标记。请打开一张照片，点「标记人物」保存姓名。"
            elif not self.items:
                hint = f"已标记「{name}」的 {len(self.references)} 张照片中，没有符合其他条件的照片。"
            else:
                hint = f"符合条件的 {len(self.items)} 张「{name}」照片中，没有高相关的场景。"
            if self.scene and self.scope and self.references and not cancelled():
                from person_search import candidates
                others = [i for i in self.scope if i["id"] not in self.labelled]
                if self.scene in MEALS:
                    pool = meal_evidence(others, engine)
                else:
                    pool = rank(others, engine.query(self.scene))
                if pool:
                    manual_ids = catalog.manual_people().get(name, set())
                    refs = [p for p in self.references if p["id"] in manual_ids]
                    matches, reason = candidates(pool, refs, name, catalog, cancelled)
                    if matches:
                        note += f"\n人脸与「{name}」相似，尚未标记。打开照片，点「标记人物」核对并保存。"
                        return SearchResult(matches, note, True, alternatives=tuple(alternatives))
                    if reason:
                        hint += "\n" + reason
        return SearchResult([], note, hint=hint, alternatives=tuple(alternatives))


def plan(text, items, people):
    remaining = clean(text).strip("*「」“”\"。！？?! ")
    remaining = re.sub(r"(?:的)?(?:照片|相片|图片)$","",remaining).strip()
    selected = []
    ids = None
    # Resolve full names first so “小明” does not also match “明”.
    for name in sorted(people, key=len, reverse=True):
        token = clean(name)
        if not token:
            continue
        pattern = re.escape(token)
        if token[0].isascii() and token[0].isalpha():
            pattern = "(?<![a-z])" + pattern
        if token[-1].isascii() and token[-1].isalpha():
            pattern += "(?![a-z])"
        if re.search(pattern,remaining):
            selected.append(name)
            remaining = re.sub(pattern," ",remaining)
            ids = people[name].copy() if ids is None else ids.intersection(people[name])
    if not selected:
        unknown = re.match(r"^([\u4e00-\u9fff]{2,4})\s*在\s*(?=(?:19|20)\d{2}\s*年)", remaining)
        if unknown and not SHENZHEN.search(unknown[1]) and unknown[1] not in MEALS | set(CATEGORIES) | {"拍摄","拍的","我们","大家","孩子","宝宝","全家","照片","合影","合照"}:
            selected.append(unknown[1])
            ids = set()
            remaining = remaining[unknown.end():]
    date = ""
    date_match = DATE.search(remaining)
    if date_match:
        date = "-".join(f"{int(x):02d}" for x in date_match.groups() if x)
        remaining = remaining[:date_match.start()] + " " + remaining[date_match.end():]
    city = "深圳" if SHENZHEN.search(remaining) else ""
    if city:
        remaining = SHENZHEN.sub(" ",remaining)
    refs = [i for i in items if i["id"] in ids] if ids is not None else []
    scope = [i for i in items if i["taken"].startswith(date)]
    missing_gps = 0
    if city:
        missing_gps = sum(p.get("latitude") is None or p.get("longitude") is None for p in scope)
        scope = [i for i in scope if in_shenzhen(i.get("latitude"), i.get("longitude"))]
    subset = [i for i in scope if i["id"] in ids] if ids is not None else scope
    filters = []
    if selected:
        filters.append("人物  " + "、".join(selected))
    if date:
        filters.append("日期  " + date)
    if city:
        filters.append("地点  " + city + "（GPS）")
    if selected:
        remaining = re.sub(r"^\s*用户\s*", "",remaining)
    remaining = re.sub(r"\s+"," ",remaining.strip(SEPARATORS)).strip()
    def make(scene):
        no_name = " ".join(s for s in (date, city, remaining) if s)
        no_city = " ".join(s for s in ("和".join(selected), date, remaining) if s)
        return Plan(subset,selected,date,scene,"   ·   ".join(filters),city,scope,refs,
                    ids or set(),missing_gps,no_name,no_city)
    if filters and not remaining:
        return make("")
    if remaining in ("合影","合照","多人合影") and len(selected)>1:
        return make("")
    if remaining in ("合影","合照"):
        remaining="多人合影"
    if remaining in CATEGORIES:
        subset = [i for i in subset if i["category"] == remaining]
        filters.append("分类  "+remaining)
        return make("")
    files = [i for i in subset if remaining and remaining in clean(Path(i["path"]).name)]
    if files and not filters:
        return Plan(files,selected,date,"","按文件名匹配")
    scene = remaining or clean(text)
    filters.append(f"「{scene}」  ·  仅显示高相关结果，最多 100 张。")
    return make(scene)
