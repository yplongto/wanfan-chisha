from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter

from app.cutout_polish import true_openings
from app.fast_matte import has_label_print


# Discard weak resize halos without binarizing the antialiased edge.
_LEVELS = [max(0, min(255, round((value - 16) * 255 / 223))) for value in range(256)]
# The model already softens fine detail. Leave intermediate opacity alone
# and taper in subpixel smoothing towards hard black and white transitions.
_SMOOTHING = [max(0, 255 - 4 * min(value, 255 - value)) for value in range(256)]


def _repair_islands(alpha: Image.Image, radius: int) -> Image.Image:
    # Only change pixels enclosed by a completely empty or solid square rim.
    # A stem or an open slot crossing any side prevents the edit. Padding is
    # transparent so a notch at the edge of the photo cannot become a hole.
    r = radius
    padded = alpha.crop((-r, -r, alpha.width + r, alpha.height + r))
    rows = np.asarray(padded.filter(ImageFilter.BoxBlur((r, 0))))
    cols = np.asarray(padded.filter(ImageFilter.BoxBlur((0, r))))
    sides = rows[:-2 * r, r:-r], rows[2 * r:, r:-r], cols[r:-r, :-2 * r], cols[r:-r, 2 * r:]
    pixels = np.array(alpha)
    for value in (0, 255):
        enclosed = sides[0] == value
        for side in sides[1:]:
            enclosed &= side == value
        # Expand each qualifying center to the whole interior, so a repair
        # cannot leave a hollow outline of the original speck.
        centers = Image.fromarray(enclosed.view(np.uint8) * 255)
        inside = centers.filter(ImageFilter.BoxBlur(r - 1))
        pixels[np.asarray(inside) > 0] = value
    return Image.fromarray(pixels)


def _trim_fringe(rgb: Image.Image, matte: Image.Image, reach: int) -> Image.Image:
    # Compare both sides of an uncertain edge in the original photo. Require
    # a definite color change across it, including on nonuniform backgrounds.
    colors = np.asarray(rgb)
    alpha = np.asarray(matte)
    result = alpha.copy()
    for axis in (0, 1):
        for direction in (1, -1):
            line = alpha.swapaxes(0, axis)[::direction]
            pixels = colors.swapaxes(0, axis)[::direction]
            target = result.swapaxes(0, axis)[::direction]
            edge = line[reach:-reach]
            # The far side of a broad transition can already be foreground
            # without being fully opaque. Requiring 255 leaves detached halos.
            rows, cols = np.nonzero((line[:-2 * reach] < 16) & (line[2 * reach:] > 128) & (edge > 0) & (edge < 224))
            if not rows.size:
                continue
            bg = pixels[rows, cols].astype(np.int16)
            fg = pixels[rows + 2 * reach, cols]
            sample = pixels[rows + reach, cols]
            matches = np.abs(sample - bg).max(axis=1) <= 18
            contrast = np.abs(fg - bg).max(axis=1) >= 48
            trim = matches & contrast
            target[rows[trim] + reach, cols[trim]] = 0
    return Image.fromarray(result)


def refine_mask(rgb: Image.Image, alpha: Image.Image) -> Image.Image:
    """Refine a generated ingredient matte without changing either input or adding a stroke."""
    if rgb.size != alpha.size:
        raise ValueError("RGB and alpha sizes must match")
    if alpha.mode != "L":
        alpha = alpha.convert("L")
    if min(alpha.size) < 8:
        return alpha.copy()
    low, high = alpha.getextrema()
    if low == high:
        return alpha.copy()
    if rgb.mode != "RGB":
        rgb = rgb.convert("RGB")

    # Keep the expansion kernel at most 19x19 so one nonzero center still
    # rounds to visible coverage in an 8-bit box average.
    radius = min(10, max(3, round(min(alpha.size) / 90)))
    cleaned = _repair_islands(alpha.point(_LEVELS), radius)
    if np.any((np.asarray(alpha) < 96) & (np.asarray(cleaned) == 255)):
        try:
            holes = true_openings(np.asarray(alpha), rgb)
        except ImportError:
            pass  # Pillow-only fallback
        else:
            cleaned.paste(alpha, mask=Image.fromarray(holes))
    smoothed = Image.composite(cleaned.filter(ImageFilter.BoxBlur(0.18)), cleaned, cleaned.point(_SMOOTHING))
    return _trim_fringe(rgb, smoothed, max(8, 2 * radius)).point(_LEVELS)


def restore_package(rgb: Image.Image, alpha: Image.Image) -> Image.Image:
    """Recover colorful foreground around a label on a neutral counter."""
    try:
        import cv2
    except ImportError:
        return alpha
    cv2.setNumThreads(1)
    thumb = rgb.copy()
    thumb.thumbnail((320, 320), Image.Resampling.BILINEAR)
    if min(thumb.size) < 64:
        return alpha
    hsv = cv2.cvtColor(np.asarray(thumb), cv2.COLOR_RGB2HSV)
    color = (hsv[:, :, 1] > 38) & (hsv[:, :, 2] > 44)
    neutral = ~color & (hsv[:, :, 2] > 135)
    rim = np.concatenate([neutral[0], neutral[-1], neutral[:, 0], neutral[:, -1]])
    mask = np.asarray(alpha.resize(thumb.size)) > 128
    if rim.mean() < .50 or (color & ~mask).mean() < .15:
        return alpha

    # Require a large connected region enclosing most of the detected label.
    # Don't promote a separate brightly colored object in the background.
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13))
    merged = cv2.morphologyEx((mask | color).astype(np.uint8), cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(merged, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return alpha
    outline = max(contours, key=cv2.contourArea)
    fill = cv2.drawContours(np.zeros_like(merged), [outline], -1, 255, cv2.FILLED)
    added = (fill > 0) & ~mask
    if not .12 < added.mean() < .65 or (fill > 0).mean() > .94 or (mask & (fill == 0)).mean() > .02:
        return alpha
    if (added & color).sum() < .65 * added.sum():
        return alpha
    restored = Image.fromarray(fill).resize(rgb.size, Image.Resampling.BILINEAR)
    restored.paste(alpha, mask=Image.fromarray(true_openings(np.asarray(alpha), rgb)))
    return restored


def closeup_mask(rgb: Image.Image, *, familiar: bool = False) -> Image.Image | None:
    """Extract a close-up with a light neutral rim, even when corners are occupied."""
    import cv2

    cv2.setNumThreads(1)
    if min(rgb.size) < 48:
        return None
    y, cr, cb = cv2.split(cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2YCrCb))

    def rim(plane):
        return np.concatenate((plane[0], plane[-1], plane[:, 0], plane[:, -1]))

    # A bright surface can be partially shaded, or interrupted by an edge
    # of the product. Estimate its level from the brighter part of the rim.
    border = rim(y)
    light = int(np.percentile(border, 72))
    if light < 150 or np.mean(border >= light - 27) < .62:
        return None
    chroma = cv2.max(cv2.absdiff(cr, 128), cv2.absdiff(cb, 128))
    if np.mean(rim(chroma) < 20) < .72:
        return None
    distance = cv2.max(cv2.subtract(light, y), cv2.add(chroma, chroma))
    rim_noise = int(np.percentile(rim(distance), 65))
    threshold = max(36, rim_noise + 13)
    if threshold > 55:
        return None
    if familiar and rim_noise < 14:
        # A light bottle on a bright table can lose its entire body.
        # Lower the threshold only for a low-noise border with a small core.
        if cv2.countNonZero(cv2.compare(distance, threshold, cv2.CMP_GT)) < .15 * y.size:
            threshold = max(20, rim_noise + 9)
    core = cv2.compare(distance, threshold, cv2.CMP_GT)
    joined = cv2.morphologyEx(core, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    joined = cv2.morphologyEx(joined, cv2.MORPH_OPEN, None)
    contours, _ = cv2.findContours(joined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours or len(contours) > 512:
        return None
    outlines = [c for c in contours if cv2.contourArea(c) > y.size * .014]
    if not 1 <= len(outlines) <= 6:
        return None
    solid = cv2.drawContours(np.zeros_like(core), outlines, -1, 255, cv2.FILLED)
    occupied = cv2.countNonZero(solid) / solid.size
    if not .12 < occupied < .966:
        return None

    # Don't cut through broad, soft shadows or low-contrast white packaging.
    edge = cv2.subtract(solid, cv2.erode(solid, None))
    gradient = cv2.morphologyEx(distance, cv2.MORPH_GRADIENT, None, iterations=2)
    strong = cv2.compare(gradient, 20, cv2.CMP_GT)
    support = cv2.countNonZero(cv2.bitwise_and(strong, edge)) / max(1, cv2.countNonZero(edge))
    if support < (.65 if familiar else .85):
        return None
    # A centered, tall bottle often touches both sides of a close crop.
    # Only relax the rim check when the edge is almost entirely supported.
    narrow = rgb.height > 1.8 * rgb.width and support >= .93 and len(outlines) == 1
    if not familiar and (len(outlines) > 2 or occupied < .18 or occupied > .9 or (not narrow and np.mean(rim(solid) > 0) > .08)):
        return None
    if support < .8:
        # Neutral shadows around brightly colored produce can mimic the
        # outline of a tray. Keep adjacent white labels and dark print.
        color = cv2.compare(chroma, 16, cv2.CMP_GT)
        if cv2.countNonZero(cv2.bitwise_and(color, solid)) < .18 * cv2.countNonZero(solid):
            return None
        color |= cv2.compare(y, max(180, light - 4), cv2.CMP_GT)
        color |= cv2.compare(y, light * .32, cv2.CMP_LT)
        color = cv2.morphologyEx(color, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
        joined = cv2.morphologyEx(color & solid, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
        vivid, _ = cv2.findContours(joined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        keep = [c for c in vivid if cv2.contourArea(c) > y.size * .005]
        if not 1 <= len(keep) <= 5:
            return None
        cleaned = cv2.drawContours(np.zeros_like(core), keep, -1, 255, cv2.FILLED)
        if cv2.countNonZero(cleaned) < .4 * cv2.countNonZero(solid):
            return None
        solid = cleaned
    # Preserve genuine handle openings without punching holes through a
    # printed paper label. A near-uniform enclosed patch must match the rim.
    holes, _ = cv2.findContours(cv2.subtract(solid, core), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for hole in holes:
        area = cv2.contourArea(hole)
        x, top, width, height = cv2.boundingRect(hole)
        if width * height < 16 or area > .35 * occupied * y.size:
            continue
        if area > .12 * occupied * y.size and area > .9 * width * height:
            continue
        section = np.s_[top:top + height, x:x + width]
        inside = cv2.drawContours(np.zeros((height, width), np.uint8), [hole], 0, 255, cv2.FILLED, offset=(-x, -top))
        if has_label_print(cv2, y[section], inside):
            continue
        inside &= cv2.bitwise_not(core[section])
        if cv2.mean(cv2.absdiff(y[section], light), mask=inside)[0] < 7 and cv2.mean(chroma[section], mask=inside)[0] < 12:
            cv2.subtract(solid[section], inside, dst=solid[section])
    return Image.fromarray(cv2.GaussianBlur(solid, (5, 5), .9))
