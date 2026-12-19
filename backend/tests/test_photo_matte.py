from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from app import photo_vision
from app.photo_matte import refine_mask


def test_preserves_stem_handle_open_slot_and_second_ingredient() -> None:
    rgb = Image.new("RGB", (192, 144), "white")
    alpha = Image.new("L", rgb.size)
    for image, foreground, background in ((alpha, 255, 0), (rgb, "green", "white")):
        draw = ImageDraw.Draw(image)
        draw.rectangle((46, 45, 139, 124), fill=foreground)
        draw.line((23, 15, 53, 45), fill=foreground, width=1)
        draw.ellipse((100, 55, 122, 82), fill=background)
        draw.rectangle((70, 108, 72, 124), fill=background)
        draw.ellipse((152, 91, 169, 107), fill=foreground)
    draw = ImageDraw.Draw(alpha)
    draw.rectangle((59, 75, 61, 77), fill=0)
    draw.rectangle((89, 93, 91, 95), fill=75)
    draw.rectangle((5, 5, 7, 7), fill=255)
    draw.point((185, 137), fill=130)
    before = rgb.tobytes(), alpha.tobytes()

    result = refine_mask(rgb, alpha)

    assert result.mode == "L" and result.size == rgb.size
    assert (rgb.tobytes(), alpha.tobytes()) == before
    assert result.getpixel((60, 76)) == result.getpixel((90, 94)) == 255
    assert result.getpixel((111, 66)) == result.getpixel((71, 116)) == 0
    assert result.getpixel((160, 99)) == 255
    assert all(result.getpixel((y + 8, y)) > 128 for y in range(16, 45))
    assert result.getbbox()[0] >= 21 and result.getbbox()[2] <= 172


def test_suppresses_background_fringe_but_keeps_soft_foreground() -> None:
    rgb = Image.new("RGB", (128, 100), "white")
    ImageDraw.Draw(rgb).rectangle((32, 20, 92, 79), fill="tomato")
    alpha = Image.new("L", rgb.size, 7)
    draw = ImageDraw.Draw(alpha)
    draw.rectangle((28, 20, 92, 79), fill=125)
    draw.rectangle((33, 20, 92, 79), fill=255)
    draw.point((93, 52), fill=255)

    result = refine_mask(rgb, alpha)

    assert result.getpixel((10, 50)) == 0
    assert result.getpixel((31, 50)) < 50
    assert 90 < result.getpixel((32, 50)) < 255
    assert result.getpixel((93, 52)) < 128
    assert result.getpixel((60, 50)) == 255


def test_wide_model_transition_leaves_no_detached_fringe() -> None:
    rgb = Image.new("RGB", (320, 240), "ivory")
    alpha = Image.new("L", rgb.size)
    for image, fill in ((rgb, "red"), (alpha, 255)):
        ImageDraw.Draw(image).rectangle((100, 50, 229, 189), fill=fill)

    result = refine_mask(rgb, alpha.filter(ImageFilter.GaussianBlur(3)))

    assert result.crop((0, 120, 100, 121)).getbbox() is None
    assert 128 < result.getpixel((100, 120)) < 255


def test_mask_touching_border_keeps_open_notch_and_low_contrast_stem() -> None:
    rgb = Image.new("RGB", (110, 90), "ivory")
    alpha = Image.new("L", rgb.size)
    draw = ImageDraw.Draw(alpha)
    draw.rectangle((0, 10, 70, 85), fill=255)
    draw.rectangle((0, 40, 2, 42), fill=0)
    draw.line((70, 30, 97, 30), fill=255)

    result = refine_mask(rgb, alpha)

    assert result.getpixel((0, 20)) == 255
    assert result.getpixel((0, 41)) == 0
    assert result.getpixel((85, 30)) > 128


@pytest.mark.parametrize("opacity", [0, 255])
def test_trivial_masks_are_unchanged(opacity: int) -> None:
    alpha = Image.new("L", (64, 64), opacity)
    result = refine_mask(Image.new("RGB", alpha.size), alpha)
    assert result.mode == "L" and result.tobytes() == alpha.tobytes()


def test_binary_mask_returns_l_and_rejects_misaligned_photo() -> None:
    alpha = Image.new("1", (64, 32))
    ImageDraw.Draw(alpha).rectangle((15, 8, 45, 23), fill=1)
    result = refine_mask(Image.new("L", alpha.size), alpha)
    assert result.mode == "L" and result.size == alpha.size
    assert result.getpixel((30, 16)) == 255 and result.getpixel((5, 5)) == 0
    with pytest.raises(ValueError, match="sizes"):
        refine_mask(Image.new("RGB", (32, 64)), alpha)


def test_model_blur_does_not_erase_a_diagonal_stem(monkeypatch: pytest.MonkeyPatch) -> None:
    rgb = Image.new("RGB", (320, 320), "white")
    scores = np.zeros((1, 1, 320, 320), dtype=np.float32)
    scores[0, 0, 70:241, 80:241] = 1
    np.fill_diagonal(scores[0, 0, 10:70, 40:100], 1)
    rgb.paste("green", mask=Image.fromarray((scores[0, 0] * 255).astype(np.uint8)))
    monkeypatch.setattr(photo_vision, "_run_model", lambda *_: [scores])
    alpha = photo_vision._model_mask(rgb, Path("u2netp.onnx"))
    assert alpha is not None and alpha.getpixel((70, 40)) > 128

    result = refine_mask(rgb, alpha)

    assert all(result.getpixel((y + 30, y)) > 128 for y in range(12, 70))


@pytest.mark.parametrize("source", ["model", "border", "border-without-cv2"])
def test_mask_producers_feed_refinement(monkeypatch: pytest.MonkeyPatch, source: str) -> None:
    rgb = Image.new("RGB", (480, 320), "white")
    ImageDraw.Draw(rgb).rectangle((120, 80, 359, 239), fill="red")
    if source == "model":
        scores = np.zeros((1, 1, 320, 320), dtype=np.float32)
        scores[0, 0, 80:240, 80:240] = 1
        scores[0, 0, 20, 20] = 1
        monkeypatch.setattr(photo_vision, "_run_model", lambda *_: [scores])
        alpha = photo_vision._model_mask(rgb, Path("u2netp.onnx"))
    else:
        if source == "border-without-cv2":
            monkeypatch.setitem(sys.modules, "cv2", None)
        ImageDraw.Draw(rgb).point((30, 20), fill="red")
        alpha = photo_vision._border_mask(rgb)
    assert alpha is not None and alpha.getbbox()[0] < 40

    result = refine_mask(rgb, alpha)

    assert photo_vision._usable_mask(result)
    assert 115 <= result.getbbox()[0] <= 121
    assert result.getpixel((240, 160)) == 255


def test_restore_package_keeps_peppers_around_a_white_price_label():
    pytest.importorskip("cv2")
    from app.photo_matte import restore_package

    rgb = Image.new("RGB", (320, 240), "ivory")
    label = Image.new("L", rgb.size)
    draw = ImageDraw.Draw(rgb)
    draw.ellipse((40, 50, 275, 175), fill="#861616")
    draw.rectangle((110, 70, 210, 150), fill="white")
    draw.rectangle((289, 199, 318, 230), fill="red")
    ImageDraw.Draw(label).rectangle((110, 70, 210, 150), fill=255)
    restored = restore_package(rgb, label)
    assert restored.getpixel((60, 112)) == 255
    assert restored.getpixel((120, 112)) == 255
    assert restored.getpixel((305, 209)) == 0
    assert restore_package(Image.new("RGB", rgb.size, "red"), label).tobytes() == label.tobytes()


@pytest.mark.parametrize("mask_kind", ["plate", "off_center", "diffuse", "tiny", "oversized", "missing", "error"])
def test_recipe_mask_only_accepts_a_clear_centered_subject(monkeypatch, tmp_path, mask_kind):
    base = tmp_path / "u2netp.onnx"
    small = tmp_path / "u2netp_recipe_256.onnx"
    if mask_kind != "missing":
        small.touch()
    calls = []

    def mask(rgb, path):
        calls.append(path)
        if path == small and mask_kind == "error":
            raise RuntimeError("unavailable")
        alpha = Image.new("L", rgb.size)
        box = {"off_center": (0, 0, 90, 220), "tiny": (112, 112, 134, 134),
               "oversized": (0, 0, 255, 255)}.get(mask_kind, (36, 36, 219, 219))
        if path == base:
            box = (36, 36, 219, 219)
        ImageDraw.Draw(alpha).rectangle(box, fill=180 if path == small and mask_kind == "diffuse" else 255)
        return alpha

    monkeypatch.setattr(photo_vision, "_find_model", lambda _: base)
    monkeypatch.setattr(photo_vision, "_model_mask", mask)
    photo = Image.new("RGB", (256, 256), "red")
    png, cut, _ = photo_vision._cutout_png(photo, plated=True)
    assert calls == ([small] if mask_kind == "plate" else [base] if mask_kind == "missing" else [small, base])
    assert cut and len(png) <= 220 * 1024
    calls.clear()
    photo_vision._cutout_png(Image.new("RGB", (256, 256), "red"))
    assert calls == [base]


def test_recipe_mask_uses_256_input_and_restores_source_dimensions(monkeypatch):
    def model(path, inputs):
        assert inputs[0].shape == (1, 3, 256, 256)
        out = np.zeros((1, 1, 256, 256), dtype=np.float32)
        out[0, 0, 48:208, 48:208] = 1
        return [out]

    monkeypatch.setattr(photo_vision, "_run_model", model)
    image = Image.new("RGB", (413, 257))
    result = photo_vision._model_mask(image, Path("u2netp_recipe_256.onnx"))
    assert result.size == image.size
    assert result.getpixel((205, 130)) > 241 and result.getpixel((0, 0)) == 0


def test_compact_plate_mask_rejects_blurry_empty_and_invalid_outputs():
    from app import plate_matte

    good = np.zeros((80, 80), dtype=np.float32)
    good[15:65, 15:65] = 1
    assert plate_matte._reliable(good)
    assert not plate_matte._reliable(good * .76)
    assert not plate_matte._reliable(np.ones_like(good))
    assert not plate_matte._reliable(1 - good)
    assert not plate_matte._reliable(good * np.nan)
    assert not plate_matte._reliable(good[:40, :40])
    assert plate_matte.predict(Image.new("RGB", (160, 200), "blue")) is None
    assert plate_matte.predict(Image.new("RGB", (90, 200), "red")) is None
    out = plate_matte._session().run(None, {"image": np.zeros((1, 5, 80, 80), np.float32)})[0]
    assert out.shape == (1, 1, 80, 80) and np.isfinite(out).all()


def test_fast_plate_fallback_only_when_needed_and_never_changes_existing_alpha(monkeypatch):
    from app import plate_matte

    events = []
    rgb = Image.new("RGB", (180, 180), "white")
    ImageDraw.Draw(rgb).ellipse((12, 12, 168, 168), fill="orange")
    alpha = Image.new("L", rgb.size)
    ImageDraw.Draw(alpha).ellipse((12, 12, 168, 168), fill=255)
    monkeypatch.setattr(photo_vision, "fast_matte", lambda *_: None)
    monkeypatch.setattr(photo_vision, "closeup_mask", lambda *args, **kw: None)
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: Path("u2netp.onnx"))
    monkeypatch.setattr(photo_vision, "_recipe_mask", lambda *_: events.append("normal") or alpha)
    monkeypatch.setattr(plate_matte, "predict", lambda *_: events.append("small") or alpha)
    assert photo_vision._cutout_png(rgb.copy(), allow_fast=True, plated=True)[1]
    assert events == ["small"]

    def broken(_):
        raise RuntimeError("not available")

    monkeypatch.setattr(plate_matte, "predict", broken)
    assert photo_vision._cutout_png(rgb.copy(), allow_fast=True, plated=True)[1]
    assert events == ["small", "normal"]
    rgb.putalpha(alpha)
    assert photo_vision._cutout_png(rgb, allow_fast=True, plated=True)[1]
    assert events == ["small", "normal"]


def test_plate_rim_needs_source_edge_not_only_a_round_prediction():
    from app import plate_matte
    import cv2

    mask = cv2.circle(np.zeros((256, 256), np.float32), (128, 128), 100, 1, -1)
    gray = np.full(mask.shape, 40, np.uint8)
    assert plate_matte._plate_rim(cv2, gray, mask) is None
    gray[mask > 0] = 180
    rim = plate_matte._plate_rim(cv2, gray, mask)
    assert rim is not None and rim[128, 128] == 255 and rim[0, 0] == 0
