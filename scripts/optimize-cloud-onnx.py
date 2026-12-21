#!/usr/bin/env python3
"""Build and compare CPU-only Cloud FoodNet variants against the supplied FP32 file.

Manifests use build-cloud-foodnet.py JSON [[relative_image_path, dish_name], ...].
Pass the original, ordered training manifest for calibration. Its internal dev
split is replayed. For a separately prepared training-only subset use --train-only.
The caller must know the provenance of the photos. Paths and byte equality can
detect overlap but cannot establish provenance or identify every re-encoding.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import multiprocessing
import os
import platform
import random
import re
import resource
import shutil
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
from PIL import Image

DEFAULT_MODEL = Path(__file__).resolve().parents[1] / "backend/app/data/dish_fast.onnx"
OUTPUTS = ["logits", "clip_emb", "alpha"]
WARMUP, RUNS = 5, 40
OPS = ["MatMul", "Gemm", "Conv"]


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--onnx", type=Path, default=DEFAULT_MODEL, help="FP32 input and optional replacement target")
    parser.add_argument("--meta", type=Path, help="class names NPZ (default: adjacent dish_fast_meta.npz)")
    parser.add_argument("--eval-manifest", type=Path, required=True, help="labeled evaluation JSON")
    parser.add_argument("--calib-manifest", type=Path, help="real training photos only, required for int8_qdq")
    parser.add_argument("--train-only", action="store_true", help="calibration manifest already excludes internal dev")
    parser.add_argument("--calib-method", choices=["MinMax", "Percentile"], default="MinMax")
    parser.add_argument("--calib-count", type=int, default=128, help="maximum calibration photos (128)")
    parser.add_argument("--eval-count", type=int, default=200, help="maximum evaluation photos (200)")
    parser.add_argument("--out-dir", type=Path, help="parent of a fresh run directory (default: system temp)")
    parser.add_argument("--apply-best", action="store_true",
                        help="atomically replace input only if 1T p50 falls >=15%% twice, top-1/3 drops <=0.5pp, "
                             "CLIP cosine >=0.992 and alpha IoU >=0.96")
    args = parser.parse_args()
    if min(args.calib_count, args.eval_count) < 1:
        parser.error("sample counts must be positive")
    if args.train_only and not args.calib_manifest:
        parser.error("--train-only requires --calib-manifest")
    return args


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def manifest(path):
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"expected a nonempty JSON array in {path}")
    for i, row in enumerate(rows, 1):
        if not (isinstance(row, list) and len(row) == 2 and all(isinstance(s, str) and s for s in row)):
            raise ValueError(f"{path} row {i}: expected [path, dish_name]")
        yield (path.parent / row[0]).resolve(), row[1]


def held_out(path):
    return any(re.search(r"(?:^|[._-])(?:val|valid|validation|eval|dev|test)(?:[._-]|$)", part.lower())
               for part in path.parts)


def datasets(args):
    with np.load(args.meta or args.onnx.with_name("dish_fast_meta.npz"), allow_pickle=False) as meta:
        names = meta["names"].tolist()
    ids = {label: i for i, label in enumerate(names)}
    if len(ids) != len(names) or len(ids) < 3:
        raise ValueError("expected at least three unique class names")
    evaluation = list(manifest(args.eval_manifest))
    unknown = {label for _, label in evaluation} - ids.keys()
    if unknown:
        raise ValueError(f"{len(unknown)} evaluation labels missing from model metadata")
    calibration = []
    if args.calib_manifest:
        blocked = {path for path, _ in evaluation}
        if held_out(args.calib_manifest.resolve()) or args.calib_manifest.samefile(args.eval_manifest):
            raise ValueError("refusing held-out calibration manifest")
        groups = defaultdict(list)
        for path, label in manifest(args.calib_manifest):
            if label not in ids or path in blocked or held_out(path):
                raise ValueError(f"unknown label or held-out calibration image: {path}")
            groups[label].append(path)
        # Match the builder's insertion order, RNG stream and per-class split.
        rng = random.Random(2026)
        for paths in groups.values():
            if not args.train_only:
                rng.shuffle(paths)
                n_dev = min(8, max(2, len(paths) // 20))
                blocked.update(paths[:n_dev])
                paths = paths[n_dev:]
            calibration.extend(paths)
        calibration = list(dict.fromkeys(p for p in calibration if p not in blocked))
        rng.shuffle(calibration)
        calibration = calibration[:args.calib_count]
        if not calibration:
            raise ValueError("no training photos after excluding dev split")
        # Compare selected training images with the entire holdout, even unsampled rows.
        fingerprints = {digest(p) for p in calibration}
        if any(digest(p) in fingerprints for p in blocked):
            raise ValueError("calibration photo duplicates held-out image content")
    random.Random(2026).shuffle(evaluation)
    return len(ids), [(p, ids[label]) for p, label in evaluation[:args.eval_count]], calibration


def photo(path):
    with Image.open(path) as image:
        if min(image.size) < 48:
            raise ValueError(f"image too small for dish_fast.predict: {path}")
        return image.convert("RGB")


def preprocess(rgb):
    interpolation = cv2.INTER_AREA if max(rgb.size) > 224 else cv2.INTER_LINEAR
    resized = cv2.resize(np.asarray(rgb), (224, 224), interpolation=interpolation)
    return np.ascontiguousarray(resized.transpose(2, 0, 1)[None], dtype=np.float32) * (1.0 / 255.0)


def session(path, threads=1, export=None):
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    if threads > 1:
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    opts.inter_op_num_threads = 1
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.enable_mem_pattern = False
    opts.enable_cpu_mem_arena = False
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    if export:
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED
        opts.optimized_model_filepath = str(export)
    return ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])


def build(variant, source, directory, calibration, method):
    target = directory / f"{variant}.onnx"
    if variant == "fp32_opt":
        session(source, export=target)
        return target

    import onnx
    from onnxruntime import quantization as q

    if variant == "int8_dyn":
        # ConvInteger kernel availability depends on the CPU provider/build.
        raw = directory / "int8_dyn.raw.onnx"
        for ops, weight in [(OPS, q.QuantType.QUInt8), (OPS[:2], q.QuantType.QInt8)]:
            try:
                q.quantize_dynamic(source, raw, op_types_to_quantize=ops, weight_type=weight)
                if not any(n.op_type in {"MatMulInteger", "ConvInteger"} for n in onnx.load(raw).graph.node):
                    raise ValueError("no supported weights quantized")
                session(raw, export=target)
                session(target).run(OUTPUTS, {"image": np.zeros((1, 3, 224, 224), np.float32)})
                print(f"int8_dyn: {ops} {weight}", flush=True)
                return target
            except Exception as exc:
                if "Conv" not in ops:
                    raise
                print(f"dynamic Conv retry without Conv: {exc}", file=sys.stderr)

    class Reader(q.CalibrationDataReader):
        def __init__(self):
            self.rewind()

        def __len__(self):
            return len(calibration)

        def set_range(self, start_index, end_index):
            self.photos = iter(calibration[start_index:end_index])

        def rewind(self):
            self.set_range(0, len(self))

        def get_next(self):
            path = next(self.photos, None)
            return None if path is None else {"image": preprocess(photo(path))}

    nodes = onnx.load(source).graph.node
    exclude = [n.name for n in nodes if n.name and
               any(head in s for head in ("cls_head", "clip_head", "matte_head") for s in (n.name, *n.input))]
    raw = directory / "int8_qdq.raw.onnx"
    # Histogram calibration otherwise retains every image's activation maps.
    options = {"CalibStridedMinMax": math.gcd(4, len(calibration))} if method == "Percentile" else {}
    q.quantize_static(source, raw, Reader(), quant_format=q.QuantFormat.QDQ, per_channel=True,
                      op_types_to_quantize=OPS, nodes_to_exclude=exclude,
                      activation_type=q.QuantType.QInt8, weight_type=q.QuantType.QInt8,
                      calibrate_method=getattr(q.CalibrationMethod, method), extra_options=options)
    if not any(n.op_type == "QuantizeLinear" for n in onnx.load(raw).graph.node):
        raise ValueError("no QDQ operators inserted")
    # Production disables online optimizations. Save QDQ fusions ahead of time.
    session(raw, export=target)
    return target


def predict(sess, rgb):
    logits, clip, alpha = sess.run(OUTPUTS, {"image": preprocess(rgb)})
    logits, clip, alpha = logits[0].astype(np.float32), clip[0].astype(np.float32), alpha[0, 0].astype(np.float32)
    norm = np.linalg.norm(clip)
    if not np.isfinite(logits).all() or not np.isfinite(norm) or norm <= 1e-6:
        raise ValueError("invalid logits or CLIP embedding")
    return logits, clip / norm, alpha


def peak_mb():
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value * (1 if sys.platform == "darwin" else 1024) / 1e6


@dataclass
class Timing:
    p50: float
    p95: float
    peak: float
    delta: float


def measure(path, threads, classes, evaluation, *, fidelity=False):
    cv2.setNumThreads(1)
    before = peak_mb()
    sess = session(path, threads)
    expected = {"image": [1, 3, 224, 224], "logits": [1, classes], "clip_emb": [1, 512]}
    valid_alpha_shapes = ([1, 1, 56, 56], [1, 1, 112, 112])
    inputs, outputs = sess.get_inputs(), sess.get_outputs()
    if ([x.name for x in inputs] != ["image"] or {x.name for x in outputs} != set(OUTPUTS)
            or any(x.type != "tensor(float)" for x in inputs + outputs)
            or any(x.shape != expected[x.name] for x in inputs + outputs if x.name in expected)
            or any(x.shape not in valid_alpha_shapes for x in outputs if x.name == "alpha")):
        raise ValueError("unexpected ONNX I/O names, types or shapes")
    times = []
    for i in range(-WARMUP, RUNS):
        rgb = photo(evaluation[i % len(evaluation)][0])
        start = time.perf_counter_ns()
        _, _, alpha = predict(sess, rgb)
        elapsed = (time.perf_counter_ns() - start) / 1e6
        if not np.isfinite(alpha).all():
            raise ValueError("nonfinite alpha")
        if i >= 0:
            times.append(elapsed)
    peak = peak_mb()
    timing = Timing(*np.percentile(times, [50, 95]), peak, peak - before)
    # Keep the full fidelity pass and its buffers out of the memory measurement.
    predictions = None
    if fidelity:
        outputs = [predict(sess, photo(p)) for p, _ in evaluation]
        predictions = tuple(np.stack(x) for x in zip(*outputs))
        if not np.isfinite(predictions[2]).all():
            raise ValueError("nonfinite evaluation alpha")
    return timing, predictions


def isolated(fn, *args, **kwargs):
    # Fresh interpreters prevent calibration, reference arrays and earlier sessions
    # from contaminating the process-lifetime RSS high-water mark.
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as worker:
        return worker.submit(fn, *args, **kwargs).result()


@dataclass
class Result:
    path: Path
    one: Timing
    three: Timing
    top1: float
    top3: float
    agreement: float
    cosine: float
    l1: float
    iou: float


def score(path, one, three, predictions, reference, labels):
    logits, clip, alpha = predictions
    top = np.argsort(-logits, axis=1, kind="stable")[:, :3]
    hit = top == labels[:, None]
    a, b = alpha >= 0.5, reference[2] >= 0.5
    union = (a | b).sum(axis=(1, 2))
    intersection = (a & b).sum(axis=(1, 2))
    iou = np.divide(intersection, union, out=np.ones(len(labels)), where=union > 0)
    return Result(path, one, three, hit[:, 0].mean(), hit.any(axis=1).mean(),
                  (top[:, 0] == reference[0].argmax(axis=1)).mean(),
                  np.sum(clip * reference[1], axis=1).mean(dtype=np.float64),
                  np.abs(alpha - reference[2]).mean(), iou.mean())


def qualifies(row, base):
    return (row.top1 + 0.005 >= base.top1 and row.top3 + 0.005 >= base.top3
            and row.cosine >= 0.992 and row.iou >= 0.96 and row.one.p50 <= 0.85 * base.one.p50)


def report(results):
    print("variant       MB    1T p50/p95 ms    3T p50/p95 ms   top1   top3   agree     CLIP   alpha L1    IoU   "
          "1T RSS+ / peak MB   3T RSS+ / peak MB  1T p50 gain")
    for name, r in results.items():
        gain = 1 - r.one.p50 / results["fp32"].one.p50
        print(f"{name:10} {r.path.stat().st_size / 1e6:6.2f}  {r.one.p50:7.2f}/{r.one.p95:7.2f}   "
              f"{r.three.p50:7.2f}/{r.three.p95:7.2f}  {r.top1:6.2%} {r.top3:6.2%} {r.agreement:7.2%} "
              f"{r.cosine:8.5f} {r.l1:9.6f} {r.iou:7.4f}  {r.one.delta:7.1f} / {r.one.peak:7.1f}   "
              f"{r.three.delta:7.1f} / {r.three.peak:7.1f}  {gain:10.1%}")


def main(args):
    original = digest(args.onnx)
    classes, evaluation, calibration = datasets(args)
    labels = np.array([i for _, i in evaluation])
    if args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="foodnet-", dir=args.out_dir))
    print(f"{platform.system()} {platform.machine()} ORT {ort.__version__} CPU | artifacts: {directory}")
    print(f"eval={len(labels)}, calibration={len(calibration)} ({args.calib_method}), "
          f"{RUNS} timed runs after {WARMUP} warmups per thread setting")
    print("Decoded RGB to predictions, excluding file I/O and decoding. RSS includes loading and decoding. "
          "Standalone process, not full container.", flush=True)
    results = {}
    hashes = {}
    for variant in ("fp32", "fp32_opt", "int8_dyn", "int8_qdq"):
        if variant == "int8_qdq" and not calibration:
            print("int8_qdq skipped: no --calib-manifest")
            continue
        try:
            path = args.onnx if variant == "fp32" else isolated(
                build, variant, args.onnx, directory, calibration, args.calib_method)
            hashes[path] = digest(path)
            one, predictions = isolated(measure, path, 1, classes, evaluation, fidelity=True)
            three, _ = isolated(measure, path, 3, classes, evaluation)
            if variant == "fp32":
                reference = predictions
            results[variant] = score(path, one, three, predictions, reference, labels)
        except Exception as exc:
            if variant == "fp32":
                raise
            print(f"{variant} unavailable: {type(exc).__name__}: {exc}", file=sys.stderr)
    report(results)
    eligible = [r for k, r in results.items() if k != "fp32" and qualifies(r, results["fp32"])]
    if not eligible:
        print("No qualifying variant. Input unchanged.")
        return
    best = min(eligible, key=lambda r: r.one.p50)
    if not args.apply_best:
        print(f"Best qualifying model: {best.path.name}. Input unchanged (dry run).")
        return
    # Reverse order to catch transient CPU contention or a slow first baseline.
    candidate, _ = isolated(measure, best.path, 1, classes, evaluation)
    baseline, _ = isolated(measure, args.onnx, 1, classes, evaluation)
    print(f"Confirmation 1T p50: {best.path.name} {candidate.p50:.3f} ms, FP32 {baseline.p50:.3f} ms")
    if candidate.p50 > 0.85 * baseline.p50:
        print("Speedup not confirmed. Input unchanged.")
        return
    with tempfile.NamedTemporaryFile(dir=args.onnx.parent, delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        shutil.copyfile(best.path, staged)
        shutil.copymode(args.onnx, staged)
        if digest(staged) != hashes[best.path] or digest(args.onnx) != original:
            raise ValueError("model changed during benchmark, refusing replacement")
        os.replace(staged, args.onnx)
        print(f"Applied {best.path.name} to {args.onnx}")
    finally:
        staged.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main(arguments())
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        sys.exit(f"error: {error}")
