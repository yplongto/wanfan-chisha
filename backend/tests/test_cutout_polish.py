"""Unit tests for HD cutout polish: RGB guided filter, primary-subject isolation,
edge decontamination, adaptive foreground lighting, and OCR clutter protection."""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app import cutout_polish, photo_vision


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
    assert calls == [544]
    assert len(lines) == 2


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
    import io
    from app import dish_fast

    img = Image.new("RGB", (600, 600), (242, 232, 198))
    d = ImageDraw.Draw(img)
    d.ellipse((180, 180, 420, 420), fill=(95, 65, 40))
    buf = io.BytesIO()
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

    def fake_recognize(target: Image.Image):
        seen_sizes.append(target.size)
        if max(target.size) < 550:
            return []  # subject_crop missed top/bottom package text
        return [{"name": "全麦面包", "amount": 350, "unit": "克", "confidence": 0.99}]

    monkeypatch.setattr(photo_vision, "_recognize_package", fake_recognize)
    _, _, analysis = photo_vision.cutout_and_analyze_photo(buf.getvalue(), mode="fridge")
    assert len(seen_sizes) == 2 and max(seen_sizes[0]) < 550 and seen_sizes[1] == (600, 600)
    assert analysis["engine"] == "ocr"
    assert analysis["ingredients"][0]["name"] == "全麦面包"
    assert analysis["ingredients"][0]["amount"] == 350
