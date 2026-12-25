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
from functools import lru_cache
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


@lru_cache(maxsize=1)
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


@lru_cache(maxsize=1)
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
    alpha = alpha[0, 0].astype(np.float32)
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
    if plated:
        return bool(0.11 < fg < 0.93 and core > 0.68 and uncertain < 0.085)
    if not (0.03 < fg < 0.94 and uncertain < 0.115):
        return False
    if core > 0.35:
        return True
    if float(np.percentile(mask, 95)) < 0.80:
        return False
    col_core = float(np.mean(mask[round(s * 0.18):round(s * 0.82), round(s * 0.36):round(s * 0.64)] > 0.65))
    row_core = float(np.mean(mask[round(s * 0.36):round(s * 0.64), round(s * 0.18):round(s * 0.82)] > 0.65))
    return bool(max(col_core, row_core) > 0.32 or (core > 0.18 and fg > 0.06))


def _can_refine_mask(rgb: Image.Image) -> bool:
    return min(rgb.size) >= 96 and max(rgb.size) <= min(rgb.size) * 2.2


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
    rgb: Image.Image, pred: FastPrediction | None,
) -> tuple[np.ndarray | None, tuple[int, int, int, int] | None]:
    """Refine once at photo resolution for OCR, visual focus and cutout."""
    if not _can_refine_mask(rgb) or pred is None or not _reliable_mask(pred.alpha, plated=False):
        return None, None
    try:
        from app import cutout_polish

        guided = cutout_polish.rgb_guided_alpha(rgb, pred.alpha)
        alpha, box = cutout_polish.isolate_primary_subject(guided)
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
