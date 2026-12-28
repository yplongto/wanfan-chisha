#!/usr/bin/env python3
"""Extract balanced 3072-d MobileCLIP2-S0 features across ALL supervised classes,
train a single UNIFIED 203-class ResMLP classifier + per-class cosine prototypes,
and save a clip512 distillation cache for CloudFoodNet (RepViT) & DeviceFoodNet (MobileOne-S0).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import importlib.util
import json
import math
import tempfile
import random
import sys
import time
from collections import defaultdict
from pathlib import Path
from zipfile import BadZipFile

import cv2
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.dish_detail import prepare, unit

_spec = importlib.util.spec_from_file_location("cloud_training", Path(__file__).with_name("build-cloud-foodnet.py"))
_cloud = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_cloud)
BlindFilter = _cloud.BlindFilter

_WORKER_SESS = None
_WORKER_INP = None
_WORKER_BASE = None


def _init_worker(encoder_path: str, base_dir: str):
    global _WORKER_SESS, _WORKER_INP, _WORKER_BASE
    import onnxruntime as ort

    cv2.setNumThreads(1)
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    _WORKER_SESS = ort.InferenceSession(encoder_path, sess_options=opts, providers=["CPUExecutionProvider"])
    _WORKER_INP = _WORKER_SESS.get_inputs()[0].name
    _WORKER_BASE = Path(base_dir)


def _extract_batch(rows: list[tuple[str, bytes]]) -> np.ndarray:
    out = np.empty((len(rows), 3072), dtype=np.float32)
    for i, (rel, expected) in enumerate(rows):
        try:
            payload = (_WORKER_BASE / rel).read_bytes()
        except OSError:
            raise RuntimeError("Training photo became unreadable after blind filtering") from None
        if hashlib.sha256(payload).digest() != expected:
            raise RuntimeError("Training photo changed after blind filtering")
        bgr = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            raise RuntimeError("Training photo failed to decode after blind filtering")
        rgb = cv2.resize(bgr[:, :, ::-1], (256, 256), interpolation=cv2.INTER_CUBIC)
        x = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None], dtype=np.float32) / 255.0
        out[i] = _WORKER_SESS.run(["dish_features"], {_WORKER_INP: x})[0][0]
    return out


def _encoder_digest(encoder: Path) -> str:
    with encoder.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _load_features(path, fingerprint, rels, names):
    try:
        with np.load(path, allow_pickle=False) as data:
            if (data["fingerprint"].item() == fingerprint and data["paths"].tolist() == rels
                    and data["names"].tolist() == names):
                features, clip = data["features"], data["clip512"]
                if (features.shape == (len(rels), 3072) and clip.shape == (len(rels), 512)
                        and features.dtype == clip.dtype == np.float16
                        and hashlib.sha256(features).hexdigest() == data["features_sha256"].item()
                        and hashlib.sha256(clip).hexdigest() == data["clip_sha256"].item()
                        and np.isfinite(features).all() and np.isfinite(clip).all()):
                    return features.astype(np.float32)
    except (OSError, KeyError, ValueError, TypeError, EOFError, BadZipFile, BufferError):
        pass
    print("[Unified CLIP] Cache fingerprint or contents invalid, rebuilding", flush=True)
    return None


def extract_parallel(manifest: Path, encoder: Path, per_class: int, workers: int = 4, cache_path: Path | None = None):
    raw = manifest.read_bytes()
    guard = BlindFilter([manifest, encoder, cache_path])
    fingerprints = {}
    records = guard.manifest_rows(manifest, rows=json.loads(raw), fingerprints=fingerprints)
    by_cls = defaultdict(list)
    for rel, lbl in records:
        by_cls[lbl].append(rel)
    if not by_cls or per_class < 1:
        raise ValueError("Unified CLIP requires allowed training photos and a positive per-class limit")

    rng = random.Random(2026)
    selected = []
    for lbl in sorted(by_cls):
        pool = by_cls[lbl]
        picked = rng.sample(pool, min(per_class, len(pool)))
        for rel in picked:
            selected.append((rel, lbl))
    rels = [r for r, _ in selected]
    names = [label for _, label in selected]
    rows = [(rel, fingerprints[(manifest.parent / rel).resolve()][0]) for rel in rels]
    del fingerprints
    encoder_sha = _encoder_digest(encoder)
    fingerprint = json.dumps({
        "version": 1, "per_class": per_class, "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "encoder_sha256": encoder_sha, "images_sha256": hashlib.sha256(b"".join(d for _, d in rows)).hexdigest(),
        "blind_filter": guard.fingerprint, "forbidden_labels": sorted(_cloud.FORBIDDEN_LABELS),
    }, sort_keys=True)
    if cache_path and cache_path.is_file():
        cached = _load_features(cache_path, fingerprint, rels, names)
        if cached is not None:
            print(f"[Unified CLIP] Verified {len(rels)} cached features", flush=True)
            return rels, names, cached
    print(f"Extracting MobileCLIP2-S0 3072-d features for {len(selected)} images across {len(by_cls)} classes ({workers} workers)...", flush=True)
    chunk_size = 64
    chunks = [rows[i:i + chunk_size] for i in range(0, len(rows), chunk_size)]
    t0 = time.time()
    parts = []
    done = 0
    with cf.ProcessPoolExecutor(max_workers=workers, initializer=_init_worker, initargs=(str(encoder), str(manifest.parent))) as ex:
        for res in ex.map(_extract_batch, chunks):
            parts.append(res)
            done += len(res)
            if done % 2560 == 0 or done == len(rels):
                rate = done / max(1e-3, time.time() - t0)
                print(f"  Extracted {done}/{len(rels)} ({rate:.1f} img/s, elapsed {time.time() - t0:.1f}s)", flush=True)
    if _encoder_digest(encoder) != encoder_sha or manifest.read_bytes() != raw:
        raise RuntimeError("Encoder or manifest changed during extraction")
    features = np.concatenate(parts, axis=0).astype(np.float16)
    del parts
    clip512 = unit(features[:, :512].astype(np.float32)).astype(np.float16)
    if not np.isfinite(features).all() or not np.isfinite(clip512).all() or not clip512.any(axis=1).all():
        raise ValueError("Invalid MobileCLIP2 features")
    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache_path.parent) as folder:
            staged = Path(folder) / "features.npz"
            np.savez(staged, fingerprint=fingerprint, paths=np.array(rels), names=np.array(names),
                     features=features, clip512=clip512, features_sha256=hashlib.sha256(features).hexdigest(),
                     clip_sha256=hashlib.sha256(clip512).hexdigest())
            staged.replace(cache_path)
        print(f"Saved feature cache to {cache_path}", flush=True)
    return rels, names, features.astype(np.float32)


def _z_stats(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Gentle per-channel standardization (0.60*median std floor) folded into fc1."""
    mu = x.mean(axis=0, keepdims=True)
    std = x.std(axis=0, keepdims=True)
    med_std = float(np.median(std))
    scale = 1.0 / np.maximum(std, 0.60 * med_std)
    x_z = (x - mu) * scale
    norm_ratio = float(np.linalg.norm(x, axis=1).mean() / max(float(np.linalg.norm(x_z, axis=1).mean()), 1e-8))
    return mu.astype(np.float32), (scale * norm_ratio).astype(np.float32)


def _train_branch(
    x_tr_raw: np.ndarray,
    y_tr_np: np.ndarray,
    n_cls: int,
    counts: np.ndarray,
    device: torch.device,
    *,
    seed: int,
    width: int,
    use_z: bool,
    lr: float,
    wd: float = 0.10,
    drop_in: float = 0.30,
    drop_hid: float = 0.55,
    epochs: int = 44,
    batch_size: int = 1024,
    label_smoothing: float = 0.06,
    mixup_alpha: float = 0.4,
    mixup_prob: float = 0.6,
    noise_std: float = 0.025,
    swa_last: int = 10,
    cos_warm: int = 2,
    cls_w_pow: float = 0.45,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    torch.manual_seed(seed)
    np.random.seed(seed)
    mu_tr = z_mult = None
    if use_z:
        mu_tr, z_mult = _z_stats(x_tr_raw)
        x_use = ((x_tr_raw - mu_tr) * z_mult).astype(np.float32)
    else:
        x_use = x_tr_raw

    x_tr = torch.tensor(x_use, device=device)
    y_tr = torch.tensor(y_tr_np, dtype=torch.long, device=device)
    cls_w = torch.tensor((counts.mean() / np.maximum(counts, 1.0)) ** cls_w_pow, dtype=torch.float32, device=device)

    model = nn.Sequential(
        nn.Dropout(drop_in),
        nn.Linear(3072, width),
        nn.BatchNorm1d(width),
        nn.GELU(),
        nn.Dropout(drop_hid),
        nn.Linear(width, n_cls),
    ).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=wd)
    n_tr = len(y_tr)
    swa_states = []

    for ep in range(epochs):
        if cos_warm > 0 and ep < cos_warm:
            cur_lr = lr * (ep + 1) / cos_warm
        else:
            t = (ep - cos_warm) / max(1, epochs - cos_warm)
            cur_lr = lr * (0.03 + 0.97 * 0.5 * (1.0 + math.cos(math.pi * t)))
        for g in opt.param_groups:
            g["lr"] = cur_lr
        model.train()
        for batch in torch.randperm(n_tr, device=device).split(batch_size):
            if len(batch) < 2:
                continue
            xb, yb = x_tr[batch], y_tr[batch]
            if noise_std > 0:
                xb = xb + torch.randn_like(xb) * noise_std
            opt.zero_grad(set_to_none=True)
            if mixup_alpha > 0 and np.random.rand() < mixup_prob:
                lam = float(np.random.beta(mixup_alpha, mixup_alpha))
                xb2, yb2 = torch.roll(xb, 1, 0), torch.roll(yb, 1, 0)
                out = model(lam * xb + (1.0 - lam) * xb2)
                loss = (lam * F.cross_entropy(out, yb, weight=cls_w, label_smoothing=label_smoothing)
                        + (1.0 - lam) * F.cross_entropy(out, yb2, weight=cls_w, label_smoothing=label_smoothing))
            else:
                out = model(xb)
                loss = F.cross_entropy(out, yb, weight=cls_w, label_smoothing=label_smoothing)
            loss.backward()
            opt.step()
        if ep >= epochs - swa_last:
            swa_states.append({k: v.detach().cpu().clone() for k, v in model.state_dict().items()})

    # SWA weight averaging + exact BN running-stat recomputation on training data
    avg = {k: (sum(s[k].float() for s in swa_states) / len(swa_states)).to(device) for k in swa_states[0]}
    model.load_state_dict({k: v.to(model.state_dict()[k].dtype) for k, v in avg.items()})
    model.train()
    with torch.no_grad():
        model[2].reset_running_stats()
        model[2].momentum = None
        for s0 in range(0, n_tr, 2048):
            model(x_tr[s0:s0 + 2048])

    st = {k: v.detach().cpu().numpy() for k, v in model.state_dict().items()}
    scale = st["2.weight"] / np.sqrt(st["2.running_var"] + 1e-5)
    w1 = st["1.weight"] * scale[:, None]
    b1 = (st["1.bias"] - st["2.running_mean"]) * scale + st["2.bias"]
    if use_z:
        zm, mt = z_mult[0], mu_tr[0]
        b1 = b1 - w1 @ (mt * zm)
        w1 = w1 * zm[None, :]
    return w1.astype(np.float32), b1.astype(np.float32), st["5.weight"].astype(np.float32), st["5.bias"].astype(np.float32)


def _collapse_ensemble(branches: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]):
    """Exact collapse of M 1-hidden-layer GELU MLPs into one single-layer GELU MLP."""
    m = len(branches)
    hidden = np.concatenate([b[0] for b in branches], axis=0)
    shift = np.concatenate([b[1] for b in branches], axis=0)
    output = np.concatenate([b[2] / m for b in branches], axis=1)
    bias = np.mean([b[3] for b in branches], axis=0)
    return hidden, shift, output, bias


def _fit_temperature(logits: np.ndarray, targets: np.ndarray) -> float:
    """Fit scalar temperature T > 0 strictly on internal dev logits to minimize NLL.

    Mixup + label smoothing softens raw logits; dividing by T restores sharp calibrated logits.
    """
    lt = torch.tensor(logits, dtype=torch.float32)
    yt = torch.tensor(targets, dtype=torch.long)
    best_t, best_nll = 1.0, float("inf")
    for t in np.linspace(0.55, 1.35, 81):
        nll = float(F.cross_entropy(lt / float(t), yt).item())
        if nll < best_nll:
            best_nll, best_t = nll, float(t)
    # Fine grid around best_t
    for t in np.linspace(max(0.50, best_t - 0.02), best_t + 0.02, 41):
        nll = float(F.cross_entropy(lt / float(t), yt).item())
        if nll < best_nll:
            best_nll, best_t = nll, float(t)
    return best_t


def train_unified(features: np.ndarray, names: list[str], *, skip_dev: bool = False):
    device = torch.device("mps" if torch.backends.mps.is_available() else "cpu")
    labels, ids = np.unique(names, return_inverse=True)
    features[:, :512] = unit(features[:, :512])
    n_cls = len(labels)

    branch_specs = (
        dict(seed=2026, width=704, use_z=False, lr=3.0e-3),
        dict(seed=2127, width=704, use_z=True, lr=2.7e-3),
    )

    temp = 1.0
    if not skip_dev:
        # Internal 95/5 dev split strictly from training cache for monitoring + NLL temperature calibration
        rng = np.random.default_rng(2026)
        perm = rng.permutation(len(ids))
        n_dev = min(3000, max(500, len(ids) // 15))
        dev_idx, tr_idx = perm[:n_dev], perm[n_dev:]
        x_tr_raw, dev_center = prepare(features[tr_idx])
        x_dev_raw, _ = prepare(features[dev_idx], dev_center)
        dev_counts = np.bincount(ids[tr_idx], minlength=n_cls).astype(np.float32)
        dev_branches = [
            _train_branch(x_tr_raw, ids[tr_idx], n_cls, dev_counts, device, **spec)
            for spec in branch_specs
        ]
        dh, ds, do, db = _collapse_ensemble(dev_branches)
        h = x_dev_raw @ dh.astype(np.float16).astype(np.float32).T + ds
        h *= 0.5 * (1.0 + np.tanh(0.79788456 * (h + 0.044715 * h ** 3)))
        logits_dev = h @ do.astype(np.float16).astype(np.float32).T + db
        y_dev = ids[dev_idx]
        acc1 = float((logits_dev.argmax(1) == y_dev).mean())
        acc3 = float((np.argpartition(-logits_dev, 3, axis=1)[:, :3] == y_dev[:, None]).any(1).mean())
        raw_nll = float(F.cross_entropy(torch.tensor(logits_dev), torch.tensor(y_dev, dtype=torch.long)).item())
        temp = _fit_temperature(logits_dev, y_dev)
        cal_nll = float(F.cross_entropy(torch.tensor(logits_dev / temp), torch.tensor(y_dev, dtype=torch.long)).item())
        print(
            f"  [Unified CLIP Head 2x704=1408] internal dev (n={n_dev}): "
            f"top1={acc1*100:.2f}% top3={acc3*100:.2f}% nll={raw_nll:.4f} -> cal_nll={cal_nll:.4f} (T={temp:.3f}, mult={1/temp:.3f})",
            flush=True,
        )

    # Train final collapsed 2x704=1408 SWA ensemble on 100% of extracted training features (zero validation leakage)
    x_all, center = prepare(features)
    all_counts = np.bincount(ids, minlength=n_cls).astype(np.float32)
    final_branches = [
        _train_branch(x_all, ids, n_cls, all_counts, device, **spec)
        for spec in branch_specs
    ]
    hidden, shift, output, bias = _collapse_ensemble(final_branches)
    # Fold internal-dev NLL-optimal temperature directly into final linear output layer
    output = output / temp
    bias = bias / temp

    # Compute per-class CLIP-512 cosine prototypes and quantiles (for ALL 203 classes!)
    clip512 = features[:, :512]
    centers = np.zeros((n_cls, 512), dtype=np.float32)
    limits = np.zeros((3, n_cls), dtype=np.float32)
    for cid in range(n_cls):
        mat = clip512[ids == cid]
        c = mat.mean(axis=0)
        c /= max(float(np.linalg.norm(c)), 1e-8)
        centers[cid] = c
        sims = mat @ c
        limits[0, cid] = float(np.quantile(sims, 0.15))
        limits[1, cid] = float(np.quantile(sims, 0.50))
        limits[2, cid] = float(np.quantile(sims, 0.85))
    global_center = centers.mean(axis=0)
    global_center /= max(float(np.linalg.norm(global_center)), 1e-8)

    return {
        "names": labels,
        "center": center.astype(np.float32),
        "hidden": hidden.astype(np.float16),
        "shift": shift.astype(np.float32),
        "output": output.astype(np.float16),
        "bias": bias.astype(np.float32),
        "centers": centers.astype(np.float16),
        "limits": limits.astype(np.float32),
        "global_center": global_center.astype(np.float32),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("encoder", type=Path)
    parser.add_argument("--cache", type=Path, required=True, help="Feature cache NPZ path (outside repo)")
    parser.add_argument("--per-class", type=int, default=220)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, default=ROOT / "backend/app/data/dish_unified_clip.npz")
    parser.add_argument("--skip-dev", action="store_true", help="Skip 95/5 dev monitoring and train final 100% model directly")
    args = parser.parse_args()

    _, names, features = extract_parallel(args.manifest, args.encoder, args.per_class, args.workers, args.cache)
    params = train_unified(features, names, skip_dev=args.skip_dev)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(args.out, **params)
    sz = args.out.stat().st_size
    print(f"Saved unified MobileCLIP2 head to {args.out} ({sz / 1048576:.2f} MiB / {sz / 1e6:.2f} MB, width={params['shift'].size}, {len(params['names'])} classes)", flush=True)


if __name__ == "__main__":
    main()
