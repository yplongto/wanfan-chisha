"""Offline-only training and export of the phone's local dish classifier.

The image input is the same as build-dish-heads. Run from an isolated
environment with torch, onnx, onnxruntime, numpy, OpenCV, Pillow and Node.
No photos, file names or account data are serialized with the coefficients.
"""
import argparse
import base64
import json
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


def train(maps, pooled, names):
    import math
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    class Classifier(nn.Module):
        def __init__(self, count):
            super().__init__()
            self.fc = nn.Linear(256, 256)
            self.bn = nn.BatchNorm1d(256)
            self.fuse = nn.Linear(256, 256)
            self.bn2 = nn.BatchNorm1d(256)
            self.fc2 = nn.Sequential(nn.Dropout(.33), nn.Linear(768, count))

        def forward(self, pixels, vector):
            x = pixels.float() / 40 - .6
            if self.training:
                jitter = torch.empty(x.shape[0], 1, 256, device=x.device).uniform_(.93, 1.07)
                x = F.dropout1d((x * jitter).transpose(1, 2), .11, True).transpose(1, 2)
            folded = self.bn(self.fc(x).flatten(0, 1)).relu()
            patches = self.bn2(self.fuse(folded)).relu().reshape(-1, 100, 256).mean(1)
            inputs = torch.cat((F.normalize(patches, dim=1) * 9, F.normalize(vector, dim=1) * 6), dim=1)
            return self.fc2(inputs)

    torch.manual_seed(54)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    classes, targets = np.unique(names, return_inverse=True)
    center = pooled.mean(axis=0)
    m = torch.from_numpy(pooled - center).to(device)
    x = torch.from_numpy(maps).to(device)
    y = torch.tensor(targets, dtype=torch.long, device=device)
    model = Classifier(len(classes)).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.004, weight_decay=.04)
    for epoch in range(23):
        for group in optimizer.param_groups:
            group["lr"] = .004 * (.1 + .9 * math.cos(epoch / 23 * math.pi / 2) ** 2)
        for batch in torch.randperm(len(y), device=device).split(256):
            optimizer.zero_grad(set_to_none=True)
            logits = model(x[batch], m[batch])
            loss = F.cross_entropy(logits, y[batch], label_smoothing=.035)
            loss.backward()
            optimizer.step()
    return {"names": classes, "mean": center, **{k: v.detach().cpu().numpy() for k, v in model.state_dict().items()}}


def pack(values):
    return base64.b64encode(values.tobytes()).decode("ascii")


def dense(weight, bias):
    scale = np.max(np.abs(weight), axis=1) / 127
    if not np.isfinite(weight).all() or not np.isfinite(bias).all() or (scale <= 0).any():
        raise ValueError("Invalid dish classifier parameters")
    return dict(scale=pack(scale.astype("<f4")), bias=pack(bias.astype("<f4")),
                weights=pack(np.rint(weight / scale[:, None]).astype(np.int8)))


def export(net):
    if len(net["names"]) != len(set(net["names"])) or len(net["names"]) < 3:
        raise ValueError("Invalid dish labels")

    def folded(affine, normalization, *, first=False):
        # Fold batch statistics and input normalization before quantizing.
        scale = net[normalization + ".weight"] / np.sqrt(net[normalization + ".running_var"] + 1e-5)
        matrix = net[affine + ".weight"] * scale[:, None]
        bias = ((net[affine + ".bias"] - net[normalization + ".running_mean"]) * scale
                + net[normalization + ".bias"])
        if first:
            bias -= .6 * matrix.sum(axis=1)
            matrix /= 40
        return dense(matrix, bias)

    params = dict(names=net["names"].tolist(), mean=pack(net["mean"].astype("<f4")),
                  patches=folded("fc", "bn", first=True), fused=folded("fuse", "bn2"),
                  logits=dense(net["fc2.1.weight"], net["fc2.1.bias"]))
    # The old classifier supplies class order and ingredient hints even
    # when the texture network runs. Reject incompatible model pairs.
    model = ROOT / "miniprogram/dishmodel/texture.js"
    source = model.with_name("weights.js").read_text().split("module.exports =", 1)[1]
    if params["names"] != json.loads(source)["names"]:
        raise ValueError("Rebuild dishmodel/weights.js with the same labels before exporting texture.js")
    js = "// Generated by scripts/build-dish-texture.py\nmodule.exports = "
    payload = (js + json.dumps(params, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    runpy.run_path(str(SCRIPTS / "build-dish-heads.py"))["publish"]({model: payload})
    print(f"Exported {len(net['names'])} classes, {model.stat().st_size} bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    export(train(*extract(parser.parse_args().manifest)))
