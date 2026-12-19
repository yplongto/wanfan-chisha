"""Conservative retrieval for a single plated meal using the phone's reference set."""

from __future__ import annotations

import base64
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image


@lru_cache(maxsize=1)
def _catalog():
    data = json.loads((Path(__file__).parent / "data" / "dish_prototypes.json").read_bytes())
    rows = data["rows"]
    entries = np.frombuffer(base64.b64decode(data["data"]), dtype=np.uint8)
    bank = np.zeros((len(rows), 192), dtype=np.float32)
    start = 0
    for i, (_, _, _, end) in enumerate(rows):
        bank[i, entries[start:end:2]] = entries[start + 1:end:2]
        start = end
    patterns = np.frombuffer(base64.b64decode(data["pattern"]), dtype=np.int8).reshape(len(rows), 36)
    return rows, bank / (6 * 255), patterns.astype(np.float32) / 127


def _rank(rgb, portion):
    # Same six histograms and 6x6 lightness pattern as vision/quick.js.
    rows, bank, patterns = _catalog()
    h, w = rgb.shape[:2]
    side = min(w, h) * portion
    x = ((np.arange(32) + .5) * side / 32 + (w - side) / 2).astype(int)
    y = ((np.arange(42) + .5) * side / 42 + (h - side) / 2).astype(int)
    pixels = rgb[y[:, None], x].astype(np.float32)
    r, g, b = pixels.transpose(2, 0, 1)
    if np.count_nonzero(np.abs(np.diff(g)) > 22) < 12:
        return None
    high = pixels.max(axis=2)
    spread = high - pixels.min(axis=2)
    den = np.maximum(1, spread)
    hue = np.where(high == r, (g - b) / den, np.where(high == g, 2 + (b - r) / den, 4 + (r - g) / den))
    color = np.floor(2 * hue + .5).astype(int) % 12 + 12 * (spread < high * .45)
    color = np.where((high < 46) | (spread < np.maximum(17, high * .13)), 24 + high.astype(int) // 32, color)
    groups = np.arange(32) * 3 // 32 + 3 * (np.arange(42)[:, None] // 21)
    hist = np.bincount((color + 32 * groups).ravel(), minlength=192).reshape(6, 32)
    vector = np.sqrt(hist / hist.sum(axis=1, keepdims=True)).astype(np.float32).ravel()
    scores = np.einsum("ij,j->i", bank, vector)
    first, second = np.argsort(-scores)[:2]
    cells = np.arange(32) * 6 // 32 + 6 * (np.arange(42)[:, None] // 7)
    light = np.bincount(cells.ravel(), weights=(r + 2 * g + b).ravel()) / np.bincount(cells.ravel())
    light -= light.mean()
    similarity = float(patterns[first] @ light / max(np.linalg.norm(light), 1e-6))
    return rows[first], float(scores[first]), float(scores[first] - scores[second]), similarity


def recognize(image: Image.Image, *, sticker: bool = False) -> tuple[str, list[str]] | None:
    if min(image.size) < 96 or max(image.size) > 2 * min(image.size):
        return None
    thumb = image.copy()
    thumb.thumbnail((160, 160), Image.Resampling.BILINEAR)
    rgb = np.asarray(thumb)
    match = _rank(rgb, .80)
    if not match:
        return None
    row, score, margin, alignment = match
    if score < .94:
        # A known but unlabelled dish should not spawn unrelated ingredients.
        if not row[1] and score >= .91 and margin >= .045:
            return row[0], []
        return None
    if score >= .989 and alignment >= .97 and margin > .006:
        return row[0], row[1] or []
    if margin < .03 or alignment < .88:
        return None
    if margin < .07:
        # Tight alpha bounds have already removed the margins. Verify
        # slightly farther out to retain the edge of the plated subject.
        closer = _rank(rgb, .86 if sticker else .75)
        if not closer or closer[0][0] != row[0] or closer[1] < .93 or closer[2] < .025:
            return None
    return row[0], row[1] or []
