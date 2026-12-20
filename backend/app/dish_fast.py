"""Fast end-to-end fine-tuned multi-task Cloud FoodNet (RepViT-M0.9 @ 224x224).

Single CPU ONNX pass (~11 ms Mac 3-thread / ~25 ms Linux 1-thread) produces:
  - Unified logits across all supervised Chinese dishes (no two-tier gate)
  - 512-d L2-normalized embedding distilled to MobileCLIP2-S0 CLIP space
  - 56x56 semantic foreground dish/plate segmentation mask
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
    alpha: np.ndarray         # [56, 56] float32 in [0, 1]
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


def _reliable_mask(mask: np.ndarray, *, plated: bool = True) -> bool:
    if mask.shape != (56, 56) or not np.isfinite(mask).all() or mask.min() < 0 or mask.max() > 1:
        return False
    fg = float(np.mean(mask > 0.45))
    core = float(np.mean(mask[17:39, 17:39] > 0.65))
    uncertain = float(np.mean(mask * (1.0 - mask)))
    if plated:
        return bool(0.11 < fg < 0.93 and core > 0.68 and uncertain < 0.085)
    return bool(0.06 < fg < 0.92 and core > 0.52 and uncertain < 0.095)


def _refine_guided_mask(rgb: Image.Image, alpha_56: np.ndarray, *, use_plate_rim: bool) -> Image.Image | None:
    if min(rgb.size) < 96 or max(rgb.size) > min(rgb.size) * 2.2:
        return None
    try:
        import cv2

        cv2.setNumThreads(1)
        if rgb.mode != "RGB":
            rgb = rgb.convert("RGB")
        height, width = rgb.height, rgb.width
        rgb_np = np.asarray(rgb)
        gray = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2GRAY)
        short = min(width, height)
        scale = min(1.0, max(240, short // 2) / short, 480 / max(width, height))
        size = (round(width * scale), round(height * scale))
        guide = cv2.resize(gray, size, interpolation=cv2.INTER_AREA) if size != rgb.size else gray
        y = guide.astype(np.float32) * (1.0 / 255.0)
        alpha = cv2.resize(alpha_56, size, interpolation=cv2.INTER_LINEAR)
        kernel = max(5, round(min(size) / 80) * 2 + 1)

        def mean(v):
            return cv2.blur(v, (kernel, kernel))

        lum, fg = mean(y), mean(alpha)
        a = (mean(y * alpha) - lum * fg) / (mean(y * y) - lum * lum + 0.003)
        guided = mean(a) * y + mean(fg - a * lum)
        if size != rgb.size:
            guided = cv2.resize(guided, (width, height), interpolation=cv2.INTER_LINEAR)
        if use_plate_rim:
            from app.plate_matte import _plate_rim

            rim = _plate_rim(cv2, gray, guided)
            if rim is not None:
                return Image.fromarray(rim)
        z = np.clip((guided - 0.25) / 0.40, 0.0, 1.0)
        return Image.fromarray(np.rint(255.0 * z * z * (3.0 - 2.0 * z)).astype(np.uint8))
    except Exception as error:
        _LOG.warning("Fast matte refinement failed (%s)", type(error).__name__)
        return None


def mask_from_prediction(rgb: Image.Image, pred: FastPrediction | None) -> Image.Image | None:
    if pred is None or not _reliable_mask(pred.alpha, plated=True):
        return None
    return _refine_guided_mask(rgb, pred.alpha, use_plate_rim=True)


def ingredient_mask_from_prediction(rgb: Image.Image, pred: FastPrediction | None) -> Image.Image | None:
    if pred is None or not _reliable_mask(pred.alpha, plated=False):
        return None
    return _refine_guided_mask(rgb, pred.alpha, use_plate_rim=False)
