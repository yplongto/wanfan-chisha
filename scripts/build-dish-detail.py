"""Offline training for the multi-output MobileCLIP image encoder."""
import argparse
from collections import Counter
import io
import json
import math
from pathlib import Path
import runpy
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.dish_detail import prepare


def extract(manifest, encoder):
    session = runpy.run_path(str(ROOT / "scripts/build-dish-heads.py"))["session"](str(encoder))
    records = json.loads(manifest.read_text())
    counts = Counter(name for _, name in records)
    if len(counts) < 3 or min(counts.values()) < 10:
        raise ValueError("Provide at least 10 training images per class and at least three classes")
    if len({path for path, _ in records}) != len(records):
        raise ValueError("Duplicate image paths in training manifest")
    matrix = np.empty((len(records), 3072), dtype=np.float32)
    for i, (path, _) in enumerate(records):
        image = cv2.imread(str(manifest.parent / path))
        if image is None:
            raise ValueError(f"Cannot read training image at manifest row {i + 1}")
        rgb = image[:, :, ::-1]
        image = cv2.resize(rgb, (256, 256), interpolation=cv2.INTER_CUBIC)
        x = np.ascontiguousarray(image.transpose(2, 0, 1)[None], np.float32) / 255
        matrix[i] = session.run(["dish_features"], {session.get_inputs()[0].name: x})[0][0]
    return matrix, [name for _, name in records]


def train(matrix, names, *, resume=None):
    import torch as t
    from torch import nn

    t.manual_seed(72)
    device = "mps" if t.backends.mps.is_available() else "cpu"
    labels, idx = np.unique(names, return_inverse=True)
    if resume is not None and not np.array_equal(resume["names"], labels):
        raise ValueError("The checkpoint has a different label order")
    values, center = prepare(matrix, resume["center"] if resume is not None else None)
    if not np.isfinite(values).all() or len(values) != len(names):
        raise ValueError("Check the input features")
    x = t.tensor(values, device=device)
    y = t.tensor(idx, device=device, dtype=t.long)
    model = nn.Sequential(nn.Dropout(.19), nn.Linear(3072, 512), nn.BatchNorm1d(512),
                          nn.GELU(), nn.Dropout(.48), nn.Linear(512, len(labels))).to(device)
    epochs, rate, weights = 23, .0025, None
    if resume is not None:
        model.load_state_dict({key: t.from_numpy(resume[key]) for key in model.state_dict()})
        epochs, rate = 14, .001
        # Replay a bounded sample per old label alongside all new photos.
        # Attenuate the prior shift toward the most recently expanded dishes.
        weights = t.tensor((np.bincount(idx).mean() / np.bincount(idx)) ** .65, dtype=t.float32, device=device)
    optimizer = t.optim.AdamW(model.parameters(), lr=rate, weight_decay=.04)
    for epoch in range(epochs):
        for group in optimizer.param_groups:
            group["lr"] = rate * (.07 + .93 * math.cos(epoch / epochs * math.pi / 2)**2)
        for batch in t.randperm(len(y), device=device).split(384):
            if len(batch) < 2:
                continue
            optimizer.zero_grad(set_to_none=True)
            loss = nn.functional.cross_entropy(model(x[batch]), y[batch], weight=weights, label_smoothing=.04)
            loss.backward()
            optimizer.step()
    return dict(center=center, names=labels, **{key: v.detach().cpu().numpy() for key, v in model.state_dict().items()})


def update_expert(previous, current):
    """Average a fine-tuned head with its starting point, preserving the feature space."""
    if (not np.array_equal(previous["names"], current["names"])
            or not np.array_equal(previous["center"], current["center"])):
        raise ValueError("Incompatible expert labels or feature normalization")
    updated = {}
    for key in previous:
        a, b = previous[key], current[key]
        if a.shape != b.shape:
            raise ValueError("Incompatible expert parameters")
        updated[key] = (a + b) * .5 if a.dtype.kind == "f" else b
    return updated


def combine(previous, current, old_records, update_records):
    """Compile both heads into one affine/GELU/affine pass with a shared input.

    Use the incremental learner most for dishes with many genuinely new
    examples. Replayed old photos do not count toward the new fraction.
    """
    labels = current["names"]
    if (not np.array_equal(previous["names"], labels)
            or not np.array_equal(previous["center"], current["center"])):
        raise ValueError("Both heads must share labels and a normalization center")
    old_paths = dict(old_records)
    if len(old_paths) != len(old_records) or len(dict(update_records)) != len(update_records):
        raise ValueError("Training manifests contain duplicate paths")
    if any(path in old_paths and old_paths[path] != label for path, label in update_records):
        raise ValueError("A replayed label changed")
    known = Counter(old_paths.values())
    added = Counter(label for path, label in update_records if path not in old_paths)
    if set(known) != set(labels) or not set(added) <= set(labels):
        raise ValueError("Training manifests do not match checkpoint labels")
    old = np.array([known[label] for label in labels], dtype=np.float32)
    new = np.array([added[label] for label in labels], dtype=np.float32)
    mix = .9 * (.15 + .85 * new / (new + old))
    combined = dict(names=labels, center=current["center"])
    for key in ("1.weight", "1.bias", "2.weight", "2.bias", "2.running_mean", "2.running_var"):
        combined[key] = np.concatenate([previous[key], current[key]], axis=0)
    combined["5.weight"] = np.concatenate([(1 - mix[:, None]) * previous["5.weight"],
                                           mix[:, None] * current["5.weight"]], axis=1)
    # Offset part of the old prior so popular classes do not dominate a tie.
    prior = np.log(old)
    combined["5.bias"] = ((1 - mix) * previous["5.bias"] + mix * current["5.bias"]
                          - .35 * (prior - prior.mean()))
    return combined


def export(net, *, expanded=False):
    path = ROOT / "backend/app/data/dish_detail.npz"
    with np.load(path.with_name("dish_head.npz"), allow_pickle=False) as fallback:
        if expanded:
            if not set(fallback["names"]) < set(net["names"]) or len(set(net["names"])) != len(net["names"]):
                raise ValueError("The expansion must include the existing dishes and at least one new label")
            path = path.with_name("dish_expanded.npz")
        elif not np.array_equal(net["names"], fallback["names"]):
            raise ValueError("Dish labels must match the existing head")
    scale = net["2.weight"] / np.sqrt(net["2.running_var"] + 1e-5)
    hidden = net["1.weight"] * scale[:, None]
    shift = (net["1.bias"] - net["2.running_mean"]) * scale + net["2.bias"]
    if not all(np.isfinite(param).all() for param in (net["center"], hidden, shift, net["5.weight"], net["5.bias"])):
        raise ValueError("Invalid dish parameters")
    buf = io.BytesIO()
    np.savez_compressed(buf, names=net["names"], center=net["center"],
                        hidden=hidden.astype(np.float16), shift=shift,
                        output=net["5.weight"].astype(np.float16), bias=net["5.bias"])
    runpy.run_path(str(ROOT / "scripts/build-dish-heads.py"))["publish"]({path: buf.getvalue()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("encoder", type=Path)
    parser.add_argument("--resume", type=Path, help="Previous full precision checkpoint for incremental training")
    parser.add_argument("--save", type=Path, help="Save the new full precision checkpoint outside the application")
    parser.add_argument("--previous-manifest", type=Path, help="Compile old and updated heads using sample counts")
    parser.add_argument("--base-head", type=Path, help="Keep the original expert and update the second one")
    parser.add_argument("--base-split", type=Path, help="Manifest used to compile the original two experts")
    parser.add_argument("--expanded", action="store_true", help="Train an auxiliary classifier with new and replayed classes")
    parser.add_argument("--train-only", action="store_true", help="Save a teacher checkpoint without replacing service weights")
    args = parser.parse_args()
    if args.train_only and (not args.save or args.previous_manifest or args.base_head or args.base_split):
        parser.error("--train-only requires --save and cannot be combined with deployment head options")
    if (args.base_head or args.base_split) and not (args.base_head and args.base_split and args.previous_manifest):
        parser.error("--base-head and --base-split require each other, --previous-manifest and --resume")
    if args.previous_manifest and not args.resume:
        parser.error("--previous-manifest requires --resume")
    initial = None
    if args.resume:
        with np.load(args.resume, allow_pickle=False) as data:
            initial = dict(data)
    net = train(*extract(args.manifest, args.encoder), resume=initial)
    if args.save:
        np.savez(args.save, **net)
    if args.train_only:
        raise SystemExit(0)
    if args.base_head:
        with np.load(args.base_head, allow_pickle=False) as data:
            net = combine(data, update_expert(initial, net), json.loads(args.previous_manifest.read_text()),
                          json.loads(args.base_split.read_text()))
    elif args.previous_manifest:
        net = combine(initial, net, json.loads(args.previous_manifest.read_text()), json.loads(args.manifest.read_text()))
    export(net, expanded=args.expanded)
