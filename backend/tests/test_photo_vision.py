from __future__ import annotations

import base64
import os
import sys
import weakref
import zlib
from io import BytesIO
from pathlib import Path

import httpx
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from app import photo_vision
from app.collab_rooms import upload_collab_media


_ASSETS = Path(__file__).resolve().parents[2] / "miniprogram" / "assets" / "dishes"
_LOCAL_MODELS = Path(__file__).resolve().parents[1] / "models"


@pytest.fixture(autouse=True)
def disable_external_vision(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VISION_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("VISION_CACHE_MOBILECLIP", raising=False)
    monkeypatch.delenv("VISION_CPU_THREADS", raising=False)
    monkeypatch.setattr(photo_vision, "_U2NET_SESSION", None)
    monkeypatch.setattr(photo_vision, "_U2NET_PATH", None)
    monkeypatch.setattr(photo_vision, "_MOBILECLIP_SESSION", None)
    monkeypatch.setattr(photo_vision, "_MOBILECLIP_PATH", None)


def image_bytes(image: Image.Image, format: str = "PNG", **kwargs) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format=format, **kwargs)
    return buffer.getvalue()


def test_image_decode_preserves_960_px_and_rejects_oversized_images() -> None:
    photo = Image.new("RGB", (1920, 1080), "white")
    assert photo_vision._read_image(image_bytes(photo, format="JPEG")).size == (960, 540)
    with pytest.raises(ValueError, match="图片像素过多"):
        photo_vision._read_image(image_bytes(Image.new("RGB", (2001, 2000))))


@pytest.mark.parametrize("with_opencv", [True, False])
def test_background_fallback_crops_centers_and_preserves_enclosed_foreground(monkeypatch: pytest.MonkeyPatch, with_opencv: bool) -> None:
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    if not with_opencv:
        monkeypatch.setitem(sys.modules, "cv2", None)
    image = Image.new("RGB", (640, 360), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((50, 65, 260, 195), fill=(199, 52, 28))
    draw.rectangle((120, 100, 185, 160), fill="white")

    png, applied = photo_vision.remove_background_to_png(image_bytes(image))

    assert applied
    with Image.open(BytesIO(png)) as cutout:
        assert cutout.format == "PNG" and cutout.mode == "RGBA"
        assert cutout.size == (512, 512)
        alpha = cutout.getchannel("A")
        left, top, right, bottom = alpha.point(lambda value: 255 if value > 24 else 0).getbbox()
        assert abs(left + right - cutout.width) <= 1
        assert abs(top + bottom - cutout.height) <= 1
        assert 30 <= left <= 36
        assert alpha.getextrema() == (0, 255)
        assert alpha.getpixel((cutout.width // 2, cutout.height // 2)) == 255


def test_cutout_corrects_exif_orientation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    image = Image.new("RGB", (240, 320), "white")
    ImageDraw.Draw(image).rectangle((80, 40, 145, 220), fill=(210, 45, 20))
    exif = image.getexif()
    exif[274] = 6
    png, applied = photo_vision.remove_background_to_png(image_bytes(image, format="JPEG", exif=exif))

    assert applied
    with Image.open(BytesIO(png)) as cutout:
        left, top, right, bottom = cutout.getchannel("A").getbbox()
        assert right - left > 2 * (bottom - top)


def test_background_fallback_keeps_uniform_image(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    png, applied = photo_vision.remove_background_to_png(image_bytes(Image.new("RGB", (400, 400), "white")))
    assert applied is False
    with Image.open(BytesIO(png)) as cutout:
        assert cutout.getpixel((320, 320)) == (255, 255, 255, 255)


def test_cutout_preserves_a_fully_transparent_input() -> None:
    transparent = Image.new("RGBA", (24, 24), (249, 60, 15, 0))
    png, applied = photo_vision.remove_background_to_png(image_bytes(transparent))
    assert applied is False
    with Image.open(BytesIO(png)) as cutout:
        assert cutout.getchannel("A").getextrema() == (0, 0)
        assert cutout.getpixel((320, 320)) == (0, 0, 0, 0)


@pytest.mark.parametrize(("subject_height", "side", "mode"), [
    (180, 512, "RGBA"), (220, 448, "RGBA"), (255, 448, "RGBA"), (600, 448, "P"),
])
def test_cutout_prefers_truecolor_and_bounds_png_size(subject_height: int, side: int, mode: str) -> None:
    pixels = np.zeros((720, 800, 4), dtype=np.uint8)
    pixels[:, :, :3] = (193, 37, 161)
    subject = pixels[60:60 + subject_height, 84:684]
    subject[:, :, :3] = np.random.default_rng(11).integers(0, 256, size=(subject_height, 600, 3), dtype=np.uint8)
    subject[:, :, 3] = 255
    png, applied = photo_vision.remove_background_to_png(image_bytes(Image.fromarray(pixels)))
    assert applied and 100 * 1024 < len(png) <= 220 * 1024
    with Image.open(BytesIO(png)) as cutout:
        assert cutout.format == "PNG" and cutout.mode == mode
        assert cutout.size == (side, side)
        result = np.array(cutout.convert("RGBA"))
        assert np.all(result[result[:, :, 3] == 0] == 0)
        assert result[side // 2, side // 2, 3] == 255
        if mode == "RGBA":
            assert len(np.unique(result[side // 2], axis=0)) > 256


@pytest.mark.parametrize("retry", [False, True])
def test_fast_png_keeps_original_pixels_and_retries_before_compacting(monkeypatch, retry):
    image = photo_vision._read_image((_ASSETS / "hz0004.jpg").read_bytes())
    mask = photo_vision.fast_matte(image)
    assert mask is not None
    encode = photo_vision._png_bytes
    attempts = []

    def record(canvas, **kwargs):
        attempts.append((kwargs.get("strategy"), canvas))
        if retry and len(attempts) == 1:
            return bytes(photo_vision._MAX_CUTOUT_PNG_BYTES + 1)
        return encode(canvas, **kwargs)

    monkeypatch.setattr(photo_vision, "_png_bytes", record)
    png, applied, _ = photo_vision._encode_fast_cutout(image, mask)
    assert applied and len(png) <= photo_vision._MAX_CUTOUT_PNG_BYTES
    assert [strategy for strategy, _ in attempts] == ([zlib.Z_RLE, None] if retry else [zlib.Z_RLE])
    with Image.open(BytesIO(png)) as result:
        assert result.mode == "RGBA" and result.tobytes() == attempts[0][1].tobytes()


@pytest.fixture(scope="module")
def chinese_font() -> Path:
    fonts = (
        os.getenv("TEST_CJK_FONT"),
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    )
    for font in fonts:
        if font and Path(font).is_file():
            return Path(font)
    pytest.skip("Synthetic Chinese labels require a CJK font (set TEST_CJK_FONT)")


@pytest.mark.parametrize(("label", "name", "amount", "unit"), [
    (("四季宝", "花生酱", "净含量340g"), "花生酱", 340, "克"),
    (("海天", "味极鲜", "生抽", "500ml"), "生抽", 500, "毫升"),
    (("老干妈", "风味豆豉"), "老干妈", None, "瓶"),
    (("黑松露菌菇酱",), "黑松露菌菇酱", None, ""),
    (("柠檬洗洁精", "500ml"), "洗洁精", 500, "毫升"),
    (("正大食品", "生鲜鸡琵琶腿", "净含量：2.6千克"), "鸡琵琶腿", 2.6, "千克"),
    (("小米椒50g",), "小米椒", 50, "克"),
    (("猪肉梅干菜", "锅盔 450g"), "猪肉梅干菜锅盔", 450, "克"),
])
def test_real_ocr_recognizes_packaging_without_visual_guesses(
    chinese_font: Path, monkeypatch: pytest.MonkeyPatch, label: tuple[str, ...], name: str, amount: float | None, unit: str,
) -> None:
    image = Image.new("RGB", (800, 500), "#f5f4ef")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((42, 35, 758, 465), radius=44, fill="#fff8d8", outline="#8e200e", width=6)
    for index, line in enumerate(label):
        font = ImageFont.truetype(str(chinese_font), 67 if index == 0 else 58)
        draw.text((400, 75 + 90 * index), line, font=font, fill="#6f220c", anchor="mt")

    def unexpected_model(_filename: str) -> None:
        pytest.fail("A recognized package should skip MobileCLIP")

    monkeypatch.setattr(photo_vision, "_find_model", unexpected_model)
    result = photo_vision.analyze_food_photo(image_bytes(image))
    assert result["engine"] == "ocr"
    assert len(result["ingredients"]) == 1
    item = result["ingredients"][0]
    assert (item["name"], item["amount"], item["unit"]) == (name, amount, unit)
    assert item["confidence"] >= 0.9


def test_ocr_ignores_label_noise_and_prefers_a_labeled_measurement() -> None:
    items = photo_vision._parse_ocr_items([
        ("特级", 0.99), ("SKIPPY", 0.96), ("100g", 0.95),
        ("净含量", 0.98), ("１.２ ｋｇ", 0.94), ("芥末酱", 0.54),
        ("配料表：白糖、盐", 0.99), ("营养成分表每100g", 0.95),
        ("示例股份有限公司", 0.96), ("精选风味酱", 0.99),
    ])
    assert items == [{"name": "花生酱", "amount": 1.2, "unit": "千克", "confidence": 0.96}]


@pytest.mark.parametrize("name", ["芥末酱", "照烧汁", "鸭胸", "牛杂煲", "抹茶粉", "牛乳粉", "洗碗块"])
def test_ocr_keeps_unknown_packaged_product_names(name: str) -> None:
    assert photo_vision._parse_ocr_items([(name, 0.99)]) == [
        {"name": name, "amount": None, "unit": "", "confidence": 0.9},
    ]


def test_ocr_leaves_amount_unknown_for_multiple_products() -> None:
    items = photo_vision._parse_ocr_items([("镇江香醋", 0.95), ("豆瓣酱", 0.97), ("500ml", 0.99)])
    assert [(item["name"], item["amount"], item["unit"]) for item in items] == [
        ("香醋", None, "瓶"), ("豆瓣酱", None, "瓶"),
    ]


@pytest.mark.parametrize(("labels", "name", "amount", "unit"), [
    (("小米椒50g",), "小米椒", 50, "克"),
    (("鲜小米辣", "净重50克"), "小米椒", 50, "克"),
    (("小米", "椒５０ｇ"), "小米椒", 50, "克"),
    (("猪肉梅干菜", "锅盔 450g"), "猪肉梅干菜锅盔", 450, "克"),
    (("猪肉 梅干菜\n锅盔450g", "配料表：猪肉、梅干菜、小麦粉"), "猪肉梅干菜锅盔", 450, "克"),
    (("猪肉梅干菜", "锅盔", "配料表：", "小麦粉、猪肉、梅干菜", "净含量450g"), "猪肉梅干菜锅盔", 450, "克"),
    (("鲜牛乳", "巴氏杀菌牛乳", "净含量950ml"), "鲜牛奶", 950, "毫升"),
    (("鲜牛奶", "巴氏杀菌", "牛乳", "250ml"), "鲜牛奶", 250, "毫升"),
    (("苹果汁", "苹果", "净含量300ml"), "苹果汁", 300, "毫升"),
    (("苹果汁 苹果 300ml",), "苹果汁", 300, "毫升"),
    (("苹果", "NFC 苹果汁", "100%果汁", "330mL"), "苹果汁", 330, "毫升"),
    (("苹果汁", "精选苹果", "果汁含量100%", "330ml"), "苹果汁", 330, "毫升"),
    (("苹果", "汁 250ml"), "苹果汁", 250, "毫升"),
    (("老豆腐380g",), "老豆腐", 380, "克"),
    (("鸡胸", "肉", "净含量500克"), "鸡胸肉", 500, "克"),
    (("生鲜鸡", "琵琶腿", "2.6千克"), "鸡琵琶腿", 2.6, "千克"),
    (("南瓜", "馒头", "净重400g"), "南瓜馒头", 400, "克"),
    (("芹菜 碎", "50g"), "芹菜碎", 50, "克"),
    (("辣椒面100g",), "辣椒面", 100, "克"),
    (("醇豆浆", "净含量250ml"), "豆浆", 250, "毫升"),
    (("凯里红", "酸汤", "500g"), "红酸汤", 500, "克"),
    (("花生", "酱", "净重340g"), "花生酱", 340, "克"),
])
def test_ocr_recognizes_split_package_names_before_assigning_amount(
    monkeypatch: pytest.MonkeyPatch, labels: tuple[str, ...], name: str, amount: float, unit: str,
) -> None:
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", lambda _: [(line, 0.96) for line in labels])
    result = photo_vision.analyze_food_photo(image_bytes(Image.new("RGB", (80, 60), "white")))
    assert result == {"engine": "ocr", "ingredients": [
        {"name": name, "amount": amount, "unit": unit, "confidence": 0.96, "kind": "食材"},
    ]}


@pytest.mark.parametrize(("labels", "names"), [
    (("鸡胸肉 鸡琵琶腿", "南瓜馒头、包子"), ["鸡胸肉", "鸡琵琶腿", "南瓜馒头", "包子"]),
    (("香菜、芹菜碎、大葱", "洋葱 生姜 彩椒"), ["香菜", "芹菜碎", "大葱", "洋葱", "生姜", "彩椒"]),
    (("小米500g", "小米椒50g", "辣椒面", "辣椒"), ["小米", "小米椒", "辣椒面", "辣椒"]),
    (("猪肉", "锅盔450g", "老豆腐380g"), ["猪肉", "锅盔", "豆腐"]),
    (("苹果汁300ml", "苹果2个"), ["苹果汁", "苹果"]),
    (("苹果汁", "苹果", "苹果2个"), ["苹果汁", "苹果"]),
    (("苹果汁300ml", "苹果", "500克"), ["苹果汁", "苹果"]),
    (("苹果", "苏打水", "吐司", "面包"), ["苹果", "苏打水", "吐司", "面包"]),
    (("苹果、苹果汁", "鲜牛乳", "巴氏杀菌牛乳"), ["苹果", "苹果汁", "牛奶"]),
    (("南瓜、馒头", "花生酱", "花生"), ["南瓜", "馒头", "花生酱", "花生"]),
    (("醇豆浆 净含量250ml 红酸汤 净重500g",), ["豆浆", "红酸汤"]),
])
def test_ocr_keeps_distinct_products_and_does_not_share_weights(labels: tuple[str, ...], names: list[str]) -> None:
    items = photo_vision._parse_ocr_items([(label, 0.97) for label in labels])
    assert [item["name"] for item in items] == names
    assert all(item["amount"] is None for item in items)


def test_ocr_uses_only_adjacent_reliable_fragments_and_keeps_their_lower_score() -> None:
    assert photo_vision._parse_ocr_items([("猪肉梅干菜", 0.93), ("锅盔450g", 0.85)]) == [
        {"name": "猪肉梅干菜锅盔", "amount": 450, "unit": "克", "confidence": 0.85},
    ]
    for boundary in [("配料表：白糖", 0.99), ("蛋白质 18g", 0.99), ("不清楚", 0.54)]:
        items = photo_vision._parse_ocr_items([("南瓜", 0.97), boundary, ("馒头", 0.95)])
        assert [item["name"] for item in items] == ["南瓜", "馒头"]


def test_ocr_discards_package_sponsors_before_assigning_net_weight() -> None:
    lines = [("正大食品", 1.0), ("世界乒联", 0.99), ("官方合作伙伴", 0.99), ("生鲜鸡琵琶腿", 1.0), ("净含量：2.6千克", 0.97)]
    assert photo_vision._parse_ocr_items(lines) == [{"name": "鸡琵琶腿", "amount": 2.6, "unit": "千克", "confidence": 1.0}]


@pytest.mark.parametrize(("name", "unit", "labels"), [
    ("鸡琵琶腿", "袋", ("生鲜鸡琵琶腿", "琵琶腿", "鸡小腿", "Chicken Drumsticks", "drumsticks", "drumsticys")),
    ("鸡胸肉", "袋", ("生鲜鸡胸肉", "鸡大胸", "鸡小胸", "CHICKEN BREAST")),
    ("鸡腿肉", "袋", ("无骨鸡腿肉", "去骨鸡腿肉", "鸡上腿")),
    ("红酸汤", "瓶", ("玉梦红酸汤", "凯里红酸汤", "贵州红酸汤", "酸汤")),
    ("牛奶", "瓶", ("优诺", "鲜牛奶", "纯牛奶", "巴氏杀菌乳", "调制乳", "每日鲜语", "光明", "特仑苏", "金典")),
    ("豆腐", "盒", ("内酯豆腐", "嫩豆腐", "老豆腐", "北豆腐", "南豆腐", "卤水豆腐", "盒装豆腐", "绢豆腐", "千页豆腐")),
    ("肉桂面包", "个", ("肉桂面包", "肉桂卷", "肉桂包", "肉桂吐司")),
    ("全麦面包", "袋", ("全麦面包",)),
    ("贝果", "个", ("贝果",)),
    ("法棍", "根", ("法棍",)),
    ("面包", "个", ("欧包", "可颂", "吐司面包", "手撕面包")),
    ("魔芋面", "袋", ("代餐魔芋面", "魔芋凉面", "魔芋丝")),
    ("牛筋丸", "袋", ("牛肉丸", "潮汕牛筋丸", "手打牛筋丸")),
    ("冻饺子", "袋", ("速冻水饺", "水饺", "手工水饺")),
    ("苹果苏打", "瓶", ("苹果苏打", "苹果苏打水")),
    ("柑橘苏打", "瓶", ("柑橘苏打水",)),
    ("苏打水", "瓶", ("苏打水", "气泡水", "苏打气泡水")),
    ("苹果汁", "瓶", ("苹果NFC", "nfc苹果汁", "NFC 果汁")),
    ("白萝卜", "根", ("白玉萝卜", "青萝卜")),
    ("年糕", "袋", ("切片年糕", "水磨年糕", "宁波年糕")),
])
def test_ocr_packaged_products_and_units(name: str, unit: str, labels: tuple[str, ...]) -> None:
    for label in labels:
        assert photo_vision._parse_ocr_items([(label, 0.98)]) == [{"name": name, "amount": None, "unit": unit, "confidence": 0.98}], label


@pytest.mark.parametrize(("text", "name", "amount", "unit", "kind"), [
    ("醇豆浆净含量儿", "豆浆", None, "瓶", "食材"),
    ("酵豆浆净量儿", "豆浆", None, "瓶", "食材"),
    ("原味豆浆饮料", "豆浆", None, "瓶", "食材"),
    ("清美5享醇豆浆", "豆浆", None, "瓶", "食材"),
    ("甄选豆浆新品", "豆浆", None, "瓶", "食材"),
    ("豆浆 净含量 250mI", "豆浆", 250, "毫升", "食材"),
    ("豆乳 净量250MI", "豆浆", 250, "毫升", "食材"),
    ("Soy Milk NET WT:1L", "豆浆", 1, "升", "食材"),
    ("豆漿 净重1l", "豆浆", 1, "升", "食材"),
    ("椰子水", "椰子水", None, "", "食材"),
    ("水杯 容量500ml", "水杯", None, "个", "生活用品"),
    ("电热水壶", "热水壶", None, "个", "生活用品"),
    ("电饭煲 容量3L", "电饭煲", None, "台", "生活用品"),
    ("怡宝 大桶水 容量18.9L", "桶装水", 18.9, "升", "食材"),
    ("咖啡机专用抹布", "抹布", None, "块", "生活用品"),
    ("鸡蛋收纳盒 容量500ml", "收纳盒", None, "个", "生活用品"),
    ("番茄保鲜袋", "密封袋", None, "盒", "生活用品"),
    ("牛奶保温杯", "保温杯", None, "个", "生活用品"),
    ("玻璃恒温壶", "热水壶", None, "个", "生活用品"),
    ("盒装牛奶 净含量250ml", "牛奶", 250, "毫升", "食材"),
])
def test_ocr_package_names_amounts_and_kinds(
    monkeypatch: pytest.MonkeyPatch, text: str, name: str, amount: float | None, unit: str, kind: str,
) -> None:
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", lambda _: [(text, 0.95)])
    result = photo_vision.analyze_food_photo(image_bytes(Image.new("RGB", (80, 60), "white")))
    assert result == {"ingredients": [{
        "name": name, "amount": amount, "unit": unit, "confidence": 0.95, "kind": kind,
    }], "engine": "ocr"}


def test_ocr_keeps_unknown_household_word_without_extracting_food() -> None:
    assert photo_vision._parse_ocr_items([("草莓沥水架 容量500ml", 0.99)]) == [
        {"name": "草莓沥水架", "amount": None, "unit": "", "confidence": 0.9, "kind": "生活用品"},
    ]


def test_ocr_substring_matching_skips_nutrition_and_ingredient_lines() -> None:
    assert photo_vision._parse_ocr_items([
        ("甄选豆浆新品", 0.95), ("配料表：添加白糖和黄豆", 0.99),
        ("营养成分表：黄豆提取物", 0.99), ("蛋白质 18g 黄豆蛋白", 0.95), ("钠 25mg", 0.96),
    ]) == [{"name": "豆浆", "amount": None, "unit": "瓶", "confidence": 0.95}]


def test_embeddings_cover_all_261_products() -> None:
    names, units, embeddings = photo_vision._ingredient_embeddings()
    assert len(set(names)) == len(units) >= 309
    assert embeddings.shape == (len(names), 512)
    assert {"贝果", "燕麦奶", "肉桂面包", "鸡琵琶腿", "苏打水", "果汁", "红酸汤", "魔芋面"} <= set(names)
    np.testing.assert_allclose(np.linalg.norm(embeddings, axis=1), 1, atol=3e-4)
    package_units = {"豆腐": "盒", "牛奶": "瓶", "鸡胸肉": "袋", "年糕": "袋"}
    for name, unit in zip(names, units, strict=True):
        assert photo_vision._parse_ocr_items([(name, 0.95)]) == [
            {"name": name, "amount": None, "unit": package_units.get(name, unit), "confidence": 0.95},
        ]


@pytest.mark.parametrize(("transparent", "first", "second", "expected"), [
    (True, 0.260, 0.236, ["花生酱", "芝麻酱"]),
    (True, 0.260, 0.234, ["花生酱"]),
    (True, 0.228, 0.209, ["花生酱"]),
    (False, 0.260, 0.236, ["花生酱", "芝麻酱", "老干妈"]),
])
def test_mobileclip_uses_two_views_only_for_cutouts(
    monkeypatch: pytest.MonkeyPatch, transparent: bool, first: float, second: float, expected: list[str],
) -> None:
    image = Image.new("RGBA", (100, 100), (255, 255, 255, 0 if transparent else 255))
    ImageDraw.Draw(image).rectangle((10, 10, 89, 89), fill=(30, 60, 90, 255))
    model = Path("mobileclip2_s0_vision.onnx")
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: model)
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", lambda _: [])
    monkeypatch.setattr(photo_vision, "_ingredient_embeddings", lambda: (
        ["花生酱", "芝麻酱", "老干妈"], ["瓶", "瓶", "瓶"], np.eye(4, dtype=np.float32)[:3],
    ))

    def infer(path: Path, inputs) -> list[np.ndarray]:
        assert path == model
        views = list(inputs)
        assert len(views) == (2 if transparent else 5)
        if transparent:
            np.testing.assert_allclose(views[0][0, :, 0, 0], np.ones(3))
            np.testing.assert_allclose(views[1][0, :, 0, 0], np.array([30, 60, 90]) / 255)
        third = 0.208 if transparent else 0.229
        feature = np.array([[first, second, third, (1 - first**2 - second**2 - third**2)**0.5]], dtype=np.float32)
        return [feature] * len(views)

    monkeypatch.setattr(photo_vision, "_run_model", infer)
    result = photo_vision.analyze_food_photo(image_bytes(image))
    assert result["engine"] == "mobileclip"
    assert [item["name"] for item in result["ingredients"]] == expected


@pytest.mark.parametrize(("target", "distractor"), [
    ("鸡蛋", "鹌鹑蛋"), ("鸡蛋", "鸭蛋"), ("鸡琵琶腿", "鸡精"), ("白萝卜", "海带"), ("白萝卜", "芋头"),
    ("牛奶", "洗发水"), ("青菜", "密封袋"), ("热水壶", "一次性手套"), ("保温壶", "沐浴露"),
    ("吸管杯", "洗手液"), ("保温杯", "湿巾"), ("水杯", "洗洁精"),
])
@pytest.mark.parametrize("single_subject", [True, False])
def test_mobileclip_prior_only_affects_visual_ranking(monkeypatch: pytest.MonkeyPatch, target: str, distractor: str, single_subject: bool) -> None:
    assert photo_vision._parse_ocr_items([(distractor, 0.97)])[0]["confidence"] == 0.97
    monkeypatch.setattr(photo_vision, "_ingredient_embeddings", lambda: ([distractor, target], ["", ""], np.eye(3, dtype=np.float32)[:2]))
    feature = np.array([[0.245, 0.230, (1 - 0.245**2 - 0.230**2)**0.5]], dtype=np.float32)
    monkeypatch.setattr(photo_vision, "_run_model", lambda path, inputs: [feature for _ in inputs])
    items = photo_vision._mobileclip_ingredients(Image.new("RGB", (80, 80)), Path("model"), single_subject=single_subject)
    assert items[0]["name"] == target and items[0]["confidence"] == 0.230


@pytest.fixture
def model_sessions(monkeypatch):
    import onnxruntime as ort

    sessions = []

    class Session:
        name = "tensor"

        def __init__(self, path, **kwargs):
            sessions.append(weakref.ref(self))

        def get_inputs(self):
            return [self]

        get_outputs = get_inputs

        def run(self, outputs, inputs):
            if self.fail:
                raise RuntimeError("inference failed")
            return [inputs["tensor"]]

        fail = False

    monkeypatch.setattr(ort, "InferenceSession", Session)
    return sessions


def test_only_u2net_session_is_cached_by_default_and_reloads_on_path_change(model_sessions) -> None:
    sessions = model_sessions
    first, second = Path("a/u2netp.onnx"), Path("b/u2netp.onnx")
    inputs = [np.ones(1)]
    for path in (first, first, Path("mobileclip2_s0_vision.onnx")):
        photo_vision._run_model(path, inputs)
    assert len(sessions) == 2 and sessions[0]() is photo_vision._U2NET_SESSION and sessions[1]() is None
    photo_vision._run_model(second, inputs)
    assert len(sessions) == 3 and sessions[0]() is None and sessions[2]() is photo_vision._U2NET_SESSION
    assert photo_vision._U2NET_PATH == second


def test_mobileclip_reuse_is_opt_in_and_releases_inputs_and_failed_sessions(monkeypatch, model_sessions):
    monkeypatch.setenv("VISION_CACHE_MOBILECLIP", "1")
    first, second = Path("a/mobileclip2_s0_vision.onnx"), Path("b/mobileclip2_s0_vision.onnx")
    image = photo_vision._read_image((_ASSETS / "classic_tomato_tofu_soup.jpg").read_bytes())
    views = list(photo_vision._vision_inputs(image, single_subject=True))
    full = weakref.ref(views[0])
    assert photo_vision._run_model(first, views[:1])[0] is views[0]
    assert photo_vision._run_model(first, views[1:])[0] is views[1]
    del views
    assert full() is None and len(model_sessions) == 1
    photo_vision._run_model(second, [np.ones(1)])
    assert model_sessions[0]() is None and len(model_sessions) == 2
    model_sessions[1]().fail = True
    with pytest.raises(RuntimeError, match="inference failed"):
        photo_vision._run_model(second, [np.ones(1)])
    assert photo_vision._MOBILECLIP_SESSION is None
    photo_vision._run_model(second, [np.ones(1)])
    monkeypatch.setenv("VISION_CACHE_MOBILECLIP", "0")
    photo_vision._run_model(second, [np.ones(1)])
    assert len(model_sessions) == 4 and model_sessions[2]() is model_sessions[3]() is None


def test_vision_cpu_threads_preserve_linux_limits_and_bound_overrides(monkeypatch):
    import onnxruntime as ort

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "cpu_count", lambda: 2)
    options = photo_vision._session_options()
    assert options.intra_op_num_threads == options.inter_op_num_threads == 1
    assert options.execution_mode == ort.ExecutionMode.ORT_SEQUENTIAL
    assert not options.enable_mem_pattern and not options.enable_cpu_mem_arena
    monkeypatch.setenv("VISION_CPU_THREADS", "4")
    options = photo_vision._session_options()
    assert options.intra_op_num_threads == 2 and options.inter_op_num_threads == 1
    assert options.get_session_config_entry("session.intra_op.allow_spinning") == "0"
    monkeypatch.setenv("VISION_CPU_THREADS", "999")
    assert photo_vision._session_options().intra_op_num_threads == 1


@pytest.mark.parametrize("package", [True, False])
def test_combined_upload_reads_original_once_and_classifies_in_memory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, package: bool) -> None:
    import rapidocr_onnxruntime

    events = []
    image = Image.new("RGB", (1600, 1000), "white")
    ImageDraw.Draw(image).rectangle((650, 300, 950, 700), fill="red")
    payload = {"mime": "image/jpeg", "data_base64": base64.b64encode(image_bytes(image, format="JPEG")).decode("ascii")}
    read = photo_vision._read_image

    def decode(data):
        events.append("decode")
        return read(data)

    class OCR:
        def __init__(self, **kwargs):
            assert kwargs["det_limit_side_len"] == kwargs["max_side_len"] == 960

        def __call__(self, rgb):
            events.append(("ocr", rgb.size))
            return ([(None, "生鲜鸡琵琶腿", 1.0), (None, "净含量：2.6千克", 0.97)] if package else []), None

    def mask(rgb, path):
        events.append(("cutout", rgb.size))
        alpha = Image.new("L", rgb.size)
        ImageDraw.Draw(alpha).rectangle((390, 180, 570, 420), fill=255)
        return alpha

    def predict(rgb, path, *, single_subject):
        events.append(("mobileclip", rgb.size, single_subject, rgb.getpixel((0, 0))))
        return [{"name": "番茄", "amount": None, "unit": "个", "confidence": 0.27}]

    monkeypatch.setattr(photo_vision, "_read_image", decode)
    monkeypatch.setattr(rapidocr_onnxruntime, "RapidOCR", OCR)
    monkeypatch.setattr(photo_vision, "_find_model", Path)
    # Exercise the full model when the fast segmenters decline a scene.
    monkeypatch.setattr(photo_vision.dish_fast, "predict", lambda _: None)
    monkeypatch.setattr(photo_vision, "fast_matte", lambda _: None)
    monkeypatch.setattr(photo_vision, "closeup_mask", lambda *a, **kw: None)
    monkeypatch.setattr(photo_vision, "_model_mask", mask)
    monkeypatch.setattr(photo_vision, "_mobileclip_ingredients", predict)
    saved = upload_collab_media(str(tmp_path / "media.sqlite"), "owner", payload, analyze_mode="fridge")
    expected = ["decode", ("ocr", (960, 600)), ("cutout", (960, 600))]
    if not package:
        expected.append(("mobileclip", (960, 600), True, (255, 255, 255)))
    assert events == expected
    assert saved["cutout"] and saved["mime"] == "image/png" and saved["data_base64"]
    assert saved["engine"] == ("ocr" if package else "mobileclip")
    assert [item["name"] for item in saved["ingredients"]] == (["鸡琵琶腿"] if package else ["番茄"])


@pytest.mark.parametrize("provider_succeeds", [True, False])
def test_configured_vision_llm_and_local_fallback(monkeypatch: pytest.MonkeyPatch, provider_succeeds: bool) -> None:
    monkeypatch.setenv("VISION_API_KEY", "test-key")
    monkeypatch.setenv("VISION_MODEL", "vision-test")
    monkeypatch.setenv("VISION_API_BASE_URL", "https://example.test/v1")
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)

    def post(url: str, *, headers: dict, json: dict, timeout: float) -> httpx.Response:
        assert url == "https://example.test/v1/chat/completions"
        assert headers["Authorization"] == "Bearer test-key"
        assert json["model"] == "vision-test"
        assert json["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        message = '{"ingredients":[{"name":"黄瓜","amount":1,"unit":"根","confidence":0.88}]}'
        return httpx.Response(
            200 if provider_succeeds else 503, request=httpx.Request("POST", url), json={"choices": [{"message": {"content": message}}]},
        )

    monkeypatch.setattr(photo_vision.httpx, "post", post)
    result = photo_vision.analyze_food_photo(image_bytes(Image.new("RGB", (80, 60), "white")), mode="recipe", text="鸡蛋")
    if provider_succeeds:
        assert result == {"ingredients": [{"name": "黄瓜", "amount": 1, "unit": "根", "confidence": 0.88}], "engine": "vision_llm"}
    else:
        assert result == {"ingredients": [{"name": "鸡蛋", "amount": None, "unit": "个", "confidence": 1.0}], "engine": "fallback"}


def test_fridge_vision_llm_classifies_household_items_and_clears_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VISION_API_KEY", "test-key")
    monkeypatch.setenv("VISION_MODEL", "vision-test")
    monkeypatch.setenv("VISION_API_BASE_URL", "https://example.test/v1")

    def post(url: str, *, headers: dict, json: dict, timeout: float) -> httpx.Response:
        prompt = json["messages"][0]["content"]
        assert "饮品包装" in prompt and "生活用品" in prompt
        message = '{"ingredients":[{"name":"电热水壶","amount":1.5,"unit":"L","confidence":0.91}]}'
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [{"message": {"content": message}}]})

    monkeypatch.setattr(photo_vision.httpx, "post", post)
    result = photo_vision.analyze_food_photo(image_bytes(Image.new("RGB", (80, 60), "white")))
    assert result == {"ingredients": [{
        "name": "电热水壶", "amount": None, "unit": "个", "confidence": 0.91, "kind": "生活用品",
    }], "engine": "vision_llm"}


def test_real_u2netp_and_mobileclip_models(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    configured = os.getenv("VISION_MODEL_DIR")
    folders = [Path(configured), _LOCAL_MODELS] if configured else [_LOCAL_MODELS]
    for folder in folders:
        cutout_model = folder / "u2netp.onnx"
        vision_model = folder / "mobileclip2_s0_vision.onnx"
        if not vision_model.is_file():
            vision_model = folder / "vision_model.onnx"
        if cutout_model.is_file() and vision_model.is_file():
            break
    else:
        pytest.skip("Local U2Net and MobileCLIP2 ONNX files are unavailable")
    ort = pytest.importorskip("onnxruntime")
    (tmp_path / "u2netp.onnx").symlink_to(cutout_model.resolve())
    (tmp_path / "mobileclip2_s0_vision.onnx").symlink_to(vision_model.resolve())
    monkeypatch.setenv("VISION_MODEL_DIR", str(tmp_path))

    def unexpected_border_fallback(_rgb: Image.Image) -> Image.Image:
        pytest.fail("The real U2Net model did not produce a usable mask")

    monkeypatch.setattr(photo_vision, "_border_mask", unexpected_border_fallback)
    png, applied = photo_vision.remove_background_to_png((_ASSETS / "hz0224.jpg").read_bytes())
    assert applied and len(png) <= 220 * 1024
    with Image.open(BytesIO(png)) as cutout:
        assert cutout.size == (448, 448)
        assert cutout.convert("RGBA").getchannel("A").getextrema() == (0, 255)
    assert photo_vision._U2NET_PATH == tmp_path / "u2netp.onnx"
    session = photo_vision._U2NET_SESSION
    assert session is not None

    soup = (_ASSETS / "classic_tomato_tofu_soup.jpg").read_bytes()
    result = photo_vision.analyze_food_photo(soup, mode="recipe", text="西红柿、番茄")
    assert result["engine"] == "mobileclip"
    items = result["ingredients"]
    assert [item["name"] for item in items][:2] == ["西红柿", "豆腐"]
    assert items[1]["amount"] is None and items[1]["unit"] == "块" and items[1]["confidence"] >= 0.20
    assert "番茄" not in {item["name"] for item in items}
    titled = photo_vision.analyze_food_photo(soup, mode="recipe", text="番茄豆腐汤")
    assert titled["engine"] == "mobileclip"
    assert "番茄豆腐汤" not in {item["name"] for item in titled["ingredients"]}
    # MobileCLIP evicts U2NetP across all platforms to enforce mutually-exclusive heavy residency.
    assert photo_vision._U2NET_SESSION is None
    options = photo_vision._session_options()
    assert options.intra_op_num_threads == (min(3, os.cpu_count() or 1) if sys.platform == "darwin" else 1)
    assert options.inter_op_num_threads == 1
    assert options.execution_mode == ort.ExecutionMode.ORT_SEQUENTIAL
    assert not options.enable_mem_pattern and not options.enable_cpu_mem_arena


def test_example_match_requires_separation_and_rejects_unknown_views(monkeypatch):
    names, vectors = photo_vision._grocery_examples()
    assert vectors.shape == (len(names), 512)
    np.testing.assert_allclose(np.linalg.norm(vectors, axis=1), 1, atol=.001)
    assert {"鸡胸肉", "生姜", "香菜", "芹菜碎", "南瓜馒头", "辣椒面", "鲜牛奶", "苹果汁"} <= set(names)
    monkeypatch.setattr(photo_vision, "_grocery_examples", lambda: (np.array(["香菜", "芹菜碎"]), np.eye(3)[:2]))
    assert photo_vision._grocery_match(np.array([[0., 1., 0.]]))["name"] == "芹菜碎"
    assert photo_vision._grocery_match(np.array([[0., 0., 1.]])) is None
    assert photo_vision._grocery_match(np.array([[1., 1., 0.]])) is None


@pytest.mark.parametrize(("choice", "confidence", "expected"), [("小米椒", .92, "小米椒"), ("小米椒", .25, "小米"), ("生姜", .92, "小米")])
def test_truncated_millet_label_needs_strong_visual_support(monkeypatch, choice, confidence, expected):
    monkeypatch.setattr(photo_vision, "_find_model", Path)
    monkeypatch.setattr(photo_vision, "_mobileclip_ingredients", lambda *a, **kw: [{"name": choice, "confidence": confidence}])
    parsed = photo_vision._parse_ocr_items([("小米 50g", .90)])
    result = photo_vision._local_analysis(Image.new("RGB", (100, 100), "red"), parsed, mode="fridge", text="", single_subject=True)
    item, = result["ingredients"]
    assert (item["name"], item["amount"], item["unit"]) == (expected, 50, "克")


def test_bounded_ocr_preserves_reading_order_and_original_scale():
    class Detector:
        def auto_text_det(self, preview):
            assert preview.shape == (272, 544, 3)
            return [np.array([[10, y], [65, y], [65, y + i], [10, y + i]]) for i, y in enumerate(range(0, 200, 20), 5)], 0

        def get_crop_img_list(self, source, boxes):
            assert source.shape == (480, 960, 3)
            np.testing.assert_allclose(boxes[:, 0, 1], np.arange(40, 200, 20) * 960 / 544, rtol=1e-6)
            return list(boxes)

        def text_rec(self, crops):
            return [("包子", .99)] * len(crops), 0

    assert photo_vision._read_label(Detector(), Image.new("RGB", (960, 480))) == [("包子", .99)] * 8


@pytest.mark.parametrize(("lines", "expected", "amount"), [
    (["挤挤瓶", "海天", "海天上等蚝油"], "蚝油", None),
    (["济挤瓶", "海天屯毛汤", "海天上等耗油", "原只鲜熬"], "蚝油", None),
    (["海天", "Yes!黄豆", "鲜香黄豆酱", "净含量：800g"], "黄豆酱", 800),
])
def test_sauce_label_has_one_product_not_its_packaging(lines, expected, amount):
    row, = photo_vision._parse_ocr_items([(line, .97) for line in lines])
    assert row["name"] == expected and row["amount"] == amount
    assert row["unit"] == ("克" if amount else "瓶")


def test_separate_soybeans_and_an_empty_bottle_are_still_recognizable():
    rows = photo_vision._parse_ocr_items([("黄豆 500克", .97), ("黄豆酱 800克", .98)])
    assert [row["name"] for row in rows] == ["黄豆", "黄豆酱"]
    bottle, = photo_vision._parse_ocr_items([("挤挤瓶", .96)])
    assert bottle["kind"] == "生活用品"


@pytest.mark.parametrize(("lines", "name", "amount", "unit"), [
    # Organic / flavor / packaging / composition claims must not spawn phantom items or drop weight.
    (["清美", "醇豆浆", "0蔗糖", "非转基因黄豆", "0添加白糖", "植物蛋白饮料", "净含量：1L"], "豆浆", 1, "升"),
    (["潮汕手打", "牛筋丸", "牛肉含量≥90%", "净含量：500g"], "牛筋丸", 500, "克"),
    (["盒马有机", "白萝卜", "净含量：500g"], "白萝卜", 500, "克"),
    (["特仑苏有机", "250mL"], "牛奶", 250, "毫升"),
    (["苹果味", "苏打气泡水", "0糖0脂0卡", "净含量：330mL"], "苹果苏打", 330, "毫升"),
    (["柑橘味", "苏打气泡水", "330ml"], "柑橘苏打", 330, "毫升"),
    (["乐事", "番茄味", "薯片", "75g"], "薯片", 75, "克"),
    (["康师傅", "红烧牛肉味", "方便面", "105g"], "方便面", 105, "克"),
    (["肉桂卷面包", "净含量：120g"], "肉桂面包", 120, "克"),
    (["红豆面包", "净含量：120g"], "面包", 120, "克"),
    (["火锅", "肥牛卷", "净含量：500g"], "肥牛", 500, "克"),
    (["鸡胸肉", "开袋", "即食", "100g"], "鸡胸肉", 100, "克"),
    (["醇豆浆", "每瓶", "净含量：1L"], "豆浆", 1, "升"),
    # Multi-category brands and GB legal product categories yield to the specific product.
    (["农夫山泉", "NFC", "苹果汁", "净含量：1L"], "苹果汁", 1, "升"),
    (["农夫山泉", "饮用天然水", "净含量：550mL"], "矿泉水", 550, "毫升"),
    (["农夫山泉", "饮用天然水", "净含量：5L"], "桶装水", 5, "升"),
    (["光明", "莫斯利安", "200g"], "酸奶", 200, "克"),
    (["优诺", "风味发酵乳", "135g"], "酸奶", 135, "克"),
    (["丘比", "烘焙芝麻酱", "200ml"], "芝麻酱", 200, "毫升"),
    (["千禾", "零添加180天", "特级生抽", "酿造酱油", "1L"], "生抽", 1, "升"),
    (["海天", "草菇老抽", "酿造酱油", "500mL"], "老抽", 500, "毫升"),
    (["恒顺", "镇江香醋", "酿造食醋", "500mL"], "香醋", 500, "毫升"),
    (["玉梦红酸汤", "半固态复合调味料", "番茄自然发酵", "净含量：500g"], "红酸汤", 500, "克"),
    (["可口可乐", "汽水", "净含量：330mL"], "可乐", 330, "毫升"),
    (["特仑苏", "纯牛奶", "灭菌乳", "3.6g乳蛋白", "250mL"], "牛奶", 250, "毫升"),
    (["亨氏", "番茄沙司", "挤压瓶", "320g"], "番茄酱", 320, "克"),
    (["海天", "海天上等蚝油", "挤挤瓶", "590g"], "蚝油", 590, "克"),
    (["双汇冷鲜肉", "猪里脊", "净重：350g"], "猪里脊", 350, "克"),
    (["千禧圣女果", "小番茄", "净含量：500g"], "番茄", 500, "克"),
    # Multi-line English labels, metadata/allergens/ingredient continuations, and amount edge cases.
    (["CHICKEN", "BREAST", "1kg"], "鸡胸肉", 1, "千克"),
    (["PEANUT", "BUTTER", "340g"], "花生酱", 340, "克"),
    (["APPLE", "SODA", "WATER", "330ml"], "苹果苏打", 330, "毫升"),
    (["代餐魔芋面", "0g脂肪", "220g"], "魔芋面", 220, "克"),
    (["醇豆浆", "净含量:1I"], "豆浆", 1, "升"),
    (["鲜鸡蛋", "10枚"], "鸡蛋", 10, "个"),
    (["白萝卜", "单价：3.9元/500g"], "白萝卜", None, "根"),
    (["全麦吐司", "过敏原信息：本产品含有小麦、鸡蛋、牛奶", "净含量：400g"], "吐司", 400, "克"),
    (["玉梦红酸汤", "烹饪建议：炖牛肉、煮鱼", "500g"], "红酸汤", 500, "克"),
    (["老豆腐", "配料表：", "饮用水、非转基因大豆、", "食品添加剂（葡萄糖酸内酯）、食用盐", "净含量：350g"], "豆腐", 350, "克"),
])
def test_ocr_strips_claims_brands_legal_categories_and_metadata(
    lines: list[str], name: str, amount: float | None, unit: str,
) -> None:
    row, = photo_vision._parse_ocr_items([(line, 0.97) for line in lines])
    assert (row["name"], row["amount"], row["unit"]) == (name, amount, unit)


def test_ocr_ignores_back_of_pack_manufacturer_and_origin_blocks() -> None:
    lines = [
        ("受委托及生产商：正大食品（宿迁）有限公司(SQ)", 0.95),
        ("产地：江苏省宿迁市宿豫区", 0.95),
        ("地址：江苏省宿迁高新技术产业开发区", 0.95),
    ]
    assert photo_vision._parse_ocr_items(lines) == []


def test_uncropped_fridge_mode_uses_high_margin_grocery_examples_but_recipe_mode_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vec = np.zeros(512, dtype=np.float32)
    vec[0] = 1.0
    other = np.zeros(512, dtype=np.float32)
    other[1] = 1.0
    monkeypatch.setattr(photo_vision, "_grocery_examples", lambda: (np.array(["鸡胸肉", "红酸汤"]), np.stack([vec, other])))
    monkeypatch.setattr(photo_vision, "_ingredient_embeddings", lambda: (["面包", "鸡胸肉"], ["个", "袋"], np.stack([other, vec])))
    views = np.stack([vec, other, other, other, other])
    fridge_match = photo_vision._rank_ingredients(views, single_subject=False, allow_examples=True)
    assert len(fridge_match) == 1 and fridge_match[0]["name"] == "鸡胸肉"
    recipe_match = photo_vision._rank_ingredients(views, single_subject=False, allow_examples=False)
    assert recipe_match[0]["name"] == "鸡胸肉" and len(recipe_match) > 1


@pytest.mark.parametrize(("target", "distractor"), [
    ("香菜", "保鲜膜"), ("牛奶", "护肤品"), ("牛奶", "牙膏"), ("豆浆", "矿泉水瓶"),
])
def test_mobileclip_prior_penalizes_wrap_and_cosmetic_distractors(
    monkeypatch: pytest.MonkeyPatch, target: str, distractor: str,
) -> None:
    assert photo_vision._parse_ocr_items([(distractor, 0.97)])[0]["confidence"] == 0.97
    monkeypatch.setattr(photo_vision, "_ingredient_embeddings", lambda: ([distractor, target], ["", ""], np.eye(3, dtype=np.float32)[:2]))
    feature = np.array([[0.255, 0.235, (1 - 0.255**2 - 0.235**2)**0.5]], dtype=np.float32)
    monkeypatch.setattr(photo_vision, "_run_model", lambda path, inputs: [feature for _ in inputs])
    items = photo_vision._mobileclip_ingredients(Image.new("RGB", (80, 80)), Path("model"), single_subject=True)
    assert items[0]["name"] == target and items[0]["confidence"] == 0.235


def test_recipe_upload_keeps_multi_ingredient_view(monkeypatch):
    flags = []
    monkeypatch.setattr(photo_vision, "_recognize_package", lambda _: [])
    monkeypatch.setattr(photo_vision, "_cutout_png", lambda image, **_: (b"png", True, image))
    monkeypatch.setattr(photo_vision, "_local_analysis", lambda *a, **kw: flags.append(kw["single_subject"]) or {})
    photo_vision.cutout_and_analyze_photo(image_bytes(Image.new("RGB", (100, 120))), mode="recipe")
    assert flags == [False]


def test_dish_prototype_uses_ingredients_without_automatically_copying_quantities(monkeypatch):
    from app import dish_vision

    rows, bank, patterns = dish_vision._catalog()
    assert bank.shape == (len(rows), 192) and patterns.shape == (len(rows), 36)
    assert dish_vision.recognize(Image.new("RGB", (800, 600), "green")) is None
    monkeypatch.setattr(photo_vision, "_vision_llm", lambda *_: pytest.fail("unnecessary remote request"))
    monkeypatch.setattr(photo_vision, "_recognize_package", lambda *_: pytest.fail("unnecessary OCR"))
    monkeypatch.setattr(photo_vision, "_cutout_png", lambda image, **_: (b"png", True, image))
    sample = (_ASSETS / "hz0004.jpg").read_bytes()
    result = photo_vision.analyze_food_photo(sample, mode="recipe", text="青椒2个")
    assert result["engine"] == "dish"
    rows = result["ingredients"]
    assert [row["name"] for row in rows] == ["青椒", "五花肉", "大蒜"]
    assert [row["amount"] for row in rows] == [2, None, None]
    assert photo_vision.cutout_and_analyze_photo(sample, mode="recipe", text="青椒2个")[2] == result


def test_unknown_dish_prototypes_do_not_break_fallback(monkeypatch):
    def unavailable(*args, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(photo_vision.dish_vision, "recognize", unavailable)
    monkeypatch.setattr(photo_vision, "_vision_llm", lambda *_: None)
    monkeypatch.setattr(photo_vision, "_recognize_package", lambda *_: [])
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    result = photo_vision.analyze_food_photo(image_bytes(Image.new("RGB", (140, 140), "white")), mode="recipe", text="鸡蛋")
    assert result["engine"] == "fallback"
    assert result["ingredients"][0]["name"] == "鸡蛋"


def test_semantic_subjects_keep_uncertain_choices_separate_and_json_safe(monkeypatch):
    import json
    from app import recipe_subject

    names = ["番茄炒蛋", "番茄蛋汤", "猫", "键盘", "背景"]
    groups = ["菜品", "菜品", "宠物", "生活用品", "忽略"]
    items = ["番茄 鸡蛋", "番茄 鸡蛋", "", "", ""]
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (names, groups, items, np.eye(5, dtype=np.float32)))

    def classify(values):
        views = np.array([values, values], dtype=np.float32)
        return recipe_subject.classify(views, np.zeros((2, 2)), ["生菜", "食盐"], set())

    assert classify([.28, .18, .10, .15, .10])["items"] == ["番茄", "鸡蛋"]
    close = classify([.26, .25, .10, .15, .10])
    assert json.loads(json.dumps(close)) == {
        "name": "番茄炒蛋", "kind": "食物", "source": "semantic", "tentative": True,
        "alternatives": ["番茄蛋汤"], "items": [],
    }
    assert classify([.11, .11, .32, .10, .09])["kind"] == "宠物"
    assert classify([.11, .11, .10, .32, .09])["kind"] == "生活用品"
    assert classify([.11, .11, .10, .12, .16]) is None
    assert classify([.19, .10, .10, .10, .10]) is None
    close_views = np.array([[.26, .25, .12, .14, .10], [.25, .26, .10, .16, .13]])
    tied = recipe_subject.classify(close_views, np.zeros((2, 2)), ["盐", "糖"], set())
    assert tied["tentative"] and set([tied["name"], *tied["alternatives"]]) == set(names[:2])
    pantry = np.array([[.30, .295], [.295, .30]])
    assert recipe_subject.classify(close_views, pantry, ["盐", "糖"], set())["name"] in names[:2]
    matched = recipe_subject.classify(close_views * .7, pantry, ["酱油", "老抽"], set())
    assert matched["tentative"] and matched["alternatives"] == ["老抽"]


def test_recipe_uses_original_for_semantics_and_never_sends_upload_to_an_external_provider(monkeypatch):
    import json
    from app import recipe_subject

    labels, _, _, vectors = recipe_subject._labels()
    assert vectors.shape == (len(set(labels)), 512)
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=.001)
    calls = []
    image = Image.new("RGB", (300, 200), "white")
    ImageDraw.Draw(image).ellipse((60, 40, 240, 160), fill="blue")

    def features(rgb, path, *, single_subject, recipe, preview=False):
        assert recipe and not preview
        calls.append((rgb.size, rgb.getpixel((150, 100)), single_subject))
        return np.stack([vectors[labels.index("猫")]] * 2)

    def unexpected(*args, **kwargs):
        pytest.fail("confident animal recognition should not invoke OCR or external models")

    monkeypatch.setattr(photo_vision, "_visual_features", features)
    monkeypatch.setattr(photo_vision, "_fast_subject", lambda _: None)
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: Path("model"))
    monkeypatch.setattr(photo_vision, "_recognize_package", unexpected)
    monkeypatch.setattr(photo_vision, "_vision_llm", unexpected)
    monkeypatch.setattr(photo_vision, "_cutout_png", lambda *_a, **_k: (b"png", True, Image.new("RGBA", (100, 100))))
    png, _, result = photo_vision.cutout_and_analyze_photo(image_bytes(image), mode="recipe")
    assert png == b"png" and calls == [((300, 200), (0, 0, 255), True)]
    assert json.loads(json.dumps(result))["subject"]["name"] == "猫"
    assert result["ingredients"] == []


def test_recipe_cutout_survives_failed_recognition_and_keeps_known_dish_title(monkeypatch):
    monkeypatch.setattr(photo_vision, "_cutout_png", lambda im, **kw: (b"png", True, im))
    monkeypatch.setattr(photo_vision, "_recipe_analysis", lambda *_: (_ for _ in ()).throw(RuntimeError()))
    sample = (_ASSETS / "hz0004.jpg").read_bytes()
    _, _, result = photo_vision.cutout_and_analyze_photo(sample, mode="recipe")
    assert result["subject"]["name"] == "农家小炒肉"
    assert result["subject"]["items"] == ["五花肉", "青椒", "大蒜"]
    assert photo_vision.cutout_and_analyze_photo(image_bytes(Image.new("RGB", (240, 240))), mode="recipe") == (b"png", True, {})


def test_dish_head_respects_non_food_and_out_of_distribution(monkeypatch):
    from app import recipe_subject

    labels, center, weights, bias = recipe_subject._dish_head()
    assert len(set(labels)) == len(labels) >= 100
    assert "麻婆豆腐" in labels and "红烧肉" in labels
    assert center.shape == (512,) and weights.shape == (len(labels), 512)
    assert all(np.isfinite(x).all() for x in (center, weights, bias))
    near = np.eye(1, 512, dtype=np.float32).repeat(2, axis=0)
    center = near[0] * .5
    names = ["麻婆豆腐", "红烧肉", "烤鱼"]
    score = np.array([.59, -.42, -.88], dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_dish_head", lambda: (names, center, np.zeros((3, 512)), score))
    pet = {"name": "猫", "kind": "宠物"}
    assert recipe_subject._trained(near, pet) is pet
    assert recipe_subject._trained(-near, None) is None
    result = recipe_subject._trained(near, None)
    assert result["name"] == names[0] and result["tentative"] is False
    score[:] = [-.12, -.14, -.19]
    result = recipe_subject._trained(near, None)
    assert result["tentative"] and result["items"] == []
    assert result["alternatives"] == names[1:]


def test_missing_dish_weights_preserve_the_original_text_match(monkeypatch):
    from app import recipe_subject

    def missing():
        raise FileNotFoundError()

    monkeypatch.setattr(recipe_subject, "_dish_head", missing)
    names, _, _, vectors = recipe_subject._labels()
    x = np.stack([vectors[names.index("番茄炒蛋")]] * 2)
    result = recipe_subject.classify(x, np.zeros((2, 2)), ["盐", "鸡蛋"], set())
    assert result["name"] == "番茄炒蛋"


def test_recipe_second_view_is_lazy_and_only_skipped_with_evidence(monkeypatch, model_sessions):
    from app import recipe_subject

    seen = []

    def views():
        seen.append("full")
        yield np.ones((1, 512), dtype=np.float32)
        seen.append("center")
        yield np.ones((1, 512), dtype=np.float32)

    path = Path("mobileclip2_s0_vision.onnx")
    assert len(photo_vision._run_model(path, views(), enough=lambda _: True)) == 1
    assert seen == ["full"]
    assert len(photo_vision._run_model(path, views(), enough=lambda _: False)) == 2
    assert seen == ["full", "full", "center"]
    vector = np.eye(1, 512, dtype=np.float32)
    center = vector[0] * .6
    labels = ["面包", "蒸蛋", "红烧肉"]
    scores = np.array([.9, -.4, -.5])
    monkeypatch.setattr(recipe_subject, "_dish_head", lambda: (labels, center, np.zeros((3, 512)), scores))
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (labels, ["菜品"] * 3, [], np.eye(3, 512)))
    assert recipe_subject.clear_dish(vector)
    assert not recipe_subject.clear_dish(-vector)
    scores[1] = .85
    assert not recipe_subject.clear_dish(vector)


def test_excluded_scene_blocks_dish_fallback_but_keeps_ocr(monkeypatch):
    from app import recipe_subject

    features = np.eye(2, 512, dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (["包装", "面包"], ["忽略", "菜品"], ["", ""], features))
    monkeypatch.setattr(recipe_subject, "_trained", lambda *_: pytest.fail("excluded scene reached food head"))
    monkeypatch.setattr(photo_vision, "_fast_subject", lambda _: None)
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: Path("model"))
    monkeypatch.setattr(photo_vision, "_visual_features", lambda *a, **kw: features[:1].repeat(2, axis=0))
    monkeypatch.setattr(photo_vision, "_rank_ingredients", lambda *a, **kw: pytest.fail("spurious ingredients"))
    monkeypatch.setattr(photo_vision, "_recognize_package", lambda _: [])
    im = Image.new("RGB", (120, 140), "white")
    ImageDraw.Draw(im).rectangle((20, 10, 95, 135), fill="blue")
    assert photo_vision._recipe_analysis(im, "") == {"engine": "fallback", "ingredients": []}
    monkeypatch.setattr(photo_vision, "_recognize_package", lambda _: [{"name": "酸奶", "confidence": 1.0}])
    assert photo_vision._recipe_analysis(im, "")["subject"]["name"] == "酸奶"


def test_missing_ingredient_vectors_do_not_break_recipe_preview(monkeypatch):
    def missing():
        raise FileNotFoundError()

    monkeypatch.setattr(photo_vision, "_ingredient_embeddings", missing)
    monkeypatch.setattr(photo_vision, "_fast_subject", lambda _: None)
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: Path("model"))
    monkeypatch.setattr(photo_vision, "_recognize_package", lambda _: [])
    monkeypatch.setattr(photo_vision, "_visual_features", lambda *a, **kw: np.ones((2, 512), np.float32))
    image = Image.new("RGB", (300, 200), "white")
    ImageDraw.Draw(image).ellipse((80, 30, 210, 170), fill="red")
    assert photo_vision.preview_recipe(image_bytes(image)) == {"engine": "fallback", "ingredients": []}


def test_trained_dish_components_share_label_order_and_need_no_extra_encoder(monkeypatch):
    from app import recipe_subject

    head = recipe_subject._dish_head()
    context = recipe_subject._context_head()
    assert context and context[0] == head[0]
    _, mean, hidden, shift, output, intercept = context
    assert hidden.shape == (512, 512) and output.shape == (len(head[0]), 512)
    assert all(np.isfinite(x).all() for x in (mean, hidden, shift, output, intercept))
    views = np.eye(2, 512, dtype=np.float32)
    scores = recipe_subject._dish_scores(views, head)
    assert scores.shape == (2, len(head[0])) and np.isfinite(scores).all()
    monkeypatch.setattr(recipe_subject, "_context_head", lambda: None)
    pooled = recipe_subject._dish_scores(views, head)
    assert not np.allclose(scores, pooled)
    monkeypatch.setattr(recipe_subject, "_context_head", lambda: (context[0][::-1], *context[1:]))
    assert np.allclose(recipe_subject._dish_scores(views, head), pooled)


def test_strong_semantic_conflict_always_requests_a_second_view(monkeypatch):
    from app import recipe_subject

    labels = ["蒸蛋", "豆腐脑", "蛋挞"]
    vector = np.eye(1, 512, dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_dish_head",
                        lambda: (labels, vector[0] * .5, np.zeros((3, 512)), np.array([-.7, 1., -.5])))
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (labels, ["菜品"] * 3, [], np.eye(3, 512)))
    assert not recipe_subject.clear_dish(vector)


def test_extended_recipe_features_preserve_embedding_and_fall_back_if_weights_missing(monkeypatch):
    from app import dish_detail, recipe_subject

    head = recipe_subject._dish_head()
    labels = head[0]
    features = np.random.default_rng(18).normal(size=(2, 3072)).astype(np.float32)
    original = features.copy()
    extra = dish_detail.scores(features, labels)
    assert extra.shape == (2, len(labels)) and np.isfinite(extra).all()
    assert dish_detail.scores(features, labels[::-1]) is None
    assert dish_detail.scores(features[:, :512], labels) is None
    assert not np.allclose(recipe_subject._dish_scores(features, head),
                           recipe_subject._dish_scores(features[:, :512], head))
    recipe_subject.clear_dish(features[:1])
    np.testing.assert_array_equal(features, original)
    monkeypatch.setattr(dish_detail, "_model", lambda: None)
    np.testing.assert_allclose(recipe_subject._dish_scores(features, head),
                               recipe_subject._dish_scores(features[:, :512], head))


@pytest.mark.parametrize("fault", ["missing", "runtime", "width", "nan", "zero", "ok"])
def test_optional_recipe_graph_is_isolated_and_restarts_whole_photo_on_failure(tmp_path, monkeypatch, fault):
    path = tmp_path / "mobileclip2_s0_vision.onnx"
    extra = path.with_name("mobileclip2_s0_dishes.onnx")
    if fault != "missing":
        extra.touch()
    calls = []

    def run(graph, inputs, *, enough=None):
        calls.append(graph)
        assert len(list(inputs)) == 2
        if graph == path:
            return [np.ones((1, 512), np.float32)]
        assert enough is not None
        if fault == "runtime":
            raise RuntimeError("unsupported output")
        values = np.full((1, 3071 if fault == "width" else 3072), 2., np.float32)
        if fault == "nan":
            values[0, -1] = np.nan
        if fault == "zero":
            values[0, :512] = 0
        return [values]

    monkeypatch.setattr(photo_vision, "_run_model", run)
    photo = Image.new("RGB", (160, 140))
    features = photo_vision._visual_features(photo, path, single_subject=True, recipe=True)
    assert calls == ([path] if fault == "missing" else [extra] if fault == "ok" else [extra, path])
    assert features.shape == (1, 3072 if fault == "ok" else 512)
    assert np.isclose(np.linalg.norm(features[:, :512]), 1)
    if fault == "ok":
        assert (features[:, 512:] == 2).all()
    calls.clear()
    assert photo_vision._visual_features(photo, path, single_subject=True).shape == (1, 512)
    assert calls == [path]


def test_recipe_graph_prefers_prebuilt_model_and_can_restart_both_views(monkeypatch, tmp_path):
    ordinary = tmp_path / "mobileclip2_s0_vision.onnx"
    extended = tmp_path / "mobileclip2_s0_dishes.onnx"
    optimized = tmp_path / "mobileclip2_s0_dishes_optimized.onnx"
    for path in (ordinary, extended, optimized):
        path.touch()
    calls = []

    def run(path, inputs, *, enough=None):
        calls.append(path)
        assert len(list(inputs)) == 2 and enough is not None
        if path == optimized:
            raise RuntimeError("incompatible optimized model")
        return [np.ones((1, 3072), dtype=np.float32)] * 2

    monkeypatch.setattr(photo_vision, "_run_model", run)
    features = photo_vision._visual_features(Image.new("RGB", (160, 200)), ordinary,
                                              single_subject=True, recipe=True)
    assert calls == [optimized, extended]
    assert features.shape == (2, 3072)
    np.testing.assert_allclose(np.linalg.norm(features[:, :512], axis=1), 1, atol=1e-6)


def test_replay_examples_do_not_inflate_the_new_class_prior():
    import runpy

    combine = runpy.run_path(str(_ASSETS.parents[2] / "scripts/build-dish-detail.py"))["combine"]
    common = {"names": np.array(["面包", "蒸蛋"]), "center": np.zeros(2),
              "1.weight": np.eye(2), "1.bias": np.zeros(2), "2.weight": np.ones(2), "2.bias": np.zeros(2),
              "2.running_mean": np.zeros(2), "2.running_var": np.ones(2), "5.weight": np.eye(2)}
    old = dict(common, **{"5.bias": np.zeros(2)})
    new = dict(common, **{"5.bias": np.ones(2)})
    train = [["a", "面包"], ["b", "蒸蛋"]]
    extra = [["c", "蒸蛋"]]
    replayed = combine(old, new, train, [*train, *extra])
    fresh = combine(old, new, train, extra)
    for key in replayed:
        np.testing.assert_array_equal(replayed[key], fresh[key])
    assert replayed["5.weight"].shape == (2, 4)
    assert 0 < replayed["5.bias"][0] < replayed["5.bias"][1] < 1
    with pytest.raises(ValueError, match="label changed"):
        combine(old, new, train, [["a", "蒸蛋"]])
    with pytest.raises(ValueError, match="duplicate paths"):
        combine(old, new, train, extra * 2)


def test_agreeing_dish_heads_cannot_skip_a_strong_conflicting_semantic_vote(monkeypatch):
    from app import recipe_subject as subject

    labels = ["番茄蛋花汤", "番茄炒蛋", "凉面"]
    views = np.eye(1, 512, dtype=np.float32)
    monkeypatch.setattr(subject, "_dish_head", lambda: (labels, views[0], None, None))
    monkeypatch.setattr(subject, "_combine", lambda x, _, **kw: (np.tile([-.3, .8, -.9], (len(x), 1)), True))
    monkeypatch.setattr(subject, "_labels", lambda: (labels, ["菜品"] * 3, ["鸡蛋", "鸡蛋", "面条"], np.eye(3, 512)))
    assert not subject.clear_dish(views)
    fallback = {"name": labels[0], "kind": "食物", "items": ["鸡蛋"], "tentative": False}
    alternative = subject._trained(views.repeat(2, axis=0), fallback)
    assert alternative["tentative"] and alternative["items"] == []
    assert labels[0] in alternative["alternatives"]


def test_two_dish_views_can_refine_a_broad_name_but_must_leave_it_as_an_alternative(monkeypatch):
    from app import recipe_subject as subject

    labels = ["炸酱面", "炒面", "意面"]
    views = np.eye(1, 512, dtype=np.float32)
    monkeypatch.setattr(subject, "_dish_head", lambda: (labels, views[0], None, None))
    monkeypatch.setattr(subject, "_combine", lambda x, _, **kw: (np.tile([.18, -.27, -.9], (len(x), 1)), True))
    words = ["凉面", *labels]
    vectors = np.zeros((4, 512))
    vectors[:, 0] = [.285, .27, .23, .22]
    monkeypatch.setattr(subject, "_labels", lambda: (words, ["菜品"] * 4, [""] * 4, vectors))
    broad = {"name": "凉面", "kind": "食物", "tentative": False}
    assert subject._trained(views, broad) is broad
    two = views.repeat(2, axis=0)
    result = subject._trained(two, broad)
    assert result["name"] == "炸酱面" and "凉面" in result["alternatives"]
    assert result["tentative"] and not result["items"]
    vectors[0, 0] = .34
    assert subject._trained(two, broad) is broad


def test_conflicting_uncovered_recipe_does_not_supply_unverified_noodles(monkeypatch):
    from app import recipe_subject as subject

    labels = ["番茄牛腩", "夫妻肺片", "口水鸡"]
    views = np.eye(1, 512, dtype=np.float32).repeat(2, axis=0)
    monkeypatch.setattr(subject, "_dish_head", lambda: (labels, views[0], None, None))
    monkeypatch.setattr(subject, "_combine", lambda x, _, **kw: (np.tile([-.26, -.65, -.9], (len(x), 1)), True))
    fallback = {"name": "番茄牛肉面", "kind": "食物", "items": ["牛肉", "面条"], "tentative": False}
    result = subject._trained(views, fallback)
    assert result["name"] == fallback["name"] and result["tentative"]
    assert result["items"] == [] and result["alternatives"] == ["番茄牛腩"]
    assert fallback["items"] == ["牛肉", "面条"] and not fallback["tentative"]


def test_thumbnail_and_full_cover_have_separate_dish_calibration(monkeypatch):
    from app import dish_detail, recipe_subject

    names = recipe_subject._dish_head()[0]
    full = dish_detail._centers()
    small = dish_detail._centers(True)
    assert full[0] == small[0] == names
    assert not np.array_equal(full[1], small[1])
    views = np.zeros((2, 3072), dtype=np.float32)
    views[:, :512] = full[1][:2]
    before = dish_detail.similarities(views, names)
    thumb = dish_detail.similarities(views, names, preview=True)
    np.testing.assert_array_equal(before[1], full[2])
    np.testing.assert_array_equal(thumb[1], small[2])
    assert dish_detail.similarities(views, names[::-1], preview=True) is None
    monkeypatch.setattr(dish_detail, "_centers", lambda preview=False: None if preview else full)
    recovered = dish_detail.similarities(views, names, preview=True)
    np.testing.assert_allclose(recovered[0], before[0])
    assert dish_detail.similarities(views[:, :512], names, preview=True) is None


def test_preview_calibration_never_leaks_to_cover_or_fridge(monkeypatch):
    from app import recipe_subject

    calls = []
    image = Image.new("RGB", (160, 120), "white")
    ImageDraw.Draw(image).ellipse((20, 10, 130, 95), fill="blue")
    photo = image_bytes(image)
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: Path("test.onnx"))
    monkeypatch.setattr(photo_vision, "_dish_suggestion", lambda *_: None)
    monkeypatch.setattr(photo_vision, "_fast_subject", lambda _: None)
    monkeypatch.setattr(photo_vision, "_cutout_png", lambda *a, **kw: (b"png", True, image))
    monkeypatch.setattr(recipe_subject, "clear_dish",
                        lambda features, preview=False: calls.append(("crop", preview)) or True)

    def run(path, inputs, *, enough):
        views = np.ones((1, 512), dtype=np.float32)
        assert enough(views)
        return [views]

    def evaluate(*args, preview=False):
        calls.append(("vote", preview))
        return {"name": "炒面", "kind": "食物", "items": []}, False

    monkeypatch.setattr(photo_vision, "_run_model", run)
    monkeypatch.setattr(recipe_subject, "evaluate", evaluate)
    assert photo_vision.preview_recipe(photo)["subject"]["name"] == "炒面"
    assert photo_vision.cutout_and_analyze_photo(photo, mode="recipe")[2]["subject"]["name"] == "炒面"
    assert calls == [("crop", True), ("vote", True), ("crop", False), ("vote", False)]


def test_quick_recipe_reuses_only_optimized_encoder_and_evicts_before_masks(monkeypatch, model_sessions):
    graph = Path("mobileclip2_s0_dishes_optimized.onnx")
    frame = np.ones((1, 3, 4, 4))
    ref = weakref.ref(frame)
    for _ in range(2):
        photo_vision._run_model(graph, [frame])
    del frame
    assert ref() is None and len(model_sessions) == 1
    photo_vision._run_model(Path("u2netp_recipe_256.onnx"), [np.ones(1)])
    assert model_sessions[0]() is None and photo_vision._MOBILECLIP_SESSION is None
    monkeypatch.setenv("VISION_CACHE_MOBILECLIP", "0")
    photo_vision._run_model(graph, [np.ones(1)])
    assert model_sessions[-1]() is None


def test_secondary_dish_head_can_extend_but_not_erase_legacy_categories(monkeypatch):
    from app import dish_detail, recipe_subject

    known, center, _, _ = recipe_subject._dish_head()
    views = np.zeros((2, 3072), np.float32)
    views[:, :512] = center / np.linalg.norm(center)
    names, logits = dish_detail.expanded_scores(views, known)
    assert set(known) < set(names) and len(names) == 164
    assert logits.shape == (2, len(names)) and np.isfinite(logits).all()
    assert dish_detail.expanded_scores(views[:, :512], known) is None
    assert dish_detail.expanded_scores(views, [*known, "不存在的菜"]) is None
    assert dish_detail.expanded_scores(views * np.nan, known) is None
    guessed = {"name": "红烧肉", "kind": "食物", "items": ["猪肉"], "tentative": True}
    replacement = names.index("京酱肉丝")
    logits[:] = 0
    logits[:, replacement] = 5.5
    monkeypatch.setattr(dish_detail, "expanded_scores", lambda *_: (names, logits))
    actual = recipe_subject._expand(views, guessed, None)
    assert actual["name"] == "京酱肉丝" and actual["items"] == [] and actual["tentative"]
    assert actual["alternatives"][0] == "红烧肉" and guessed["items"] == ["猪肉"]
    for skip in ({"name": "狗", "kind": "宠物", "tentative": True}, {**guessed, "tentative": False}):
        assert recipe_subject._expand(views, skip, None) is skip
    assert recipe_subject._expand(-views, guessed, None) is guessed
    logits[:, replacement] = .5
    assert recipe_subject._expand(views, guessed, None) is guessed


def test_pepper_vote_needs_both_views_and_food_colors_in_center(monkeypatch):
    from app import recipe_subject

    views = np.zeros((2, 512), dtype=np.float32)
    views[:, 0] = .29
    views[:, 1] = .293
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (
        ["彩椒炒肉", "大盘鸡"], ["菜品"] * 2, ["彩椒", "鸡肉"], np.eye(2, 512)))
    previous = {"name": "大盘鸡", "kind": "食物", "items": ["鸡肉"]}
    image = Image.new("RGB", (160, 160), "white")
    draw = ImageDraw.Draw(image)
    for x in range(0, 160, 4):
        shade = [(210, 65, 15), (236, 165, 33), (95, 140, 35)][(x // 4) % 3]
        draw.rectangle((x, 0, x + 3, 159), fill=shade)
    result = photo_vision._pepper_stir_fry(image, views, previous)
    assert result["name"] == "彩椒炒肉" and result["tentative"] and result["items"] == []
    assert photo_vision._pepper_stir_fry(image, views[:1], previous) is previous
    assert photo_vision._pepper_stir_fry(image, -views, previous) is previous
    draw.rectangle((20, 20, 140, 140), fill="white")
    assert photo_vision._pepper_stir_fry(image, views, previous) is previous


def _vision_scene(side=400):
    pixels = np.full((side, side, 3), 240, np.uint8)
    pixels[side // 8:-side // 8, side // 8:-side // 8] = np.random.default_rng(7).integers(
        65, 220, size=(side * 3 // 4, side * 3 // 4, 3), dtype=np.uint8,
    )
    return Image.fromarray(pixels)


def _vision_prediction(alpha):
    return photo_vision.dish_fast.FastPrediction(
        names=["番茄炒蛋", "红烧肉", "炒饭"], logits=np.array([2.2, 1.4, 1.0], np.float32),
        clip_emb=np.eye(1, 512, dtype=np.float32)[0], alpha=alpha,
        centers=None, limits=None, global_center=None,
    )


def test_hd_sticker_keeps_tightly_cropped_rectangular_package(monkeypatch):
    rgb = _vision_scene(640)
    alpha = np.zeros((640, 640), np.uint8)
    alpha[80:560, 80:560] = 255
    tight = Image.fromarray(alpha[78:562, 78:562])
    assert not photo_vision._usable_mask(tight)
    assert photo_vision._usable_cropped_mask(tight)
    assert photo_vision._usable_cropped_mask(Image.new("L", (200, 300), 255))
    assert not photo_vision._usable_cropped_mask(Image.new("L", (200, 300)))
    assert not photo_vision._usable_cropped_mask(Image.new("F", (200, 300), float("nan")))
    monkeypatch.setattr(photo_vision, "_cutout_png", lambda *a, **kw: pytest.fail("discarded HD sticker"))
    png, applied = photo_vision._box_guided_hd_cutout(
        b"", [125, 125, 875, 875], mode="fridge", precomputed=(rgb, alpha),
    )
    sticker = Image.open(BytesIO(png))
    assert applied and sticker.width >= 256 and len(png) <= photo_vision._MAX_HD_STICKER_PNG_BYTES
    assert np.count_nonzero(np.all(np.asarray(sticker) == 255, axis=2)) > 1000


def test_subject_box_detaches_connected_background_with_soft_falloff():
    alpha = np.zeros((400, 400), np.uint8)
    alpha[100:300, 80:220] = 255
    alpha[140:260, 215:395] = 255
    guided = photo_vision._apply_subject_box_guidance(alpha, _vision_scene(), [200, 250, 550, 750], "fridge")
    assert np.all(guided[100:300, 80:220] == 255)
    assert not guided[:, 260:].any()
    assert np.any((guided[200, 220:260] > 0) & (guided[200, 220:260] < 255))


def test_semantic_box_sees_off_center_subject_before_isolation(monkeypatch):
    alpha = np.zeros((112, 112), np.float32)
    alpha[30:85, 37:90] = 1
    alpha[8:26, 4:24] = 1
    pred = _vision_prediction(alpha)
    calls = []
    monkeypatch.setattr(photo_vision.dish_fast, "predict", lambda rgb: calls.append(rgb.size) or pred)
    rgb = _vision_scene()
    raw, saved = photo_vision._full_context_raw_alpha(rgb, mode="fridge")
    assert saved is pred and raw[60, 50] > 200 and raw[200, 200] > 200
    guided = photo_vision._apply_subject_box_guidance(raw, rgb, [35, 70, 215, 235], "fridge")
    assert guided[60, 50] > 200 and not guided[150:, :].any()
    assert calls == [rgb.size]


@pytest.mark.parametrize("local_hit", [False, True])
def test_missed_box_retries_only_local_fpn_and_never_restores_global_clutter(monkeypatch, local_hit):
    raw = np.zeros((400, 400), np.uint8)
    raw[150:360, 150:360] = 255
    alpha = np.zeros((224, 224), np.float32)
    if local_hit:
        alpha[60:164, 60:164] = 1
        assert photo_vision.dish_fast._reliable_mask(alpha)
    calls = []
    monkeypatch.setattr(photo_vision.dish_fast, "predict", lambda im: calls.append(im.size) or _vision_prediction(alpha))
    out = photo_vision._apply_subject_box_guidance(raw, _vision_scene(), [100, 100, 300, 300], "fridge")
    assert calls == [(152, 152)]
    assert out is None or not out[150:, :].any()
    if local_hit:
        assert out[80, 80] > 200


def test_nosh_white_rim_follows_entire_one_pixel_straw():
    rgba = np.zeros((400, 400, 4), np.uint8)
    rgba[190:340, 100:300, :3] = np.asarray(_vision_scene())[190:340, 100:300]
    rgba[190:340, 100:300, 3] = 255
    rgba[30:190, 199, 3] = 176
    sticker = photo_vision.cutout_polish.add_nosh_pro_sticker(Image.fromarray(rgba), shadow=False)
    assert np.all(np.asarray(sticker)[30:190, 204] == 255)


def test_isolation_repairs_opaque_interior_and_keeps_thin_stem_and_attached_part():
    alpha = np.zeros((960, 960), np.uint8)
    alpha[300:700, 300:700] = 255
    alpha[465:535, 455:545] = 0
    alpha[40:300, 479] = 199
    alpha[420:580, 710:810] = 246
    cleaned, box = photo_vision.cutout_polish.isolate_primary_subject(alpha)
    assert box == (300, 40, 810, 700)
    assert np.all(cleaned[465:535, 455:545] >= 245)
    assert np.all(cleaned[40:300, 479] == 199)
    assert cleaned[500, 760] == 246


def test_isolation_preserves_real_openings_and_exterior_notches():
    cup = Image.new("L", (320, 320))
    draw = ImageDraw.Draw(cup)
    draw.rectangle((70, 45, 220, 275), 255)
    draw.ellipse((195, 90, 275, 185), 255)
    draw.ellipse((228, 106, 260, 168), 0)
    draw.rectangle((125, 45, 145, 95), 0)
    cleaned, _ = photo_vision.cutout_polish.isolate_primary_subject(cup)
    assert cleaned[135, 245] == cleaned[80, 135] == 0
    bagel = Image.new("L", (320, 320))
    draw = ImageDraw.Draw(bagel)
    draw.ellipse((40, 40, 280, 280), 255)
    draw.ellipse((135, 135, 185, 185), 0)
    assert photo_vision.cutout_polish.isolate_primary_subject(bagel)[0][160, 160] == 0


def test_polish_downsampling_does_not_mix_hidden_background_colors():
    alpha = np.zeros((400, 400), np.uint8)
    alpha[40:360, 40:360] = 255
    alpha[40:190, 40:175] = 0
    def resize(hidden):
        rgb = np.full((400, 400, 3), hidden, np.uint8)
        rgb[alpha > 0] = (245, 200, 170)
        image, mask, _ = photo_vision.cutout_polish.polish_cutout(
            Image.fromarray(rgb), Image.fromarray(alpha), isolate=False, enhance=False,
            crop_output=True, target_max_side=100,
        )
        return np.asarray(image)[np.asarray(mask) > 0]
    np.testing.assert_array_equal(resize(0), resize(255))


@pytest.fixture
def local_vision_fallback(monkeypatch):
    monkeypatch.setattr(photo_vision.openai_agent, "is_vision_enabled", lambda: True)
    monkeypatch.setattr(photo_vision.openai_agent, "analyze_photo_vision", lambda *a, **kw: None)
    monkeypatch.setattr(photo_vision, "_dish_suggestion", lambda *_: None)
    monkeypatch.setattr(photo_vision, "_fast_subject", lambda *_: None)
    monkeypatch.setattr(photo_vision.recipe_subject, "evaluate_fast", lambda p: {
        "name": p.names[0], "kind": "食物", "source": "semantic", "items": [],
    })
    monkeypatch.setattr(photo_vision, "_may_have_label", lambda _: False)
    monkeypatch.setattr(photo_vision, "_fast_fridge_analysis", lambda p, text: {
        "engine": "fastnet", "ingredients": [photo_vision._grocery_item("香蕉", .35)],
    })
    monkeypatch.setattr(photo_vision, "_recognize_package", lambda *a, **kw: pytest.fail("unexpected OCR"))


@pytest.mark.parametrize("mode", ["recipe", "fridge"])
def test_openai_failure_reuses_one_backbone_and_one_isolation(monkeypatch, local_vision_fallback, mode):
    alpha = np.zeros((112, 112), np.float32)
    alpha[14:98, 14:98] = 1
    pred = _vision_prediction(alpha)
    calls = []
    isolate = photo_vision.cutout_polish.isolate_primary_subject
    monkeypatch.setattr(photo_vision.dish_fast, "predict", lambda _: calls.append("predict") or pred)
    monkeypatch.setattr(photo_vision.cutout_polish, "isolate_primary_subject",
                        lambda *a, **kw: calls.append("isolate") or isolate(*a, **kw))
    _, applied, result = photo_vision.cutout_and_analyze_photo(image_bytes(_vision_scene()), mode=mode, db_path="mock")
    assert applied and result["engine"] == "fastnet"
    assert calls == ["predict", "isolate"]


@pytest.mark.parametrize("mode", ["recipe", "fridge"])
@pytest.mark.parametrize("fault", ["speck", "strip", "no_box", "isolation_error"])
def test_remote_failure_rejects_unsafe_precomputed_mattes(monkeypatch, local_vision_fallback, mode, fault):
    alpha = np.zeros((224, 224), np.float32)
    if fault == "speck":
        alpha[:8, :8] = 1
    elif fault == "strip":
        alpha[:16] = 1
    else:
        alpha[36:188, 36:188] = 1
    pred = _vision_prediction(alpha)
    calls = []
    isolate = photo_vision.cutout_polish.isolate_primary_subject

    def remote(*args, **kwargs):
        if fault == "speck":
            raise TimeoutError
        return {} if fault == "strip" else None

    def first_isolation(raw, **kwargs):
        if "fallback" not in calls:
            if fault == "no_box":
                return raw, None
            if fault == "isolation_error":
                raise RuntimeError("shadow extraction failed")
        return isolate(raw, **kwargs)

    def fallback(rgb):
        calls.append("fallback")
        mask = Image.new("L", rgb.size)
        ImageDraw.Draw(mask).rectangle((100, 100, 300, 300), fill=255)
        return mask

    monkeypatch.setattr(photo_vision.openai_agent, "analyze_photo_vision", remote)
    monkeypatch.setattr(photo_vision.dish_fast, "predict", lambda _: calls.append("predict") or pred)
    monkeypatch.setattr(photo_vision.cutout_polish, "isolate_primary_subject", first_isolation)
    monkeypatch.setattr(photo_vision.cutout_polish, "masked_ocr_crop",
                        lambda *a: pytest.fail("unsafe mask leaked into OCR"))
    monkeypatch.setattr(photo_vision, "fast_matte", fallback)
    png, applied, result = photo_vision.cutout_and_analyze_photo(image_bytes(_vision_scene()), mode=mode, db_path="mock")
    assert calls == ["predict", "fallback"]
    assert applied and result["engine"] == "fastnet"
    assert np.asarray(Image.open(BytesIO(png)))[180:260, 180:260, :3].std() > 10


@pytest.mark.parametrize("fault", ["refine_mask", "rgb_guided_alpha", "add_nosh_pro_sticker", "polish_cutout"])
def test_optional_matte_failure_keeps_a_usable_cutout(monkeypatch, fault):
    rgb = _vision_scene()
    calls = []

    def fail(*args, **kwargs):
        calls.append(fault)
        raise RuntimeError("optional step unavailable")

    monkeypatch.setattr(photo_vision.dish_fast, "predict", lambda _: None)
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    monkeypatch.setattr(photo_vision, "fast_matte", lambda _: None)
    monkeypatch.setattr(photo_vision, "closeup_mask", lambda *a, **kw: None)
    monkeypatch.setattr(photo_vision if fault == "refine_mask" else photo_vision.cutout_polish, fault, fail)
    raw, _ = photo_vision._full_context_raw_alpha(rgb, mode="fridge")
    assert raw is not None and raw[200, 200] > 128
    png, applied = photo_vision._box_guided_hd_cutout(
        b"", [125, 125, 875, 875], mode="fridge", precomputed=(rgb, raw),
    )
    assert calls and applied and Image.open(BytesIO(png)).getchannel("A").getextrema() == (0, 255)
    png, applied = photo_vision.remove_background_to_png(image_bytes(rgb))
    assert applied and Image.open(BytesIO(png)).getchannel("A").getextrema() == (0, 255)


@pytest.mark.parametrize(("name", "label", "expected"), [
    ("香蕉", False, "fastnet"), ("香蕉", True, "ocr"), ("牛奶", False, "ocr"),
])
def test_fridge_fast_path_only_skips_ocr_for_unprinted_unpacked_subjects(monkeypatch, name, label, expected):
    alpha = np.zeros((112, 112), np.float32)
    alpha[18:94, 18:94] = 1
    pred = _vision_prediction(alpha)
    calls = []
    monkeypatch.setattr(photo_vision, "_fast_subject", lambda *_: None)
    monkeypatch.setattr(photo_vision.dish_fast, "predict", lambda _: calls.append("predict") or pred)
    monkeypatch.setattr(photo_vision, "_grocery_match", lambda *a, **kw: None)
    monkeypatch.setattr(photo_vision, "_ingredient_embeddings", lambda: ([name, "苹果"], ["个", "个"], None))
    monkeypatch.setattr(photo_vision, "_pantry_scores", lambda _: np.array([[.34, .24]]))
    monkeypatch.setattr(photo_vision.recipe_subject, "_open_vocab_summary", lambda *_: {})
    monkeypatch.setattr(photo_vision, "_may_have_label", lambda _: label)
    monkeypatch.setattr(photo_vision, "_mobileclip_ingredients", lambda *a, **kw: pytest.fail("unexpected CLIP"))
    def read(im, **kwargs):
        calls.append("ocr")
        assert im.width < 400
        return [{"name": "牛奶", "amount": 250, "unit": "毫升", "confidence": .99}]
    monkeypatch.setattr(photo_vision, "_recognize_package", read)
    _, _, result = photo_vision.cutout_and_analyze_photo(image_bytes(_vision_scene()), mode="fridge")
    assert result["engine"] == expected
    item, = result["ingredients"]
    assert (item["name"], item["confidence"]) == (("香蕉", .34) if expected == "fastnet" else ("牛奶", .99))
    assert calls == (["predict"] if expected == "fastnet" else ["predict", "ocr"])
