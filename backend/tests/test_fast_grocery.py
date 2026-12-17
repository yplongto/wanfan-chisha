from __future__ import annotations

from io import BytesIO

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app import fast_grocery, photo_vision
from app.photo_matte import closeup_mask


def photo():
    image = Image.new("RGB", (560, 480), "ivory")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((130, 80, 420, 405), 40, fill="#7c2124")
    draw.rectangle((164, 165, 370, 268), fill="white")
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def test_real_encoder_compatible_with_packaged_vectors():
    names, flags, center, bank = fast_grocery._catalog()
    assert len(names) == len(flags) == len(bank)
    assert {"土豆", "鲜牛奶", "鸡琵琶腿", "香菜", "芹菜碎", "辣椒面", "南瓜馒头"} <= set(names)
    assert flags.any() and not flags.all()
    sample = fast_grocery.descriptor(np.asarray(photo_vision._read_image(photo())))
    assert bank.shape[1] == sample.size == 352 and np.isfinite(sample).all()
    np.testing.assert_allclose(np.linalg.norm(bank, axis=1), 1, atol=.001)
    assert np.isfinite(fast_grocery.normalized(sample, center)).all()


def test_ambiguous_and_unrelated_views_decline_the_fast_path(monkeypatch):
    image = photo_vision._read_image(photo())
    names = np.array(["香菜", "芹菜碎"])
    monkeypatch.setattr(fast_grocery, "_catalog", lambda: (names, [False, False], None, np.eye(2)))
    monkeypatch.setattr(fast_grocery, "descriptor", lambda pixels: None)
    for scores in ([.92, .86], [.46, .12], [np.nan, np.nan]):
        monkeypatch.setattr(fast_grocery, "normalized", lambda *_: np.array(scores))
        assert fast_grocery.recognize(image) is None
    assert fast_grocery.recognize(image.convert("RGBA")) is None


@pytest.mark.parametrize("has_label", [False, True])
def test_familiar_product_uses_current_amount_and_keeps_alpha(monkeypatch, has_label):
    match = fast_grocery.Match("小米椒", .94, has_label)
    monkeypatch.setattr(fast_grocery, "recognize", lambda _: match)
    monkeypatch.setattr(photo_vision, "_may_have_label", lambda _: False)
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: pytest.fail("unexpected full model"))
    calls = []

    def read(_):
        calls.append(1)
        return [("小米", .95), ("净重125克", .99)]

    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", read)
    png, cutout, result = photo_vision.cutout_and_analyze_photo(photo(), mode="fridge")
    assert len(calls) == int(has_label)
    assert result["engine"] == ("ocr" if has_label else "grocery")
    item, = result["ingredients"]
    assert item["name"] == "小米椒" and item["amount"] == (125 if has_label else None)
    assert cutout and len(png) <= 220 * 1024
    with Image.open(BytesIO(png)) as image:
        assert image.getchannel("A").getextrema() == (0, 255)
        assert image.getpixel((image.width // 2, image.height // 2))[3] == 255


def test_optional_encoder_failure_still_reads_label(monkeypatch):
    def fail(_):
        raise OSError("missing graph")

    monkeypatch.setattr(fast_grocery, "recognize", fail)
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", lambda _: [("苹果汁", .99)])
    _, _, result = photo_vision.cutout_and_analyze_photo(photo(), mode="fridge")
    assert result["engine"] == "ocr" and result["ingredients"][0]["name"] == "苹果汁"


def test_closeup_bottle_preserves_handle_opening_and_white_rectangular_label():
    image = Image.new("RGB", (200, 500), "white")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((3, 80, 196, 479), 24, fill="green")
    draw.rectangle((60, 27, 140, 96), fill="green")
    draw.ellipse((23, 110, 55, 192), fill="white")
    draw.rectangle((22, 220, 177, 322), fill="white")
    mask = closeup_mask(image)
    assert mask is not None
    assert mask.getpixel((40, 150)) == 0 and mask.getpixel((55, 270)) == 255
    assert closeup_mask(Image.new("RGB", (20, 20))) is None


def sticker():
    image = Image.new("RGBA", (180, 200), (180, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((30, 20, 149, 179), fill="#335522")
    draw.rectangle((70, 40, 110, 65), fill=(99, 33, 11, 0))
    raw = BytesIO()
    image.save(raw, format="PNG")
    return raw.getvalue()


def test_sticker_match_crops_around_alpha_and_discards_hidden_rgb(monkeypatch):
    def recognize(image):
        assert image.mode == "RGB" and image.size == (120, 160)
        assert image.getpixel((60, 30)) == (255, 255, 255)
        assert image.getpixel((80, 100)) == (51, 85, 34)
        return fast_grocery.Match("香菜", .99, False)

    monkeypatch.setattr(photo_vision, "_vision_llm", lambda *_: None)
    monkeypatch.setattr(fast_grocery, "recognize", recognize)
    monkeypatch.setattr(photo_vision, "_may_have_label", lambda _: pytest.fail("unexpected text detector"))
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", lambda _: pytest.fail("unexpected text reader"))
    assert photo_vision._fast_subject(Image.new("RGBA", (120, 160))) is None
    result = photo_vision.analyze_food_photo(sticker())
    assert result["engine"] == "grocery"
    item, = result["ingredients"]
    assert item["name"] == "香菜" and item["amount"] is None
    result = photo_vision.analyze_food_photo(sticker(), text="鸡蛋3个")
    assert [row["name"] for row in result["ingredients"]] == ["鸡蛋", "香菜"]


@pytest.mark.parametrize(("sample", "check", "score"), [(photo, False, .99), (sticker, True, .99), (sticker, False, .91)])
def test_fresh_printed_evidence_overrides_a_similar_shape(monkeypatch, sample, check, score):
    monkeypatch.setattr(photo_vision, "_vision_llm", lambda *_: None)
    monkeypatch.setattr(fast_grocery, "recognize", lambda _: fast_grocery.Match("蜂蜜", score, check))
    monkeypatch.setattr(photo_vision, "_may_have_label", lambda image: image.mode == "RGB")
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", lambda _: [("苹果汁", .99), ("净含量1L", .99)])
    result = (photo_vision.analyze_food_photo(sample()) if sample is sticker
              else photo_vision.cutout_and_analyze_photo(sample(), mode="fridge")[2])
    assert result["engine"] == "ocr"
    item, = result["ingredients"]
    assert item["name"] == "苹果汁" and item["amount"] == 1


@pytest.mark.parametrize("scores", [(.20, .12), (.231, .223)])
def test_single_subject_does_not_prefill_a_weak_or_ambiguous_guess(monkeypatch, scores):
    monkeypatch.setattr(photo_vision, "_ingredient_embeddings", lambda: (
        ["鸡胸肉", "面包"], ["块", "个"], np.eye(3, dtype=np.float32)[:2],
    ))
    feature = np.array([[*scores, (1 - sum(x*x for x in scores))**.5]], dtype=np.float32)
    monkeypatch.setattr(photo_vision, "_run_model", lambda path, inputs: [feature, feature])
    image = Image.new("RGB", (140, 160))
    assert photo_vision._mobileclip_ingredients(image, None, single_subject=True) == []
