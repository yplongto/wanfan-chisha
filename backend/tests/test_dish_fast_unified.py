from __future__ import annotations

import importlib.util
import io
import weakref
import zlib
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw

from app import dish_detail, dish_fast, photo_vision, recipe_subject


_ROOT = Path(__file__).resolve().parents[2]
_ASSETS = _ROOT / "miniprogram" / "assets" / "dishes"


def _unit(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32)
    return arr / max(float(np.linalg.norm(arr)), 1e-8)


def _basis(dim: int, *pairs: tuple[int, float]) -> np.ndarray:
    vec = np.zeros(dim, dtype=np.float32)
    for idx, val in pairs:
        vec[idx] = val
    return _unit(vec)


def _synthetic_plate_mask(radius: int = 20, *, blur: float = 0.6) -> np.ndarray:
    alpha = np.zeros((56, 56), dtype=np.float32)
    cv2.circle(alpha, (28, 28), radius, 1.0, -1)
    if blur > 0:
        alpha = cv2.GaussianBlur(alpha, (3, 3), blur)
    return np.clip(alpha, 0.0, 1.0).astype(np.float32)


def _synthetic_plate_rgb(size: tuple[int, int] = (240, 240), *, with_rim: bool = True) -> Image.Image:
    w, h = size
    img = np.full((h, w, 3), (38, 32, 28), dtype=np.uint8)
    r = int(min(w, h) * 0.36)
    if with_rim:
        cv2.circle(img, (w // 2, h // 2), r, (235, 232, 224), -1)
        cv2.circle(img, (w // 2, h // 2), int(r * 0.78), (196, 86, 42), -1)
    else:
        cv2.rectangle(img, (w // 4, h // 4), (3 * w // 4, 3 * h // 4), (190, 95, 45), -1)
    return Image.fromarray(img, mode="RGB")


def _make_fast_pred(
    names: list[str],
    logits: list[float],
    clip_emb: np.ndarray,
    *,
    alpha: np.ndarray | None = None,
    centers: np.ndarray | None = None,
    limits: np.ndarray | None = None,
    global_center: np.ndarray | None = None,
) -> dish_fast.FastPrediction:
    return dish_fast.FastPrediction(
        names=names,
        logits=np.asarray(logits, dtype=np.float32),
        clip_emb=_unit(clip_emb),
        alpha=_synthetic_plate_mask() if alpha is None else alpha,
        centers=centers,
        limits=limits,
        global_center=global_center,
    )


# ---------------------------------------------------------------------------
# 1. dish_fast: FastPrediction, _reliable_mask, mask_from_prediction, predict
# ---------------------------------------------------------------------------


def test_reliable_mask_accepts_centered_plate_and_rejects_degenerate_masks() -> None:
    good = _synthetic_plate_mask(radius=20, blur=0.6)
    assert dish_fast._reliable_mask(good)

    # Wrong shape, NaN, out-of-range
    assert not dish_fast._reliable_mask(good[:40, :40])
    bad_nan = good.copy()
    bad_nan[0, 0] = np.nan
    assert not dish_fast._reliable_mask(bad_nan)
    assert not dish_fast._reliable_mask(good * 1.2)
    assert not dish_fast._reliable_mask(good - 0.1)

    # Empty, full-frame, tiny, off-center/hollow core, diffuse/uncertain
    assert not dish_fast._reliable_mask(np.zeros((56, 56), dtype=np.float32))
    assert not dish_fast._reliable_mask(np.ones((56, 56), dtype=np.float32))
    assert not dish_fast._reliable_mask(_synthetic_plate_mask(radius=6, blur=0.0))
    assert not dish_fast._reliable_mask(1.0 - good)
    assert not dish_fast._reliable_mask(np.full((56, 56), 0.55, dtype=np.float32))
    assert not dish_fast._reliable_mask(good * 0.70)


@pytest.mark.parametrize("thickness", [8, 20])
@pytest.mark.parametrize("turns", range(4))
def test_reliable_mask_rejects_a_strip_clinging_to_one_edge(thickness, turns):
    alpha = np.zeros((224, 224), np.float32)
    alpha[:thickness] = .99
    alpha[100:103, 100:103] = .99  # isolated specks do not support the strip
    for plated in (False, True):
        assert not dish_fast._reliable_mask(np.rot90(alpha, turns), plated=plated)


def test_reliable_mask_keeps_a_thin_off_axis_subject_and_one_extending_inward():
    alpha = np.zeros((224, 224), np.float32)
    alpha[28:196, 8:22] = .99
    for plated in (False, True):
        assert dish_fast._reliable_mask(alpha, plated=plated)
    alpha[28:196, :48] = .99
    for plated in (False, True):
        assert dish_fast._reliable_mask(alpha, plated=plated)


def test_mask_from_prediction_refines_plate_and_rejects_invalid_inputs() -> None:
    rgb = _synthetic_plate_rgb((240, 240), with_rim=True)
    pred = _make_fast_pred(
        ["番茄炒蛋", "红烧肉", "麻婆豆腐"],
        [5.0, 1.0, 0.0],
        _basis(512, (0, 1.0)),
    )
    mask = dish_fast.mask_from_prediction(rgb, pred)
    assert mask is not None and mask.mode == "L" and mask.size == rgb.size
    assert mask.getpixel((120, 120)) >= 245
    assert mask.getpixel((5, 5)) == 0

    large = _synthetic_plate_rgb((959, 721))
    large_mask = dish_fast.mask_from_prediction(large, pred)
    assert large_mask is not None and large_mask.size == large.size
    assert large_mask.getpixel((479, 360)) >= 245 and large_mask.getpixel((5, 5)) == 0

    # Non-circular rectangular foreground exercises smoothstep guided fallback (no ellipse rim)
    rect_rgb = _synthetic_plate_rgb((240, 240), with_rim=False)
    rect_alpha = np.zeros((56, 56), dtype=np.float32)
    rect_alpha[14:42, 14:42] = 1.0
    rect_pred = _make_fast_pred(
        ["番茄炒蛋", "红烧肉", "麻婆豆腐"],
        [5.0, 1.0, 0.0],
        _basis(512, (0, 1.0)),
        alpha=rect_alpha,
    )
    rect_mask = dish_fast.mask_from_prediction(rect_rgb, rect_pred)
    assert rect_mask is not None and rect_mask.size == rect_rgb.size
    assert rect_mask.getpixel((120, 120)) >= 240 and rect_mask.getpixel((4, 4)) == 0

    # RGBA input is safely converted without failing
    rgba_mask = dish_fast.mask_from_prediction(rgb.convert("RGBA"), pred)
    assert rgba_mask is not None and rgba_mask.size == rgb.size

    # Rejection cases: None pred, unreliable mask, too small, extreme aspect ratio
    assert dish_fast.mask_from_prediction(rgb, None) is None
    bad_pred = _make_fast_pred(
        ["番茄炒蛋", "红烧肉", "麻婆豆腐"],
        [5.0, 1.0, 0.0],
        _basis(512, (0, 1.0)),
        alpha=np.zeros((56, 56), dtype=np.float32),
    )
    assert dish_fast.mask_from_prediction(rgb, bad_pred) is None
    assert dish_fast.mask_from_prediction(Image.new("RGB", (80, 80), "white"), pred) is None
    assert dish_fast.mask_from_prediction(Image.new("RGB", (300, 100), "white"), pred) is None


def test_dish_fast_predict_and_meta_validation_with_synthetic_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    names = ["番茄炒蛋", "红烧肉", "麻婆豆腐"]
    centers = np.eye(3, 512, dtype=np.float32)
    limits = np.tile([[0.65], [0.78], [0.88]], (1, 3)).astype(np.float32)
    gc = _basis(512, (0, 1.0), (1, 1.0), (2, 1.0))

    meta_path = tmp_path / "dish_fast_meta.npz"
    np.savez_compressed(meta_path, names=np.array(names), centers=centers.astype(np.float16), limits=limits, global_center=gc)
    monkeypatch.setattr(dish_fast, "_DATA_DIR", tmp_path)
    dish_fast._meta.cache_clear()
    loaded = dish_fast._meta()
    assert loaded is not None and loaded[0] == names
    assert loaded[1].shape == (3, 512) and loaded[2].shape == (3, 3) and loaded[3].shape == (512,)

    raw_emb = np.full((1, 512), 2.0, dtype=np.float32)
    raw_alpha = _synthetic_plate_mask()[None, None]
    state = {"logits": np.array([[4.5, 0.5, -0.5]], dtype=np.float32), "emb": raw_emb}

    class FakeSession:
        def run(self, outputs, feeds):
            assert outputs == ["logits", "clip_emb", "alpha"]
            img = feeds["image"]
            assert img.shape == (1, 3, 224, 224) and img.dtype == np.float32
            assert 0.0 <= float(img.min()) and float(img.max()) <= 1.0
            return [state["logits"], state["emb"], raw_alpha]

    monkeypatch.setattr(dish_fast, "_session", lambda: FakeSession())
    pred = dish_fast.predict(_synthetic_plate_rgb((960, 720)).convert("RGBA"))
    assert isinstance(pred, dish_fast.FastPrediction)
    assert pred.names == names
    assert np.isclose(np.linalg.norm(pred.clip_emb), 1.0, atol=1e-5)
    assert pred.alpha.shape == (56, 56)

    # Too small image -> None
    assert dish_fast.predict(Image.new("RGB", (32, 32), "red")) is None

    # Non-finite logits -> None
    state["logits"] = np.array([[np.nan, 0.5, 0.0]], dtype=np.float32)
    assert dish_fast.predict(_synthetic_plate_rgb((128, 128))) is None

    # Class count mismatch -> None
    state["logits"] = np.array([[1.0, 2.0]], dtype=np.float32)
    assert dish_fast.predict(_synthetic_plate_rgb((128, 128))) is None

    dish_fast._meta.cache_clear()


# ---------------------------------------------------------------------------
# 2. recipe_subject.evaluate_fast()
# ---------------------------------------------------------------------------


def test_evaluate_fast_covers_high_conf_ood_nonfood_and_unfamiliar_escalation(monkeypatch: pytest.MonkeyPatch) -> None:
    supervised = ["番茄炒蛋", "红烧肉", "麻婆豆腐", "宫保鸡丁"]
    # Open-vocab label space: 4 supervised dishes + 1 unseen dish + pet + household + ignore
    ov_words = [*supervised, "铁锅炖大鹅", "猫", "键盘", "背景"]
    ov_groups = ["菜品", "菜品", "菜品", "菜品", "菜品", "宠物", "生活用品", "忽略"]
    ov_items = ["番茄 鸡蛋", "猪肉", "豆腐 猪肉", "鸡肉 花生", "大鹅 土豆", "", "", ""]
    ov_vecs = np.eye(len(ov_words), 512, dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (ov_words, ov_groups, ov_items, ov_vecs))

    centers = np.eye(len(supervised), 512, dtype=np.float32)
    limits = np.tile([[0.70], [0.82], [0.90]], (1, len(supervised))).astype(np.float32)
    global_center = _basis(512, (0, 1.0), (1, 1.0), (2, 1.0), (3, 1.0))  # dot with e_0 is 0.50 >= 0.36

    # (a) Very high confidence in-dist fast return (p1 >= 0.92 -> no alternatives)
    emb_tomato = _basis(512, (0, 1.0))
    pred_strong = _make_fast_pred(
        supervised, [6.0, 2.0, 1.0, 0.0], emb_tomato,
        centers=centers, limits=limits, global_center=global_center,
    )
    res_strong = recipe_subject.evaluate_fast(pred_strong)
    assert res_strong == {
        "name": "番茄炒蛋", "kind": "食物", "source": "semantic",
        "tentative": False, "items": ["番茄", "鸡蛋"], "alternatives": [],
    }

    # (b) High-conf in-dist fast return with 0.72 <= p1 < 0.92 -> includes top-2 alternatives
    pred_mid = _make_fast_pred(
        supervised, [3.2, 1.4, 0.8, 0.0], emb_tomato,
        centers=centers, limits=limits, global_center=global_center,
    )
    res_mid = recipe_subject.evaluate_fast(pred_mid)
    assert res_mid is not None
    assert res_mid["name"] == "番茄炒蛋" and res_mid["tentative"] is False
    assert res_mid["items"] == ["番茄", "鸡蛋"]
    assert res_mid["alternatives"] == ["红烧肉", "麻婆豆腐"]

    # (c) Low-margin / uncertain logits escalate to MobileCLIP2
    pred_uncertain = _make_fast_pred(
        supervised, [2.0, 1.4, 0.5, 0.0], emb_tomato,
        centers=centers, limits=limits, global_center=global_center,
    )
    assert recipe_subject.evaluate_fast(pred_uncertain) is None

    # (d) OOD class prototype rejection (proto_sim < limits[0, top])
    emb_ood_proto = _basis(512, (0, 0.55), (20, 0.835))  # dot with e_0 = 0.55 < 0.70, still top dish & dot gc=0.275
    gc_ok = _basis(512, (0, 0.6), (20, 0.8))  # dot = 0.998 >= 0.36 so only class proto rejects
    pred_ood_proto = _make_fast_pred(
        supervised, [6.0, 1.0, 0.0, 0.0], emb_ood_proto,
        centers=centers, limits=limits, global_center=gc_ok,
    )
    assert recipe_subject.evaluate_fast(pred_ood_proto) is None

    # (e) OOD global center rejection (dot < 0.36)
    pred_ood_gc = _make_fast_pred(
        supervised, [6.0, 1.0, 0.0, 0.0], emb_tomato,
        centers=centers, limits=limits, global_center=_basis(512, (50, 1.0)),
    )
    assert recipe_subject.evaluate_fast(pred_ood_gc) is None

    # (f) Non-food rejection (pet, household, ignore)
    for idx in (5, 6, 7):
        emb_nonfood = _basis(512, (idx, 0.9), (0, 0.436))
        pred_nf = _make_fast_pred(
            supervised, [6.0, 1.0, 0.0, 0.0], emb_nonfood,
            centers=np.tile(emb_nonfood, (4, 1)), limits=limits, global_center=emb_nonfood,
        )
        assert recipe_subject.evaluate_fast(pred_nf) is None

    # (g) Unfamiliar open-vocab dish escalation (铁锅炖大鹅 clearly leads 番茄炒蛋)
    emb_unfamiliar = _basis(512, (0, 0.23), (4, 0.245), (30, 0.942))
    pred_unfamiliar = _make_fast_pred(
        supervised, [6.0, 1.0, 0.0, 0.0], emb_unfamiliar,
        centers=np.tile(emb_unfamiliar, (4, 1)), limits=limits, global_center=emb_unfamiliar,
    )
    assert recipe_subject.evaluate_fast(pred_unfamiliar) is None

    # (h) None and malformed predictions return None safely
    assert recipe_subject.evaluate_fast(None) is None
    assert recipe_subject.evaluate_fast(_make_fast_pred(["只有两类", "第二类"], [3.0, 0.0], emb_tomato)) is None


@pytest.mark.parametrize("missing", ["centers", "limits", "global_center"])
def test_evaluate_fast_requires_complete_metadata(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    names = ["番茄炒蛋", "红烧肉", "麻婆豆腐"]
    centers = np.eye(3, 512, dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (names, ["菜品"] * 3, [""] * 3, centers))
    metadata = dict(centers=centers, limits=np.tile([[0.7], [0.8], [0.9]], (1, 3)), global_center=centers[0])
    args = names, [6.0, 1.0, 0.0], centers[0]
    assert recipe_subject.evaluate_fast(_make_fast_pred(*args, **metadata)) is not None
    metadata[missing] = None
    assert recipe_subject.evaluate_fast(_make_fast_pred(*args, **metadata)) is None


# ---------------------------------------------------------------------------
# 3. recipe_subject._evaluate_unified() & evaluate() legacy-cache isolation
# ---------------------------------------------------------------------------


def _make_3072_views(emb_512: np.ndarray, n_views: int = 2) -> np.ndarray:
    views = np.zeros((n_views, 3072), dtype=np.float32)
    views[:, :512] = _unit(emb_512)
    return views


@pytest.mark.parametrize(("peak", "other", "proto", "quantiles"), [
    pytest.param(0.001, 0.0, 0.88, (0.70, 0.82, 0.90), id="flat-ood"),
    pytest.param(1.19, -10.0, 0.88, (0.70, 0.82, 0.90), id="low-raw-peak"),
    pytest.param(10.0, 0.0, 0.69, (0.70, 0.75, 0.90), id="below-p15"),
    pytest.param(10.0, 0.0, 0.71, (0.70, 0.85, 0.90), id="below-prototype-z-floor"),
])
def test_unified_never_confirms_weak_evidence(monkeypatch: pytest.MonkeyPatch, peak, other, proto, quantiles) -> None:
    names = [f"菜{i}" for i in range(203)]
    vectors = np.eye(len(names), 512, dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (names, ["菜品"] * 203, ["盐"] * 203, vectors))
    emb = vectors[0]
    # With per-image normalization even [0.001, 0, ..., 0] gets near-unit softmax.
    logits = [peak] + [other] * 202
    pred = _make_fast_pred(names, logits, emb)
    limits = np.repeat(np.array(quantiles)[:, None], len(names), axis=1)
    unified = (names, pred.logits[None], np.full((1, len(names)), proto), limits, emb)
    result = recipe_subject._evaluate_unified(_make_3072_views(emb, 1), None, fast_pred=pred, _unified=unified)
    assert result is None or (result["tentative"] is True and result["items"] == [])


@pytest.mark.parametrize("affinity", [0.1, 0.36])
def test_flat_ood_cannot_confirm_supervised_dish_through_semantic_fallback(
    monkeypatch: pytest.MonkeyPatch, affinity: float,
) -> None:
    names = ["番茄炒蛋", "红烧肉", "麻婆豆腐"]
    vectors = np.eye(3, 512, dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (names, ["菜品"] * 3, ["鸡蛋", "", ""], vectors))
    pred = _make_fast_pred(names, [0.001, 0.0, 0.0], vectors[0])
    gc = _basis(512, (0, affinity), (1, np.sqrt(1 - affinity**2)))
    limits = np.tile([[0.70], [0.82], [0.90]], (1, 3))
    unified = (names, pred.logits[None], np.full((1, 3), 0.5), limits, gc)
    monkeypatch.setattr(dish_detail, "unified_scores", lambda *a, **kw: unified)
    views = _make_3072_views(vectors[0], 1)
    subject, blocked = recipe_subject.evaluate(views, np.zeros((1, 2)), ["盐", "糖"], set(), fast_pred=pred)
    assert not blocked and subject is not None and subject["name"] == names[0]
    assert subject["tentative"] is True and subject["items"] == []


def test_evaluate_unified_ensembles_fast_pred_and_handles_catalog_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    supervised = ["番茄炒蛋", "红烧肉", "麻婆豆腐", "宫保鸡丁"]
    ov_words = [*supervised, "铁锅炖大鹅", "猫", "键盘", "背景"]
    ov_groups = ["菜品", "菜品", "菜品", "菜品", "菜品", "宠物", "生活用品", "忽略"]
    ov_items = ["番茄 鸡蛋", "猪肉", "豆腐 猪肉", "鸡肉 花生", "大鹅 土豆", "", "", ""]
    ov_vecs = np.eye(len(ov_words), 512, dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (ov_words, ov_groups, ov_items, ov_vecs))

    limits = np.tile([[0.70], [0.82], [0.90]], (1, len(supervised))).astype(np.float32)
    gc = _basis(512, (0, 1.0), (1, 1.0))
    # MobileCLIP2 slightly favors 红烧肉, RepViT strongly favors 番茄炒蛋
    clip_logits = np.tile([[1.8, 2.0, 0.0, 0.0]], (2, 1)).astype(np.float32)
    cos_views = np.tile([[0.85, 0.80, 0.20, 0.20]], (2, 1)).astype(np.float32)
    monkeypatch.setattr(
        dish_detail, "unified_scores",
        lambda views, preview=False: (supervised, clip_logits, cos_views, limits, gc),
    )

    views = _make_3072_views(_basis(512, (0, 0.72), (1, 0.69)))
    # Without fast_pred -> MobileCLIP2 alone chooses 红烧肉 (tentative due to narrow gap)
    clip_only = recipe_subject._evaluate_unified(views, None)
    assert clip_only is not None and clip_only["name"] == "红烧肉" and clip_only["tentative"] is True

    # With matching fast_pred -> ensemble promotes 番茄炒蛋 to confident match
    fast_pred = _make_fast_pred(supervised, [6.0, 0.2, 0.0, 0.0], _basis(512, (0, 1.0)))
    ensembled = recipe_subject._evaluate_unified(views, None, fast_pred=fast_pred)
    assert ensembled is not None
    assert ensembled["name"] == "番茄炒蛋" and ensembled["tentative"] is False
    assert ensembled["items"] == ["番茄", "鸡蛋"]

    # With mismatched catalog -> safely ignores fast_pred and uses clip_logits
    mismatched_pred = _make_fast_pred(supervised[::-1], [6.0, 0.2, 0.0, 0.0], _basis(512, (0, 1.0)))
    fallback_clip = recipe_subject._evaluate_unified(views, None, fast_pred=mismatched_pred)
    assert fallback_clip is not None and fallback_clip["name"] == "红烧肉"


def test_evaluate_unified_unfamiliar_dish_competes_with_confident_closed_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervised = ["番茄炒蛋", "红烧肉", "麻婆豆腐", "宫保鸡丁"]
    ov_words = [*supervised, "铁锅炖大鹅", "小鸡炖蘑菇", "猫", "背景"]
    ov_groups = ["菜品", "菜品", "菜品", "菜品", "菜品", "菜品", "宠物", "忽略"]
    ov_items = ["番茄 鸡蛋", "猪肉", "豆腐 猪肉", "鸡肉 花生", "大鹅 土豆", "鸡肉 蘑菇", "", ""]
    ov_vecs = np.eye(len(ov_words), 512, dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (ov_words, ov_groups, ov_items, ov_vecs))

    limits = np.tile([[0.70], [0.82], [0.90]], (1, len(supervised))).astype(np.float32)
    # Embedding matches unfamiliar dish 铁锅炖大鹅 (idx 4, sim=0.31) far more than 红烧肉 (idx 1, sim=0.20)
    emb = _basis(512, (4, 0.31), (1, 0.20), (5, 0.22), (30, 0.905))
    gc = emb.copy()  # affinity = 1.0

    # Case 1: Weak supervised class (proto_cos < p50, modest logits) -> unfamiliar dish wins cleanly!
    weak_logits = np.tile([[0.2, 1.6, 0.8, 0.1]], (2, 1)).astype(np.float32)
    weak_cos = np.tile([[0.50, 0.74, 0.50, 0.50]], (2, 1)).astype(np.float32)
    monkeypatch.setattr(
        dish_detail, "unified_scores",
        lambda views, preview=False: (supervised, weak_logits, weak_cos, limits, gc),
    )
    res_unfamiliar = recipe_subject._evaluate_unified(_make_3072_views(emb), None)
    assert res_unfamiliar is not None
    assert res_unfamiliar["name"] == "铁锅炖大鹅"
    assert res_unfamiliar["tentative"] is False
    assert res_unfamiliar["items"] == ["大鹅", "土豆"]
    assert "红烧肉" in res_unfamiliar["alternatives"]

    # Even a confident closed-set mistake cannot veto a much stronger unfamiliar text match.
    strong_logits = np.tile([[0.0, 6.0, 1.0, 0.0]], (2, 1)).astype(np.float32)
    strong_cos = np.tile([[0.50, 0.88, 0.50, 0.50]], (2, 1)).astype(np.float32)
    monkeypatch.setattr(
        dish_detail, "unified_scores",
        lambda views, preview=False: (supervised, strong_logits, strong_cos, limits, gc),
    )
    corrected = recipe_subject._evaluate_unified(_make_3072_views(emb), None)
    assert corrected is not None and corrected["name"] == "铁锅炖大鹅"
    assert corrected["tentative"] is False and corrected["items"] == ["大鹅", "土豆"]

    # With comparable text evidence, the strong in-distribution match remains protected.
    close = _basis(512, (4, 0.31), (1, 0.295), (5, 0.22), (30, 0.88))
    res_protected = recipe_subject._evaluate_unified(_make_3072_views(close), None)
    assert res_protected is not None
    assert res_protected["name"] == "红烧肉"
    assert res_protected["tentative"] is False
    assert res_protected["items"] == ["猪肉"]
    assert res_protected["alternatives"][0] == "铁锅炖大鹅"


@pytest.mark.parametrize(("known", "unseen", "runner_up", "pet", "expected"), [
    (0.21, 0.237, 0.23, 0.22, "铁锅炖大鹅"),
    (0.25, 0.255, 0.23, 0.22, "红烧肉"),
    (0.21, 0.255, 0.253, 0.22, "红烧肉"),
    (0.21, 0.278, 0.276, 0.22, "铁锅炖大鹅"),
    (0.21, 0.255, 0.23, 0.252, "红烧肉"),
    (0.21, 0.255, 0.23, 0.272, None),
])
def test_unified_compares_all_dish_and_nonfood_competitors(
    monkeypatch: pytest.MonkeyPatch, known, unseen, runner_up, pet, expected,
) -> None:
    names = ["红烧肉", "番茄炒蛋", "麻婆豆腐"]
    words = [*names, "铁锅炖大鹅", "小鸡炖蘑菇", "猫"]
    vectors = np.eye(len(words), 512, dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (words, ["菜品"] * 5 + ["宠物"], [""] * 6, vectors))
    emb = np.zeros(512, dtype=np.float32)
    emb[:6] = [0.18, known, 0.16, unseen, runner_up, pet]
    emb[6] = np.sqrt(1 - np.dot(emb, emb))
    limits = np.tile([[0.7], [0.8], [0.9]], (1, 3))
    unified = (names, np.array([[1.5, 1.0, 0.0]]), np.array([[0.74, 0.6, 0.5]]), limits, emb)
    result = recipe_subject._evaluate_unified(_make_3072_views(emb, 1), None, _unified=unified)
    assert (result["name"] if result else None) == expected


def test_evaluate_unified_nonfood_guards_and_weak_ood(monkeypatch: pytest.MonkeyPatch) -> None:
    supervised = ["番茄炒蛋", "红烧肉", "麻婆豆腐", "宫保鸡丁"]
    ov_words = [*supervised, "猫", "键盘", "背景"]
    ov_groups = ["菜品", "菜品", "菜品", "菜品", "宠物", "生活用品", "忽略"]
    ov_items = ["番茄 鸡蛋", "猪肉", "豆腐 猪肉", "鸡肉 花生", "", "", ""]
    ov_vecs = np.eye(len(ov_words), 512, dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (ov_words, ov_groups, ov_items, ov_vecs))

    limits = np.tile([[0.70], [0.82], [0.90]], (1, len(supervised))).astype(np.float32)
    weak_logits = np.tile([[1.4, 0.9, 0.5, 0.1]], (2, 1)).astype(np.float32)
    weak_cos = np.tile([[0.60, 0.50, 0.50, 0.50]], (2, 1)).astype(np.float32)

    # (a) Non-food fallback passed in is returned immediately
    pet_fb = {"name": "猫", "kind": "宠物", "source": "semantic", "tentative": False}
    assert recipe_subject._evaluate_unified(np.zeros((2, 3072), dtype=np.float32), pet_fb) is pet_fb

    # (b) "忽略" guard returns None when not in_dist_strong
    emb_ignore = _basis(512, (6, 0.30), (20, 0.954))
    monkeypatch.setattr(
        dish_detail, "unified_scores",
        lambda views, preview=False: (supervised, weak_logits, weak_cos, limits, emb_ignore),
    )
    assert recipe_subject._evaluate_unified(_make_3072_views(emb_ignore), None) is None

    # (c) "宠物" guard returns non-food pet dict
    emb_cat = _basis(512, (4, 0.29), (0, 0.20), (20, 0.936))
    monkeypatch.setattr(
        dish_detail, "unified_scores",
        lambda views, preview=False: (supervised, weak_logits, weak_cos, limits, emb_cat),
    )
    res_cat = recipe_subject._evaluate_unified(_make_3072_views(emb_cat), None)
    assert res_cat == {"name": "猫", "kind": "宠物", "source": "semantic", "tentative": False}

    # (d) "生活用品" guard returns tentative household dict when 0.22 <= sim < 0.25
    emb_kb = _basis(512, (5, 0.235), (0, 0.19), (20, 0.953))
    monkeypatch.setattr(
        dish_detail, "unified_scores",
        lambda views, preview=False: (supervised, weak_logits, weak_cos, limits, emb_kb),
    )
    res_kb = recipe_subject._evaluate_unified(_make_3072_views(emb_kb), None)
    assert res_kb == {"name": "键盘", "kind": "生活用品", "source": "semantic", "tentative": True}

    # (e) Low affinity OOD returns fallback (None when no fallback)
    emb_dish = _basis(512, (0, 0.28), (20, 0.96))
    far_gc = _basis(512, (99, 1.0))  # affinity = 0.0 < 0.26
    monkeypatch.setattr(
        dish_detail, "unified_scores",
        lambda views, preview=False: (supervised, weak_logits, weak_cos, limits, far_gc),
    )
    assert recipe_subject._evaluate_unified(_make_3072_views(emb_dish), None) is None


def test_evaluate_never_loads_legacy_models_when_unified_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    """When dish_unified_clip.npz is available, legacy dish_detail/dish_expanded/dish_head must NOT load."""
    supervised = ["番茄炒蛋", "红烧肉", "麻婆豆腐", "宫保鸡丁"]
    ov_words = [*supervised, "猫", "背景"]
    ov_groups = ["菜品", "菜品", "菜品", "菜品", "宠物", "忽略"]
    ov_items = ["番茄 鸡蛋", "猪肉", "豆腐 猪肉", "鸡肉 花生", "", ""]
    ov_vecs = np.eye(len(ov_words), 512, dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_labels", lambda: (ov_words, ov_groups, ov_items, ov_vecs))

    def forbid(*_a, **_kw):
        pytest.fail("Legacy dish_detail / dish_expanded / dish_head must not be loaded when unified model succeeds")

    monkeypatch.setattr(dish_detail, "_model", forbid)
    monkeypatch.setattr(dish_detail, "_centers", forbid)
    monkeypatch.setattr(recipe_subject, "_dish_head", forbid)
    monkeypatch.setattr(recipe_subject, "_context_head", forbid)

    limits = np.tile([[0.70], [0.82], [0.90]], (1, len(supervised))).astype(np.float32)
    weak_logits = np.tile([[1.2, 0.8, 0.4, 0.1]], (2, 1)).astype(np.float32)
    weak_cos = np.tile([[0.50, 0.40, 0.40, 0.40]], (2, 1)).astype(np.float32)
    far_gc = _basis(512, (99, 1.0))  # Forces _evaluate_unified to return None (OOD)
    monkeypatch.setattr(
        dish_detail, "unified_scores",
        lambda views, preview=False: (supervised, weak_logits, weak_cos, limits, far_gc),
    )

    pantry = np.zeros((2, 2), dtype=np.float32)
    # OOD view where _semantic returns None AND _evaluate_unified returns None -> must NOT fall through to legacy!
    ood_views = _make_3072_views(_basis(512, (50, 1.0)))
    subject, blocked = recipe_subject.evaluate(ood_views, pantry, ["盐", "糖"], set())
    assert subject is None and blocked is False

    # Confident dish view -> unified returns match without touching legacy heads
    strong_logits = np.tile([[5.5, 0.5, 0.0, 0.0]], (2, 1)).astype(np.float32)
    strong_cos = np.tile([[0.86, 0.30, 0.30, 0.30]], (2, 1)).astype(np.float32)
    emb_dish = _basis(512, (0, 1.0))
    monkeypatch.setattr(
        dish_detail, "unified_scores",
        lambda views, preview=False: (supervised, strong_logits, strong_cos, limits, emb_dish),
    )
    subject, blocked = recipe_subject.evaluate(_make_3072_views(emb_dish), pantry, ["盐", "糖"], set())
    assert subject is not None and subject["name"] == "番茄炒蛋" and blocked is False


# ---------------------------------------------------------------------------
# 4. dish_detail.unified_scores() against REAL dish_unified_clip.npz
# ---------------------------------------------------------------------------


def test_real_unified_clip_model_and_scores() -> None:
    model = dish_detail._unified_model()
    assert model is not None
    names, center, hidden, shift, output, bias, centers, limits, global_center = model

    assert len(names) == len(set(names)) == 203
    assert {"麻婆豆腐", "红烧肉", "番茄炒蛋", "农家小炒肉"} <= set(names)
    width = shift.size
    assert width in (512, 1024, 1280, 1408, 1536)
    assert center.shape == (3072,)
    assert hidden.shape == (width, 3072) and shift.shape == (width,)
    assert output.shape == (203, width) and bias.shape == (203,)
    assert centers.shape == (203, 512) and limits.shape == (3, 203)
    assert global_center.shape == (512,)
    assert all(np.isfinite(arr).all() for arr in (center, hidden, shift, output, bias, centers, limits, global_center))
    np.testing.assert_allclose(np.linalg.norm(centers, axis=1), 1.0, atol=2e-3)
    np.testing.assert_allclose(np.linalg.norm(global_center), 1.0, atol=1e-4)
    assert (np.diff(limits, axis=0) >= -1e-6).all()

    # Score two synthetic 3072-d views aligned with two real dish prototypes
    idx_a, idx_b = names.index("麻婆豆腐"), names.index("红烧肉")
    views = np.zeros((2, 3072), dtype=np.float32)
    views[0, :512] = centers[idx_a]
    views[1, :512] = centers[idx_b]
    views[:, 512:] = center[512:]

    full = dish_detail.unified_scores(views, preview=False)
    prev = dish_detail.unified_scores(views, preview=True)
    assert full is not None and prev is not None
    out_names, adj_full, cosine, out_limits, out_gc = full
    _, adj_prev, _, _, _ = prev

    assert out_names == names
    assert adj_full.shape == cosine.shape == (2, 203)
    assert np.isfinite(adj_full).all() and np.isfinite(cosine).all()
    assert cosine[0, idx_a] > 0.99 and cosine[1, idx_b] > 0.99
    assert int(cosine[0].argmax()) == idx_a and int(cosine[1].argmax()) == idx_b
    assert not np.allclose(adj_full, adj_prev)
    np.testing.assert_array_equal(out_limits, limits)
    np.testing.assert_array_equal(out_gc, global_center)

    # Reject invalid shapes and NaN inputs
    assert dish_detail.unified_scores(views[:, :512]) is None
    assert dish_detail.unified_scores(views[0]) is None
    bad = views.copy()
    bad[0, 10] = np.nan
    assert dish_detail.unified_scores(bad) is None


def test_real_recipe_subjects_text_bias_and_debiasing(monkeypatch: pytest.MonkeyPatch) -> None:
    # Real recipe_subjects.npz preserves 4-tuple _labels() contract and provides finite text_bias
    words, groups, items, vectors = recipe_subject._labels()
    assert len(words) == len(groups) == len(items) == len(vectors) >= 500
    assert vectors.shape[1] == 512
    data_path = _ROOT / "backend" / "app" / "data" / "recipe_subjects.npz"
    with np.load(data_path, allow_pickle=False) as data:
        assert "text_bias" in data
        tb = data["text_bias"].astype(np.float32)
        assert tb.shape == (len(words),) and np.isfinite(tb).all()
        food_mask = np.array([g == "菜品" for g in groups], dtype=bool)
        assert 0.05 < float(np.median(tb[food_mask])) < 0.25

    # Synthetic hubness debiasing: generic hub 肉夹馍 (+0.04 shift) loses to specific 汉堡 (-0.04 shift)
    # while non-food safety (猫) stays strictly on unshifted raw similarities!
    syn_words = ["肉夹馍", "番茄炒蛋", "麻婆豆腐", "汉堡", "猫"]
    syn_groups = ["菜品", "菜品", "菜品", "菜品", "宠物"]
    syn_items = ["猪肉", "番茄 鸡蛋", "豆腐", "", ""]
    syn_vecs = np.eye(len(syn_words), 512, dtype=np.float32)
    syn_shift = np.array([+0.035, 0.0, 0.0, -0.035, 0.0], dtype=np.float32)
    monkeypatch.setattr(recipe_subject, "_subject_data", lambda: (syn_words, syn_groups, syn_items, syn_vecs, syn_shift))

    # Raw 肉夹馍=0.250 > 汉堡=0.225, but after debiasing: 肉夹馍=0.215 < 汉堡=0.260!
    emb_burger = _basis(512, (0, 0.250), (3, 0.225), (4, 0.140), (20, 0.931))
    ov = recipe_subject._open_vocab_summary(emb_burger, {"肉夹馍", "番茄炒蛋", "麻婆豆腐"})
    assert ov["debiased"] is True
    assert ov["u_name"] == "汉堡"
    assert ov["u_sim"] > ov["best_k_sim"] + 0.04
    assert np.isclose(ov["u_raw_sim"], 0.225, atol=1e-3)

    # Non-food safety: cat photo with weak raw 汉堡=0.180 (debiased 0.215) vs raw 猫=0.280 must stay 宠物!
    emb_cat = _basis(512, (4, 0.280), (3, 0.180), (0, 0.150), (20, 0.931))
    ov_cat = recipe_subject._open_vocab_summary(emb_cat, {"肉夹馍", "番茄炒蛋", "麻婆豆腐"})
    assert ov_cat["top_group"] == "宠物" and ov_cat["top_name"] == "猫"
    assert ov_cat["best_raw_u_sim"] < ov_cat["best_nonfood_sim"]

    # evaluate_fast escalates when debiased unfamiliar dish leads OR raw predicted text sim < 0.18
    limits = np.tile([[0.70], [0.82], [0.90]], (1, 3)).astype(np.float32)
    pred_burger = _make_fast_pred(
        ["肉夹馍", "番茄炒蛋", "麻婆豆腐"], [5.0, 1.0, 0.0], emb_burger,
        centers=np.tile(emb_burger, (3, 1)), limits=limits, global_center=emb_burger,
    )
    assert recipe_subject.evaluate_fast(pred_burger) is None

    # Low raw predicted text sim (< 0.18) on a supervised prediction also escalates
    emb_weak_s = _basis(512, (0, 0.160), (1, 0.260), (4, 0.140), (20, 0.942))
    pred_weak_s = _make_fast_pred(
        ["肉夹馍", "番茄炒蛋", "麻婆豆腐"], [5.0, 1.0, 0.0], emb_weak_s,
        centers=np.tile(emb_weak_s, (3, 1)), limits=limits, global_center=emb_weak_s,
    )
    assert recipe_subject.evaluate_fast(pred_weak_s) is None


# ---------------------------------------------------------------------------
# 5. Fast-path PNG encoding, memory eviction, and CloudRun packaging checks
# ---------------------------------------------------------------------------


def test_fast_cutout_png_uses_level1_rle_bounds_size_and_clears_same_size_alpha(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = photo_vision._read_image((_ASSETS / "hz0004.jpg").read_bytes())
    mask = photo_vision.fast_matte(image)
    assert mask is not None

    recorded = []
    real_png = photo_vision._png_bytes

    def spy(im: Image.Image, **kwargs) -> bytes:
        recorded.append(kwargs)
        return real_png(im, **kwargs)

    monkeypatch.setattr(photo_vision, "_png_bytes", spy)
    png, applied, _ = photo_vision._encode_fast_cutout(image, mask)
    assert applied and len(png) <= photo_vision._MAX_CUTOUT_PNG_BYTES
    assert recorded == [{"strategy": zlib.Z_RLE, "compress_level": 1}]
    with Image.open(io.BytesIO(png)) as decoded:
        assert decoded.format == "PNG" and decoded.mode == "RGBA"
        assert decoded.getchannel("A").getextrema() == (0, 255)

    # Same-size bounding box (394x394 on density > 0.56 -> side=448, w=h=394) still zeroes transparent RGB
    rng = np.random.default_rng(19)
    noisy = Image.fromarray(rng.integers(50, 220, size=(394, 394, 3), dtype=np.uint8))
    circle = np.zeros((394, 394), dtype=np.uint8)
    cv2.circle(circle, (197, 197), 196, 255, -1)
    recorded.clear()
    png2, applied2, canvas2 = photo_vision._encode_fast_cutout(noisy, Image.fromarray(circle))
    assert applied2 and len(png2) <= photo_vision._MAX_CUTOUT_PNG_BYTES
    assert recorded[:2] == [{"strategy": zlib.Z_RLE, "compress_level": 1}] * 2
    arr = np.asarray(canvas2)
    assert np.all(arr[arr[:, :, 3] == 0] == 0)


def test_recipe_analysis_reuses_detail_check_and_keeps_warm_encoder(monkeypatch: pytest.MonkeyPatch) -> None:
    rgb = _synthetic_plate_rgb()
    warm = object()
    subject = {"name": "红烧肉", "kind": "食物", "items": []}
    checks = []
    monkeypatch.delenv("VISION_CACHE_MOBILECLIP", raising=False)
    monkeypatch.setattr(photo_vision, "_MOBILECLIP_SESSION", warm)
    monkeypatch.setattr(photo_vision, "_MOBILECLIP_PATH", Path(__file__))
    monkeypatch.setattr(photo_vision, "_fast_subject", lambda image: None)
    monkeypatch.setattr(photo_vision, "_find_model", lambda name: Path(__file__))
    monkeypatch.setattr(photo_vision, "_has_detail", lambda image: checks.append(image) or True)
    monkeypatch.setattr(dish_fast, "predict", lambda image: object())
    monkeypatch.setattr(recipe_subject, "evaluate_fast", lambda pred: subject)
    assert photo_vision._recipe_analysis(rgb, "")["engine"] == "fastnet"
    # Heavy ONNX sessions are mutually exclusive across all platforms to stay under 512 MiB RSS.
    assert photo_vision._MOBILECLIP_SESSION is None

    checks.clear()
    monkeypatch.setattr(recipe_subject, "evaluate_fast", lambda pred: None)
    monkeypatch.setattr(photo_vision, "_visual_features", lambda *a, **kw: np.zeros((1, 3072), np.float32))
    monkeypatch.setattr(recipe_subject, "evaluate", lambda *a, **kw: (subject, False))
    assert photo_vision._recipe_analysis(rgb, "")["engine"] == "mobileclip"
    assert checks == [rgb]


def test_linux_u2net_releases_cached_sessions_and_trims_heap(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import onnxruntime as ort
    import rapidocr_onnxruntime

    trims: list[int] = []
    sessions: list[weakref.ReferenceType] = []

    class FakeSession:
        name = "x"

        def __init__(self, _path, **_kwargs):
            sessions.append(weakref.ref(self))

        def get_inputs(self):
            return [self]

        get_outputs = get_inputs

        def run(self, _outputs, inputs):
            return [inputs["x"]]

    monkeypatch.setattr(ort, "InferenceSession", FakeSession)
    monkeypatch.setattr(photo_vision, "_MALLOC_TRIM", lambda n: trims.append(int(n.value)) or 1)
    monkeypatch.setattr(dish_fast, "_MALLOC_TRIM", lambda n: trims.append(int(n.value)) or 1)
    monkeypatch.setattr(photo_vision, "_MOBILECLIP_SESSION", None)
    monkeypatch.setattr(photo_vision, "_MOBILECLIP_PATH", None)
    monkeypatch.setattr(photo_vision, "_U2NET_SESSION", None)
    monkeypatch.setattr(photo_vision, "_U2NET_PATH", None)
    monkeypatch.delenv("VISION_CACHE_MOBILECLIP", raising=False)

    # Populate dish_fast._session cache with a synthetic ONNX path
    (tmp_path / "dish_fast.onnx").write_bytes(b"fake")
    monkeypatch.setattr(dish_fast, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(dish_fast, "_meta", lambda: (["番茄炒蛋", "红烧肉", "麻婆豆腐"], None, None, None))
    dish_fast._session.cache_clear()
    assert dish_fast.release() is False
    assert dish_fast._session() is not None
    assert dish_fast._session.cache_info().currsize == 1

    # Populate _package_reader cache to verify MobileCLIP2 clears it on Linux
    photo_vision._package_reader.cache_clear()
    _ = photo_vision._package_reader(lambda **kw: object())
    assert photo_vision._package_reader.cache_info().currsize == 1

    # Load optimized MobileCLIP2 -> kept cached and evicts RapidOCR on Linux
    photo_vision._run_model(Path("mobileclip2_s0_dishes_optimized.onnx"), [np.ones(1, dtype=np.float32)])
    assert photo_vision._MOBILECLIP_SESSION is not None and len(sessions) == 2
    assert photo_vision._package_reader.cache_info().currsize == 0

    # Re-populate _package_reader, then run U2NetP: on Linux it must evict
    # MobileCLIP2, dish_fast, AND RapidOCR and call malloc_trim
    _ = photo_vision._package_reader(lambda **kw: object())
    assert photo_vision._package_reader.cache_info().currsize == 1
    photo_vision._run_model(Path("u2netp_recipe_256.onnx"), [np.ones(1, dtype=np.float32)])
    assert photo_vision._MOBILECLIP_SESSION is None
    assert sessions[0]() is None  # dish_fast evicted
    assert sessions[1]() is None  # MobileCLIP2 evicted
    assert dish_fast._session.cache_info().currsize == 0
    assert photo_vision._package_reader.cache_info().currsize == 0
    assert len(trims) >= 3

    # Reload dish_fast and verify RapidOCR (_ocr_extract_lines) evicts it on Linux
    assert dish_fast._session() is not None
    fast_ref = sessions[-1]
    assert fast_ref() is not None

    class FakeOCR:
        def __init__(self, **_kwargs):
            pass

        def __call__(self, _rgb):
            return [], None

    monkeypatch.setattr(rapidocr_onnxruntime, "RapidOCR", FakeOCR)
    photo_vision._ocr_extract_lines(_synthetic_plate_rgb((128, 128)))
    assert dish_fast._session.cache_info().currsize == 0
    assert fast_ref() is None

    # Clean up globals and caches
    photo_vision._U2NET_SESSION = photo_vision._U2NET_PATH = None
    photo_vision._package_reader.cache_clear()
    dish_fast._session.cache_clear()


def test_session_retries_after_transient_load_failure_and_only_caches_success(monkeypatch, tmp_path):
    import onnxruntime as ort

    (tmp_path / "dish_fast.onnx").write_bytes(b"fake")
    monkeypatch.setattr(dish_fast, "_DATA_DIR", tmp_path)
    session = object()
    attempts = []

    def load(path, **kwargs):
        attempts.append(path)
        if len(attempts) == 1:
            raise RuntimeError("transient load failure")
        return session

    monkeypatch.setattr(ort, "InferenceSession", load)
    dish_fast._session.cache_clear()
    dish_fast._meta.cache_clear()
    try:
        assert dish_fast._session() is None  # metadata not available yet
        assert not attempts and not dish_fast.release()
        np.savez(tmp_path / "dish_fast_meta.npz", names=["A", "B", "C"])
        assert not dish_fast.available()
        assert len(attempts) == 1 and dish_fast._session.cache_info().currsize == 0
        assert dish_fast.available() and dish_fast._session() is session
        assert len(attempts) == 2 and dish_fast._session.cache_info().currsize == 1
        assert dish_fast.release() and not dish_fast.release()
        assert dish_fast._session() is session and len(attempts) == 3
    finally:
        dish_fast._session.cache_clear()
        dish_fast._meta.cache_clear()


def test_dish_fast_release_handles_monkeypatched_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dish_fast, "_session", lambda: object())
    assert dish_fast.release() is False


def test_package_cloudrun_upgrade_sets_unix_permissions(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location(
        "package_cloudrun_upgrade", _ROOT / "scripts" / "package-cloudrun-upgrade.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    dest = tmp_path / "upgrade.zip"
    mod.package(dest)
    with ZipFile(dest) as zf:
        names = set(zf.namelist())
        assert "deploy/Dockerfile" in names
        assert "Dockerfile" in names
        assert "backend/app/data/recipe_subjects.npz" in names
        dockerfile = zf.read("deploy/Dockerfile")
        assert zf.read("Dockerfile") == dockerfile
        assert b"ENV CLOUDRUN_SNAPSHOT_GUARD=" in dockerfile
        assert dockerfile.count(b"\nUSER 10001:10001") == 1
        for info in zf.infolist():
            assert info.create_system == 3, info.filename
            mode = (info.external_attr >> 16) & 0o777
            if info.is_dir():
                assert mode == 0o755, (info.filename, oct(mode))
            else:
                assert mode in (0o644, 0o755), (info.filename, oct(mode))


def test_fast_fridge_analysis_and_1view_rank_and_lettuce_key(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. 生菜 must stay distinct from 青菜 in _CLOSE_INGREDIENTS
    assert photo_vision._photo_ingredient_key("生菜") != photo_vision._photo_ingredient_key("青菜")

    # 2. _rank_ingredients handles 1-view embeddings cleanly without ValueError
    names = ["生菜", "青菜", "土豆"]
    units = ["棵", "把", "个"]
    emb = np.eye(512, dtype=np.float32)[:3]
    monkeypatch.setattr(photo_vision, "_ingredient_embeddings", lambda: (names, units, emb))
    monkeypatch.setattr(photo_vision, "_ingredient_embeddings_full", lambda: (names, units, emb, None))
    monkeypatch.setattr(photo_vision, "_grocery_match", lambda *a, **kw: None)
    single_view = np.zeros((1, 512), dtype=np.float32)
    single_view[0, 0] = 0.35
    ranked = photo_vision._rank_ingredients(single_view, single_subject=True)
    assert ranked and ranked[0]["name"] == "生菜"

    # 3. _fast_fridge_analysis short-circuits confident produce and escalates ambiguous/non-food
    pred_clear = dish_fast.FastPrediction(
        names=["番茄炒蛋", "麻婆豆腐", "宫保鸡丁"],
        logits=np.zeros(3, dtype=np.float32),
        clip_emb=single_view[0],
        alpha=np.full((56, 56), 0.1, dtype=np.float32),
        centers=None, limits=None, global_center=None,
    )
    monkeypatch.setattr(
        photo_vision.recipe_subject, "_open_vocab_summary",
        lambda *_a, **_kw: {"top_group": "菜品", "top_sim": 0.25},
    )
    fast_res = photo_vision._fast_fridge_analysis(pred_clear, "")
    assert fast_res is not None
    assert fast_res["ingredients"][0]["name"] == "生菜"

    # Escalate when non-food/pet challenges pantry food
    monkeypatch.setattr(
        photo_vision.recipe_subject, "_open_vocab_summary",
        lambda *_a, **_kw: {"top_group": "宠物", "top_sim": 0.42},
    )
    assert photo_vision._fast_fridge_analysis(pred_clear, "") is None

    # 4. ingredient_mask_from_prediction accepts non-plated produce masks
    alpha_box = np.zeros((56, 56), dtype=np.float32)
    alpha_box[12:44, 14:42] = 0.92
    pred_mask = dish_fast.FastPrediction(
        names=pred_clear.names, logits=pred_clear.logits, clip_emb=pred_clear.clip_emb,
        alpha=alpha_box, centers=None, limits=None, global_center=None,
    )
    rgb = Image.new("RGB", (240, 240), (235, 235, 235))
    ImageDraw.Draw(rgb).rectangle((55, 50, 185, 190), fill=(60, 175, 70))
    mask = dish_fast.ingredient_mask_from_prediction(rgb, pred_mask)
    assert mask is not None and mask.size == (240, 240)


@pytest.mark.parametrize(("summary", "escalate"), [
    ({}, False), ({"top_group": "宠物"}, False),
    ({"top_group": "菜品", "top_sim": .45, "best_nonfood_sim": .3599}, False),
    ({"top_group": "菜品", "top_sim": .45, "best_nonfood_sim": .36}, True),
    ({"best_nonfood_sim": .361}, True), ({"top_group": "生活用品", "top_sim": .36}, True),
])
def test_fast_fridge_compares_nonfood_at_margin_even_if_food_ranks_first(monkeypatch, summary, escalate):
    pred = _make_fast_pred(["番茄炒蛋"], [.1], _basis(512, (0, 1.)))
    monkeypatch.setattr(photo_vision, "_ingredient_embeddings", lambda: (["生菜", "青菜"], ["棵", "把"], None))
    monkeypatch.setattr(photo_vision, "_grocery_match", lambda *a, **kw: None)
    monkeypatch.setattr(photo_vision, "_pantry_scores", lambda _: np.array([[.375, .19]], np.float32))
    monkeypatch.setattr(recipe_subject, "_open_vocab_summary", lambda *_: summary)
    result = photo_vision._fast_fridge_analysis(pred, "")
    if escalate:
        assert result is None
    else:
        assert result["ingredients"][0]["name"] == "生菜"
