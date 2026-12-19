"""Calibrate per-dish similarity from a training manifest, never from validation data."""
import argparse
from collections import Counter
import io
import json
from pathlib import Path
import runpy

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-8)


def fit(embedding, names):
    if embedding.shape != (len(names), 512) or not np.isfinite(embedding).all():
        raise ValueError("Expected finite image vectors")
    if len(set(names)) < 3 or min(Counter(names).values()) < 10 or (np.linalg.norm(embedding, axis=1) == 0).any():
        raise ValueError("Require at least 10 valid training images for each class")
    labels, indices = np.unique(names, return_inverse=True)
    x = unit(embedding)
    centers = np.zeros((len(labels), 512), dtype=np.float32)
    np.add.at(centers, indices, x)
    centers = unit(centers)
    cosine = np.einsum("ij,ij->i", x, centers[indices])
    limits = np.stack([np.percentile(cosine[indices == i], [5, 12, 50])
                       for i in range(len(labels))], axis=1).astype(np.float32)
    return dict(names=labels, centers=centers, limits=limits)


def export(params, *, preview=False):
    path = ROOT / "backend/app/data" / ("dish_preview_centers.npz" if preview else "dish_centers.npz")
    with np.load(path.with_name("dish_head.npz"), allow_pickle=False) as base:
        if not np.array_equal(params["names"], base["names"]):
            raise ValueError("Inconsistent dish labels")
    buf = io.BytesIO()
    np.savez_compressed(buf, **params)
    runpy.run_path(str(ROOT / "scripts/build-dish-heads.py"))["publish"]({path: buf.getvalue()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("encoder", type=Path)
    parser.add_argument("--preview", action="store_true", help="Write calibration for the thumbnail endpoint only")
    args = parser.parse_args()
    detail = runpy.run_path(str(ROOT / "scripts/build-dish-detail.py"))
    features, names = detail["extract"](args.manifest, args.encoder)
    export(fit(features[:, :512], names), preview=args.preview)
