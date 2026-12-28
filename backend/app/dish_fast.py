"""Fast end-to-end fine-tuned multi-task Cloud FoodNet (RepViT-M0.9 @ 224x224).

Single CPU ONNX pass (~11 ms Mac 3-thread / ~25 ms Linux 1-thread) produces:
  - Unified logits across all supervised Chinese dishes (no two-tier gate)
  - 512-d L2-normalized embedding distilled to MobileCLIP2-S0 CLIP space
  - 56/112/224 px semantic foreground dish/plate segmentation mask
"""
from __future__ import annotations

import ctypes
import gc
import logging
import os
import sys
from dataclasses import dataclass
from functools import lru_cache, wraps
from pathlib import Path
from zipfile import BadZipFile

import numpy as np
from PIL import Image

_LOG = logging.getLogger(__name__)
_DATA_DIR = Path(__file__).resolve().parent / "data"
_MALLOC_TRIM = getattr(ctypes.CDLL(None), "malloc_trim", None) if sys.platform == "linux" else None


def _trim_heap() -> None:
    if _MALLOC_TRIM is not None:
        _MALLOC_TRIM(ctypes.c_size_t(0))


@dataclass(frozen=True)
class FastPrediction:
    names: list[str]
    logits: np.ndarray        # [C] float32
    clip_emb: np.ndarray      # [512] float32 unit-norm
    alpha: np.ndarray         # square FPN output, float32 in [0, 1]
    centers: np.ndarray | None
    limits: np.ndarray | None
    global_center: np.ndarray | None


def _cache_available(load):
    """Keep successful loads until eviction. A missing dependency can recover on the next call."""
    class Unavailable(Exception):
        pass

    @lru_cache(maxsize=1)
    def cached():
        value = load()
        if value is None:
            raise Unavailable
        return value

    @wraps(load)
    def lookup():
        try:
            return cached()
        except Unavailable:
            return None

    lookup.cache_clear = cached.cache_clear
    lookup.cache_info = cached.cache_info
    return lookup


@_cache_available
def _meta():
    path = _DATA_DIR / "dish_fast_meta.npz"
    if not path.is_file():
        return None
    try:
        with np.load(path, allow_pickle=False) as d:
            names = d["names"].tolist()
            centers = d["centers"].astype(np.float32) if "centers" in d else None
            limits = d["limits"].astype(np.float32) if "limits" in d else None
            global_center = d["global_center"].astype(np.float32) if "global_center" in d else None
        if (not isinstance(names, list) or len(names) < 3
                or not all(isinstance(name, str) and name for name in names)
                or len(set(names)) != len(names)):
            return None
        if centers is not None and (centers.shape != (len(names), 512) or not np.isfinite(centers).all()):
            centers = None
        if limits is not None and (limits.shape != (3, len(names)) or not np.isfinite(limits).all()):
            limits = None
        if global_center is not None and (global_center.shape != (512,) or not np.isfinite(global_center).all()):
            global_center = None
        return names, centers, limits, global_center
    except (OSError, ValueError, KeyError, EOFError, BadZipFile):
        return None


@_cache_available
def _session():
    path = _DATA_DIR / "dish_fast.onnx"
    if not path.is_file() or _meta() is None:
        return None
    try:
        import onnxruntime as ort

        options = ort.SessionOptions()
        threads = os.getenv("VISION_CPU_THREADS", "3" if sys.platform == "darwin" else "1")
        options.intra_op_num_threads = min(int(threads), os.cpu_count() or 1) if threads in {"1", "2", "3", "4"} else 1
        if options.intra_op_num_threads > 1:
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.enable_mem_pattern = False
        options.enable_cpu_mem_arena = False
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
        return ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
    except Exception as error:
        _LOG.warning("Fast food backbone unavailable (%s)", type(error).__name__)
        return None
    finally:
        _trim_heap()


def release() -> bool:
    clear = getattr(_session, "cache_clear", None)
    info = getattr(_session, "cache_info", None)
    if clear is None or (info is not None and not info().currsize):
        return False
    clear()
    gc.collect(0)
    _trim_heap()
    return True


def available() -> bool:
    return _session() is not None and _meta() is not None


def predict(rgb: Image.Image) -> FastPrediction | None:
    sess = _session()
    meta = _meta()
    if sess is None or meta is None or min(rgb.size) < 48:
        return None
    if rgb.mode != "RGB":
        rgb = rgb.convert("RGB")
    try:
        import cv2

        cv2.setNumThreads(1)
        arr = np.asarray(rgb)
        long_side = max(rgb.size)
        if long_side > 448:
            # Use OpenCV's integer 2x area reduction for typical 960px uploads.
            scale = 0.5 if 768 <= long_side <= 960 else 448 / long_side
            arr = cv2.resize(arr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        resized = cv2.resize(arr, (224, 224), interpolation=cv2.INTER_AREA if long_side > 224 else cv2.INTER_LINEAR)
    except Exception:
        resized = np.asarray(rgb.resize((224, 224), Image.Resampling.BILINEAR))
    x = np.ascontiguousarray(resized.transpose(2, 0, 1)[None], dtype=np.float32) * (1.0 / 255.0)
    try:
        logits, clip_emb, alpha = sess.run(["logits", "clip_emb", "alpha"], {"image": x})
    finally:
        _trim_heap()
    logits = logits[0].astype(np.float32)
    clip_emb = clip_emb[0].astype(np.float32)
    # FPN exports may retain or squeeze the singleton channel dimension.
    if alpha.ndim < 2 or alpha.shape[:-2] not in ((), (1,), (1, 1)):
        return None
    alpha = alpha.reshape(alpha.shape[-2:]).astype(np.float32)
    if not (np.isfinite(logits).all() and np.isfinite(clip_emb).all()):
        return None
    norm = float(np.linalg.norm(clip_emb))
    if norm > 1e-6:
        clip_emb = clip_emb / norm
    names, centers, limits, global_center = meta
    if len(logits) != len(names):
        return None
    return FastPrediction(names=names, logits=logits, clip_emb=clip_emb, alpha=alpha,
                          centers=centers, limits=limits, global_center=global_center)


def _valid_mask(mask: np.ndarray) -> bool:
    if mask.ndim != 2 or mask.shape[0] != mask.shape[1] or mask.shape[0] not in (56, 112, 224):
        return False
    return bool(np.isfinite(mask).all() and mask.min() >= 0 and mask.max() <= 1)


def _reliable_mask(mask: np.ndarray, *, plated: bool = True) -> bool:
    if not _valid_mask(mask):
        return False
    s = mask.shape[0]
    c0, c1 = round(s * 0.30), round(s * 0.70)
    fg = float(np.mean(mask > 0.45))
    core = float(np.mean(mask[c0:c1, c0:c1] > 0.65))
    uncertain = float(np.mean(mask * (1.0 - mask)))
    unc_ok = uncertain < (0.085 if plated else 0.115) or (
        not plated and fg > 0.12 and core > 0.55 and uncertain < 0.160
    )
    if not (0.03 < fg < (0.93 if plated else 0.94) and unc_ok):
        return False
    if (plated and fg > 0.11 and core > 0.68) or (not plated and core > 0.35):
        return True
    if not plated and float(np.percentile(mask, 95)) >= .80:
        # Keep the previous axial support route for diffuse or fragmented subjects.
        outer = slice(round(s * .18), round(s * .82))
        inner = slice(round(s * .36), round(s * .64))
        if (core > .18 and fg > .06) or max(np.mean(mask[outer, inner] > .65),
                                           np.mean(mask[inner, outer] > .65)) > .32:
            return True
    # A ring, a narrow bottle or an off-axis subject can miss every central
    # window. Require coherent high-confidence support away from the frame
    # instead, so inverted backgrounds and scattered peaks still fall back.
    confident = (mask >= 0.80).astype(np.uint8)
    support = np.count_nonzero(confident)
    if support < mask.size * fg * 0.35:
        return False
    sides = (confident, confident[::-1], confident.T, confident.T[::-1])
    coverage = [side[0].mean() for side in sides]
    if sum(coverage) > 2:
        return False
    # A strip of background can span one edge without touching the opposite
    # edge. Require support extending beyond that side's outer tenth.
    band = round(s * .10)
    if any(edge >= .25 and np.count_nonzero(side[:band]) >= .90 * support
           for edge, side in zip(coverage, sides)):
        return False
    try:
        import cv2
    except ImportError:
        return False
    _, _, stats, _ = cv2.connectedComponentsWithStats(confident, connectivity=8)
    _, _, width, height, area = stats[1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])]
    return bool(area >= mask.size * max(.012, fg * .18) and (not plated or max(width, height) >= s * .30))


def _can_refine_mask(rgb: Image.Image) -> bool:
    return min(rgb.size) >= 96 and max(rgb.size) <= min(rgb.size) * 2.2


def needs_matte_fusion(rgb: Image.Image, mask: np.ndarray, *, plated: bool = False) -> bool:
    """Only spend a second local inference on diffuse, low-contrast, or severed-handle boundaries."""
    import cv2

    if not _can_refine_mask(rgb) or not _valid_mask(mask):
        return False
    s = mask.shape[0]
    c0, c1 = round(s * 0.30), round(s * 0.70)
    core = float(np.mean(mask[c0:c1, c0:c1] > 0.65))
    unc_map = mask * (1.0 - mask)
    unc = float(np.mean(unc_map))
    fg = (mask >= .5).view(np.uint8)
    boundary = cv2.morphologyEx(fg, cv2.MORPH_GRADIENT, None) > 0
    b_cnt = int(np.count_nonzero(boundary))
    if core < .72:
        if unc > .048:
            return True
    else:
        # Crisp close-up subjects with a solid core only carry normal boundary antialiasing;
        # require genuinely diffuse interior uncertainty or a compressed-range washed-out matte.
        b_rad = max(3, round(s * .018))
        b_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * b_rad + 1, 2 * b_rad + 1))
        b_band = cv2.dilate(boundary.astype(np.uint8), b_k) > 0
        nonedge_unc = float(np.mean(unc_map * (~b_band)))
        washed_out = float(mask.min()) > .03 and float(mask.max()) < .97 and unc > .045
        if nonedge_unc > .085 or washed_out:
            return True
    if b_cnt < 16:
        return False
    pixels = cv2.resize(np.asarray(rgb), mask.shape[::-1], interpolation=cv2.INTER_AREA)
    contrast = cv2.morphologyEx(pixels, cv2.MORPH_GRADIENT, None, iterations=2).max(axis=2)
    low_b = boundary & (contrast < 20)
    low_cnt = int(np.count_nonzero(low_b))
    if low_cnt / b_cnt >= .35:
        return True
    low_u8 = low_b.astype(np.uint8)
    # A long contiguous low-contrast arc (e.g. pale cap/handle against pale wall)
    # can miss the 35% global perimeter threshold yet still drop part of the subject.
    min_arc = max(16, round(s * .45))
    if low_cnt >= min_arc:
        n_cc, lab_cc, _, _ = cv2.connectedComponentsWithStats(
            cv2.dilate(low_u8, np.ones((3, 3), np.uint8)), connectivity=8,
        )
        if n_cc > 1 and int(np.bincount(lab_cc[low_b], minlength=n_cc)[1:].max(initial=0)) >= min_arc:
            return True
    # A severed same-color handle (e.g. white kettle handle against white wall/microwave)
    # leaves a coherent weak probability halo attached to a low-contrast boundary cut.
    # Skip on plated dishes so a soft white bowl rim never triggers food-only U2NetP trimming.
    if not plated and low_cnt >= 4:
        min_far = max(16, round(s * s * .006))
        rad = max(3, round(s * .03))
        k_rad = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rad + 1, 2 * rad + 1))
        low_zone = cv2.dilate(low_u8, k_rad) > 0
        d_fg = cv2.distanceTransform(1 - fg, cv2.DIST_L2, 5)
        rim = max(2.0, s * .018)
        min_reach = s * .095
        # Probe 0.08 before 0.05 so faint 0.05..0.08 background fog cannot merge into the
        # handle component and dilute its color match below 55%.
        for weak_lo in (.08, .05):
            weak = (mask >= weak_lo) & (mask < .50)
            if int(np.count_nonzero(weak)) < min_far:
                continue
            nw, lw, st, _ = cv2.connectedComponentsWithStats(weak.astype(np.uint8), connectivity=8)
            for cid in range(1, nw):
                if st[cid, cv2.CC_STAT_AREA] < min_far:
                    continue
                comp = lw == cid
                if not np.any(comp & low_zone):
                    continue
                far = comp & (d_fg >= rim)
                far_cnt = int(np.count_nonzero(far))
                if far_cnt < min_far or float(d_fg[far].max()) < min_reach:
                    continue
                touch = cv2.dilate(comp.astype(np.uint8), k_rad) > 0
                anchor = low_b & touch
                if not np.any(anchor):
                    continue
                anchor_rgb = np.median(pixels[anchor], axis=0)
                matched = np.abs(pixels[far].astype(np.float32) - anchor_rgb).max(axis=1) <= 38.0
                m_cnt = int(np.count_nonzero(matched))
                if m_cnt >= min_far and m_cnt / far_cnt >= .55 and float(d_fg[far][matched].max()) >= min_reach:
                    return True
    return False


def _refine_guided_mask(rgb: Image.Image, alpha_low: np.ndarray, *, use_plate_rim: bool) -> Image.Image | None:
    if not _can_refine_mask(rgb):
        return None
    try:
        import cv2
        from app import cutout_polish

        cv2.setNumThreads(1)
        if rgb.mode != "RGB":
            rgb = rgb.convert("RGB")
        guided_u8 = cutout_polish.rgb_guided_alpha(rgb, alpha_low, low_cut=0.28, high_cut=0.72)
        if use_plate_rim:
            from app.plate_matte import _plate_rim

            gray = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2GRAY)
            rim = _plate_rim(cv2, gray, guided_u8.astype(np.float32) * (1.0 / 255.0))
            if rim is not None:
                return Image.fromarray(rim)
        return Image.fromarray(guided_u8, mode="L")
    except Exception as error:
        _LOG.warning("Fast matte refinement failed (%s)", type(error).__name__)
        return None


def primary_mask_and_box(
    rgb: Image.Image, pred: FastPrediction | None, *, fused: np.ndarray | None = None,
) -> tuple[np.ndarray | None, tuple[int, int, int, int] | None]:
    """Refine once at photo resolution for OCR, visual focus and cutout."""
    if not _can_refine_mask(rgb) or pred is None or not _reliable_mask(pred.alpha, plated=False):
        return None, None
    try:
        from app import cutout_polish

        guided = cutout_polish.rgb_guided_alpha(rgb, pred.alpha if fused is None else fused)
        alpha, box = cutout_polish.isolate_primary_subject(guided, rgb=rgb)
        return (alpha, box) if box is not None else (None, None)
    except Exception as error:
        _LOG.warning("Primary subject refinement failed (%s)", type(error).__name__)
        return None, None


def primary_box_from_prediction(rgb: Image.Image, pred: FastPrediction | None) -> tuple[int, int, int, int] | None:
    """Return the primary subject's tight box in original RGB coordinates."""
    return primary_mask_and_box(rgb, pred)[1]


def mask_from_prediction(rgb: Image.Image, pred: FastPrediction | None) -> Image.Image | None:
    if pred is None or not _reliable_mask(pred.alpha, plated=True):
        return None
    return _refine_guided_mask(rgb, pred.alpha, use_plate_rim=True)


def ingredient_mask_from_prediction(rgb: Image.Image, pred: FastPrediction | None) -> Image.Image | None:
    if pred is None or not _reliable_mask(pred.alpha, plated=False):
        return None
    return _refine_guided_mask(rgb, pred.alpha, use_plate_rim=False)
