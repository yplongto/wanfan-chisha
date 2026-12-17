from __future__ import annotations

import base64
import os
import sys
import weakref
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
    monkeypatch.setattr(photo_vision, "_U2NET_SESSION", None)
    monkeypatch.setattr(photo_vision, "_U2NET_PATH", None)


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
    ("面包", "个", ("全麦面包", "欧包", "贝果", "可颂", "法棍", "吐司面包", "手撕面包")),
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
    assert len(set(names)) == len(units) == 261
    assert embeddings.shape == (261, 512)
    assert {"肉桂面包", "鸡琵琶腿", "苏打水", "果汁", "红酸汤", "魔芋面"} <= set(names)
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


def test_only_u2net_session_is_cached_and_reloads_on_path_change(monkeypatch: pytest.MonkeyPatch) -> None:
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
            return [inputs["tensor"]]

    monkeypatch.setattr(ort, "InferenceSession", Session)
    first, second = Path("a/u2netp.onnx"), Path("b/u2netp.onnx")
    inputs = [np.ones(1)]
    for path in (first, first, Path("mobileclip2_s0_vision.onnx")):
        photo_vision._run_model(path, inputs)
    assert len(sessions) == 2 and sessions[0]() is photo_vision._U2NET_SESSION and sessions[1]() is None
    photo_vision._run_model(second, inputs)
    assert len(sessions) == 3 and sessions[0]() is None and sessions[2]() is photo_vision._U2NET_SESSION
    assert photo_vision._U2NET_PATH == second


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
    monkeypatch.setattr(photo_vision, "fast_matte", lambda _: None)
    monkeypatch.setattr(photo_vision, "closeup_mask", lambda *a, **kw: None)
    monkeypatch.setattr(photo_vision, "_model_mask", mask)
    monkeypatch.setattr(photo_vision, "_mobileclip_ingredients", predict)
    saved = upload_collab_media(str(tmp_path / "media.sqlite"), "owner", payload, analyze_mode="fridge")
    expected = ["decode", ("ocr", (960, 600)), ("cutout", (960, 600))]
    if not package:
        expected.append(("mobileclip", (512, 512), True, (255, 255, 255)))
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
    assert photo_vision._U2NET_SESSION is session
    options = photo_vision._session_options()
    assert options.intra_op_num_threads == options.inter_op_num_threads == 1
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
