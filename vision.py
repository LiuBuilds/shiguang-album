"""Offline Chinese CLIP inference. Only pixel data is used for classification."""
from pathlib import Path
from functools import cached_property, lru_cache
import os
import numpy as np
from PIL import Image
import onnxruntime as ort
from tokenizers import Tokenizer

from model_assets import ASSETS
# An equal number of descriptions per class avoids bias from uneven max pooling.
PROMPTS = {
    "人物肖像": ("一个人的肖像照", "人物肖像摄影", "穿着制服的人物照片", "一张自拍照"),
    "亲子儿童": ("正在玩耍的小朋友", "小宝宝", "大人抱着孩子", "可爱的小女孩或小男孩"),
    "多人合影": ("一家人合照", "一群人的合影", "两个人的合照", "朋友聚会合影"),
    "自然风光": ("大自然风光", "山川河流和湖泊", "蓝天白云下的草地", "日落夜空美景"),
    "海滩水岸": ("海边的沙滩", "海岸风景", "大海和海浪", "沙滩度假海景"),
    "城市建筑": ("建筑物的照片", "城市街道风景", "高楼大厦", "古建筑和寺庙"),
    "花草植物": ("一朵鲜花", "绿植和树叶", "花卉植物特写", "开满花的花园"),
    "宠物动物": ("动物的照片", "可爱的猫咪", "宠物狗", "野生动物鸟类或昆虫"),
    "美食饮品": ("食物的照片", "餐桌上的美食", "饮料和咖啡", "水果和甜品"),
    "交通出行": ("交通工具", "公路上的车", "飞机火车和轮船", "发射升空的飞行器"),
    "家居日常": ("客厅和卧室", "房间内部装饰", "室内家居照片", "日常生活用品"),
    "截图文档": ("手机屏幕截图", "电脑网页截图", "聊天记录截屏", "纸质文件发票和证件"),
}
CATEGORIES = tuple(PROMPTS)
UNCERTAIN = 0.012

# Complement the short first-pass prompts with examples of composition and
# subject. Each category has the same number of additional text embeddings.
_REVIEW_PROMPTS = {
    "人物肖像": ("一个人面对镜头的半身照", "穿工作服的人物肖像", "人的脸部和上半身特写", "一位成年人在户外的照片"),
    "亲子儿童": ("小孩子的成长照片", "父母陪孩子玩耍", "婴幼儿的脸部特写", "儿童在户外活动"),
    "多人合影": ("几个人一起看着镜头", "家庭成员的集体照", "多人并排站着拍照", "两位朋友一起自拍"),
    "自然风光": ("山地森林的风景", "远处的山脉和天空", "户外草原田野的景色", "云彩和晚霞的风景照"),
    "海滩水岸": ("湖畔和河岸的风景", "沙滩边的海水", "海边礁石和海浪", "夕阳下的海面"),
    "城市建筑": ("城市天际线和楼房", "房屋的外观", "传统建筑和塔楼", "街道两旁的建筑"),
    "花草植物": ("盛开的花朵和花瓣", "盆栽植物", "树枝和叶子的近景", "花园里的花草"),
    "宠物动物": ("家里的宠物照片", "小动物脸部的特写", "鸟类和野生动物", "猫和狗的照片"),
    "美食饮品": ("盘子里的菜肴", "一杯饮料", "面包和糕点", "餐厅桌上的饭菜"),
    "交通出行": ("行驶的车辆", "路面上的汽车和摩托车", "天空中的飞行器", "轨道上的列车"),
    "家居日常": ("家里的家具和电器", "室内的桌椅和摆设", "生活物品的照片", "房间里的床和沙发"),
    "截图文档": ("手机应用界面的截屏", "文字表格和文档", "拍下的书本和纸张", "带文字的电子屏幕截图"),
}

def session(name):
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 2) // 2))
    opt.inter_op_num_threads = 1
    opt.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return ort.InferenceSession(str(ASSETS / (name + ".onnx")), opt,
                                providers=["CPUExecutionProvider"])


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


class Vision:
    def __init__(self):
        self.tokenizer = Tokenizer.from_file(str(ASSETS / "tokenizer.json")).compile()
        self.text_model = session("text")
        self.image_model = session("image")
        self.labels = self.texts([p for group in PROMPTS.values() for p in group])
        self.mean = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
        self.std = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)

    def texts(self, captions):
        tokens = [self.tokenizer.encode(t).ids for t in captions]
        width = min(52, max(map(len, tokens)))
        ids = np.zeros((len(tokens), width), dtype=np.int64)
        for dest, src in zip(ids, tokens):
            n = min(width, len(src))
            dest[:n] = src[:n]
            dest[n-1] = 102
        values = {"input_ids": ids, "attention_mask": (ids != 0).astype(np.int64)}
        return unit(self.text_model.run(None, values)[0])

    @lru_cache(maxsize=30)
    def query(self, phrase):
        return self.texts([phrase])[0]

    def _encode_image(self, image):
        photo = image.convert("RGB") if image.mode != "RGB" else image
        resized = photo.resize((224, 224), Image.Resampling.BICUBIC, reducing_gap=3.0)
        values = ((np.asarray(resized, dtype=np.float32) / 255 - self.mean) / self.std)
        tensor = np.ascontiguousarray(values.transpose(2, 0, 1)[None])
        vector = unit(self.image_model.run(None, {"pixel_values": tensor})[0])[0]
        if not np.isfinite(vector).all() or vector.shape != (512,):
            raise RuntimeError("视觉模型未生成有效向量")
        return vector

    def classify(self, image):
        vector = self._encode_image(image)
        scores = (self.labels @ vector).reshape(len(CATEGORIES), -1)
        # Use both the most specific prompt and the broader class context.
        match = scores.max(axis=1) * .78 + scores.mean(axis=1) * .22
        runner, best = match.argsort()[-2:]
        return CATEGORIES[best], float(match[best] - match[runner]), vector.astype("<f4").tobytes()

    @cached_property
    def _review_labels(self):
        extra = self.texts([p for key in CATEGORIES for p in _REVIEW_PROMPTS[key]])
        return np.concatenate([matrix.reshape(len(CATEGORIES), -1, 512)
                               for matrix in (self.labels, extra)], axis=1)

    def review(self, image: Image.Image, vector: bytes) -> tuple[str, float]:
        """Re-rank categories using cached full-frame evidence and up to two crops.

        The margin is a raw score difference, not a calibrated probability.
        """
        original = np.frombuffer(vector, dtype="<f4") if vector and len(vector) == 2048 else None
        valid = (original is not None and np.isfinite(original).all()
                 and .99 < float(original @ original) < 1.01)
        if not valid:
            # Recover from missing embeddings without a third image inference.
            original = self._encode_image(image)
        labels = self._review_labels

        def scores(view):
            evidence = np.sort(labels @ view, axis=1)
            return .56 * evidence[:, -1] + .26 * evidence[:, -2] + .18 * evidence.mean(axis=1)

        result = scores(original)
        weight = 1.
        # The wider view retains context. The tighter upper-central crop can
        # recover details of a face or foreground subject near the horizon.
        width, height = image.size
        for fraction, y, influence in ((.82, .5, .47), (.52, .385, .30))[:2 if valid else 1]:
            side = round(min(width, height) * fraction)
            if side < 48:
                break
            left = (width - side) // 2
            top = max(0, round(y * height - side / 2))
            local = self._encode_image(image.crop((left, top, left + side, top + side)))
            # De-emphasize crops dominated by backgrounds or unrelated objects.
            agreement = float(np.clip((original @ local - .40) / .45, 0., 1.))
            result += scores(local) * (influence * agreement)
            weight += influence * agreement
        result /= weight
        runner, best = result.argsort()[-2:]
        return CATEGORIES[best], float(result[best] - result[runner])


def rank(items, vector):
    if not items:
        return []
    matrix = np.frombuffer(b"".join(i["vector"] for i in items), dtype="<f4").reshape(len(items), 512)
    similarities = matrix @ vector
    order = (-similarities).argsort()[:100]
    # Reject weak best matches and weak tails independently. Similarity is
    # encoder-specific and never presented to the user as a probability.
    cutoff = max(.38, float(similarities[order[0]])-.028)
    if len(items)>=64:
        cutoff=max(cutoff, min(.41,float(np.median(similarities))+.055))
    order = [i for i in order if similarities[i] >= cutoff]
    return [items[i] for i in order]


if __name__ == "__main__":
    import time
    engine = Vision()
    sample = []
    for path in sorted(Path("qa_samples").glob("*")):
        if path.suffix not in (".jpg", ".png"):
            continue
        start = time.monotonic()
        with Image.open(path) as img:
            cat, gap, vec = engine.classify(img)
        print(path.name, cat, round(gap, 4), round(time.monotonic()-start, 3))
        sample.append(dict(name=path.name, vector=vec))
    for query in ["猫咪", "一杯咖啡", "鲜花", "中国古建筑", "宇航员", "拿着相机的人", "火箭发射"]:
        print(query, [r["name"] for r in rank(sample, engine.query(query))])
