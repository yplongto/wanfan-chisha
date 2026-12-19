"""Train the phone context model from [relative path, label, view] training rows.

View 0 is the full view, 1 the second crop, and 2 bilinear downsampling.
Only the 25-cell classifier is exported. No training photos ship with it.
"""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import runpy

import cv2
import numpy as np

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
TEXTURE = runpy.run_path(str(SCRIPTS / "build-dish-texture.py"))


def reduce_map(patches):
    cells = patches.reshape(5, 2, 5, 2, 256).transpose(0, 2, 1, 3, 4).reshape(25, 4, 256)
    means = (cells.sum(axis=1, dtype=np.uint16) + 2) // 4
    return np.concatenate([means, cells.max(axis=1)], axis=1).astype(np.uint8)


def extract(manifest):
    script = runpy.run_path(str(SCRIPTS / "build-dish-heads.py"))
    graph = runpy.run_path(str(SCRIPTS / "build-grocery-encoder.py"))["build"](recipe=True, texture=True)
    session = script["session"](graph.SerializeToString())
    rows = json.loads(manifest.read_text())
    labels = [name for _, name, _ in rows]
    counts = Counter(labels)
    if len(counts) < 3 or min(counts.values()) < 10 or len(set(path for path, _, _ in rows)) != len(rows):
        raise ValueError("Require unique training images and at least 10 records per class")
    cells = np.empty((len(rows), 25, 512), dtype=np.uint8)
    pooled = np.empty((len(rows), 512), dtype=np.float32)
    for i, (filename, _, view) in enumerate(rows):
        image = cv2.imread(str(manifest.parent / filename))
        if image is None or view not in (0, 1, 2):
            raise ValueError(f"Invalid training input at row {i + 1}")
        rgb = image[:, :, ::-1]
        pixels = (script["detail_view"](rgb) if view == 1 else
                  script["mobile_view"](rgb, interpolation=cv2.INTER_LINEAR if view == 2 else cv2.INTER_AREA))
        tensor = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None], np.float32) - 128
        vector, local = session.run(None, {"pixels": tensor})
        cells[i] = reduce_map(local.reshape(256, 100).T.astype(np.uint8))
        pooled[i] = vector.ravel()
    return cells, pooled, labels


def train(cells, pooled, labels):
    import torch
    from torch import nn
    from torch.nn import functional as F

    class Context(nn.Module):
        def __init__(self, count):
            super().__init__()
            self.cells = nn.Sequential(nn.BatchNorm1d(512), nn.Linear(512, 224), nn.BatchNorm1d(224), nn.ReLU(),
                                       nn.Linear(224, 224), nn.BatchNorm1d(224), nn.ReLU())
            self.head = nn.Sequential(nn.BatchNorm1d(960), nn.Dropout(.28), nn.Linear(960, 320),
                                      nn.BatchNorm1d(320), nn.ReLU(), nn.Dropout(.34), nn.Linear(320, count))

        def forward(self, values, vector):
            x = F.dropout1d(values.float().transpose(1, 2), .055, self.training).transpose(1, 2)
            h = self.cells(x.flatten(0, 1)).view(len(x), 25, 224)
            return self.head(torch.cat([h.mean(1), (h.square().mean(1) + 1e-5).sqrt(), vector], 1))

    torch.manual_seed(41)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    names, ids = np.unique(labels, return_inverse=True)
    x = torch.as_tensor(cells, device=device)
    m = torch.as_tensor(pooled, device=device)
    y = torch.tensor(ids, dtype=torch.long, device=device)
    model = Context(len(names)).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.003, weight_decay=.035)
    counts = np.bincount(ids)
    weights = torch.tensor((counts.mean() / counts)**.55, dtype=torch.float32, device=device)
    for epoch in range(24):
        for group in optimizer.param_groups:
            group["lr"] = .003 * (.08 + .92 * math.cos(epoch / 24 * math.pi / 2)**2)
        for batch in torch.randperm(len(y), device=device).split(384):
            if len(batch) < 2:
                continue
            optimizer.zero_grad(set_to_none=True)
            logits = model(x[batch], m[batch])
            loss = F.cross_entropy(logits, y[batch], weight=weights, label_smoothing=.035)
            loss.backward()
            optimizer.step()
    return {"names": names, **{k: v.detach().cpu().numpy() for k, v in model.state_dict().items()}}


def export(net, texture_manifest):
    folder = ROOT / "miniprogram/dishmodel"
    names = net["names"].tolist()
    if json.loads((folder / "weights.js").read_text().split("module.exports =", 1)[1])["names"] != names:
        raise ValueError("Mismatched device class order")

    def stats(key):
        scale = net[key + ".weight"] / np.sqrt(net[key + ".running_var"] + 1e-5)
        return scale, net[key + ".bias"] - scale * net[key + ".running_mean"]

    def norm(key):
        scale, bias = stats(key)
        if not np.isfinite(scale).all() or not np.isfinite(bias).all():
            raise ValueError("Invalid normalization")
        return dict(scale=TEXTURE["pack"](scale.astype("<f4")), bias=TEXTURE["pack"](bias.astype("<f4")))

    def layer(key, bn=None):
        weight, bias = net[key + ".weight"], net[key + ".bias"]
        if bn:
            scale, shift = stats(bn)
            weight, bias = weight * scale[:, None], bias * scale + shift
        return TEXTURE["dense"](weight, bias)

    counts = Counter(label for _, label in json.loads(texture_manifest.read_text()))
    if set(names) != set(counts):
        raise ValueError("The texture training labels do not match")
    prior = np.log(np.array([counts[name] for name in names], dtype=np.float32))
    prior = TEXTURE["pack"]((prior - prior.mean()).astype("<f4"))
    params = dict(names=names, prior=prior, pixels=norm("cells.0"), first=layer("cells.1", "cells.2"),
                  second=layer("cells.4", "cells.5"), features=norm("head.0"),
                  hidden=layer("head.2", "head.3"), output=layer("head.6"))
    prefix = "// Generated by scripts/build-dish-context.py\nmodule.exports = "
    payload = (prefix + json.dumps(params, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    target = folder / "context-weights.js"
    if sum(p.stat().st_size for p in folder.rglob("*") if p.is_file() and p != target) + len(payload) >= 2**21:
        raise ValueError("Dish model subpackage would exceed the size limit")
    runpy.run_path(str(SCRIPTS / "build-dish-heads.py"))["publish"]({target: payload})


def export_prior(manifest):
    """Calibrate the vote using training frequencies, keyed by label."""
    folder = ROOT / "miniprogram/dishmodel"
    labels = json.loads((folder / "weights.js").read_text().split("module.exports =", 1)[1])["names"]
    records = json.loads(manifest.read_text())
    counts = Counter(name for _, name in records)
    if len(dict(records)) != len(records) or set(counts) != set(labels):
        raise ValueError("Invalid context training manifest")
    prior = np.log([counts[label] for label in labels])
    values = dict(zip(labels, (.30 * (prior - prior.mean()).round(5)).round(5).tolist()))
    prefix = "// Generated from training class counts by scripts/build-dish-context.py\nmodule.exports = "
    payload = (prefix + json.dumps(values, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    runpy.run_path(str(SCRIPTS / "build-dish-heads.py"))["publish"]({folder / "class-prior.js": payload})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("texture_manifest", type=Path, nargs="?")
    parser.add_argument("--prior-only", action="store_true", help="Rebuild class frequencies only")
    parser.add_argument("--save", type=Path)
    args = parser.parse_args()
    if args.prior_only:
        export_prior(args.manifest)
        raise SystemExit(0)
    if not args.texture_manifest:
        parser.error("texture_manifest is required to train the context model")
    model = train(*extract(args.manifest))
    if args.save:
        np.savez(args.save, **model)
    export(model, args.texture_manifest)
