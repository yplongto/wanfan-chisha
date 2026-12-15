from __future__ import annotations

import base64
import ctypes
import gc
import json
import logging
import math
import os
import re
import sys
import threading
from collections.abc import Iterable
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Literal, NotRequired, TypedDict
from unicodedata import normalize

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from app.collector import _parse_ingredient
from app.pricing import ingredient_key
from app.store import infer_fridge_defaults


_LOG = logging.getLogger(__name__)
# Serialize the whole local pipeline so waiting requests do not retain decoded images.
_MODEL_LOCK = threading.RLock()
_U2NET_SESSION = None
_U2NET_PATH: Path | None = None
# The slim Linux image uses glibc. Return free inference buffers between models on small workers.
_MALLOC_TRIM = getattr(ctypes.CDLL(None), "malloc_trim", None) if sys.platform == "linux" else None
_EMBEDDINGS_PATH = Path(__file__).resolve().parent / "data" / "ingredient_embeddings.npz"
_MAX_IMAGE_PIXELS = 4_000_000
_MAX_CUTOUT_PNG_BYTES = 220 * 1024
_MODES = {"fridge": 6, "recipe": 5}
_VISUAL_PRIOR_PENALTY = {
    **dict.fromkeys(("一次性手套", "湿巾", "抽纸", "垃圾袋", "密封袋", "冰袋", "洗发水", "沐浴露", "洗手液", "洗洁精", "面膜"), 0.075),
    **dict.fromkeys(("鸡精", "五香粉", "八角", "紫菜", "海带", "鹌鹑蛋", "鸭蛋", "皮蛋", "蛋白粉"), 0.060),
    **dict.fromkeys(("汤圆", "茶叶", "淀粉", "榨菜", "火锅底料", "红豆", "黄豆", "板栗", "红枣", "芋头"), 0.045),
}
_CLOSE_INGREDIENTS = {
    "西红柿": "番茄", "圣女果": "番茄", "油菜": "青菜", "生菜": "青菜",
    "卷心菜": "包菜", "甘蓝": "包菜", "彩椒": "青椒", "甜椒": "青椒",
    "五花肉": "猪肉", "牛腩": "牛肉", "肥牛": "牛肉", "鸡翅": "鸡肉",
    "蘑菇": "口蘑", "马铃薯": "土豆", "芝士": "奶酪",
}
_OCR_ALIASES = {
    "花生酱": ("四季宝", "skippy", "peanut butter"),
    "芝麻酱": ("麻酱", "sesame paste", "tahini"),
    "老干妈": ("油辣椒", "风味豆豉", "lao gan ma"),
    "生抽": ("味极鲜", "特级生抽", "light soy sauce"),
    "老抽": ("dark soy sauce",),
    "蚝油": ("oyster sauce",),
    "沙拉酱": ("丘比", "蛋黄酱", "千岛酱", "mayonnaise"),
    "番茄酱": ("番茄沙司", "ketchup"),
    "豆瓣酱": ("郫县豆瓣", "郫县豆瓣酱"),
    "腐乳": ("豆腐乳",),
    "榨菜": ("乌江",),
    "香醋": ("镇江香醋",),
    "陈醋": ("老陈醋", "山西陈醋"),
    "炼乳": ("炼奶",),
    "咖喱块": ("咖喱", "百梦多"),
    "香油": ("芝麻油",),
    "酸奶": ("安慕希", "纯甄", "莫斯利安", "风味发酵乳"),
    "牛奶": ("优诺", "鲜牛奶", "纯牛奶", "巴氏杀菌乳", "调制乳", "每日鲜语", "光明", "特仑苏", "金典"),
    "鸡琵琶腿": ("生鲜鸡琵琶腿", "琵琶腿", "鸡小腿", "chicken drumsticks", "drumsticks", "drumsticys"),
    "鸡胸肉": ("生鲜鸡胸肉", "鸡大胸", "鸡小胸", "chicken breast"),
    "鸡腿肉": ("无骨鸡腿肉", "去骨鸡腿肉", "鸡上腿"),
    "红酸汤": ("玉梦红酸汤", "凯里红酸汤", "贵州红酸汤", "酸汤"),
    "豆腐": ("内酯豆腐", "嫩豆腐", "老豆腐", "北豆腐", "南豆腐", "卤水豆腐", "盒装豆腐", "绢豆腐", "千页豆腐"),
    "肉桂面包": ("肉桂卷", "肉桂包", "肉桂吐司"),
    "面包": ("全麦面包", "欧包", "贝果", "可颂", "法棍", "吐司面包", "手撕面包"),
    "魔芋面": ("代餐魔芋面", "魔芋凉面", "魔芋丝"),
    "牛筋丸": ("牛肉丸", "潮汕牛筋丸", "手打牛筋丸"),
    "冻饺子": ("速冻水饺", "水饺", "手工水饺"),
    "苹果苏打": ("苹果苏打水",),
    "柑橘苏打": ("柑橘苏打水",),
    "苏打水": ("气泡水", "苏打气泡水"),
    "苹果汁": ("苹果nfc", "nfc苹果汁", "nfc果汁"),
    "白萝卜": ("白玉萝卜", "青萝卜"),
    "年糕": ("切片年糕", "水磨年糕", "宁波年糕"),
    "豆浆": ("醇豆浆", "豆奶", "豆乳", "豆浆饮料", "豆漿", "soy milk", "soymilk"),
    "椰奶": ("椰汁",),
    "芝士": ("干酪", "奶酪"),
    "淡奶油": ("稀奶油",),
    "锡纸": ("铝箔", "铝箔纸"),
    "厨房纸": ("厨房用纸", "厨房纸巾"),
    "抽纸": ("面巾纸",),
    "密封袋": ("保鲜袋", "自封袋"),
    "热水壶": ("电热水壶", "烧水壶", "电水壶", "恒温壶", "开水壶"),
    "水杯": ("杯子", "随行杯"),
    "吸管杯": ("带吸管杯",),
    "保温壶": ("保温水壶",),
    "茶壶": ("泡茶壶",),
    "桶装水": ("农夫山泉", "怡宝", "大桶水"),
    "矿泉水": ("饮用天然水", "饮用纯净水"),
    "可乐": ("可口可乐", "百事可乐"),
}
_OCR_ALIAS_NAMES = {alias: name for name, aliases in _OCR_ALIASES.items() for alias in aliases}
_OCR_EXTRA_PRODUCTS = {
    **dict.fromkeys(("白醋", "菜籽油", "玉米油", "葵花籽油", "香醋", "豆浆", "红酸汤", "牛奶", "苹果苏打", "柑橘苏打", "苏打水", "苹果汁"), "瓶"),
    **dict.fromkeys(("鸡琵琶腿", "鸡胸肉", "鸡腿肉", "魔芋面", "牛筋丸", "冻饺子", "年糕"), "袋"),
    "豆腐": "盒",
    "肉桂面包": "个",
    "面包": "个",
    "白萝卜": "根",
    "桶装水": "桶",
    "椰子水": "",
}
_CONTAINER_UNITS = {
    **dict.fromkeys((
        "水杯", "保温杯", "吸管杯", "马克杯", "玻璃杯", "杯子", "热水壶", "保温壶", "茶壶", "冷水壶",
        "保鲜盒", "收纳盒", "餐盒", "调料罐", "碗", "盘子", "厨房秤",
    ), "个"),
    **dict.fromkeys(("电饭煲", "空气炸锅", "咖啡机", "榨汁机"), "台"),
    "锅": "口",
    "矿泉水瓶": "瓶",
}
_HOUSEHOLD_PRODUCTS = _CONTAINER_UNITS.keys() | {
    "砧板", "菜板", "菜刀", "筷子", "勺子", "抹布", "洗碗海绵", "保鲜膜", "锡纸", "烘焙纸",
    "厨房纸", "抽纸", "垃圾袋", "密封袋", "一次性手套", "湿巾", "洗洁精", "洗碗块", "洗衣液",
    "洗发水", "沐浴露", "洗手液", "护肤品", "面膜", "牙膏", "药品", "冰袋",
}
_OCR_METADATA = re.compile(
    r"配料(?:表)?|营养(?:成分)?|生产(?:日期|商|厂家)|保质期|(?:股份)?有限公司|"
    r"地址|电话|热线|标准(?:号|代号)?|许可证|贮存|储存|食用方法"
)
_OCR_NUTRITION = re.compile(r"^\s*(?:蛋白质|(?:反式|饱和)?脂肪|碳水|能量|每\s*100|nrv\b|(?:钠|钙|维生素\s*[a-z]*)\s*[:\d])")
_OCR_QUALIFIERS = re.compile(r"原味|香甜|柔滑|特级|精选|风味|发酵|添加|含量|低糖|低脂|无糖|零糖")
_OCR_NOISE = re.compile(r"正大食品|世界乒联|官方合作(?:伙伴)?")
_OCR_PRODUCT_NAME = re.compile(
    r"[\u3400-\u9fff]{1,7}[腿翅胸排爪肚肝筋腱腩条片块丝丁馅丸饺包卷饼糕腐干皮竹汤煲粥面粉米线奶酪乳浆汁水茶咖酒醋油酱盐糖精料椒葱蒜姜菜瓜果豆菇菌笋藕薯芋蛋鱼虾蟹贝蛤蚝螺肉肠纸膜袋液膏盒罐杯壶]"
)
_OCR_HOUSEHOLD_SUFFIXES = tuple("盒壶杯锅碗盘袋膜纸机秤刀板布刷架桶瓶")
_OCR_WORD = re.compile(r"[\u3400-\u9fff]+(?:nfc)?|nfc[\u3400-\u9fff]+|[a-z]+(?:[ -]+[a-z]+)*")
_OCR_UNITS = {
    "g": "克", "克": "克", "kg": "千克", "千克": "千克",
    "ml": "毫升", "mi": "毫升", "毫升": "毫升", "l": "升", "升": "升",
}
_OCR_AMOUNT_PATTERN = r"(\d+(?:\.\d+)?)\s*(千克|毫升|kg|ml|mi|g|克|l|升)(?![a-z])"
_OCR_AMOUNT = re.compile(rf"(?<![0-9.a-z%-]){_OCR_AMOUNT_PATTERN}")
_OCR_AMOUNT_LABEL = r"净含量|净重|规格|容量|net\s*wt|净量"
_OCR_LABELED_AMOUNT = re.compile(rf"(?:{_OCR_AMOUNT_LABEL})[\s:()]*{_OCR_AMOUNT_PATTERN}")
_RECIPE_DISH_TITLE = re.compile(r"[炒煎蒸炖焖烩拌][\u3400-\u9fff]+|红烧|清蒸|油炸|干锅|[汤羹煲炖焗]$")


class PhotoIngredient(TypedDict):
    name: str
    amount: float | None
    unit: str
    confidence: float
    kind: NotRequired[Literal["生活用品", "食材"]]


def _find_model(filename: str) -> Path | None:
    configured = os.getenv("VISION_MODEL_DIR")
    folders = [Path("/app/models"), Path(__file__).resolve().parents[1] / "models"]
    if configured:
        folders.insert(0, Path(configured))
    return next((folder / filename for folder in folders if (folder / filename).is_file()), None)


def _session_options():
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.enable_mem_pattern = False
    options.enable_cpu_mem_arena = False
    return options


def _run_model(path: Path, inputs: Iterable[np.ndarray]) -> list[np.ndarray]:
    global _U2NET_PATH, _U2NET_SESSION
    import onnxruntime as ort

    with _MODEL_LOCK:
        cache = path.name == "u2netp.onnx"
        if cache and path != _U2NET_PATH:
            _U2NET_SESSION = _U2NET_PATH = None
        session = _U2NET_SESSION if cache else None
        if session is None:
            session = ort.InferenceSession(str(path), sess_options=_session_options(), providers=["CPUExecutionProvider"])
            if cache:
                _U2NET_SESSION, _U2NET_PATH = session, path
        try:
            input_name = session.get_inputs()[0].name
            output_name = session.get_outputs()[0].name
            return [session.run([output_name], {input_name: value})[0] for value in inputs]
        finally:
            if not cache:
                del session
                gc.collect()
            if _MALLOC_TRIM is not None:
                _MALLOC_TRIM(ctypes.c_size_t(0))


def _read_image(image_bytes: bytes) -> Image.Image:
    # Avoid decoding full-resolution images while an ONNX session is allocating inference buffers.
    with _MODEL_LOCK:
        try:
            with Image.open(BytesIO(image_bytes), formats=("JPEG", "PNG", "WEBP")) as image:
                if image.width * image.height > _MAX_IMAGE_PIXELS:
                    raise ValueError("图片像素过多，请缩小后再试。")
                image.draft("RGB", (960, 960))
                image.thumbnail((960, 960), Image.Resampling.LANCZOS)
                ImageOps.exif_transpose(image, in_place=True)
                has_alpha = "A" in image.getbands() or "transparency" in image.info
                return image.convert("RGBA" if has_alpha else "RGB")
        except (OSError, SyntaxError, Image.DecompressionBombError) as error:
            raise ValueError("无法读取图片。") from error


def _model_mask(rgb: Image.Image, path: Path) -> Image.Image | None:
    pixels = np.asarray(rgb.resize((320, 320), Image.Resampling.BILINEAR), dtype=np.float32)
    pixels /= 255.0
    pixels -= np.array([0.485, 0.456, 0.406], dtype=np.float32)
    pixels /= np.array([0.229, 0.224, 0.225], dtype=np.float32)
    pixels = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])
    output = _run_model(path, [pixels])[0][0, 0]
    low, high = float(output.min()), float(output.max())
    if not math.isfinite(high - low) or high - low < 1e-6:
        return None
    normalized = (output - low) / (high - low)
    transition = np.clip((normalized - 0.18) / (0.62 - 0.18), 0.0, 1.0)
    alpha = (255 * transition**2 * (3 - 2 * transition)).astype(np.uint8)
    return Image.fromarray(alpha).resize(rgb.size, Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(0.6))


def _border_mask(rgb: Image.Image) -> Image.Image:
    with _MODEL_LOCK:
        pixels = np.array(rgb, dtype=np.float32)
        border = np.concatenate((pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]))
        color = np.median(border, axis=0)
        spread = np.percentile(np.linalg.norm(border - color, axis=1), 70)
        tolerance = float(np.clip(spread + 14, 25, 70))
        pixels -= color
        similar = np.einsum("ijk,ijk->ij", pixels, pixels) <= tolerance**2
        del pixels
        # The padded rim connects all four sides. Flood fill leaves enclosed color matches as foreground.
        padded = np.pad(similar.astype(np.uint8), 1, constant_values=1)
        try:
            import cv2
        except ImportError:
            fallback = Image.fromarray(padded).copy()
            ImageDraw.floodfill(fallback, (0, 0), 2)
            padded = np.asarray(fallback)
        else:
            cv2.floodFill(padded, None, (0, 0), 2, flags=4)
        connected = padded[1:-1, 1:-1] == 2
        return Image.fromarray(np.where(connected, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.8))


def _usable_mask(alpha: Image.Image) -> bool:
    return 0.03 <= np.mean(np.asarray(alpha) > 128) <= 0.97


def _cutout_canvas(image: Image.Image, size: int) -> Image.Image:
    subject_side = round(size * 0.88)
    scale = subject_side / max(image.size)
    width, height = (max(1, round(length * scale)) for length in image.size)
    canvas = Image.new("RGBA", (size, size))
    canvas.paste(image.resize((width, height), Image.Resampling.LANCZOS), ((size - width) // 2, (size - height) // 2))
    pixels = np.array(canvas)
    pixels[pixels[..., 3] == 0] = 0
    return Image.fromarray(pixels)


def _png_bytes(image: Image.Image) -> bytes:
    with BytesIO() as buffer:
        image.save(buffer, format="PNG", compress_level=3)
        return buffer.getvalue()


def remove_background_to_png(image_bytes: bytes) -> tuple[bytes, bool]:
    with _MODEL_LOCK:
        png, cutout, _ = _cutout_png(_read_image(image_bytes))
        return png, cutout


def _cutout_png(image: Image.Image) -> tuple[bytes, bool, Image.Image]:
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    alpha = image.getchannel("A") if image.mode == "RGBA" else None
    if alpha is None or alpha.getextrema() == (255, 255):
        alpha = None
        if (path := _find_model("u2netp.onnx")) is not None:
            try:
                alpha = _model_mask(rgb, path)
            except Exception as error:
                _LOG.warning("U2Net photo processing failed (%s)", type(error).__name__)
        if alpha is None or not _usable_mask(alpha):
            alpha = _border_mask(rgb)
            if not _usable_mask(alpha):
                alpha = None

    box = alpha.getbbox() if alpha is not None else None
    if alpha is not None:
        image = rgb
        image.putalpha(alpha)
        if box is not None:
            image = image.crop(box)
    else:
        image = rgb.convert("RGBA")

    cutout = box is not None
    for size in (512, 448):
        canvas = _cutout_canvas(image, size)
        png = _png_bytes(canvas)
        if len(png) <= _MAX_CUTOUT_PNG_BYTES:
            return png, cutout, canvas

    # Keep the truecolor canvas for classification even when the stored PNG needs a palette.
    indexed = canvas.quantize(colors=255, method=Image.Quantize.FASTOCTREE)
    # Reserve palette index 255 for fully transparent pixels so quantization cannot tint them.
    indexed.paste(255, mask=canvas.getchannel("A").point([255] + [0] * 255))
    palette = indexed.getpalette("RGBA")
    palette.extend([0] * (1024 - len(palette)))
    palette[-4:] = [0, 0, 0, 0]
    indexed.putpalette(palette, rawmode="RGBA")
    return _png_bytes(indexed), cutout, canvas


@lru_cache(maxsize=1)
def _ingredient_embeddings() -> tuple[list[str], list[str], np.ndarray]:
    with np.load(_EMBEDDINGS_PATH, allow_pickle=False) as data:
        return data["names"].tolist(), data["units"].tolist(), data["embeddings"].astype(np.float32)


def _ocr_extract_lines(rgb: Image.Image) -> list[tuple[str, float]]:
    if min(rgb.size) < 30:
        return []
    with _MODEL_LOCK:
        ocr = None
        try:
            import cv2
            from rapidocr_onnxruntime import RapidOCR

            cv2.setNumThreads(1)
            ocr = RapidOCR(
                det_use_cuda=False, rec_use_cuda=False, cls_use_cuda=False,
                use_angle_cls=False, use_cls=False,
                intra_op_num_threads=1, inter_op_num_threads=1,
                det_limit_side_len=960, det_limit_type="max", max_side_len=960, rec_batch_num=1,
            )
            results, _ = ocr(rgb)
            return [(text, float(score)) for _, text, score in results or []]
        except Exception as error:
            _LOG.warning("RapidOCR photo analysis failed (%s)", type(error).__name__)
            return []
        finally:
            del ocr
            gc.collect()
            if _MALLOC_TRIM is not None:
                _MALLOC_TRIM(ctypes.c_size_t(0))


@lru_cache(maxsize=1)
def _ocr_catalog() -> tuple[dict[str, str], dict[str, str], list[str]]:
    names, units, _ = _ingredient_embeddings()
    units_by_name = {**dict(zip(names, units)), **_CONTAINER_UNITS, **_OCR_EXTRA_PRODUCTS}
    names_by_keyword = {**{name: name for name in units_by_name}, **_OCR_ALIAS_NAMES}
    keywords = sorted((key for key in names_by_keyword if len(key) >= 2), key=len, reverse=True)
    return units_by_name, names_by_keyword, keywords


def _parse_ocr_items(lines: list[tuple[str, float]]) -> list[PhotoIngredient]:
    confident_lines = [(normalize("NFKC", text).casefold(), score) for text, score in lines if score >= 0.55]
    if not confident_lines:
        return []
    units, names, keywords = _ocr_catalog()
    items: dict[str, PhotoIngredient] = {}
    quantity_lines: list[str] = []
    for line, score in confident_lines:
        label = _OCR_METADATA.search(line)
        if label:
            line = line[:label.start()]
        if _OCR_NUTRITION.search(line):
            continue
        quantity_lines.append(line)
        line = _OCR_NOISE.sub(" ", re.split(_OCR_AMOUNT_LABEL, line, maxsplit=1)[0])
        line = re.sub(r"\s*nfc\s*", "nfc", line)
        for word in _OCR_WORD.findall(line):
            household_suffix = word.endswith(_OCR_HOUSEHOLD_SUFFIXES)
            keyword = word if word in names else next((
                key for key in keywords if word.endswith(key) and (not household_suffix or names[key] in _HOUSEHOLD_PRODUCTS)
            ), None)
            if keyword is None and not household_suffix:
                keyword = next((key for key in keywords if key in word), None)
            unknown_household = keyword is None and household_suffix and 1 < len(word) <= 36
            if keyword is not None:
                name, confidence = names[keyword], round(score, 3)
            elif score >= 0.65 and (
                unknown_household or (_OCR_PRODUCT_NAME.fullmatch(word) and not _OCR_QUALIFIERS.search(word))
            ):
                name, confidence = word, round(min(0.9, score), 3)
            else:
                continue
            if name not in items or items[name]["confidence"] < confidence:
                item: PhotoIngredient = {"name": name, "amount": None, "unit": units.get(name, ""), "confidence": confidence}
                if unknown_household:
                    item["kind"] = "生活用品"
                items[name] = item

    if len(items) == 1:
        item = next(iter(items.values()))
        if item["name"] in _CONTAINER_UNITS or item.get("kind") == "生活用品":
            return [item]
        text = "\n".join(quantity_lines)
        labeled_match = _OCR_LABELED_AMOUNT.search(text)
        match = labeled_match or _OCR_AMOUNT.search(text)
        if match is not None:
            amount = float(match[1])
            unit = _OCR_UNITS[match[2]]
            if 0 < amount <= 1_000_000 and (labeled_match is not None or unit in ("千克", "升") or amount >= 15):
                item.update(amount=amount, unit=unit)
    return list(items.values())


def _vision_inputs(rgb: Image.Image, *, single_subject: bool) -> Iterable[np.ndarray]:
    width, height = rgb.size
    boxes = [(0, 0, width, height)]
    if single_subject:
        x, y = round(width * 0.10), round(height * 0.10)
        boxes.append((x, y, width - x, height - y))
    else:
        crop_width, crop_height = max(1, round(width * 0.65)), max(1, round(height * 0.65))
        boxes.extend((x, y, x + crop_width, y + crop_height) for y in (0, height - crop_height) for x in (0, width - crop_width))
    for box in boxes:
        crop = rgb.crop(box).resize((256, 256), Image.Resampling.BICUBIC)
        pixels = np.asarray(crop, dtype=np.float32) / 255.0
        yield np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])


def _mobileclip_ingredients(rgb: Image.Image, path: Path, *, single_subject: bool = False) -> list[PhotoIngredient]:
    names, units, embeddings = _ingredient_embeddings()
    features = np.concatenate(_run_model(path, _vision_inputs(rgb, single_subject=single_subject)), axis=0)
    norms = np.linalg.norm(features, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or (norms == 0).any():
        raise ValueError("Invalid MobileCLIP embeddings")
    scores = (features / norms) @ embeddings.T
    scores -= np.array([_VISUAL_PRIOR_PENALTY.get(name, 0.0) for name in names], dtype=np.float32)
    full, peaks = scores[0], scores[1:].max(axis=0)
    if single_subject:
        best_scores = np.maximum(full, peaks)
        first, second = np.argsort(-best_scores, kind="stable")[:2]
        candidates = {}
        if best_scores[first] >= 0.17:
            candidates[first] = float(best_scores[first])
            if best_scores[second] >= 0.21 and best_scores[first] - best_scores[second] <= 0.025:
                candidates[second] = float(best_scores[second])
    else:
        ranked_full = np.argsort(-full, kind="stable")
        candidates = {index: float(full[index]) for index in ranked_full[:3] if full[index] >= 0.20}
        for index in np.flatnonzero(peaks >= 0.235):
            candidates[index] = max(candidates.get(index, 0.0), float(peaks[index]))
        if not candidates:
            candidates = {index: float(full[index]) for index in ranked_full[:2] if full[index] >= 0.17}
    return [
        {"name": names[index], "amount": None, "unit": units[index], "confidence": round(score, 3)}
        for index, score in sorted(candidates.items(), key=lambda match: -match[1])
    ]


def _photo_ingredient_key(name: str) -> str:
    key = ingredient_key(name)
    return _CLOSE_INGREDIENTS.get(key, key)


def _photo_ingredient_kind(name: str, detected: str | None) -> Literal["生活用品", "食材"]:
    return "生活用品" if name in _HOUSEHOLD_PRODUCTS or detected == "生活用品" else "食材"


def _merge_ingredients(items: Iterable[PhotoIngredient], *, mode: str) -> list[PhotoIngredient]:
    unique: dict[str, PhotoIngredient] = {}
    for item in items:
        unique.setdefault(_photo_ingredient_key(item["name"]), item)
        if len(unique) == _MODES[mode]:
            break
    if mode != "fridge":
        return list(unique.values())
    classified: list[PhotoIngredient] = []
    for item in unique.values():
        name = normalize("NFKC", item["name"]).casefold()
        name = _OCR_ALIAS_NAMES.get(name, name)
        item = {**item, "kind": _photo_ingredient_kind(name, item.get("kind"))}
        if default_unit := _CONTAINER_UNITS.get(name):
            unit = normalize("NFKC", item["unit"]).strip().casefold()
            if not unit or unit in _OCR_UNITS:
                item.update(amount=None, unit=default_unit)
        classified.append(item)
    return classified


def _text_ingredients(text: str, *, mode: str) -> list[PhotoIngredient]:
    items: list[PhotoIngredient] = []
    chunks = [chunk.strip() for chunk in re.split(r"[,，;；\r\n、。]+|以及|和", normalize("NFKC", text)) if chunk.strip()]
    for chunk in chunks:
        parsed = _parse_ingredient(chunk, allow_unmeasured=True)
        if parsed:
            item, measured = parsed
            if mode == "recipe" and len(chunks) == 1 and not measured and _RECIPE_DISH_TITLE.search(chunk):
                _, names, _ = _ocr_catalog()
                if chunk.casefold() not in names and item.name not in names:
                    continue
            unit = item.unit if measured else infer_fridge_defaults(item.name)[1]
            items.append({"name": item.name, "amount": item.amount if measured else None, "unit": unit, "confidence": 1.0})
    return items


def _color_ingredients(rgb: Image.Image) -> list[PhotoIngredient]:
    hsv = np.asarray(rgb.resize((64, 64), Image.Resampling.BILINEAR).convert("HSV"))
    hue, saturation, value = hsv.transpose(2, 0, 1)
    vivid = (saturation > 105) & (value > 70)
    bands = [
        ("番茄", "个", (hue <= 7) | (hue >= 248)),
        ("胡萝卜", "根", (hue > 7) & (hue <= 25)),
        ("香蕉", "根", (hue > 25) & (hue <= 44)),
        ("青菜", "把", (hue > 44) & (hue <= 108)),
    ]
    name, unit, share = max(((name, unit, np.mean(vivid & band)) for name, unit, band in bands), key=lambda item: item[2])
    return [{"name": name, "amount": None, "unit": unit, "confidence": round(float(share) * 0.35, 3)}] if share >= 0.12 else []


def _vision_llm(rgb: Image.Image, mode: str, text: str) -> list[PhotoIngredient] | None:
    for config in (("VISION_API_KEY", "VISION_MODEL", "VISION_API_BASE_URL"), ("LLM_API_KEY", "LLM_VISION_MODEL", "LLM_BASE_URL")):
        api_key, model, base_url = (os.getenv(name, "").strip() for name in config)
        if api_key and model and base_url:
            break
    else:
        return None

    image_buffer = BytesIO()
    rgb.save(image_buffer, format="JPEG", quality=85)
    data_url = "data:image/jpeg;base64," + base64.b64encode(image_buffer.getvalue()).decode("ascii")
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    example: PhotoIngredient = {"name": "番茄", "amount": None, "unit": "个", "confidence": 0.8}
    subject = "菜谱照片中的食材"
    instructions = ""
    if mode == "fridge":
        subject = "冰箱照片中的食材、饮品包装及常见厨房日用品和生活用品"
        example["kind"] = "食材"
        instructions = "kind 只填写食材或生活用品，饮品归入食材。器皿的容量不作为库存数量。"
    prompt = (
        f"识别{subject}，最多返回 {_MODES[mode]} 项。"
        f'仅输出 JSON：{json.dumps({"ingredients": [example]}, ensure_ascii=False)}。'
        f"{instructions}无法辨认时返回空数组，数量不确定时用 null。"
    )
    response = httpx.post(
        url,
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "max_tokens": 512,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": [{"type": "text", "text": f"补充说明：{text}"}, {"type": "image_url", "image_url": {"url": data_url}}]},
            ],
        },
        timeout=8.0,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"].strip()
    if content.startswith("```"):
        content = content.removeprefix("```").removeprefix("json").removesuffix("```").strip()
    ingredients = json.loads(content)["ingredients"]
    if not isinstance(ingredients, list):
        raise ValueError("Invalid vision LLM ingredients")
    items: list[PhotoIngredient] = []
    for entry in ingredients:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"].strip():
            raise ValueError("Invalid vision LLM ingredient")
        amount = entry.get("amount")
        confidence = entry.get("confidence", 0.0)
        item: PhotoIngredient = {
            "name": entry["name"].strip()[:40],
            "amount": amount if type(amount) in (int, float) and 0 < amount <= 1_000_000 else None,
            "unit": str(entry.get("unit") or "")[:10],
            "confidence": round(float(confidence), 3) if type(confidence) in (int, float) and 0 <= confidence <= 1 else 0.0,
        }
        kind = entry.get("kind")
        if mode == "fridge" and kind in ("生活用品", "食材"):
            item["kind"] = kind
        items.append(item)
    return _merge_ingredients(items, mode=mode)


def _on_white(image: Image.Image) -> Image.Image:
    if image.mode == "RGB":
        return image
    rgb = Image.new("RGB", image.size, "white")
    rgb.paste(image, mask=image.getchannel("A"))
    return rgb


def _recognize_package(image: Image.Image) -> list[PhotoIngredient]:
    try:
        return _parse_ocr_items(_ocr_extract_lines(_on_white(image)))
    except Exception as error:
        _LOG.warning("Package recognition failed (%s)", type(error).__name__)
        return []


def _local_analysis(image: Image.Image, recognized: list[PhotoIngredient], *, mode: str, text: str, single_subject: bool) -> dict:
    typed = _text_ingredients(text, mode=mode) if text else []
    if recognized:
        return {"ingredients": _merge_ingredients([*recognized, *typed], mode=mode), "engine": "ocr"}
    rgb = _on_white(image)
    if (path := _find_model("mobileclip2_s0_vision.onnx")) is not None:
        try:
            predicted = _mobileclip_ingredients(rgb, path, single_subject=single_subject)
            return {"ingredients": _merge_ingredients([*typed, *predicted], mode=mode), "engine": "mobileclip"}
        except Exception as error:
            _LOG.warning("MobileCLIP photo analysis failed (%s)", type(error).__name__)
    return {"ingredients": _merge_ingredients(typed or _color_ingredients(rgb), mode=mode), "engine": "fallback"}


def cutout_and_analyze_photo(image_bytes: bytes, *, mode: str, text: str = "") -> tuple[bytes, bool, dict]:
    with _MODEL_LOCK:
        image = _read_image(image_bytes)
        recognized = _recognize_package(image)
        png, cutout, canvas = _cutout_png(image)
        del image
        try:
            analysis = _local_analysis(canvas, recognized, mode=mode, text=text[:2000].strip(), single_subject=True)
        except Exception as error:
            _LOG.warning("Cutout analysis failed (%s)", type(error).__name__)
            analysis = {}
        return png, cutout, analysis


def analyze_food_photo(image_bytes: bytes, *, mode: str = "fridge", text: str = "") -> dict:
    if mode not in _MODES:
        raise ValueError("识图模式必须为 fridge 或 recipe。")
    text = text[:2000].strip()
    image = _read_image(image_bytes)
    single_subject = False
    if image.mode == "RGBA":
        alpha = image.getchannel("A")
        ix, iy = round(image.width * 0.07), round(image.height * 0.07)
        inner = alpha.crop((ix, iy, max(ix + 1, image.width - ix), max(iy + 1, image.height - iy)))
        total_transparent = alpha.histogram()[0] / max(1, image.width * image.height)
        inner_transparent = inner.histogram()[0] / max(1, inner.width * inner.height)
        single_subject = total_transparent >= 0.28 or inner_transparent >= 0.08
    rgb = _on_white(image)
    try:
        if (ingredients := _vision_llm(rgb, mode, text)) is not None:
            return {"ingredients": ingredients, "engine": "vision_llm"}
    except Exception as error:
        _LOG.warning("Vision LLM photo analysis failed (%s)", type(error).__name__)
    with _MODEL_LOCK:
        return _local_analysis(rgb, _recognize_package(rgb), mode=mode, text=text, single_subject=single_subject)
