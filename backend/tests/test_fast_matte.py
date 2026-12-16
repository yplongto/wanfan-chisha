from __future__ import annotations

import sys
from io import BytesIO

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from app.fast_matte import fast_matte


def test_missing_opencv_defers_to_model(monkeypatch: pytest.MonkeyPatch) -> None:
    rgb = Image.new("RGB", (200, 150), "white")
    ImageDraw.Draw(rgb).ellipse((40, 25, 160, 125), fill="red")
    monkeypatch.setitem(sys.modules, "cv2", None)
    assert fast_matte(rgb) is None


def test_package_keeps_label_stem_and_neighbor_without_lifting_the_table() -> None:
    pytest.importorskip("cv2")
    rgb = Image.new("RGB", (480, 320), "white")
    draw = ImageDraw.Draw(rgb)
    draw.rounded_rectangle((94, 75, 350, 271), radius=15, fill="maroon")
    draw.rectangle((160, 142, 279, 241), fill="white")
    draw.ellipse((181, 87, 264, 120), fill="white")
    draw.rectangle((120, 219, 121, 271), fill="white")
    draw.line((50, 21, 120, 91), fill="green", width=1)
    draw.ellipse((365, 147, 429, 231), fill="orange")
    draw.rectangle((449, 37, 459, 43), fill="green")
    before = rgb.tobytes()

    alpha = fast_matte(rgb)

    assert alpha is not None and alpha.mode == "L" and alpha.size == rgb.size
    assert rgb.tobytes() == before
    assert alpha.getpixel((220, 194)) == alpha.getpixel((392, 180)) == 255
    assert alpha.getpixel((202, 102)) == 0 and alpha.getpixel((121, 245)) < 64
    assert alpha.getpixel((357, 166)) == alpha.getpixel((454, 40)) == 0
    assert all(alpha.getpixel((x, x - 29)) > 128 for x in range(53, 104))
    assert 128 < alpha.getpixel((94, 160)) < 255
    assert alpha.getpixel((92, 160)) == 0
    assert alpha.getbbox()[2] <= 431


def test_transparent_bag_keeps_contents_and_opens_nested_handle() -> None:
    pytest.importorskip("cv2")
    table = (189, 192, 184)
    rgb = Image.new("RGB", (400, 320), table)
    draw = ImageDraw.Draw(rgb)
    draw.polygon([(54, 42), (338, 35), (361, 267), (62, 281)], fill=(195, 198, 190), outline=(112, 120, 103), width=3)
    draw.ellipse((146, 56, 244, 86), fill=table, outline=(123, 129, 124), width=3)
    draw.ellipse((83, 98, 212, 242), fill="green")
    draw.ellipse((188, 120, 320, 230), fill="tomato")
    draw.rectangle((147, 150, 245, 213), fill="white")

    alpha = fast_matte(rgb)

    assert alpha is not None
    assert alpha.getpixel((195, 70)) == alpha.getpixel((35, 172)) == 0
    assert 0 < alpha.getpixel((98, 77)) < 230
    assert alpha.getpixel((110, 170)) == alpha.getpixel((262, 152)) == alpha.getpixel((180, 169)) == 255
    assert alpha.getpixel((57, 67)) > 128


def _bottle_photo() -> tuple[Image.Image, Image.Image]:
    # Composite a known silhouette before adding camera noise and compression.
    size = (800, 600)
    y, x = np.ogrid[:size[1], :size[0]]
    light = 162 + 44 * x / size[0] + 26 * y / size[1]
    table = Image.fromarray((light[:, :, None] + [6, 2, -1]).astype(np.uint8))
    truth = Image.new("L", size)
    shape = ImageDraw.Draw(truth)
    shape.rounded_rectangle((278, 155, 517, 535), radius=48, fill=255)
    shape.rectangle((346, 73, 448, 175), fill=255)
    shape.rounded_rectangle((335, 38, 463, 81), radius=11, fill=255)
    shadow = truth.filter(ImageFilter.GaussianBlur(16)).point(lambda value: value // 6)
    table.paste("black", (22, 19, 822, 619), shadow)
    table.paste((28, 67, 49), mask=truth)
    draw = ImageDraw.Draw(table)
    draw.rounded_rectangle((335, 38, 463, 81), radius=11, fill=(149, 59, 30))
    draw.rectangle((290, 247, 505, 426), fill="ivory")
    draw.text((325, 329), "500 ml", fill="black")
    noise = np.random.default_rng(42).normal(0, 3, (size[1], size[0], 3))
    noisy = Image.fromarray(np.clip(np.asarray(table) + noise, 0, 255).astype(np.uint8))
    with BytesIO() as stream:
        noisy.save(stream, format="JPEG", quality=83)
        with Image.open(stream) as photo:
            return photo.convert("RGB"), truth


def test_jpeg_bottle_on_shaded_table_matches_known_outline() -> None:
    pytest.importorskip("cv2")
    rgb, truth = _bottle_photo()
    alpha = fast_matte(rgb)
    assert alpha is not None
    expected = np.asarray(truth) > 128
    actual = np.asarray(alpha) > 128
    assert (actual & expected).sum() / (actual | expected).sum() > 0.97
    assert alpha.getpixel((400, 60)) == alpha.getpixel((400, 110)) == alpha.getpixel((400, 360)) == 255
    assert alpha.getpixel((530, 350)) == 0


@pytest.mark.parametrize("scene", ["empty", "faint", "tiny", "frame", "clipped", "distant", "clutter", "shadow", "texture"])
def test_uncertain_scenes_defer_to_model(scene: str) -> None:
    pytest.importorskip("cv2")
    rgb = Image.new("RGB", (320, 240), (218, 218, 218))
    draw = ImageDraw.Draw(rgb)
    if scene == "faint":
        draw.ellipse((45, 35, 268, 200), fill=(202, 204, 203))
    elif scene == "tiny":
        draw.rectangle((150, 109, 167, 129), fill="red")
    elif scene == "frame":
        draw.rectangle((5, 5, 314, 234), fill="red")
    elif scene == "clipped":
        draw.rectangle((0, 45, 194, 195), fill="red")
    elif scene == "distant":
        draw.rectangle((32, 60, 154, 194), fill="green")
        draw.ellipse((260, 43, 301, 84), fill="red")
    elif scene == "clutter":
        for x in range(18, 270, 62):
            for y in range(26, 190, 62):
                draw.ellipse((x, y, x + 46, y + 46), fill="green")
    elif scene == "shadow":
        draw.ellipse((76, 66, 244, 174), fill=(147, 147, 147))
        rgb = rgb.filter(ImageFilter.GaussianBlur(17))
    elif scene == "texture":
        rgb = Image.fromarray(np.random.default_rng(1).integers(0, 256, (240, 320, 3), dtype=np.uint8))
    assert fast_matte(rgb) is None
