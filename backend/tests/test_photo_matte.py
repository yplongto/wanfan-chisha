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
