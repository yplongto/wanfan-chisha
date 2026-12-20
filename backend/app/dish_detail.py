"""Pool local color and texture variation alongside the ordinary image embedding."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from zipfile import BadZipFile

import numpy as np

# CLIP output, two pairs of channel statistics, and pre-projection features.
GROUPS = ((0, 512, 1.), (512, 768, .6), (768, 1024, .65),
          (1024, 1536, .7), (1536, 2048, .7), (2048, 3072, 1.))


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


def prepare(x, center=None):
    features = np.concatenate([unit(x[:, start:end]) for start, end, _ in GROUPS], axis=1)
    if center is None:
        center = features.mean(axis=0)
    out = np.concatenate([unit(features[:, a:b] - center[a:b]) * scale for a, b, scale in GROUPS], axis=1)
    return out, center


@lru_cache(maxsize=2)
def _model(filename="dish_detail.npz"):
    try:
        with np.load(Path(__file__).parent / "data" / filename, allow_pickle=False) as data:
            names = data["names"].tolist()
            params = [data[key].astype(np.float32) for key in ("center", "hidden", "shift", "output", "bias")]
        width = params[2].size
        if (width not in (512, 1024) or not isinstance(names, list) or len(names) < 3
                or not all(isinstance(name, str) and name for name in names) or len(set(names)) != len(names)):
            return None
        shapes = [(3072,), (width, 3072), (width,), (len(names), width), (len(names),)]
        if any(x.shape != shape or not np.isfinite(x).all() for x, shape in zip(params, shapes)):
            return None
        return names, *params
    except (OSError, ValueError, KeyError, EOFError, BadZipFile):
        return None


def scores(views, labels):
    if views.ndim != 2 or views.shape[1] != 3072 or not np.isfinite(views).all():
        return None
    model = _model()
    if model is None or model[0] != labels:
        return None
    return _predict(views, model)


def expanded_scores(views, labels):
    """Score additional dishes from the same encoder pass. Never invent a label index."""
    if views.ndim != 2 or views.shape[1] != 3072 or not np.isfinite(views).all():
        return None
    model = _model("dish_expanded.npz")
    if model is None or not set(labels) < set(model[0]):
        return None
    return model[0], _predict(views, model)


def _predict(views, model):
    _, center, matrix, shift, output, bias = model
    inputs, _ = prepare(views, center)
    values = inputs @ matrix.T + shift
    values *= .5 * (1 + np.tanh(.79788456 * (values + .044715 * values**3)))
    return values @ output.T + bias


@lru_cache(maxsize=2)
def _centers(preview=False):
    """Only model statistics are cached. Never retain an incoming image."""
    try:
        filename = "dish_preview_centers.npz" if preview else "dish_centers.npz"
        with np.load(Path(__file__).parent / "data" / filename, allow_pickle=False) as data:
            names = data["names"].tolist()
            centers, limits = data["centers"].astype(np.float32), data["limits"].astype(np.float32)
        if (centers.shape != (len(names), 512) or limits.shape != (3, len(names))
                or not np.isfinite(centers).all() or not np.isfinite(limits).all()
                or (np.diff(limits, axis=0) < 0).any() or (np.abs(limits) > 1.001).any()
                or not np.allclose(np.linalg.norm(centers, axis=1), 1, atol=.001)):
            return None
        return names, centers, limits
    except (OSError, ValueError, KeyError, EOFError, BadZipFile):
        return None


def similarities(views, labels, *, preview=False):
    model = _centers(True) if preview else _centers()
    if model is None and preview:
        model = _centers()
    if model is None or model[0] != labels or views.shape[1] != 3072:
        return None
    _, centers, limits = model
    return np.einsum("ij,kj->ik", views[:, :512], centers), limits


def adjust(logits, evidence, *, preview=False):
    if evidence is None:
        return logits
    cosine, limits = evidence
    # Per-class reference levels allow both visually diverse dishes and
    # tightly clustered dishes to compete on comparable evidence.
    margin = cosine - (limits[1] + limits[2]) * .5
    z = (margin - margin.mean(axis=1, keepdims=True)) / (margin.std(axis=1, keepdims=True) + 1e-6)
    return logits + (.75 if preview else .6) * z


@lru_cache(maxsize=1)
def _unified_model():
    path = Path(__file__).parent / "data" / "dish_unified_clip.npz"
    if not path.is_file():
        return None
    try:
        with np.load(path, allow_pickle=False) as data:
            names = data["names"].tolist()
            center = data["center"].astype(np.float32)
            hidden = data["hidden"].astype(np.float32)
            shift = data["shift"].astype(np.float32)
            output = data["output"].astype(np.float32)
            bias = data["bias"].astype(np.float32)
            centers = data["centers"].astype(np.float32)
            limits = data["limits"].astype(np.float32)
            global_center = data["global_center"].astype(np.float32)
        width = shift.size
        if (width not in (512, 1024, 1280, 1408, 1536) or not isinstance(names, list) or len(names) < 3
                or not all(isinstance(name, str) and name for name in names)
                or len(set(names)) != len(names)
                or center.shape != (3072,) or shift.shape != (width,)
                or hidden.shape != (width, 3072) or output.shape != (len(names), width)
                or bias.shape != (len(names),) or centers.shape != (len(names), 512)
                or limits.shape != (3, len(names)) or global_center.shape != (512,)):
            return None
        if not all(np.isfinite(x).all() for x in (center, hidden, shift, output, bias, centers, limits, global_center)):
            return None
        return names, center, hidden, shift, output, bias, centers, limits, global_center
    except (OSError, ValueError, KeyError, EOFError, BadZipFile):
        return None


def unified_scores(views: np.ndarray, *, preview: bool = False):
    """Unified full-catalog MobileCLIP2-S0 classifier across all supervised dishes."""
    if views.ndim != 2 or views.shape[1] != 3072 or not np.isfinite(views).all():
        return None
    model = _unified_model()
    if model is None:
        return None
    names, center, hidden, shift, output, bias, centers, limits, global_center = model
    logits = _predict(views, (names, center, hidden, shift, output, bias))
    cosine = np.einsum("ij,kj->ik", views[:, :512], centers)
    adjusted = adjust(logits, (cosine, limits), preview=preview)
    return names, adjusted, cosine, limits, global_center
