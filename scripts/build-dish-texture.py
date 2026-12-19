"""Train the phone extension on whole and close-up views of each training photo.

The image input is the same as build-dish-heads. Run from an isolated
environment with torch, onnx, onnxruntime, numpy, OpenCV, Pillow and Node.
No photos, file names or account data are serialized with the coefficients.
"""
import argparse
import base64
from collections import Counter
import json
import math
from pathlib import Path
import runpy

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def extract(manifest, *, detail=False):
    from PIL import Image, ImageOps

    script = runpy.run_path(str(SCRIPTS / "build-dish-heads.py"))
    graph = runpy.run_path(str(SCRIPTS / "build-grocery-encoder.py"))["build"](recipe=True, texture=True)
    session = script["session"](graph.SerializeToString())
    records = json.loads(manifest.read_text())
    maps = np.empty((len(records), 100, 256), np.uint8)
    pooled = np.empty((len(records), 512), np.float32)
    names = []
    for i, (filename, name) in enumerate(records):
        with Image.open(manifest.parent / filename) as image:
            pixels = np.asarray(ImageOps.exif_transpose(image).convert("RGB"))
        pixels = script["detail_view" if detail else "mobile_view"](pixels)
        tensor = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None], np.float32) - 128
        vector, features = session.run(None, {"pixels": tensor})
        pooled[i] = vector.ravel()
        maps[i] = features.reshape(256, 100).T
        names.append(name)
    return maps, pooled, names


def pack(values):
    return base64.b64encode(values.tobytes()).decode("ascii")


def dense(weight, bias):
    scale = np.max(np.abs(weight), axis=1) / 127
    if not np.isfinite(weight).all() or not np.isfinite(bias).all() or (scale <= 0).any():
        raise ValueError("Invalid dish classifier parameters")
    return dict(scale=pack(scale.astype("<f4")), bias=pack(bias.astype("<f4")),
                weights=pack(np.rint(weight / scale[:, None]).astype(np.int8)))


def compact_inputs(manifest, *, detail):
    # Match context.pool without materializing a second 100-cell float tensor.
    maps, pooled, names = extract(manifest, detail=detail)
    cells = np.empty((len(names), 25, 512), np.uint8)
    for offset in range(0, len(names), 384):
        batch = maps[offset:offset + 384].reshape(-1, 5, 2, 5, 2, 256)
        local = batch.transpose(0, 1, 3, 2, 4, 5).reshape(-1, 25, 4, 256)
        cells[offset:offset + len(batch), :, :256] = (local.sum(2, dtype=np.uint16) + 2) // 4
        cells[offset:offset + len(batch), :, 256:] = local.max(2)
    return cells, pooled, names


def base_names():
    raw = (ROOT / "miniprogram/dishmodel/weights.js").read_text()
    return json.loads(raw.split("module.exports =", 1)[1])["names"]


def train(manifest):
    import torch
    from torch import nn
    from torch.nn import functional as F

    class Compact(nn.Module):
        def __init__(self, count):
            super().__init__()
            self.local = nn.Sequential(nn.BatchNorm1d(512), nn.Linear(512, 128), nn.BatchNorm1d(128),
                                       nn.ReLU(), nn.Linear(128, 128), nn.BatchNorm1d(128), nn.ReLU())
            self.output = nn.Sequential(nn.BatchNorm1d(768), nn.Dropout(.32), nn.Linear(768, count))

        def forward(self, pixels, vector):
            x = F.dropout1d(pixels.float().transpose(1, 2), .065, self.training).transpose(1, 2)
            h = self.local(x.flatten(0, 1)).view(len(x), 25, 128)
            return self.output(torch.cat((h.mean(1), (h.square().mean(1) + 1e-5).sqrt(), vector), dim=1))

    rows = json.loads(manifest.read_text())
    counts = Counter(name for _, name in rows)
    old = base_names()
    if (len(dict(rows)) != len(rows) or not set(old) < set(counts) or min(counts.values()) < 10):
        raise ValueError("Require unique photos, all base labels, new labels and at least 10 examples per class")
    labels = old + sorted(set(counts) - set(old))
    lookup = {label: i for i, label in enumerate(labels)}
    primary, pooled, names = compact_inputs(manifest, detail=False)
    close, detail, other = compact_inputs(manifest, detail=True)
    if names != other or names != [name for _, name in rows]:
        raise ValueError("Inconsistent views in training manifest")
    torch.manual_seed(91)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    x = torch.as_tensor(np.concatenate([primary, close]), device=device)
    m = torch.as_tensor(np.concatenate([pooled, detail]), device=device)
    ids = np.array([lookup[name] for name in names], dtype=np.int64)
    y = torch.as_tensor(ids, device=device)
    model = Compact(len(labels)).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.004, weight_decay=.04)
    frequency = np.bincount(ids)
    weights = torch.tensor((frequency.mean() / frequency)**.8, dtype=torch.float32, device=device)
    epochs = 27
    for epoch in range(epochs):
        for group in optimizer.param_groups:
            group["lr"] = .004 * (.065 + .935 * math.cos(epoch / epochs * math.pi / 2)**2)
        for batch in torch.randperm(len(y), device=device).split(384):
            if len(batch) < 2:
                continue
            # Randomize the view without counting two crops as independent photos.
            indices = batch + torch.randint(2, (len(batch),), device=device) * len(y)
            optimizer.zero_grad(set_to_none=True)
            logits = model(x[indices], m[indices])
            loss = F.cross_entropy(logits, y[batch], weight=weights, label_smoothing=.025)
            loss.backward()
            optimizer.step()
    return dict(names=np.array(labels), **{k: v.detach().cpu().numpy() for k, v in model.state_dict().items()})


def export(net):
    names = net["names"].tolist()
    base = base_names()
    if names[:len(base)] != base or len(names) <= len(base) or len(set(names)) != len(names):
        raise ValueError("The extension must append unique labels after the original model")

    def stats(key):
        scale = net[key + ".weight"] / np.sqrt(net[key + ".running_var"] + 1e-5)
        return scale, net[key + ".bias"] - scale * net[key + ".running_mean"]

    def norm(key, width):
        scale, bias = stats(key)
        if scale.shape != (width,) or bias.shape != (width,) or not np.isfinite(scale).all() or not np.isfinite(bias).all():
            raise ValueError("Invalid normalization parameters")
        return dict(scale=pack(scale.astype("<f4")), bias=pack(bias.astype("<f4")))

    def layer(key, shape, normalization=None):
        weight, bias = net[key + ".weight"], net[key + ".bias"]
        if weight.shape != shape or bias.shape != (shape[0],):
            raise ValueError("Invalid layer shape")
        if normalization:
            scale, offset = stats(normalization)
            weight, bias = weight * scale[:, None], bias * scale + offset
        return dense(weight, bias)

    params = dict(names=base, extra=names[len(base):], pixels=norm("local.0", 512),
                  first=layer("local.1", (128, 512), "local.2"),
                  second=layer("local.4", (128, 128), "local.5"),
                  features=norm("output.0", 768), output=layer("output.2", (len(names), 768)))
    js = "// Generated by scripts/build-dish-texture.py\nmodule.exports = "
    target = ROOT / "miniprogram/dishmodel/texture.js"
    payload = (js + json.dumps(params, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    size = sum(p.stat().st_size for p in target.parent.rglob("*") if p.is_file() and p != target)
    if size + len(payload) >= 2**21:
        raise ValueError("Dish model subpackage would exceed the size limit")
    runpy.run_path(str(SCRIPTS / "build-dish-heads.py"))["publish"]({target: payload})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("manifest", nargs="?", type=Path)
    source.add_argument("--checkpoint", type=Path)
    parser.add_argument("--save", type=Path, help="Store training weights outside the deployed model")
    args = parser.parse_args()
    if args.checkpoint:
        with np.load(args.checkpoint, allow_pickle=False) as saved:
            model = dict(saved)
    else:
        model = train(args.manifest)
    if args.save:
        np.savez(args.save, **model)
    export(model)
