"""Build both recognition heads from a private, labeled training manifest.

The manifest is a JSON array of [relative photo path, confirmed dish name].
Keep validation images out of it. No input photos or paths go in the outputs.
"""
import argparse
import base64
import json
import io
import tempfile
import runpy
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


def fit(features, labels, *, paired=False):
    from sklearn.svm import LinearSVC

    names, indices = np.unique(labels, return_inverse=True)
    # A few popular dishes have several hundred images each. Limit their
    # influence on the global center without dropping viewpoints.
    weights = (np.minimum(1., (120 if paired else 60) / np.bincount(indices)) ** .8)[indices].astype(np.float32)
    normalized = unit(features)
    center = np.average(normalized, axis=0, weights=weights)
    x = unit(normalized - center)
    svm = LinearSVC(C=.35 if paired else .5, dual=True, tol=.003, max_iter=200, random_state=42).fit(x, labels)
    return names, center, svm.coef_.astype(np.float32), svm.intercept_.astype(np.float32)


def mobile_view(rgb, *, interpolation=cv2.INTER_AREA):
    height, width = rgb.shape[:2]
    if width > 1.12 * height:
        frame = np.full((160, 160, 3), 255, np.uint8)
        h = max(1, round(height * 160 / width))
        y = (160 - h) // 2
        frame[y:y + h] = cv2.resize(rgb, (160, h), interpolation=interpolation)
        return frame
    side = max(1, round(min(width, height) * .94))
    x, y = (width - side) // 2, (height - side) // 2
    return cv2.resize(rgb[y:y + side, x:x + side], (160, 160), interpolation=interpolation)


def detail_view(rgb):
    """Second phone crop, preserving the white margin on wide photographs."""
    h, w = rgb.shape[:2]
    wide = w > 1.12 * h
    side = max(1, round((max(w, h) if wide else min(w, h)) * .8))
    x, y = (w - side) // 2, (h - side) // 2
    if wide:
        y -= round(h * .05)
    if y < 0:
        rgb = cv2.copyMakeBorder(rgb, -y, max(0, y + side - h), 0, 0, cv2.BORDER_CONSTANT, value=[255] * 3)
        y = 0
    return cv2.resize(rgb[y:y + side, x:x + side], (160, 160), interpolation=cv2.INTER_AREA)


def session(path):
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = opts.inter_op_num_threads = 1
    return ort.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"])


def encode(model, pixels):
    tensor = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None], np.float32)
    return model.run(None, {model.get_inputs()[0].name: tensor})[0].reshape(-1)


def extract(manifest, clip_path, *, server_only=False):
    cv2.setNumThreads(1)
    clip = session(str(clip_path))
    if not server_only:
        encoder = runpy.run_path(str(ROOT / "scripts/build-grocery-encoder.py"))["build"]
        mobile = session(encoder(recipe=True).SerializeToString())
    names, device, server, details = [], [], [], []
    for filename, label in json.loads(manifest.read_text()):
        with Image.open(manifest.parent / filename) as image:
            rgb = np.asarray(ImageOps.exif_transpose(image).convert("RGB"))
        names.append(label)
        if not server_only:
            device.append(encode(mobile, mobile_view(rgb).astype(np.float32) - 128))
            details.append(encode(mobile, detail_view(rgb).astype(np.float32) - 128))
        server.append(encode(clip, cv2.resize(rgb, (256, 256), interpolation=cv2.INTER_CUBIC).astype(np.float32) / 255))
    if server_only:
        return np.stack(server), names
    return names, np.stack(device), np.stack(server), np.stack(details)


def build(labels, device, server, details):
    counts = Counter(labels)
    if len(counts) < 3 or min(counts.values()) < 10:
        raise ValueError("Provide at least 10 examples of each of at least three dishes")
    for matrix in (device, server, details):
        if matrix.shape != (len(labels), 512) or not np.isfinite(matrix).all():
            raise ValueError("Invalid image features")
    names, center, model, bias = fit(device, labels)
    # Average the original and two-crop classifiers offline. The exported
    # model remains a single linear layer and costs one dot product per class.
    _, other_center, other_model, other_bias = fit(
        np.concatenate((device, details)), np.tile(labels, 2), paired=True
    )
    center = (center + other_center) / 2
    model = (model + other_model) / 2
    bias = (bias + other_bias) / 2
    ingredients = {}
    for line in Path(__file__).with_name("recipe-subjects.tsv").read_text().splitlines():
        fields = line.split("\t")
        if len(fields) == 3 and fields[0] in counts:
            ingredients[fields[0]] = fields[2].split()
    # Per-class scales retain small coefficients without a large JS array.
    scale = np.max(np.abs(model), axis=1) / 127
    if (scale <= 0).any():
        raise ValueError('Empty dish weight row')
    data = np.rint(model / scale[:, None]).astype(np.int8)

    def b64(a):
        return base64.b64encode(a.tobytes()).decode("ascii")

    payload = dict(names=names.tolist(), items=ingredients, center=b64(center.astype("<f4")), bias=b64(bias.astype("<f4")),
                   scale=b64(scale.astype("<f4")), weights=b64(data))
    js = "// Generated by scripts/build-dish-heads.py\nmodule.exports = "
    client = ROOT / "miniprogram/dishmodel/weights.js"
    for model_name in ("texture.js", "region-weights.js", "context-weights.js"):
        companion = client.with_name(model_name)
        if companion.exists():
            check = json.loads(companion.read_text().split("module.exports =", 1)[1])
            if check["names"] != payload["names"]:
                raise ValueError("Dish labels changed. Rebuild all dish models in an isolated output tree.")
    # Finish training and serialization before touching either installed file.
    encoded = (js + json.dumps(payload, ensure_ascii=False) + "\n").encode()
    publish({client: encoded, SERVER_MODEL: server_bytes(server, labels)})
    print(f"Built {len(counts)} classes from {len(labels)} examples")


def train_context(features, names):
    """Train a nonlinear companion to the linear head on the same 512 features."""
    import math
    import torch
    from torch import nn

    torch.manual_seed(89)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    labels, ids = np.unique(names, return_inverse=True)
    normalized = unit(features)
    center = normalized.mean(axis=0)
    x = torch.tensor(unit(normalized - center) * 18, device=device)
    y = torch.tensor(ids, dtype=torch.long, device=device)
    model = nn.Sequential(nn.Dropout(.15), nn.Linear(512, 512), nn.BatchNorm1d(512),
                          nn.GELU(), nn.Dropout(.45), nn.Linear(512, len(labels))).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.002, weight_decay=.05)
    for epoch in range(25):
        for group in optimizer.param_groups:
            group["lr"] = .002 * (.08 + .92 * math.cos(epoch / 25 * math.pi / 2) ** 2)
        for batch in torch.randperm(len(y), device=device).split(256):
            if len(batch) < 2:
                continue
            optimizer.zero_grad(set_to_none=True)
            loss = nn.functional.cross_entropy(model(x[batch]), y[batch], label_smoothing=.045)
            loss.backward()
            optimizer.step()
    return dict(names=labels, center=center, **{k: v.detach().cpu().numpy() for k, v in model.state_dict().items()})


def encode_server(linear, context):
    names, center, weights, bias = linear
    if not np.array_equal(names, context["names"]):
        raise ValueError("Dish labels do not match")
    scale = context["2.weight"] / np.sqrt(context["2.running_var"] + 1e-5)
    hidden = context["1.weight"] * scale[:, None] * 18
    shift = (context["1.bias"] - context["2.running_mean"]) * scale + context["2.bias"]
    buffer = io.BytesIO()
    np.savez_compressed(buffer, names=names, center=center,
                        weights=weights.astype(np.float16), bias=bias,
                        hidden=hidden.astype(np.float16), shift=shift, mean=context["center"],
                        output=context["5.weight"].astype(np.float16), intercept=context["5.bias"])
    return buffer.getvalue()


SERVER_MODEL = ROOT / "backend/app/data/dish_head.npz"


def publish(outputs):
    """Stage complete files and restore earlier replacements if a later move fails."""
    staged, previous = {}, {}
    try:
        for target, data in outputs.items():
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
                staged[target] = Path(stream.name)
                stream.write(data)
            staged[target].chmod(0o644)
        for target, path in staged.items():
            original = target.read_bytes() if target.exists() else None
            path.replace(target)
            previous[target] = original
    except BaseException:
        for target, original in previous.items():
            if original is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(original)
        raise
    finally:
        for path in staged.values():
            path.unlink(missing_ok=True)


def server_bytes(features, names):
    counts = Counter(names)
    if len(counts) < 3 or min(counts.values()) < 10 or not np.isfinite(features).all():
        raise ValueError("Expected finite feature vectors from at least 10 examples per class")
    return encode_server(fit(features, names), train_context(features, names))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("clip_model", type=Path)
    parser.add_argument("--server-only", action="store_true", help="Keep the existing on-device fallback")
    args = parser.parse_args()
    if args.server_only:
        publish({SERVER_MODEL: server_bytes(*extract(args.manifest, args.clip_model, server_only=True))})
    else:
        build(*extract(args.manifest, args.clip_model))
