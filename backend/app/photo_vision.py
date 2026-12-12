from __future__ import annotations

import base64
import gc
import json
import logging
import math
import os
import re
import threading
from collections.abc import Iterable
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import TypedDict
from unicodedata import normalize

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from app.collector import _parse_ingredient
from app.pricing import ingredient_key
from app.store import infer_fridge_defaults


_LOG = logging.getLogger(__name__)
_MODEL_LOCK = threading.Lock()
_MODEL_SESSION = None
_MODEL_PATH: Path | None = None
_EMBEDDINGS_PATH = Path(__file__).resolve().parent / "data" / "ingredient_embeddings.npz"
_MAX_IMAGE_PIXELS = 4_000_000
_MODES = {"fridge": 6, "recipe": 5}
_CLOSE_INGREDIENTS = {
    "西红柿": "番茄", "圣女果": "番茄", "油菜": "青菜", "生菜": "青菜",
    "卷心菜": "包菜", "甘蓝": "包菜", "彩椒": "青椒", "甜椒": "青椒",
    "五花肉": "猪肉", "牛腩": "牛肉", "肥牛": "牛肉", "鸡翅": "鸡肉",
    "蘑菇": "口蘑", "马铃薯": "土豆", "芝士": "奶酪",
}


class PhotoIngredient(TypedDict):
    name: str
    amount: float | None
    unit: str
    confidence: float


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
    global _MODEL_PATH, _MODEL_SESSION
    import onnxruntime as ort

    with _MODEL_LOCK:
        _MODEL_SESSION = ort.InferenceSession(str(path), sess_options=_session_options(), providers=["CPUExecutionProvider"])
        _MODEL_PATH = path
        try:
            input_name = _MODEL_SESSION.get_inputs()[0].name
            output_name = _MODEL_SESSION.get_outputs()[0].name
            return [_MODEL_SESSION.run([output_name], {input_name: value})[0] for value in inputs]
        finally:
            _MODEL_SESSION = None
            _MODEL_PATH = None
            gc.collect()


def _read_image(image_bytes: bytes) -> Image.Image:
    # Avoid decoding full-resolution images while an ONNX session is allocating inference buffers.
    with _MODEL_LOCK:
        try:
            with Image.open(BytesIO(image_bytes), formats=("JPEG", "PNG", "WEBP")) as image:
                if image.width * image.height > _MAX_IMAGE_PIXELS:
                    raise ValueError("图片像素过多，请缩小后再试。")
                image.draft("RGB", (640, 640))
                image.thumbnail((640, 640), Image.Resampling.LANCZOS)
                ImageOps.exif_transpose(image, in_place=True)
                has_alpha = "A" in image.getbands() or "transparency" in image.info
                return image.convert("RGBA" if has_alpha else "RGB")
        except (OSError, SyntaxError, Image.DecompressionBombError) as error:
            raise ValueError("无法读取图片。") from error


def _model_mask(rgb: Image.Image, path: Path) -> Image.Image | None:
    pixels = np.asarray(rgb.resize((320, 320), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    pixels -= np.array([0.485, 0.456, 0.406], dtype=np.float32)
    pixels /= np.array([0.229, 0.224, 0.225], dtype=np.float32)
    output = _run_model(path, [np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])])[0][0, 0]
    low, high = float(output.min()), float(output.max())
    if not math.isfinite(high - low) or high - low < 1e-6:
        return None
    normalized = (output - low) / (high - low)
    transition = np.clip((normalized - 0.14) / (0.65 - 0.14), 0.0, 1.0)
    alpha = (255 * transition**2 * (3 - 2 * transition)).astype(np.uint8)
    return Image.fromarray(alpha).resize(rgb.size, Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(0.8))


def _border_mask(rgb: Image.Image) -> Image.Image:
    with _MODEL_LOCK:
        pixels = np.asarray(rgb, dtype=np.float32)
        border = np.concatenate((pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]))
        color = np.median(border, axis=0)
        spread = np.percentile(np.linalg.norm(border - color, axis=1), 70)
        tolerance = float(np.clip(spread + 14, 25, 70))
        similar = np.linalg.norm(pixels - color, axis=2) <= tolerance
        # The padded rim connects all four sides. Flood fill leaves enclosed color matches as foreground.
        padded = ImageOps.expand(Image.fromarray(similar.astype(np.uint8) * 255), border=1, fill=255)
        ImageDraw.floodfill(padded, (0, 0), 128)
        connected = np.asarray(padded)[1:-1, 1:-1] == 128
        return Image.fromarray(np.where(connected, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.8))


def _usable_mask(alpha: Image.Image) -> bool:
    return 0.03 <= np.mean(np.asarray(alpha) > 128) <= 0.97


def remove_background_to_png(image_bytes: bytes) -> tuple[bytes, bool]:
    image = _read_image(image_bytes)
    rgb = image.convert("RGB")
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

    cutout = alpha is not None and alpha.getbbox() is not None
    if alpha is not None:
        image = rgb
        image.putalpha(alpha)
        box = alpha.point(lambda value: 255 if value > 24 else 0).getbbox()
        if box is not None:
            image = image.crop(box)
    else:
        image = rgb.convert("RGBA")

    side = math.ceil(max(image.size) / 0.84)
    canvas = Image.new("RGBA", (side, side))
    canvas.paste(image, ((side - image.width) // 2, (side - image.height) // 2))
    canvas.thumbnail((420, 420), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    canvas.save(buffer, format="PNG", optimize=True)
    if buffer.tell() > 150 * 1024:
        while True:
            buffer.seek(0)
            buffer.truncate()
            canvas.quantize(colors=256, method=Image.Quantize.FASTOCTREE).save(buffer, format="PNG", optimize=True)
            if buffer.tell() <= 160 * 1024:
                break
            canvas.thumbnail(tuple(max(1, int(length * 0.8)) for length in canvas.size), Image.Resampling.LANCZOS)
    return buffer.getvalue(), cutout


@lru_cache(maxsize=1)
def _ingredient_embeddings() -> tuple[list[str], list[str], np.ndarray]:
    with np.load(_EMBEDDINGS_PATH, allow_pickle=False) as data:
        return data["names"].tolist(), data["units"].tolist(), data["embeddings"].astype(np.float32)


def _vision_inputs(rgb: Image.Image) -> Iterable[np.ndarray]:
    width, height = rgb.size
    crop_width, crop_height = max(1, round(width * 0.65)), max(1, round(height * 0.65))
    boxes = [(0, 0, width, height)]
    boxes.extend((x, y, x + crop_width, y + crop_height) for y in (0, height - crop_height) for x in (0, width - crop_width))
    for box in boxes:
        crop = rgb.crop(box).resize((256, 256), Image.Resampling.BICUBIC)
        pixels = np.asarray(crop, dtype=np.float32) / 255.0
        yield np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])


def _mobileclip_ingredients(rgb: Image.Image, path: Path) -> list[PhotoIngredient]:
    names, units, embeddings = _ingredient_embeddings()
    features = np.concatenate(_run_model(path, _vision_inputs(rgb)), axis=0)
    norms = np.linalg.norm(features, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or (norms == 0).any():
        raise ValueError("Invalid MobileCLIP embeddings")
    scores = (features / norms) @ embeddings.T
    full, peaks = scores[0], scores[1:].max(axis=0)
    ranked_full = np.argsort(-full, kind="stable")
    candidates = {int(index): float(full[index]) for index in ranked_full[:3] if full[index] >= 0.20}
    for index in np.flatnonzero(peaks >= 0.235):
        candidates[index] = max(candidates.get(index, 0.0), float(peaks[index]))
    if not candidates:
        candidates = {int(index): float(full[index]) for index in ranked_full[:2] if full[index] >= 0.17}
    return [
        {"name": names[index], "amount": None, "unit": units[index], "confidence": round(score, 3)}
        for index, score in sorted(candidates.items(), key=lambda match: -match[1])
    ]


def _photo_ingredient_key(name: str) -> str:
    key = ingredient_key(name)
    return _CLOSE_INGREDIENTS.get(key, key)


def _merge_ingredients(items: Iterable[PhotoIngredient], limit: int) -> list[PhotoIngredient]:
    unique: dict[str, PhotoIngredient] = {}
    for item in items:
        unique.setdefault(_photo_ingredient_key(item["name"]), item)
        if len(unique) == limit:
            break
    return list(unique.values())


def _text_ingredients(text: str) -> list[PhotoIngredient]:
    items: list[PhotoIngredient] = []
    for chunk in re.split(r"[,，;；\r\n、。]+|以及|和", normalize("NFKC", text)):
        parsed = _parse_ingredient(chunk.strip(), allow_unmeasured=True)
        if parsed:
            item, measured = parsed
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
    prompt = (
        f"识别{'冰箱照片' if mode == 'fridge' else '菜谱照片'}中的食材，最多返回 {_MODES[mode]} 项。"
        '仅输出 JSON：{"ingredients":[{"name":"番茄","amount":null,"unit":"个","confidence":0.8}]}。'
        "无法辨认时返回空数组，数量不确定时用 null。"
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
        items.append({
            "name": entry["name"].strip()[:40],
            "amount": amount if type(amount) in (int, float) and 0 < amount <= 1_000_000 else None,
            "unit": str(entry.get("unit") or "")[:10],
            "confidence": round(float(confidence), 3) if type(confidence) in (int, float) and 0 <= confidence <= 1 else 0.0,
        })
    return _merge_ingredients(items, _MODES[mode])


def analyze_food_photo(image_bytes: bytes, *, mode: str = "fridge", text: str = "") -> dict:
    if mode not in _MODES:
        raise ValueError("识图模式必须为 fridge 或 recipe。")
    limit = _MODES[mode]
    text = text[:2000].strip()
    image = _read_image(image_bytes)
    if image.mode == "RGBA":
        rgb = Image.new("RGB", image.size, "white")
        rgb.paste(image, mask=image.getchannel("A"))
    else:
        rgb = image
    try:
        if (ingredients := _vision_llm(rgb, mode, text)) is not None:
            return {"ingredients": ingredients, "engine": "vision_llm"}
    except Exception as error:
        _LOG.warning("Vision LLM photo analysis failed (%s)", type(error).__name__)

    typed = _text_ingredients(text) if text else []
    if (path := _find_model("mobileclip2_s0_vision.onnx")) is not None:
        try:
            predicted = _mobileclip_ingredients(rgb, path)
            return {"ingredients": _merge_ingredients([*typed, *predicted], limit), "engine": "mobileclip"}
        except Exception as error:
            _LOG.warning("MobileCLIP photo analysis failed (%s)", type(error).__name__)
    return {"ingredients": _merge_ingredients(typed or _color_ingredients(rgb), limit), "engine": "fallback"}
