from __future__ import annotations

import os
from io import BytesIO
from pathlib import Path

import httpx
import numpy as np
import pytest
from PIL import Image, ImageDraw

from app import photo_vision


_ASSETS = Path(__file__).resolve().parents[2] / "miniprogram" / "assets" / "dishes"
_SCRATCH_MODELS = Path.home() / ".gemini/antigravity/brain/c0d9da25-46d6-4588-9668-179f33617b2e/scratch/vision_bench"


@pytest.fixture(autouse=True)
def disable_external_vision(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VISION_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)


def image_bytes(image: Image.Image, format: str = "PNG", **kwargs) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format=format, **kwargs)
    return buffer.getvalue()


def test_background_fallback_crops_centers_and_preserves_enclosed_foreground(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    image = Image.new("RGB", (640, 360), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((50, 65, 260, 195), fill=(199, 52, 28))
    draw.rectangle((120, 100, 185, 160), fill="white")

    png, applied = photo_vision.remove_background_to_png(image_bytes(image))

    assert applied
    with Image.open(BytesIO(png)) as cutout:
        assert cutout.format == "PNG" and cutout.mode == "RGBA"
        assert 210 < cutout.width == cutout.height < 300
        alpha = cutout.getchannel("A")
        left, top, right, bottom = alpha.point(lambda value: 255 if value > 24 else 0).getbbox()
        assert abs(left + right - cutout.width) <= 1
        assert abs(top + bottom - cutout.height) <= 1
        assert 18 <= left <= 26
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
        assert cutout.getpixel((210, 210)) == (255, 255, 255, 255)


def test_cutout_preserves_a_fully_transparent_input() -> None:
    transparent = Image.new("RGBA", (24, 24), (249, 60, 15, 0))
    png, applied = photo_vision.remove_background_to_png(image_bytes(transparent))
    assert applied is False
    with Image.open(BytesIO(png)) as cutout:
        assert cutout.getchannel("A").getextrema() == (0, 0)


def test_cutout_quantizes_large_png_and_preserves_transparency() -> None:
    pixels = np.zeros((540, 540, 4), dtype=np.uint8)
    pixels[35:-35, 35:-35, :3] = np.random.default_rng(11).integers(0, 256, size=(470, 470, 3), dtype=np.uint8)
    pixels[35:-35, 35:-35, 3] = 255
    png, applied = photo_vision.remove_background_to_png(image_bytes(Image.fromarray(pixels)))
    assert applied and len(png) <= 160 * 1024
    with Image.open(BytesIO(png)) as cutout:
        assert cutout.mode == "P"
        assert cutout.width == cutout.height <= 420
        assert cutout.convert("RGBA").getchannel("A").getextrema() == (0, 255)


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


def test_real_u2netp_and_mobileclip_models(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    configured = os.getenv("VISION_MODEL_DIR")
    folders = [Path(configured), _SCRATCH_MODELS] if configured else [_SCRATCH_MODELS]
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
    assert applied
    with Image.open(BytesIO(png)) as cutout:
        assert cutout.width == cutout.height <= 420
        assert cutout.convert("RGBA").getchannel("A").getextrema() == (0, 255)
    assert photo_vision._MODEL_SESSION is None and photo_vision._MODEL_PATH is None

    soup = (_ASSETS / "classic_tomato_tofu_soup.jpg").read_bytes()
    result = photo_vision.analyze_food_photo(soup, mode="recipe", text="西红柿、番茄")
    assert result["engine"] == "mobileclip"
    items = result["ingredients"]
    assert [item["name"] for item in items][:2] == ["西红柿", "豆腐"]
    assert items[1]["amount"] is None and items[1]["unit"] == "块" and items[1]["confidence"] >= 0.20
    assert "番茄" not in {item["name"] for item in items}
    assert photo_vision._MODEL_SESSION is None and photo_vision._MODEL_PATH is None
    options = photo_vision._session_options()
    assert options.intra_op_num_threads == options.inter_op_num_threads == 1
    assert options.execution_mode == ort.ExecutionMode.ORT_SEQUENTIAL
    assert not options.enable_mem_pattern and not options.enable_cpu_mem_arena
