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
    assert photo_vision._MOBILECLIP_SESSION is None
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


@pytest.mark.parametrize("size", [4, 18])
def test_color_evidence_separates_openings_from_label_dropouts(size):
    alpha = np.zeros((180, 180), np.uint8)
    alpha[15:165, 15:165] = 255
    rgb = np.full((*alpha.shape, 3), (230, 223, 212), np.uint8)
    rgb[alpha > 0] = (158, 61, 27)
    opening = np.s_[60:60 + size, 54:54 + size]
    dropout = np.s_[100:100 + size, 113:113 + size]
    alpha[opening] = alpha[dropout] = 0
    rgb[opening] = (228, 218, 207)
    holes = cutout_polish.fill_enclosed_holes(alpha, rgb=rgb)
    assert holes[opening].all() and not holes[dropout].any()
    assert not alpha[opening].any() and np.all(alpha[dropout] == 255)
    cleaned, _ = cutout_polish.isolate_primary_subject(alpha, rgb=rgb)
    assert not cleaned[opening].any()


@pytest.mark.parametrize("sticker", [cutout_polish.add_sticker_border, cutout_polish.add_nosh_pro_sticker])
def test_sticker_only_backs_exterior_with_white_and_shadow(sticker):
    rgba = np.zeros((160, 160, 4), np.uint8)
    rgba[22:138, 22:138, :3] = np.random.default_rng(20).integers(40, 200, (116, 116, 3), np.uint8)
    rgba[22:138, 22:138, 3] = 255
    rgba[61:75, 65:95, 3] = 0
    rgba[60, 65:95, 3] = 80
    result = np.asarray(sticker(Image.fromarray(rgba)))
    assert result.shape == rgba.shape and np.all(result[20, 80] == 255)
    assert not result[61:75, 65:95].any()
    assert result[60, 80, 3] == 80
    assert result[-1, 80, 3] < result[149, 80, 3] or result[-1, 80, 3] == 0


def test_guidance_keeps_high_confidence_handle_beyond_base_padding(monkeypatch):
    alpha = np.zeros((400, 400), np.uint8)
    alpha[90:310, 100:260] = 255
    alpha[133:141, 258:293] = alpha[254:262, 258:293] = 238
    alpha[133:262, 285:293] = 238
    alpha[150:247, 295:385] = 255
    rgb = Image.fromarray(np.where(alpha[..., None] > 0, [188, 190, 182], [233, 233, 233]).astype(np.uint8))
    monkeypatch.setattr(dish_fast, "predict", lambda _: None)
    guided = photo_vision._apply_subject_box_guidance(alpha, rgb, [250, 225, 650, 775], "fridge")
    assert np.all(guided[133:262, 290] >= 225)
    assert not guided[:, 295:].any() and guided[210, 275] == 0


@pytest.mark.parametrize("fault", ["edge", "pollution"])
def test_box_rechecks_truncation_or_contamination_with_context(monkeypatch, fault):
    alpha = np.zeros((400, 400), np.uint8)
    alpha[120:280, 120:280] = 250
    if fault == "edge":
        alpha[145:255, 280:370] = 250
    else:
        alpha[100:300, 100:300] = 127
        alpha[135:265, 135:265] = 250
    calls = []
    monkeypatch.setattr(dish_fast, "predict", lambda im: calls.append(im.size))
    guided = photo_vision._apply_subject_box_guidance(alpha, Image.new("RGB", (400, 400)),
                                                      [250, 250, 750, 750], "fridge")
    assert calls == [(380, 380)] and guided[200, 200] == 250


def test_low_contrast_thin_stem_and_loop_survive_refinement():
    alpha = np.zeros((320, 320), np.float32)
    alpha[65:255, 92:220] = 1
    alpha[29:65, 154:156] = .75
    alpha[78:84, 220:315] = alpha[231:237, 220:315] = .96
    alpha[78:237, 280:315] = .96
    pixels = np.full((*alpha.shape, 3), 235, np.uint8)
    pixels[alpha > 0] = 230
    guided = cutout_polish.rgb_guided_alpha(pixels, alpha)
    assert np.all(guided[32:65, 154] >= 170)
    cleaned, _ = cutout_polish.isolate_primary_subject(guided, rgb=pixels)
    assert cleaned[155, 308] > 200 and cleaned[155, 245] == 0
    assert np.all(cleaned[80, 215:296] >= 160)


@pytest.mark.parametrize("axis", [0, 1])
def test_detail_detects_isoluminant_stripes_in_both_axes(axis):
    pixels = np.full((48, 48, 3), [255, 0, 0], np.uint8)
    pixels.swapaxes(0, axis)[::2] = (0, 130, 0)
    assert photo_vision._has_detail(Image.fromarray(pixels))
    assert not photo_vision._has_detail(Image.new("RGB", (48, 48), "blue"))


def test_fusion_gates_disconnected_clutter_and_keeps_handle_and_pale_core():
    fpn = np.zeros((224, 224), np.float32)
    fpn[50:192, 60:150] = .99
    fpn[30:50, 98:115] = .96
    u2 = np.zeros_like(fpn)
    u2[50:192, 60:150] = 1
    u2[71:77, 148:181] = u2[148:154, 148:181] = 1
    u2[71:154, 175:181] = 1
    u2[60:140, 186:222] = 1
    u2[:46, :45] = 1
    fused = cutout_polish.fuse_fpn_u2net(fpn, u2)
    assert fused.shape == fpn.shape and fused.dtype == np.float32
    assert np.isfinite(fused).all() and 0 <= fused.min() <= fused.max() <= 1
    assert fused[40, 105] > .65 and fused[88, 178] > .7
    assert fused[85, 205] < .15 and fused[23, 22] < .15 and fused[100, 160] < .2


@pytest.mark.parametrize("producer", ["fast_matte", "closeup_mask"])
def test_classical_masks_keep_horizontal_and_rectangular_openings(producer):
    rgb = Image.new("RGB", (320, 320), "white")
    draw = ImageDraw.Draw(rgb)
    draw.rounded_rectangle((60, 30, 260, 280), 20, fill="maroon")
    draw.rectangle((130, 53, 184, 79), fill="white")
    draw.ellipse((119, 185, 196, 219), fill="white")
    mask = getattr(photo_vision, producer)(rgb)
    assert mask is not None and mask.getpixel((150, 68)) == mask.getpixel((150, 204)) == 0
    assert mask.getpixel((150, 110)) == 255


def test_guided_downsampling_preserves_small_true_opening_through_sticker():
    alpha = np.zeros((960, 960), np.uint8)
    alpha[200:760, 200:760] = 255
    alpha[477:483, 477:483] = 0
    pixels = np.full((*alpha.shape, 3), 222, np.uint8)
    pixels[alpha > 0] = 182
    pixels[320:395, 270:690] = (174, 81, 37)
    rgb = Image.fromarray(pixels)
    refined = photo_vision._refine_generated_mask(rgb, Image.fromarray(alpha))
    assert refined.getpixel((480, 480)) < 16
    png, applied = photo_vision._box_guided_hd_cutout(
        b"", [208, 208, 792, 792], mode="fridge", precomputed=(rgb, np.asarray(refined)),
    )
    result = Image.open(BytesIO(png))
    assert applied and result.getpixel((result.width // 2, result.height // 2))[3] < 20


def test_frame_touching_bicolor_loop_survives_both_neck_filters():
    alpha = np.zeros((320, 320), np.uint8)
    alpha[40:280, 94:213] = 255
    alpha[82:91, 213:] = alpha[220:229, 213:] = 195
    alpha[82:229, 280:] = 255
    rgb = np.full((*alpha.shape, 3), 230, np.uint8)
    rgb[alpha > 0] = 110
    rgb[40:280, 94:213] = (180, 90, 10)
    cleaned, box = cutout_polish.isolate_primary_subject(alpha, rgb=rgb)
    assert box == (94, 40, 320, 280)
    assert cleaned[160, 313] == 255 and cleaned[160, 246] == 0


def test_edge_decontamination_does_not_darken_light_edge_from_another_surface():
    alpha = np.zeros((80, 80), np.uint8)
    rgb = np.full((*alpha.shape, 3), (235, 230, 220), np.uint8)
    alpha[20:60, 20:60] = 255
    rgb[20:60, 20:60] = (12, 29, 120)
    alpha[19, 20:60] = 100
    fixed = cutout_polish.decontaminate_edges(rgb, alpha)
    assert fixed[19, 40, 0] > 220 and fixed[19, 40, 1] > 215


def test_rim_repairs_only_plate_edge_and_keeps_spoon_and_hole():
    import cv2

    prob = cv2.circle(np.zeros((320, 320), np.float32), (160, 160), 115, 1., -1)
    prob[158:162, 270:311] = 1
    prob[144:156, 144:156] = 0
    prob[55:65, 50:60] = 1
    gray = np.where(prob > 0, 200, 50).astype(np.uint8)
    rim = photo_vision.plate_matte._plate_rim(cv2, gray, prob)
    assert rim is not None and rim[160, 307] == 255
    assert rim[150, 150] == rim[60, 55] == 0


def test_unboxed_plate_prunes_distant_tableware_but_keeps_sauce():
    alpha = np.zeros((320, 320), np.uint8)
    alpha[72:248, 72:235] = 255
    alpha[121:159, 254:292] = 255
    alpha[4:48, 6:52] = 255
    cleaned, box = photo_vision._unboxed_primary_mask(
        Image.new("RGB", (320, 320)), alpha, None, single_subject=False, plated=True,
    )
    assert box == (72, 72, 292, 248) and cleaned[133, 265] == 255
    assert not cleaned[:48].any()


@pytest.mark.parametrize("fault", ["no_bbox", "speck", "full"])
def test_both_encoders_decline_degenerate_polish_and_hd_fallback_has_context(monkeypatch, fault):
    rgb = Image.new("RGB", (400, 400))
    alpha = np.zeros((400, 400), np.uint8)
    alpha[100:300, 100:300] = 255
    result = np.full_like(alpha, 255)
    bbox = None if fault == "no_bbox" else (0, 0, 400, 400)
    if fault == "speck":
        result.fill(0)
        result[152:157, 152:157] = 255
    monkeypatch.setattr(cutout_polish, "polish_cutout", lambda *a, **kw: (rgb, Image.fromarray(result), bbox))
    with pytest.raises(ValueError):
        photo_vision._encode_fast_cutout(rgb, Image.fromarray(alpha))
    monkeypatch.setattr(photo_vision, "_cutout_png", lambda image, **kw: (str(image.size).encode(), False, image))
    assert photo_vision._box_guided_hd_cutout(
        b"", [250, 250, 750, 750], mode="fridge", precomputed=(rgb, alpha),
    ) == (b"(272, 272)", False)


@pytest.mark.parametrize("scenario", ["easy", "uncertain", "pale", "missing", "broken", "parallel"])
def test_fusion_runs_one_optional_graph_before_guidance(monkeypatch, scenario):
    import onnxruntime as ort

    mask = np.zeros((224, 224), np.float32)
    mask[56:168, 56:168] = 1
    rgb = Image.new("RGB", (224, 224), "white")
    rgb.paste((245, 245, 245) if scenario == "pale" else (175, 75, 45), (56, 56, 168, 168))
    if scenario in {"uncertain", "missing", "broken"}:
        mask = .88 * mask + .06
    pred = SimpleNamespace(alpha=mask)
    events = []

    class Session:
        def __init__(self, path, **kwargs):
            events.append(Path(path).name)

        def get_inputs(self):
            return [SimpleNamespace(name="image")]

        get_outputs = get_inputs

        def run(self, outputs, inputs):
            side = inputs["image"].shape[-1]
            if scenario == "broken":
                raise RuntimeError("optional graph failed")
            result = np.zeros((1, 1, side, side), np.float32)
            result[:, :, side // 4:3 * side // 4, side // 4:3 * side // 4] = 1
            return [result]

    monkeypatch.setattr(ort, "InferenceSession", Session)
    monkeypatch.setattr(photo_vision, "_U2NET_SESSION", None)
    monkeypatch.setattr(photo_vision, "_U2NET_PATH", None)
    monkeypatch.setattr(photo_vision, "_evict_for", events.append)
    monkeypatch.setattr(photo_vision, "_find_model", lambda name: None if scenario == "missing" else Path(name))
    monkeypatch.setattr(dish_fast, "predict", lambda _: events.append("predict") or pred)
    guided = cutout_polish.rgb_guided_alpha
    monkeypatch.setattr(cutout_polish, "rgb_guided_alpha",
                        lambda rgb, prob, **kw: events.append(prob.shape) or guided(rgb, prob, **kw))
    if scenario == "parallel":
        matte = photo_vision._precompute_matte(rgb, "fridge")
        assert matte.fast_pred is pred and matte.alpha[100, 100] > 200
        assert events == ["dish_fast", "predict", "u2net", "u2netp.onnx", (320, 320)]
    else:
        _, applied, _ = photo_vision._cutout_png(rgb, allow_fast=True, fast_pred=pred, plated=True)
        assert applied
        if scenario in {"easy", "missing"}:
            assert events == [(224, 224)]
        else:
            side = 224 if scenario == "broken" else 256
            assert events == ["u2net", "u2netp_recipe_256.onnx", (side, side)]


def test_needs_matte_fusion_catches_contiguous_low_contrast_arc_and_severed_handle():
    # 1. Contiguous low-contrast cap arc (~18% of perimeter, below 35% global threshold)
    rgb = np.full((224, 224, 3), (232, 228, 220), np.uint8)
    rgb[110:, :] = (40, 50, 60)  # dark lower background -> high contrast on lower 75% of boundary
    mask = np.zeros((224, 224), np.float32)
    mask[40:184, 62:162] = 1.0
    rgb[40:110, 62:162] = (224, 220, 212)  # pale beige cap matching upper wall
    rgb[110:184, 62:162] = (205, 165, 50)  # golden lower body (high contrast)
    assert dish_fast.needs_matte_fusion(Image.fromarray(rgb), mask)

    # 2. High-contrast subject with no weak halo stays on fast FPN-only path
    rgb_easy = np.full((224, 224, 3), (35, 45, 55), np.uint8)
    rgb_easy[40:184, 62:162] = (220, 170, 90)
    assert not dish_fast.needs_matte_fusion(Image.fromarray(rgb_easy), mask)

    # 3. Severed white kettle handle: dark background around body, tiny white-on-white cut
    #    at handle attachment, and same-color weak halo (0.10) extending along the handle.
    rgb_kettle = np.full((224, 224, 3), (45, 45, 48), np.uint8)
    rgb_kettle[50:175, 55:145] = (218, 218, 215)  # white kettle body
    rgb_kettle[60:155, 145:180] = (214, 214, 210)  # white handle outside FPN mask
    rgb_kettle[75:140, 150:166] = (45, 45, 48)  # dark handle opening
    mask_k = np.zeros((224, 224), np.float32)
    mask_k[50:175, 55:145] = 1.0
    mask_k[60:74, 145:176] = 0.12
    mask_k[60:155, 166:180] = 0.10
    mask_k[140:155, 145:176] = 0.12
    assert dish_fast.needs_matte_fusion(Image.fromarray(rgb_kettle), mask_k)

    # 4. Different-color weak background halo (e.g. dark green sign behind orange subject) does NOT trigger
    rgb_sign = np.full((224, 224, 3), (45, 45, 48), np.uint8)
    rgb_sign[50:175, 55:145] = (210, 130, 60)  # orange subject
    rgb_sign[60:76, 142:150] = (205, 128, 62)  # small low-contrast touch
    rgb_sign[60:155, 150:182] = (35, 95, 40)  # dark green background sign
    assert not dish_fast.needs_matte_fusion(Image.fromarray(rgb_sign), mask_k)

    # 5. Faint 0.05..0.07 background fog touching a 0.08+ severed white handle still triggers,
    #    while plated=True skips severed-handle probing so white bowl rims stay unbroken.
    rgb_fog = rgb_kettle.copy()
    rgb_fog[75:140, 145:166] = (45, 45, 48)  # dark handle opening meets body -> low_arc < min_arc
    mask_fog = mask_k.copy()
    mask_fog[155:210, 135:215] = 0.06  # large dark-background fog blob merging with handle at 0.05
    assert dish_fast.needs_matte_fusion(Image.fromarray(rgb_fog), mask_fog, plated=False)
    assert not dish_fast.needs_matte_fusion(Image.fromarray(rgb_fog), mask_fog, plated=True)

    # 6. Crisp solid-core subject with only boundary antialiasing stays on fast FPN path.
    cv2_mod = pytest.importorskip("cv2")
    crisp = np.zeros((224, 224), np.float32)
    crisp[28:196, 28:196] = 1.0
    crisp = cv2_mod.GaussianBlur(crisp, (15, 15), 2.5)
    rgb_crisp = np.full((224, 224, 3), (35, 45, 55), np.uint8)
    rgb_crisp[28:196, 28:196] = (215, 160, 50)
    assert not dish_fast.needs_matte_fusion(Image.fromarray(rgb_crisp), crisp)


def test_fuse_fpn_u2net_heals_same_color_cap_dropout_without_leaking_background():
    fpn = np.zeros((224, 224), np.float32)
    fpn[60:190, 75:145] = 0.95  # bottle body + left cap
    fpn[60:95, 125:145] = 0.22  # low-contrast dropout notch on top-right of beige cap
    u2 = np.zeros_like(fpn)
    # U2NetP merges the bottle with a huge blue water jug behind it -> dominant_background conflict!
    u2[15:195, 70:195] = 0.98
    rgb = np.full((224, 224, 3), (235, 232, 228), np.uint8)
    rgb[15:195, 70:195] = (55, 115, 195)  # blue water jug behind bottle
    rgb[60:190, 75:145] = (205, 198, 178)  # uniform beige bottle cap & body
    fused = cutout_polish.fuse_fpn_u2net(fpn, u2, rgb)
    assert fused[75, 134] > 0.65  # same-color beige cap notch healed
    assert fused[30, 120] < 0.15  # blue water jug above cap stays suppressed
    assert fused[120, 175] < 0.15  # blue water jug to the right stays suppressed


def test_competing_cores_detaches_diagonal_mug_and_side_blister_without_splitting_cap():
    # 1. Centered bagel (with interior hole!) bridged to a solid round off-center coffee mug
    alpha = np.zeros((320, 240), np.uint8)
    rgb = np.full((320, 240, 3), (80, 72, 65), np.uint8)
    cv2_mod = pytest.importorskip("cv2")
    cv2_mod.circle(alpha, (105, 145), 52, 255, -1)
    cv2_mod.circle(alpha, (105, 145), 14, 0, -1)  # bagel hole
    rgb[alpha > 0] = (195, 135, 75)
    # Bridge + dark-rimmed coffee mug at bottom-right (diagonal offset, near right edge)
    alpha[165:195, 130:162] = 255
    cv2_mod.circle(alpha, (186, 204), 38, 255, -1)
    mug = np.zeros((320, 240), np.uint8)
    cv2_mod.circle(mug, (186, 204), 38, 1, -1)
    rgb[mug > 0] = (28, 28, 30)  # dark mug rim
    inner_mug = np.zeros((320, 240), np.uint8)
    cv2_mod.circle(inner_mug, (186, 204), 32, 1, -1)
    rgb[inner_mug > 0] = (232, 226, 212)  # milky coffee interior
    cleaned, _ = cutout_polish.isolate_primary_subject(alpha, rgb=rgb)
    assert cleaned[115, 105] == 255  # bagel preserved
    assert cleaned[145, 105] == 0  # bagel hole preserved
    assert cleaned[204, 186] == 0  # off-center coffee mug detached

    # 2. Small low-confidence exterior side-blister separated by a sharp color edge is pruned
    sp_alpha = np.zeros((320, 240), np.uint8)
    sp_rgb = np.full((320, 240, 3), (235, 232, 225), np.uint8)
    sp_alpha[70:255, 70:155] = 255
    sp_rgb[70:255, 70:155] = (225, 225, 222)  # white spray bottle
    sp_alpha[112:136, 155:176] = 175  # low-confidence pen sliver on right
    sp_rgb[112:136, 155:176] = (40, 65, 175)  # blue pen color -> sharp gradient
    sp_clean, _ = cutout_polish.isolate_primary_subject(sp_alpha, rgb=sp_rgb)
    assert sp_clean[160, 110] == 255
    assert sp_clean[124, 166] == 0

    # 3. Co-axial contrasting bottle cap aligned on top of bottle is NEVER split
    cap_alpha = np.zeros((320, 240), np.uint8)
    cap_rgb = np.full((320, 240, 3), (235, 232, 225), np.uint8)
    cap_alpha[105:265, 75:165] = 255
    cap_rgb[105:265, 75:165] = (190, 150, 40)  # golden oil bottle body
    cap_alpha[52:105, 85:155] = 255
    cap_rgb[52:105, 85:155] = (45, 48, 52)  # dark contrasting cap directly above center
    cap_clean, _ = cutout_polish.isolate_primary_subject(cap_alpha, rgb=cap_rgb)
    assert cap_clean[75, 120] == 255 and cap_clean[180, 120] == 255

    # 4. Rival-band neck detaches diagonally offset near-edge mug even when a taller
    #    column on the opposite side of main makes full-frame vertical projection flat.
    flat_alpha = np.zeros((320, 240), np.uint8)
    flat_rgb = np.full((320, 240, 3), (80, 72, 65), np.uint8)
    flat_alpha[85:230, 70:148] = 255  # tall centered column
    flat_rgb[85:230, 70:148] = (195, 135, 75)
    flat_alpha[165:210, 148:162] = 255  # narrow bridge inside mug's row band
    flat_alpha[155:225, 162:225] = 255  # shorter near-edge mug (height 70 < 145)
    flat_rgb[155:225, 162:225] = (28, 28, 30)  # dark rim -> sharp gradient >= 52
    flat_rgb[163:217, 170:217] = (232, 226, 212)
    flat_clean, _ = cutout_polish.isolate_primary_subject(flat_alpha, rgb=flat_rgb)
    assert flat_clean[140, 110] == 255  # centered main preserved
    assert flat_clean[190, 195] == 0    # diagonally offset mug detached via band neck


def test_cutout_analysis_skips_foreground_focus_for_closeup_subject(monkeypatch):
    from app import photo_vision

    rgb = Image.new("RGB", (200, 200), (210, 180, 140))
    buf = BytesIO()
    rgb.save(buf, format="JPEG")
    payload = buf.getvalue()
    seen_sff: list[tuple[int, int, int, int]] = []

    monkeypatch.setattr(photo_vision, "_fast_subject", lambda _img: None)
    monkeypatch.setattr(photo_vision, "_has_detail", lambda _img: True)
    monkeypatch.setattr(photo_vision, "_evict_for", lambda _t: None)
    monkeypatch.setattr(photo_vision.dish_fast, "predict", lambda _rgb: object())
    monkeypatch.setattr(photo_vision, "_fusion_probability", lambda *_a, **_kw: None)
    monkeypatch.setattr(photo_vision, "_fast_fridge_analysis", lambda *_a, **_kw: None)
    monkeypatch.setattr(photo_vision, "_recognize_package", lambda *_a, **_kw: [])
    monkeypatch.setattr(photo_vision, "_read_full_package", lambda *_a, **_kw: [])
    monkeypatch.setattr(photo_vision, "_cutout_png", lambda *_a, **_kw: (b"png", True, rgb))
    monkeypatch.setattr(photo_vision, "_local_analysis", lambda *_a, **_kw: {"ingredients": [], "engine": "mobileclip"})
    monkeypatch.setattr(photo_vision, "_prefer_pet", lambda *_a, **_kw: None)
    monkeypatch.setattr(cutout_polish, "masked_ocr_crop", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        cutout_polish,
        "soft_foreground_focus",
        lambda _rgb, _a, box: seen_sff.append(box) or _rgb,
    )

    alpha = np.full((200, 200), 255, dtype=np.uint8)
    # Close-up subject (150x150 = 56.25% >= 45%) keeps full original context.
    monkeypatch.setattr(photo_vision.dish_fast, "primary_mask_and_box", lambda *_a, **_kw: (alpha, (25, 25, 175, 175)))
    photo_vision.cutout_and_analyze_photo(payload, mode="fridge")
    assert seen_sff == []

    # Small cluttered-table subject (80x80 = 16% < 45%) still uses foreground focus.
    monkeypatch.setattr(photo_vision.dish_fast, "primary_mask_and_box", lambda *_a, **_kw: (alpha, (60, 60, 140, 140)))
    photo_vision.cutout_and_analyze_photo(payload, mode="fridge")
    assert seen_sff == [(60, 60, 140, 140)]


@pytest.mark.parametrize("producer", ["fast_matte", "closeup_mask"])
@pytest.mark.parametrize("print_type", ["barcode", "text"])
def test_small_white_label_keeps_paper_while_plain_handle_stays_open(producer, print_type):
    rgb = Image.new("RGB", (320, 320), "white")
    draw = ImageDraw.Draw(rgb)
    draw.rounded_rectangle((60, 30, 260, 280), 20, fill="maroon")
    for y in (55, 175):
        draw.rectangle((107, y, 213, y + 34), fill="white")
    if print_type == "barcode":
        for x in range(130, 199, 5):
            draw.rectangle((x, 181, x + 1, 201), fill="black")
    else:
        draw.text((135, 186), "500 ml", fill="black")
    alpha = getattr(photo_vision, producer)(rgb)
    assert alpha is not None
    assert alpha.getpixel((120, 72)) == 0
    assert np.min(np.asarray(alpha)[179:206, 112:209]) > 240


@pytest.mark.parametrize("route", ["fast", "model", "polish_error"])
@pytest.mark.parametrize("inside", [False, True])
def test_region_retry_checks_original_box_before_centering_sticker(monkeypatch, route, inside):
    rgb = Image.new("RGB", (600, 400), "white")
    # Original box (300,100)-(540,300) starts at (43,36) in the 18% padded retry.
    mask = Image.new("L", (326, 272))
    mask.paste(255, (85, 60, 225, 210) if inside else (5, 40, 34, 232))
    monkeypatch.setattr(photo_vision, "_apply_subject_box_guidance", lambda *a: None)
    monkeypatch.setattr(photo_vision, "fast_matte", lambda _: mask if route == "fast" else None)
    monkeypatch.setattr(photo_vision, "closeup_mask", lambda *a, **kw: None)
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: Path("u2netp.onnx"))
    monkeypatch.setattr(photo_vision, "_model_mask", lambda *a: mask)
    monkeypatch.setattr(photo_vision, "_refine_generated_mask", lambda _, alpha: alpha)
    if route == "polish_error":
        def fail(*a, **kw):
            raise RuntimeError("optional polish unavailable")
        monkeypatch.setattr(cutout_polish, "polish_cutout", fail)
    png, applied = photo_vision._box_guided_hd_cutout(
        b"", [500, 250, 900, 750], mode="fridge", precomputed=(rgb, None),
    )
    assert applied is inside
    assert Image.open(BytesIO(png)).mode == "RGBA"


def test_subject_overlap_measures_alpha_in_resized_crop_not_just_intersecting_bounds():
    mask = Image.new("L", (300, 200), 255)
    mask.paste(0, (40, 20, 260, 180))
    assert not photo_vision._valid_cutout(mask, (50, 100, 950, 700), (960, 800),
                                          subject_box=(200, 200, 800, 600))
    mask.paste(255, (51, 35, 249, 165))
    assert photo_vision._valid_cutout(mask, (50, 100, 950, 700), (960, 800),
                                      subject_box=(200, 200, 800, 600))


@pytest.mark.parametrize("target", ["u2net", "dish_fast", "ocr", "mobileclip"])
def test_onnx_eviction_keeps_only_requested_model_without_malloc_trim(monkeypatch, target):
    from functools import lru_cache

    monkeypatch.setenv("VISION_CACHE_MOBILECLIP", "1")
    monkeypatch.setattr(photo_vision, "_MALLOC_TRIM", None)
    monkeypatch.setattr(photo_vision, "_MOBILECLIP_SESSION", object())
    monkeypatch.setattr(photo_vision, "_MOBILECLIP_PATH", Path("mobileclip2_s0_dishes_optimized.onnx"))
    monkeypatch.setattr(photo_vision, "_U2NET_SESSION", object())
    monkeypatch.setattr(photo_vision, "_U2NET_PATH", Path("u2netp.onnx"))
    reader = lru_cache(maxsize=1)(object)
    session = lru_cache(maxsize=1)(object)
    reader()
    session()
    monkeypatch.setattr(photo_vision, "_package_reader", reader)
    monkeypatch.setattr(dish_fast, "_session", session)
    photo_vision._evict_for(target)
    assert (photo_vision._MOBILECLIP_SESSION is not None) == (target == "mobileclip")
    assert (photo_vision._MOBILECLIP_PATH is not None) == (target == "mobileclip")
    assert (photo_vision._U2NET_SESSION is not None) == (target == "u2net")
    assert (photo_vision._U2NET_PATH is not None) == (target == "u2net")
    assert reader.cache_info().currsize == int(target == "ocr")
    assert session.cache_info().currsize == int(target == "dish_fast")


def test_fusion_releases_fast_graph_before_u2net_construction_without_trim(monkeypatch):
    from functools import lru_cache
    import weakref

    import onnxruntime as ort

    class Session:
        def __init__(self, *args, **kwargs):
            events.append(fast_ref() is None)

        def get_inputs(self):
            return [SimpleNamespace(name="input")]

        get_outputs = get_inputs

        def run(self, outputs, inputs):
            return [prob[None, None]]

    events = []
    prob = np.zeros((320, 320), np.float32)
    prob[80:240, 80:240] = 1
    cached = lru_cache(maxsize=1)(lambda: np.zeros(1))
    fast_ref = weakref.ref(cached())
    assert fast_ref() is not None
    monkeypatch.setattr(dish_fast, "_session", cached)
    monkeypatch.setattr(photo_vision, "_U2NET_SESSION", None)
    monkeypatch.setattr(photo_vision, "_U2NET_PATH", None)
    monkeypatch.setattr(photo_vision, "_MALLOC_TRIM", None)
    monkeypatch.setattr(photo_vision, "_find_model", Path)
    monkeypatch.setattr(ort, "InferenceSession", Session)
    result = photo_vision._fusion_probability(
        Image.new("RGB", (320, 320)), SimpleNamespace(alpha=prob), set(), parallel=True, plated=False,
    )
    assert events == [True]
    assert result is not None and result[160, 160] > .9
