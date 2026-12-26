"""Unit tests for HD cutout polish: RGB guided filter, primary-subject isolation,
edge decontamination, adaptive foreground lighting, and OCR clutter protection."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app import cutout_polish, dish_fast, photo_vision


@pytest.mark.parametrize("side", [320, 640])
def test_isolation_bounds_unlabeled_shadows_even_when_all_labels_are_kept(side: int) -> None:
    alpha = np.zeros((side, side), np.uint8)
    lo, hi = side // 4, 3 * side // 4
    alpha[lo:hi, lo:hi] = 255
    alpha[lo - 2:lo, lo:hi] = 70
    alpha[4:50, 8:48] = np.arange(20, 112, 2, dtype=np.uint8)[:, None]
    alpha[-50:-5, -70:-20] = 111
    cleaned, box = cutout_polish.isolate_primary_subject(alpha)
    assert box == (lo, lo, hi, hi)
    assert not cleaned[:50].any() and not cleaned[-50:].any()
    assert cleaned[lo - 1, side // 2] == 70
    assert np.all(cleaned[lo:hi, lo:hi] == 255)


@pytest.mark.parametrize(("width", "opacity"), [(1, 255), (2, 255), (1, 200)])
def test_isolation_preserves_thin_opaque_stems_but_removes_floating_scraps(width, opacity):
    alpha = np.zeros((960, 960), np.uint8)
    alpha[300:660, 300:660] = 255
    # The two-pixel stem straddles a 3x3 downsampling boundary.
    alpha[59:300, 479:479 + width] = opacity
    alpha[479:479 + width, 660:890] = opacity
    alpha[30:90, 55:135] = 111
    alpha[780:880, 800:800 + width] = 255
    cleaned, box = cutout_polish.isolate_primary_subject(alpha)
    assert box == (300, 59, 890, 660)
    np.testing.assert_array_equal(cleaned[:, 300:700], alpha[:, 300:700])
    assert np.all(cleaned[479:479 + width, 660:890] == opacity)
    assert not cleaned[:100, :150].any() and not cleaned[750:].any()


def test_sticker_preserves_subject_and_composites_white_rim_over_offset_shadow() -> None:
    rgba = np.full((320, 320, 4), (120, 40, 12, 0), np.uint8)
    rgba[70:250, 80:240, :3] = np.random.default_rng(17).integers(40, 200, (180, 160, 3), np.uint8)
    rgba[70:250, 80:240, 3] = 255
    rgba[30:70, 100] = (110, 80, 30, 255)  # one-pixel straw
    rgba[69, 160] = (55, 135, 215, 64)
    canvas = Image.fromarray(rgba)
    sticker = np.asarray(cutout_polish.add_sticker_border(canvas))
    plain = np.asarray(cutout_polish.add_sticker_border(canvas, shadow=False))
    opaque = rgba[:, :, 3] == 255
    np.testing.assert_array_equal(sticker[opaque], rgba[opaque])
    assert tuple(sticker[45, 103]) == (255, 255, 255, 255)
    assert tuple(sticker[66, 160]) == (255, 255, 255, 255)
    assert tuple(sticker[69, 160]) == (205, 225, 245, 255)
    assert 120 <= plain[63, 160, 3] <= 135  # 7 px stroke, smooth half coverage
    assert plain[259, 160, 3] == sticker[60, 160, 3] == 0
    red, green, blue, peak = sticker[259, 160]
    assert red > green > blue and 44 <= peak <= 46
    assert 0 < sticker[261, 160, 3] < peak
    assert np.all(sticker[sticker[:, :, 3] == 0] == 0)


def test_sticker_skips_flat_and_out_of_range_foregrounds() -> None:
    flat = Image.new("RGBA", (200, 200))
    ImageDraw.Draw(flat).rectangle((40, 40, 160, 160), fill="brown")
    assert cutout_polish.add_sticker_border(flat).tobytes() == flat.tobytes()
    rgba = np.random.default_rng(18).integers(0, 256, (200, 200, 4), np.uint8)
    for inset in (0, 90):
        rgba[:, :, 3] = 0
        rgba[inset:200-inset, inset:200-inset, 3] = 255
        canvas = Image.fromarray(rgba)
        assert cutout_polish.add_sticker_border(canvas).tobytes() == canvas.tobytes()


@pytest.mark.parametrize("fast", [True, False])
def test_generated_sticker_stays_truecolor_under_png_limit(monkeypatch, fast: bool) -> None:
    rgb = Image.fromarray(np.random.default_rng(21).integers(25, 200, (480, 480, 3), np.uint8))
    mask = Image.new("L", rgb.size)
    ImageDraw.Draw(mask).rectangle((48, 48, 431, 431), fill=255)
    monkeypatch.setattr(photo_vision, "_find_model", Path)
    monkeypatch.setattr(photo_vision, "_model_mask", lambda *_: mask)
    png, applied, canvas = photo_vision._cutout_png(
        rgb, allow_fast=fast, isolated_alpha=np.asarray(mask) if fast else None,
    )
    assert applied and len(png) <= 220 * 1024
    with Image.open(BytesIO(png)) as result:
        assert result.mode == "RGBA" and result.tobytes() == canvas.tobytes()
        # The guided slow path also retains a narrow antialiased fringe.
        rim = np.asarray(result)[result.height // 2, round(result.width * .07):round(result.width * .12)]
        assert np.count_nonzero(np.all(rim == 255, axis=1)) >= 2
        assert result.getpixel((0, 0)) == (0, 0, 0, 0)


def test_focus_and_ocr_preserve_the_foreground_but_suppress_background_print() -> None:
    pixels = np.zeros((360, 440, 3), np.uint8)
    pixels[:, ::2] = 255
    pixels[80:280, 100:340] = np.random.default_rng(7).integers(0, 256, (200, 240, 3), np.uint8)
    rgb = Image.fromarray(pixels)
    alpha = np.zeros((360, 440), np.uint8)
    alpha[80:280, 100:340] = 255
    box = (100, 80, 340, 280)
    focus = cutout_polish.soft_foreground_focus(rgb, Image.fromarray(alpha), box)
    masked = cutout_polish.masked_ocr_crop(rgb, alpha, box)
    assert focus is not None and masked is not None and focus.size == masked.size == (308, 256)
    for crop in (focus, masked):
        np.testing.assert_array_equal(np.asarray(crop)[28:228, 34:274], pixels[80:280, 100:340])
    background = np.asarray(focus)[:, :5]
    assert background.std() < 3 and 167 < background.mean() < 176
    assert np.all(np.asarray(masked)[:, :8] == 248)
    assert masked.getpixel((23, 120)) == (0, 0, 0)  # label just beyond the mask
    assert 0 < masked.getpixel((17, 120))[0] < 248
    assert cutout_polish.masked_ocr_crop(rgb, alpha, None) is None
    assert cutout_polish.soft_foreground_focus(rgb, np.zeros_like(alpha), box) is None


def test_isolate_primary_subject_prunes_border_scrap_and_separate_object() -> None:
    pytest.importorskip("cv2")
    alpha = Image.new("L", (400, 500), 0)
    draw = ImageDraw.Draw(alpha)
    # Main centered subject (toast)
    draw.rectangle((100, 150, 310, 380), fill=255)
    # Disconnected border scrap at top-left (neighboring bagel edge)
    draw.ellipse((45, 0, 145, 75), fill=255)
    # Separate object in bottom-right corner
    draw.ellipse((325, 400, 395, 490), fill=255)

    cleaned, bbox = cutout_polish.isolate_primary_subject(alpha)
    assert bbox is not None
    assert int((cleaned[:90, :] > 0).sum()) == 0
    assert int((cleaned[400:, 325:] > 0).sum()) == 0
    assert int(cleaned[260, 205]) == 255
    assert 96 <= bbox[0] <= 104 and 146 <= bbox[1] <= 154


def test_decontaminate_edges_removes_dark_background_bleed() -> None:
    pytest.importorskip("cv2")
    h, w = 120, 120
    rgb = np.full((h, w, 3), 25, dtype=np.uint8)  # dark desk background
    alpha = np.zeros((h, w), dtype=np.uint8)
    # Bright golden subject interior
    rgb[30:90, 30:90] = (230, 195, 130)
    alpha[30:90, 30:90] = 255
    # Contaminated semi-transparent outer 2px border (blended with dark desk)
    rgb[28:30, 30:90] = (100, 85, 65)
    alpha[28:30, 30:90] = 110

    cleaned = cutout_polish.decontaminate_edges(rgb, alpha)
    # Decontaminated edge must shift strongly toward clean interior gold (> 160 R)
    assert float(cleaned[29, 60, 0]) > 155.0
    assert float(cleaned[60, 60, 0]) == 230.0


def test_enhance_subject_lighting_brightens_dim_photo_and_skips_flat_graphics() -> None:
    pytest.importorskip("cv2")
    rng = np.random.default_rng(7)
    alpha = np.zeros((200, 200), dtype=np.uint8)
    alpha[30:170, 30:170] = 255

    # 1. Flat synthetic graphic -> untouched (preserves exact synthetic test colors)
    flat = np.full((200, 200, 3), 255, dtype=np.uint8)
    flat[30:170, 30:170] = (110, 70, 50)
    assert np.array_equal(cutout_polish.enhance_subject_lighting(flat, alpha), flat)

    # 2. Dim textured indoor food -> median brightness rises cleanly without blowing highlights
    dim = np.zeros((200, 200, 3), dtype=np.uint8)
    dim[30:170, 30:170] = np.clip(rng.normal(105, 22, (140, 140, 3)), 20, 195).astype(np.uint8)
    bright = cutout_polish.enhance_subject_lighting(dim, alpha)
    assert float(bright[50:150, 50:150].mean()) > float(dim[50:150, 50:150].mean()) + 14.0
    assert int(bright[50:150, 50:150].max()) < 252


def test_rgb_guided_alpha_snaps_to_chroma_boundary() -> None:
    pytest.importorskip("cv2")
    import cv2

    # Same luminance (~128), sharply different hue (golden food vs cool gray-blue desk)
    rgb = np.full((240, 240, 3), (120, 128, 138), dtype=np.uint8)
    rgb[60:180, 60:180] = (165, 122, 72)
    coarse = np.zeros((56, 56), dtype=np.float32)
    coarse[14:42, 14:42] = 1.0
    coarse = cv2.GaussianBlur(coarse, (5, 5), 1.4)

    refined = cutout_polish.rgb_guided_alpha(rgb, coarse)
    assert refined.shape == (240, 240)
    assert int(refined[120, 120]) >= 240
    assert int(refined[30, 30]) == 0
    # Crisp snap right across the isoluminant chroma boundary (y=58 background vs y=62 foreground)
    assert int(refined[58, 120]) < 40
    assert int(refined[62, 120]) > 215


def test_primary_subject_crop_excludes_background_margin() -> None:
    rgb = Image.new("RGB", (600, 800), "gray")
    crop = cutout_polish.primary_subject_crop(rgb, (180, 240, 420, 520), pad_ratio=0.10)
    assert crop is not None
    assert crop.size == (288, 336)
    # Full-frame box returns None (no unnecessary re-crop)
    assert cutout_polish.primary_subject_crop(rgb, (0, 0, 600, 800)) is None


def test_date_only_ocr_does_not_trigger_redundant_second_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    class FakeOCR:
        def auto_text_det(self, _):
            return [], None

        def get_crop_img_list(self, *_):
            return []

        def text_rec(self, *_):
            return [], None

    monkeypatch.setattr(photo_vision, "_package_reader", lambda _: FakeOCR())
    monkeypatch.setattr(photo_vision, "_read_label", lambda _o, _rgb, side=544: calls.append(side) or [
        ("生产日期：20261209", 0.99), ("保质期至：20261222 Z", 0.98),
    ])
    lines = photo_vision._ocr_extract_lines(Image.new("RGB", (720, 960), "white"))
    assert calls == [480]
    assert len(lines) == 2


@pytest.mark.parametrize("size", [(960, 60), (60, 960)])
def test_first_ocr_pass_keeps_narrow_label_readable(monkeypatch, size):
    previews = []

    class Reader:
        def auto_text_det(self, preview):
            previews.append(preview.shape[:2])
            return [[[2, 2], [26, 2], [26, 12], [2, 12]]], None

        def get_crop_img_list(self, source, boxes):
            assert source.shape[:2] == size[::-1]
            return list(boxes)

        def text_rec(self, crops):
            return [("牛奶 250ml", .98)] * len(crops), None

    monkeypatch.setattr(photo_vision, "_package_reader", lambda _: Reader())
    items = photo_vision._recognize_package(Image.new("RGB", size))
    assert len(previews) == 1 and min(previews[0]) >= 32
    assert [(i["name"], i["amount"], i["unit"]) for i in items] == [("牛奶", 250, "毫升")]


@pytest.mark.parametrize(("gap", "single", "keep"), [(18, True, True), (46, True, False), (46, False, True)])
def test_confident_pair_requires_a_close_neighbor_in_single_subject_mode(gap, single, keep):
    alpha = np.zeros((320, 320), np.uint8)
    alpha[75:245, 100:190] = 255
    alpha[110:210, 190 + gap:240 + gap] = 245
    cleaned, box = cutout_polish.isolate_primary_subject(alpha, single_subject=single)
    assert box == (100, 75, 240 + gap if keep else 190, 245)
    assert np.all(cleaned[75:245, 100:190] == 255)
    assert np.all(cleaned[110:210, 190 + gap:240 + gap] == (245 if keep else 0))


@pytest.mark.parametrize("vertical", [False, True])
@pytest.mark.parametrize("opacity", [140, 190])
def test_confidence_dip_alone_does_not_split_a_continuous_strip(vertical, opacity):
    alpha = np.zeros((320, 320), np.uint8)
    alpha[138:182, 28:302] = 255
    alpha[138:182, 224:242] = opacity
    if vertical:
        alpha = alpha.T
    rgb = np.full((*alpha.shape, 3), 225, np.uint8)
    rgb[alpha > 0] = (180, 70, 35)
    cleaned, _ = cutout_polish.isolate_primary_subject(alpha, rgb=rgb)
    np.testing.assert_array_equal(cleaned, alpha)


@pytest.mark.parametrize("opacity", [140, 190])
def test_confidence_dip_across_a_narrower_bridge_still_detaches_a_rival(opacity):
    alpha = np.zeros((320, 320), np.uint8)
    alpha[45:285, 104:200] = 255
    alpha[100:230, 200:257] = opacity
    alpha[75:255, 257:317] = 255
    cleaned, _ = cutout_polish.isolate_primary_subject(alpha)
    assert np.all(cleaned[45:285, 104:200] == 255)
    assert not cleaned[:, 257:].any()


def test_isolate_primary_subject_preserves_multipack_tumbler_lid_and_skewer() -> None:
    pytest.importorskip("cv2")
    # 1. Side-by-side equal-sized centered multi-pack (4px gap) -> BOTH retained
    mp = Image.new("L", (320, 320), 0)
    d = ImageDraw.Draw(mp)
    d.rectangle((48, 80, 158, 240), fill=255)
    d.rectangle((162, 80, 272, 240), fill=255)
    cleaned, _ = cutout_polish.isolate_primary_subject(mp)
    assert float((cleaned > 0).sum()) / float((np.asarray(mp) > 0).sum()) >= 0.95

    # 2. Tumbler with thin-necked lid -> co-axial lid preserved
    cup = Image.new("L", (320, 320), 0)
    d = ImageDraw.Draw(cup)
    d.rectangle((115, 110, 205, 290), fill=255)  # body
    d.rectangle((155, 86, 165, 115), fill=255)   # narrow neck
    d.rectangle((120, 30, 200, 90), fill=255)    # lid
    cleaned_cup, _ = cutout_polish.isolate_primary_subject(cup)
    assert float((cleaned_cup > 0).sum()) / float((np.asarray(cup) > 0).sum()) >= 0.95
    assert int(cleaned_cup[60, 160]) == 255

    # 3. Four-segment skewer -> all 4 segments preserved
    sk = Image.new("L", (320, 320), 0)
    d = ImageDraw.Draw(sk)
    d.rectangle((26, 157, 294, 163), fill=255)  # thin skewer stick
    for x0 in (32, 98, 164, 230):
        d.ellipse((x0, 134, x0 + 54, 186), fill=255)
    cleaned_sk, _ = cutout_polish.isolate_primary_subject(sk)
    assert float((cleaned_sk > 0).sum()) / float((np.asarray(sk) > 0).sum()) >= 0.95
    assert int(cleaned_sk[160, 58]) == 255 and int(cleaned_sk[160, 256]) == 255


def test_cutout_fridge_falls_back_to_full_image_ocr_when_crop_misses_text(monkeypatch: pytest.MonkeyPatch) -> None:
    img = Image.new("RGB", (600, 600), (242, 232, 198))
    d = ImageDraw.Draw(img)
    d.ellipse((180, 180, 420, 420), fill=(95, 65, 40))
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=92)

    alpha = np.zeros((56, 56), dtype=np.float32)
    alpha[16:40, 16:40] = 1.0
    fake_pred = dish_fast.FastPrediction(
        names=["番茄炒蛋"], logits=np.array([0.05], dtype=np.float32),
        clip_emb=np.zeros(512, dtype=np.float32), alpha=alpha,
        centers=None, limits=None, global_center=None,
    )
    monkeypatch.setattr(dish_fast, "predict", lambda _rgb: fake_pred)
    monkeypatch.setattr(photo_vision, "_fast_subject", lambda _img: None)
    seen_sizes = []

    def fake_recognize(target: Image.Image, *, allow_second_pass: bool = True):
        seen_sizes.append((target.size, allow_second_pass))
        if max(target.size) < 550:
            return []  # subject_crop missed top/bottom package text
        return [{"name": "全麦面包", "amount": 350, "unit": "克", "confidence": 0.99}]

    monkeypatch.setattr(photo_vision, "_recognize_package", fake_recognize)
    _, _, analysis = photo_vision.cutout_and_analyze_photo(buf.getvalue(), mode="fridge")
    assert len(seen_sizes) == 2 and max(seen_sizes[0][0]) < 550
    assert seen_sizes[0][1] and seen_sizes[1] == ((600, 600), False)
    assert analysis["engine"] == "ocr"
    assert analysis["ingredients"][0]["name"] == "全麦面包"
    assert analysis["ingredients"][0]["amount"] == 350


def _fridge_scene(monkeypatch: pytest.MonkeyPatch) -> tuple[bytes, dish_fast.FastPrediction]:
    rgb = Image.new("RGB", (900, 800), (55, 90, 30))
    ImageDraw.Draw(rgb).rectangle((160, 143, 739, 656), fill=(221, 185, 125))
    buf = BytesIO()
    rgb.save(buf, format="PNG")
    mask = np.zeros((56, 56), np.float32)
    mask[10:46, 10:46] = 1
    pred = dish_fast.FastPrediction(
        names=["番茄炒蛋"], logits=np.zeros(1, np.float32), clip_emb=np.eye(1, 512, dtype=np.float32)[0],
        alpha=mask, centers=None, limits=None, global_center=None,
    )
    monkeypatch.setattr(dish_fast, "predict", lambda _: pred)
    monkeypatch.setattr(photo_vision, "_fast_subject", lambda _: None)
    return buf.getvalue(), pred


def test_primary_mask_and_box_uses_source_coordinates_and_declines_bad_masks(monkeypatch: pytest.MonkeyPatch) -> None:
    data, pred = _fridge_scene(monkeypatch)
    rgb = photo_vision._read_image(data)
    alpha, box = dish_fast.primary_mask_and_box(rgb, pred)
    assert alpha is not None and alpha.shape == (800, 900) and alpha.dtype == np.uint8
    np.testing.assert_allclose(box, (160, 143, 740, 657), atol=4)
    assert dish_fast.primary_box_from_prediction(rgb, pred) == box
    assert dish_fast.primary_mask_and_box(rgb, None) == (None, None)
    pred.alpha.fill(np.nan)
    assert dish_fast.primary_mask_and_box(rgb, pred) == (None, None)


@pytest.mark.parametrize(("size", "accepted"), [
    ((95, 150), False), ((150, 95), False), ((221, 100), False), ((100, 221), False),
    ((96, 96), True), ((100, 220), True),
])
def test_primary_mask_obeys_guided_refinement_size_limits(monkeypatch, size, accepted):
    _, pred = _fridge_scene(monkeypatch)
    rgb = Image.new("RGB", size)
    alpha, box = dish_fast.primary_mask_and_box(rgb, pred)
    assert (alpha is not None) == (box is not None) == accepted
    assert (dish_fast.ingredient_mask_from_prediction(rgb, pred) is not None) == accepted


@pytest.mark.parametrize(("full_name", "amount"), [("牛奶", 1), ("桶装水", None)])
def test_fridge_reuses_guided_mask_and_limits_full_ocr_to_one_pass(monkeypatch, full_name, amount):
    data, _ = _fridge_scene(monkeypatch)
    guided = cutout_polish.rgb_guided_alpha
    calls, reads = [], []

    def refine(*args, **kwargs):
        calls.append(1)
        return guided(*args, **kwargs)

    def read_label(_reader, image, *, side):
        reads.append((image.size, side))
        if image.size == (900, 800):
            # With a second pass enabled this label would trigger another scan.
            return [(full_name, .98), ("净含量 1i", .99)]
        assert image.getpixel((0, 0)) == (248, 248, 248)
        return [("牛奶", .98)]

    fake = SimpleNamespace(auto_text_det=None, get_crop_img_list=None, text_rec=None)
    warm = object()
    monkeypatch.delenv("VISION_CACHE_MOBILECLIP", raising=False)
    monkeypatch.setattr(photo_vision, "_MOBILECLIP_SESSION", warm)
    monkeypatch.setattr(photo_vision, "_MOBILECLIP_PATH", Path("mobileclip2_s0_dishes_optimized.onnx"))
    monkeypatch.setattr(photo_vision, "_package_reader", lambda _: fake)
    monkeypatch.setattr(photo_vision, "_read_label", read_label)
    monkeypatch.setattr(cutout_polish, "rgb_guided_alpha", refine)
    _, applied, result = photo_vision.cutout_and_analyze_photo(data, mode="fridge")
    assert applied and len(calls) == 1
    assert photo_vision._MOBILECLIP_SESSION is warm
    assert [side for _, side in reads] == [480, 672, 544]
    assert reads[0][0] == reads[1][0] != reads[2][0] == (900, 800)
    item, = result["ingredients"]
    assert (item["name"], item["amount"]) == ("牛奶", amount)


@pytest.mark.parametrize(("fragment", "full_quantity", "expected"), [
    ("净含量250m", "1000ml", None), ("２５０Ｍ", "净含量1000ml", None),
    ("净含量：250", "1000ml", None), ("净重2.5千", "净重25千克", None),
    ("250毫", "250g", None), ("净含量250m", "250ml", 250),
])
def test_masked_quantity_must_agree_with_full_photo(monkeypatch, fragment, full_quantity, expected):
    data, _ = _fridge_scene(monkeypatch)
    passes = []

    def read(_reader, image, *, side):
        if image.size == (900, 800):
            passes.append(side)
            return [("牛奶", .98), (full_quantity, .99)]
        return [("牛奶", .98), (fragment, .97)]

    reader = SimpleNamespace(auto_text_det=None, get_crop_img_list=None, text_rec=None)
    monkeypatch.setattr(photo_vision, "_package_reader", lambda _: reader)
    monkeypatch.setattr(photo_vision, "_read_label", read)
    _, _, result = photo_vision.cutout_and_analyze_photo(data, mode="fridge")
    item, = result["ingredients"]
    assert (item["name"], item["amount"], item["unit"]) == ("牛奶", expected, "毫升" if expected else "瓶")
    assert passes == [544]


def test_truncated_labeled_amount_blocks_unrelated_quantity_in_same_ocr_result():
    for other in ("1000ml", "净含量1000ml"):
        item, = photo_vision._parse_ocr_items([("牛奶", .97), ("净含量250m", .98), (other, .99)])
        assert (item["amount"], item["unit"]) == (None, "瓶")


@pytest.mark.parametrize("name", ["绿茶粉", "红茶粉", "乌龙茶粉", "阿萨姆红茶", "绿茶", "红茶"])
def test_ocr_preserves_tea_product_names(name):
    item, = photo_vision._parse_ocr_items([(name, .98)])
    assert item["name"] == name


@pytest.mark.parametrize("label", [
    "绿茶洗面奶", "红茶沐浴露", "绿茶洗发水", "红茶护手霜", "绿茶香皂", "红茶牙膏",
])
def test_tea_toiletries_only_return_household_products(label):
    items = photo_vision._parse_ocr_items([(label, .98)])
    item, = photo_vision._merge_ingredients(items, mode="fridge")
    assert item["kind"] == "生活用品" and item["name"] not in ("绿茶", "红茶")


@pytest.mark.parametrize("claim", [
    "无酒精", "不含酒精", "不含消毒剂", "无消毒", "不含酒精喷雾", "无消毒液",
    "无添加酒精", "0.75%酒精", "０．７５ ％ 酒精", "不含75%酒精",
])
def test_negated_and_decimal_alcohol_claims_are_not_products(claim):
    assert photo_vision._parse_ocr_items([(claim, .98)]) == []
    item, = photo_vision._parse_ocr_items([("湿巾", .96), (claim, .98)])
    assert item["name"] == "湿巾"


@pytest.mark.parametrize(("label", "name", "unit"), [
    ("喷油壶", "油壶", "个"), ("控油壶", "油壶", "个"), ("玻璃油壶", "油壶", "个"),
    ("75%酒精", "酒精喷雾", "瓶"), ("75 ％ 酒精消毒液", "酒精喷雾", "瓶"),
    ("消毒喷雾", "酒精喷雾", "瓶"), ("医用酒精", "酒精喷雾", "瓶"), ("酒精消毒液", "酒精喷雾", "瓶"),
    ("喷雾瓶", "喷雾瓶", "瓶"), ("消毒液", "消毒液", "瓶"), ("鼠标", "鼠标", "个"), ("键盘", "键盘", "个"),
])
def test_household_ocr_names_and_count_units(monkeypatch, label, name, unit):
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", lambda _: [(label, .98), ("容量：500ml", .97)])
    rgb = Image.new("RGB", (160, 160))
    items = photo_vision._recognize_package(rgb)
    result = photo_vision._local_analysis(rgb, items, mode="fridge", text="", single_subject=True)
    assert result == {"engine": "ocr", "ingredients": [
        {"name": name, "unit": unit, "amount": None, "kind": "生活用品", "confidence": .98}
    ]}


@pytest.mark.parametrize("fault", ["none", "missing", "error", "zero", 512, 513, 1024, 3073])
def test_fridge_reuses_optimized_vision_head_or_restarts_both_views(tmp_path: Path, monkeypatch, fault):
    original = tmp_path / "mobileclip2_s0_vision.onnx"
    optimized = tmp_path / "mobileclip2_s0_dishes_optimized.onnx"
    if fault != "missing":
        optimized.touch()
    calls = []

    def run(path, inputs):
        calls.append(path)
        assert len(list(inputs)) == 2
        if path == optimized and fault == "error":
            raise RuntimeError("unsupported graph")
        width = fault if isinstance(fault, int) else 3072
        features = np.zeros((2, width if path == optimized else 512), np.float32)
        features[:, 512:] = 100
        if path == original or fault != "zero":
            features[:, :2] = (3, 4)
        return [features]

    monkeypatch.setattr(photo_vision, "_run_model", run)
    views = photo_vision._visual_features(Image.new("RGB", (90, 90)), original, single_subject=True)
    assert calls == {"none": [optimized], "missing": [original]}.get(fault, [optimized, original])
    assert views.shape == (2, 512)
    np.testing.assert_allclose(views[:, :2], [[.6, .8], [.6, .8]])


@pytest.mark.parametrize("mode", ["fridge", "recipe", "millet"])
def test_optimized_graph_works_without_original_model(tmp_path, monkeypatch, mode):
    optimized = tmp_path / "mobileclip2_s0_dishes_optimized.onnx"
    optimized.touch()
    data, _ = _fridge_scene(monkeypatch)
    runs = []

    def run(path, inputs, **kwargs):
        runs.append(path)
        return [np.ones((1, 3072), np.float32) for _ in inputs]

    def rank(views, **kwargs):
        assert views.shape[1] == 512
        return [photo_vision._grocery_item("小米椒", .9)]

    def evaluate(views, *args, **kwargs):
        assert views.shape[1] == 3072
        return {"name": "猫", "source": "semantic", "kind": "宠物"}, True

    monkeypatch.setattr(photo_vision, "_find_model", lambda name: optimized if name == optimized.name else None)
    monkeypatch.setattr(photo_vision, "_run_model", run)
    monkeypatch.setattr(photo_vision, "_rank_ingredients", rank)
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", lambda _: [("小米", .96)] if mode == "millet" else [])
    monkeypatch.setattr(photo_vision, "_dish_suggestion", lambda *_: None)
    monkeypatch.setattr(dish_fast, "predict", lambda _: None)
    monkeypatch.setattr(photo_vision.recipe_subject, "evaluate", evaluate)
    if mode == "millet":
        # The truncated millet cross-check is specific to a single subject.
        monkeypatch.setattr(photo_vision, "_cutout_png", lambda image, **kw: (b"png", True, image))
        _, _, result = photo_vision.cutout_and_analyze_photo(data, mode="fridge")
    else:
        result = photo_vision.analyze_food_photo(data, mode=mode, allow_external=False)
    assert runs == [optimized]
    assert result["engine"] == ("ocr" if mode == "millet" else "mobileclip")
    if mode == "recipe":
        assert result["subject"]["name"] == "猫"
    else:
        assert result["ingredients"][0]["name"] == "小米椒"


@pytest.mark.parametrize(("graph", "width"), [
    ("vision", 511), ("vision", 513), ("vision", 1024), ("vision", 3072),
    ("dishes_optimized", 512), ("dishes_optimized", 1024),
])
def test_invalid_mobileclip_graph_without_alternative_falls_back(tmp_path, monkeypatch, graph, width):
    path = tmp_path / f"mobileclip2_s0_{graph}.onnx"
    path.touch()
    runs = []

    def run(model, inputs):
        runs.append(model)
        return [np.ones((1, width), np.float32) for _ in inputs]

    monkeypatch.setattr(photo_vision, "_find_model", lambda name: path if name == path.name else None)
    monkeypatch.setattr(photo_vision, "_run_model", run)
    monkeypatch.setattr(photo_vision, "_rank_ingredients", lambda *a, **kw: pytest.fail("invalid features ranked"))
    result = photo_vision._local_analysis(Image.new("RGB", (90, 90)), [], mode="fridge", text="", single_subject=True)
    assert runs == [path] and result == {"engine": "fallback", "ingredients": []}


@pytest.mark.parametrize("entry", ["analyze", "cutout", "cutout_fast"])
@pytest.mark.parametrize(("food", "sim", "evidence", "wins"), [
    (.24, .26, "", True), (.24, .24, "", False), (.26, .23, "", False), (.28, .36, "", False),
    (.24, .36, "typed", False), (.24, .36, "ocr", False),
])
def test_pet_must_lead_weak_visual_food_and_respect_stronger_evidence(monkeypatch, entry, food, sim, evidence, wins):
    data, _ = _fridge_scene(monkeypatch)
    visual = np.eye(1, 512, k=1, dtype=np.float32)

    def summary(vec, _):
        pet = bool(vec[0] if entry == "cutout_fast" else vec[1])
        return {"top_group": "宠物" if pet else "菜品", "top_name": "猫", "top_sim": sim, "top_gap": .025}

    monkeypatch.setattr(photo_vision, "_find_model", Path)
    monkeypatch.setattr(photo_vision, "_visual_features", lambda *a, **kw: visual)
    monkeypatch.setattr(photo_vision, "_rank_ingredients", lambda *a, **kw: [photo_vision._grocery_item("土豆", food)])
    monkeypatch.setattr(photo_vision, "_fast_fridge_analysis", lambda *_: None)
    monkeypatch.setattr(photo_vision, "_cutout_png", lambda image, **kw: (b"png", True, image))
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", lambda *a, **kw: [("牛奶 250ml", .97)] if evidence == "ocr" else [])
    monkeypatch.setattr(photo_vision.recipe_subject, "_open_vocab_summary", summary)
    text = "番茄" if evidence == "typed" else ""
    if entry == "analyze":
        result = photo_vision.analyze_food_photo(data, text=text, allow_external=False)
    else:
        _, _, result = photo_vision.cutout_and_analyze_photo(data, mode="fridge", text=text)
    if wins:
        assert result["subject"] == {"name": "猫", "kind": "宠物", "source": "semantic"}
        assert result["ingredients"] == []
    else:
        assert "subject" not in result
        assert result["ingredients"][0]["name"] == {"typed": "番茄", "ocr": "牛奶"}.get(evidence, "土豆")


@pytest.mark.parametrize(("source", "sim", "gap", "hit"), [
    ("fast", .22, .015, True), ("mobile", .23, .02, True),
    ("mobile", .219, .02, False), ("fast", .3, .014, False),
])
def test_fridge_uses_focused_photo_and_only_reports_clear_pets_separately(monkeypatch, source, sim, gap, hit):
    data, _ = _fridge_scene(monkeypatch)
    seen = []

    def encode(image, path, *, single_subject):
        seen.append((image, single_subject))
        return np.eye(1, 512, k=1, dtype=np.float32).repeat(2, axis=0)

    def summary(vec, _):
        matches = bool(vec[0]) if source == "fast" else bool(vec[1])
        return {"top_group": "宠物" if matches else "生活用品", "top_name": "猫", "top_sim": sim, "top_gap": gap}

    monkeypatch.setattr(photo_vision, "_recognize_package", lambda *a, **kw: [])
    monkeypatch.setattr(photo_vision, "_fast_fridge_analysis", lambda *a: None)
    monkeypatch.setattr(photo_vision, "_find_model", Path)
    monkeypatch.setattr(photo_vision, "_visual_features", encode)
    monkeypatch.setattr(photo_vision, "_rank_ingredients", lambda *a, **kw: [])
    monkeypatch.setattr(photo_vision.recipe_subject, "_open_vocab_summary", summary)
    _, _, result = photo_vision.cutout_and_analyze_photo(data, mode="fridge")
    (image, single_subject), = seen
    assert single_subject and 600 < image.width < 900
    assert image.getpixel((0, 0)) == tuple(round(.52 * c + .48 * 218) for c in (55, 90, 30))
    assert image.getpixel((image.width // 2, image.height // 2)) == (221, 185, 125)
    assert result["engine"] == "mobileclip" and result["ingredients"] == []
    assert result.get("subject") == ({"name": "猫", "kind": "宠物", "source": "semantic"} if hit else None)
