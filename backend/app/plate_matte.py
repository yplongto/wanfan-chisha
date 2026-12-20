"""Low-cost proposal for a single centered dish. Ambiguous scenes defer to U²-Net."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image


@lru_cache(maxsize=1)
def _session():
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = options.enable_mem_pattern = False
    path = Path(__file__).parent / "data" / "plate_matte.onnx"
    return ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])


def _reliable(mask: np.ndarray) -> bool:
    if mask.shape != (80, 80) or not np.isfinite(mask).all() or mask.min() < 0 or mask.max() > 1:
        return False
    # Reject washed-out predictions even if they happen to cover the center.
    return bool(.15 < np.mean(mask > .45) < .9 and np.mean(mask[26:54, 26:54] > .72) > .76
                and np.mean(mask * (1 - mask)) < .06)


def _plate_rim(cv2, gray, mask):
    """Repair scalloped edges only when the image supports an almost complete ellipse."""
    solid = (mask > .45).astype(np.uint8)
    outlines, _ = cv2.findContours(solid, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not outlines:
        return None
    contour = max(outlines, key=cv2.contourArea)
    if len(contour) < 40:
        return None
    ellipse = cv2.fitEllipse(contour)
    small, large = sorted(ellipse[1])
    if small < .7 * large or small < min(gray.shape) * .42 or large > max(gray.shape) * 1.12:
        return None
    oval = cv2.ellipse(np.zeros_like(solid), ellipse, 1, -1)
    if (oval & solid).sum() < .94 * (oval | solid).sum():
        return None
    # Fit against the actual rim, not the low-resolution network boundary.
    outline = cv2.morphologyEx(oval, cv2.MORPH_GRADIENT, None)
    contrast = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, None, iterations=2)
    near = cv2.dilate((contrast > 28).astype(np.uint8), None, iterations=max(2, round(small / 80)))
    edge = outline > 0
    if not edge.any() or near[edge].mean() < .91:
        return None
    return cv2.ellipse(np.zeros_like(solid), ellipse, 255, -1, cv2.LINE_AA)


def predict(rgb: Image.Image) -> Image.Image | None:
    import cv2

    cv2.setNumThreads(1)
    if min(rgb.size) < 96 or max(rgb.size) > min(rgb.size) * 2:
        return None
    small = cv2.resize(np.asarray(rgb), (80, 80), interpolation=cv2.INTER_AREA)
    if np.ptp(small) < 24 or np.max(small.std(axis=(0, 1))) < 10:
        return None
    x = np.empty((1, 5, 80, 80), np.float32)
    x[0, :3] = small.transpose(2, 0, 1).astype(np.float32) / 128 - 1
    u = np.abs(np.arange(80, dtype=np.float32) / 39.5 - 1)
    x[0, 3], x[0, 4] = u, u[:, None]
    mask = _session().run(["alpha"], {"image": x})[0][0, 0]
    if not _reliable(mask):
        return None
    # Smooth the low-resolution output in source coordinates, then snap
    # the opacity transition towards luminance edges using a guided filter.
    height, width = rgb.height, rgb.width
    gray = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2GRAY)
    y = gray.astype(np.float32) / 255
    alpha = cv2.resize(mask, (width, height), interpolation=cv2.INTER_LINEAR)
    kernel = max(5, round(min(height, width) / 80) * 2 + 1)

    def mean(v):
        return cv2.blur(v, (kernel, kernel))

    lum, fg = mean(y), mean(alpha)
    a = (mean(y * alpha) - lum * fg) / (mean(y * y) - lum * lum + .003)
    guided = mean(a) * y + mean(fg - a * lum)
    rim = _plate_rim(cv2, gray, guided)
    if rim is not None:
        return Image.fromarray(rim)
    z = np.clip((guided - .25) / .4, 0, 1)
    return Image.fromarray(np.rint(255 * z**2 * (3 - 2 * z)).astype(np.uint8))
