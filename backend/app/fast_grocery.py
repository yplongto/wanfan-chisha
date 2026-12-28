"""CPU grocery retrieval. Unknown views go through the normal OCR / MobileCLIP path."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PIL import Image


_DATA = Path(__file__).parent / "data"
_SIDE = 96


class Match(NamedTuple):
    name: str
    similarity: float
    check_label: bool


@lru_cache(maxsize=1)
def _encoder():
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    return ort.InferenceSession(str(_DATA / "grocery_mobile.onnx"), sess_options=options, providers=["CPUExecutionProvider"])


def _unit(values: np.ndarray) -> np.ndarray:
    return values / np.maximum(np.linalg.norm(values, axis=-1, keepdims=True), 1e-6)


def descriptor(pixels: np.ndarray) -> np.ndarray:
    """Pool texture and regional color separately so shape alone cannot identify a drink."""
    import cv2

    cv2.setNumThreads(1)
    h, w = pixels.shape[:2]
    scale = _SIDE / max(h, w)
    width, height = max(1, round(w * scale)), max(1, round(h * scale))
    frame = np.full((_SIDE, _SIDE, 3), 255, np.uint8)
    x, y = (_SIDE - width) // 2, (_SIDE - height) // 2
    # Use the integer 2x area kernel before the final fractional resample.
    # This keeps fine label patterns from aliasing into the texture descriptor.
    while max(pixels.shape[:2]) >= 4 * _SIDE and min(pixels.shape[:2]) >= 2:
        pixels = cv2.resize(pixels, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    frame[y:y + height, x:x + width] = cv2.resize(pixels, (width, height), interpolation=cv2.INTER_AREA)
    tensor = np.ascontiguousarray(frame.transpose(2, 0, 1)[None], dtype=np.float32)
    texture = _encoder().run(None, {"pixels": tensor - 128})[0].ravel()

    hue, sat, value = cv2.split(cv2.cvtColor(frame, cv2.COLOR_RGB2HSV))
    chromatic = (hue.astype(np.int32) + 7) // 15 % 12 + 12 * (sat > 105)
    bins = np.where((sat < 31) | (value < 38), 24 + value // 32, chromatic)
    bins += 32 * (np.arange(_SIDE, dtype=np.int32)[:, None] * 3 // _SIDE)
    colors = np.sqrt(np.bincount(bins.ravel(), minlength=96).astype(np.float32))
    return np.concatenate((texture, colors))


def normalized(raw: np.ndarray, center: np.ndarray) -> np.ndarray:
    texture = _unit(raw[..., :256] - center)
    color = _unit(raw[..., 256:])
    return _unit(np.concatenate((texture, 0.55 * color), axis=-1))


@lru_cache(maxsize=1)
def _catalog():
    with np.load(_DATA / "grocery_fast.npz", allow_pickle=False) as data:
        rows = data["vectors"].astype(np.float32)
        center = rows[:, :256].mean(axis=0)
        return data["names"], data["printed"], center, normalized(rows, center)


def recognize(image: Image.Image) -> Match | None:
    if image.mode != "RGB" or min(image.size) < _SIDE or max(image.size) > 5 * min(image.size):
        return None
    names, printed, center, bank = _catalog()
    features = normalized(descriptor(np.asarray(image)), center)
    scores = np.einsum("ij,j->i", bank, features)
    top = int(scores.argmax())
    similarity = float(scores[top])
    margin = similarity - scores[names != names[top]].max(initial=0)
    # Require a near match and a clear lead over every other class. These
    # are cosine similarities, not calibrated probabilities.
    if not (similarity >= .80 and margin >= .14):
        return None
    return Match(str(names[top]), min(.99, similarity), bool(printed[top]))
