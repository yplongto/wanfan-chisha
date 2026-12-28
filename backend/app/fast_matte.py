"""Conservative foreground extraction for products on a neutral surface."""

from __future__ import annotations

import numpy as np
from PIL import Image


def _rim(plane: np.ndarray) -> np.ndarray:
    return np.concatenate((plane[0], plane[-1], plane[:, 0], plane[:, -1]))


def _foreground(cv2, pixels: np.ndarray) -> tuple[np.ndarray, np.ndarray, int, np.ndarray] | None:
    # Let brightness vary across the table, but require consistent chroma on
    # all four sides. A single RGB threshold confuses shading with the object.
    y, cr, cb = cv2.split(cv2.cvtColor(pixels, cv2.COLOR_RGB2YCrCb))
    h, w = y.shape
    red, blue = (int(np.median(_rim(channel))) for channel in (cr, cb))
    if max(abs(red - 128), abs(blue - 128)) > 24:
        return None

    side = min(h, w) // 20
    corners = np.array([[np.median(row[:, :side]), np.median(row[:, -side:])] for row in (y[:side], y[-side:])])
    # Interpolate a small grid first. Resizing 2x2 directly would extend
    # the corner samples as constants over the outer quarters of the image.
    top, bottom = np.linspace(corners[:, 0], corners[:, 1], 24).T
    table = cv2.resize(np.linspace(top, bottom, 24).round().astype(np.uint8), (w, h))
    chroma = cv2.max(cv2.absdiff(cr, red), cv2.absdiff(cb, blue))
    distance = cv2.max(cv2.absdiff(y, table), cv2.add(chroma, chroma))
    noise = int(np.percentile(_rim(distance), 90))
    if noise > 22:
        return None
    threshold = max(12, round(noise * 1.6 + 3))
    foreground = cv2.compare(distance, threshold, cv2.CMP_GT)
    if not 0.015 < cv2.countNonZero(foreground) / foreground.size < 0.88:
        return None

    # A cast shadow darkens the table with little chroma change. Suppress
    # smooth darkening, keeping sharp boundaries of neutral packaging.
    shadow = cv2.inRange(cv2.subtract(table, y), 10, 48)
    shadow &= cv2.compare(chroma, max(9, noise // 2 + 3), cv2.CMP_LE)
    detail = cv2.morphologyEx(distance, cv2.MORPH_GRADIENT, None)
    shadow &= cv2.compare(detail, max(15, threshold - 2), cv2.CMP_LT)
    foreground = cv2.subtract(foreground, shadow)
    # Three occupied pixels in a 3x3 window suffice for a diagonal stem.
    foreground &= cv2.compare(cv2.blur(foreground, (3, 3)), 56, cv2.CMP_GT)
    return foreground, distance, threshold, y


def has_label_print(cv2, luminance: np.ndarray, filled: np.ndarray) -> bool:
    """Look for dark strokes against light paper, excluding the opening's own rim."""
    if min(filled.shape) < 7:
        return False
    inside = cv2.erode(filled, None, iterations=2, borderType=cv2.BORDER_CONSTANT, borderValue=0)
    area = cv2.countNonZero(inside)
    if area < 16 or cv2.mean(luminance, mask=inside)[0] < 150:
        return False
    # Closing bridges narrow print but not a broad dark object seen through film.
    light = cv2.morphologyEx(luminance, cv2.MORPH_CLOSE, None, iterations=3)
    ink = (inside != 0) & (luminance < 145) & (light >= 175) & (cv2.subtract(light, luminance) >= 75)
    return np.count_nonzero(ink) >= max(8, area * .002)


def _silhouette(cv2, foreground: np.ndarray, distance: np.ndarray, threshold: int, luminance: np.ndarray) -> np.ndarray | None:
    # Close pinholes and short breaks in thin transparent packaging. Keep
    # the original resolution throughout so a one-pixel stem stays attached.
    closed = cv2.morphologyEx(foreground, cv2.MORPH_CLOSE, None)
    outlines, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not outlines or len(outlines) > 256:
        return None
    areas = [cv2.contourArea(c) for c in outlines]
    largest = max(areas)
    if largest < foreground.size * 0.02:
        return None
    minimum = max(foreground.size * 0.001, largest * 0.01)
    keep = [c for c, area in zip(outlines, areas) if area >= minimum]
    if len(keep) > 8:
        return None
    if len(keep) > 1:
        # Distant components can be unrelated objects on the counter.
        x, y, w, h = cv2.boundingRect(outlines[areas.index(largest)])
        for contour in keep:
            left, top, width, height = cv2.boundingRect(contour)
            gap = max(left - x - w, x - left - width, top - y - h, y - top - height)
            if gap > 0.15 * min(foreground.shape):
                return None
    solid = cv2.drawContours(np.zeros_like(closed), keep, -1, 255, cv2.FILLED)
    if np.count_nonzero(_rim(solid)) > 0.04 * sum(solid.shape):
        return None

    # A handle may itself be surrounded by clear film. Keep nested regions
    # separate so adjusting the film cannot fill the handle or fade its contents.
    # Compare with the original candidates to recover narrow open slots
    # temporarily bridged when closing gaps in the outside contour.
    voids = cv2.subtract(solid, foreground)
    holes, hierarchy = cv2.findContours(voids, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if len(holes) > 512:
        return None
    labels = []
    for index, contour in enumerate(holes):
        if hierarchy[0, index, 3] != -1:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if w * h < 16:
            continue
        area = cv2.contourArea(contour)
        region = np.s_[y:y + h, x:x + w]
        hole = np.zeros((h, w), np.uint8)
        # Inspect the filled outline before subtracting child contours (the ink).
        cv2.drawContours(hole, [contour], 0, 255, cv2.FILLED, offset=(-x, -y))
        if has_label_print(cv2, luminance[region], hole):
            labels.append(contour)
            continue
        hole.fill(0)
        cv2.drawContours(hole, holes, index, 255, cv2.FILLED, hierarchy=hierarchy, maxLevel=1, offset=(-x, -y))
        difference = cv2.mean(distance[region], mask=hole)[0]
        if area > 0.4 * largest and cv2.countNonZero(hole) < 0.85 * area and difference < threshold:
            film = cv2.convertScaleAbs(distance[region], alpha=128 / threshold, beta=32)
            cv2.copyTo(film, hole, solid[region])
            continue
        # A large rectangular panel can be a printed label on a white
        # table. Shape alone must not close a small rectangular handle.
        width, height = cv2.minAreaRect(contour)[1]
        if (area > .12 * largest and area > .96 * width * height
                and min(width, height) > .4 * max(width, height)):
            continue
        if difference < threshold * 0.6:
            cv2.subtract(solid[region], hole, dst=solid[region])
    # CCOMP can return the white counters inside printed digits as separate voids.
    for contour in labels:
        cv2.drawContours(solid, [contour], 0, 255, cv2.FILLED)
    return solid


def fast_matte(rgb: Image.Image) -> Image.Image | None:
    """Return a same-size L matte, or defer ambiguous photos to the model."""
    if min(rgb.size) < 48:
        return None
    try:
        import cv2
    except ImportError:
        return None

    cv2.setNumThreads(1)
    estimate = _foreground(cv2, np.asarray(rgb if rgb.mode == "RGB" else rgb.convert("RGB")))
    if estimate is None:
        return None
    foreground, distance, threshold, luminance = estimate
    solid = _silhouette(cv2, foreground, distance, threshold, luminance)
    if solid is None:
        return None
    area = cv2.countNonZero(solid)
    if not 0.035 < area / solid.size < 0.88:
        return None
    strong = cv2.compare(distance, max(26, threshold + 10), cv2.CMP_GT)
    if cv2.countNonZero(cv2.bitwise_and(strong, solid)) < 0.15 * area:
        return None

    # Smooth shadows can be far from the estimated table color but have no
    # sharp edge. Require local support along the proposed silhouette.
    low = cv2.erode(distance, None, iterations=2)
    contrast = cv2.subtract(cv2.dilate(distance, None, iterations=2), low)
    silhouette = cv2.compare(solid, 0, cv2.CMP_GT)
    edge = cv2.subtract(silhouette, cv2.erode(silhouette, None, iterations=2))
    supported = cv2.compare(contrast, max(15, threshold), cv2.CMP_GT)
    if cv2.countNonZero(cv2.bitwise_and(edge, supported)) < 0.75 * cv2.countNonZero(edge):
        return None

    # Estimate subpixel coverage from local background/foreground colors.
    # Only change the inner edge, never promote detached background pixels.
    coverage = cv2.divide(cv2.subtract(distance, low), contrast, scale=255)
    cv2.copyTo(coverage, cv2.bitwise_and(edge, supported), solid)
    alpha = cv2.GaussianBlur(solid, (3, 3), 0.5)
    if cv2.countNonZero(cv2.compare(alpha, 128, cv2.CMP_GT)) < 0.03 * alpha.size:
        return None
    return Image.fromarray(alpha)
