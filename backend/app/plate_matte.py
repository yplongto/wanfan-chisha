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
    # Fit the plate, excluding slender protrusions from the fit only.
    radius = min(7, max(2, round(min(gray.shape) * .018)))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))
    plate = cv2.morphologyEx(solid, cv2.MORPH_OPEN, kernel)
    outlines, _ = cv2.findContours(plate, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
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
    rim = cv2.ellipse(np.zeros_like(solid), ellipse, 255, -1, cv2.LINE_AA)
    original = np.rint(np.clip(mask, 0, 1) * 255).astype(np.uint8)
    # Repair just the rim. Preserve interior holes and confident extensions
    # attached to the plate, without admitting a separate object nearby.
    interior = cv2.erode(oval, kernel) > 0
    rim[interior] = original[interior]
    _, labels = cv2.connectedComponents(solid, connectivity=8)
    main = np.bincount(labels[interior & (solid > 0)]).argmax()
    return np.maximum(rim, np.where((labels == main) & (mask >= .65), original, 0))


def predict(rgb: Image.Image) -> Image.Image | None:
    import cv2

    cv2.setNumThreads(1)
    if min(rgb.size) < 96 or max(rgb.size) > min(rgb.size) * 2:
        return None
    pixels = np.asarray(rgb)
    small = cv2.resize(pixels, (80, 80), interpolation=cv2.INTER_AREA)
    if np.ptp(small) < 24 or np.max(small.std(axis=(0, 1))) < 10:
        return None
    x = np.empty((1, 5, 80, 80), np.float32)
    x[0, :3] = small.transpose(2, 0, 1).astype(np.float32) / 128 - 1
    u = np.abs(np.arange(80, dtype=np.float32) / 39.5 - 1)
    x[0, 3], x[0, 4] = u, u[:, None]
    mask = _session().run(["alpha"], {"image": x})[0][0, 0]
    if not _reliable(mask):
        return None
    # Estimate the local linear model and check the rim on a bounded grid.
    # Apply the upsampled coefficients to source luminance for crisp edges.
    scale = min(1., 360 / max(rgb.size))
    width, height = round(rgb.width * scale), round(rgb.height * scale)
    source = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    gray = cv2.resize(source, (width, height), interpolation=cv2.INTER_AREA) if scale < 1 else source
    y = gray.astype(np.float32) / 255
    alpha = cv2.resize(mask, (width, height), interpolation=cv2.INTER_LINEAR)
    kernel = max(5, round(min(height, width) / 80) * 2 + 1)

    def mean(v):
        return cv2.blur(v, (kernel, kernel))

    lum, fg = mean(y), mean(alpha)
    a = (mean(y * alpha) - lum * fg) / (mean(y * y) - lum * lum + .003)
    slope, offset = mean(a), mean(fg - a * lum)
    guided = slope * y + offset
    rim = _plate_rim(cv2, gray, guided)
    if rim is not None:
        if scale < 1:
            rim = cv2.resize(rim, rgb.size, interpolation=cv2.INTER_LINEAR)
        return Image.fromarray(rim)
    if scale < 1:
        guided = cv2.resize(slope, rgb.size, interpolation=cv2.INTER_LINEAR)
        cv2.multiply(guided, source, dst=guided, scale=1 / 255, dtype=cv2.CV_32F)
        guided += cv2.resize(offset, rgb.size, interpolation=cv2.INTER_LINEAR)
    guided -= .25
    guided /= .4
    z = np.clip(guided, 0, 1, out=guided)
    return Image.fromarray(np.rint(255 * z**2 * (3 - 2 * z)).astype(np.uint8))
