"""Distil a small local dish matte from an offline training manifest.

The local matte is advisory. Original photos and cloud covers are unchanged.
The CLI can rebuild the weights from training images or an existing checkpoint.
"""
import argparse
import base64
import json
import math
from pathlib import Path
import runpy

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def examples(manifest, teacher):
    import cv2
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    model = ort.InferenceSession(str(teacher), sess_options=opts, providers=["CPUExecutionProvider"])
    mean = np.array([.485, .456, .406], np.float32)
    scale = np.array([.229, .224, .225], np.float32)
    rows = json.loads(manifest.read_text())
    if not rows or len({p for p, _ in rows}) != len(rows):
        raise ValueError("Empty or repeated training records")
    images, masks = [], []
    for file, _ in rows:
        src = cv2.imread(str(manifest.parent / file))
        if src is None:
            raise ValueError("Unreadable training photo")
        rgb = src[:, :, ::-1]
        resized = cv2.resize(rgb, (256, 256), interpolation=cv2.INTER_LINEAR)
        x = (resized.astype(np.float32) / 255 - mean) / scale
        mask = model.run(None, {model.get_inputs()[0].name: np.ascontiguousarray(x.transpose(2, 0, 1)[None])})[0][0, 0]
        normalized = (mask - mask.min()) / max(1e-6, mask.max() - mask.min())
        z = np.clip((normalized - .18) / .44, 0, 1)
        alpha = cv2.resize(z*z*(3-2*z), (80, 80), interpolation=cv2.INTER_AREA)
        quantized = np.rint(alpha * 255).astype(np.uint8)
        if .04 < (quantized > 128).mean() < .975:
            images.append(cv2.resize(rgb, (80, 80), interpolation=cv2.INTER_AREA))
            masks.append(quantized)
    return np.stack(images), np.stack(masks)


def train(images, masks):
    import torch
    from torch import nn
    from torch.nn import functional as F

    def layer(n, m, stride=1):
        return nn.Sequential(nn.Conv2d(n, m, 3, stride, 1, bias=False), nn.BatchNorm2d(m), nn.ReLU())

    class Preview(nn.Module):
        def __init__(self):
            super().__init__()
            self.a = layer(5, 8, 2)
            self.b = layer(8, 12, 2)
            self.c = layer(12, 16, 2)
            self.d = layer(16, 20, 2)
            self.e = layer(20, 20)
            self.f = layer(36, 12)
            self.g = layer(24, 8)
            self.h = layer(16, 6)
            self.out = nn.Conv2d(6, 1, 1)

        def forward(self, x):
            def link(a, b):
                return torch.cat([a, F.interpolate(b, scale_factor=2, mode="nearest")], 1)
            a = self.a(x)
            b = self.b(a)
            c = self.c(b)
            d = self.e(self.d(c))
            f = self.f(link(c, d))
            g = self.g(link(b, f))
            return self.out(self.h(link(a, g)))

    torch.manual_seed(114)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    x = torch.tensor(images, device=device)
    y = torch.tensor(masks, device=device)
    net = Preview().to(device, memory_format=torch.channels_last)
    opt = torch.optim.AdamW(net.parameters(), lr=.004, weight_decay=.015)
    u = (torch.arange(80, device=device, dtype=torch.float32) / 39.5 - 1).abs()
    for epoch in range(42):
        for group in opt.param_groups:
            group["lr"] = .004 * (.05 + .95 * math.cos(epoch / 42 * math.pi / 2)**2)
        for i, batch in enumerate(torch.randperm(len(x), device=device).split(96)):
            a, b = x[batch], y[batch]
            if i % 2:
                a, b = a.flip(2), b.flip(2)
            xx = u.view(1, 1, 1, 80).expand(len(a), 1, 80, 80)
            a = torch.cat([a.float().permute(0, 3, 1, 2) / 128 - 1, xx, xx.transpose(2, 3)], 1)
            if i % 3 == 0:
                a[:, :3] += torch.empty(len(a), 1, 1, 1, device=device).uniform_(-.09, .09)
            b = F.avg_pool2d(b[:, None].float() / 255, 2)
            opt.zero_grad(set_to_none=True)
            logits = net(a)
            z = logits.sigmoid()
            dice = 1 - (2 * (z * b).sum((2, 3)) + 1) / (z.sum((2, 3)) + b.sum((2, 3)) + 1)
            loss = F.binary_cross_entropy_with_logits(logits, b) + dice.mean()
            loss.backward()
            opt.step()
    return {key: value.detach().cpu().numpy() for key, value in net.state_dict().items()}


def export(net):
    def encode(x):
        return base64.b64encode(x.tobytes()).decode("ascii")

    layers = []
    for name in "abcdefgh":
        w = net[name + ".0.weight"]
        bn = name + ".1."
        scale = net[bn + "weight"] / np.sqrt(net[bn + "running_var"] + 1e-5)
        bias = net[bn + "bias"] - net[bn + "running_mean"] * scale
        # Store kernels with four adjacent output channels in the inner loop.
        weight = (w * scale[:, None, None, None]).transpose(2, 3, 1, 0).reshape(-1, len(bias))
        step = np.max(np.abs(weight), axis=0) / 127
        if not np.isfinite(weight).all() or not np.isfinite(bias).all() or (step <= 0).any():
            raise ValueError("Invalid preview weights")
        layers.append([encode(np.rint(weight / step).astype(np.int8)),
                       encode(step.astype("<f4")), encode(bias.astype("<f4"))])
    layers.append(encode(np.r_[net["out.weight"].ravel(), net["out.bias"]].astype("<f4")))
    target = ROOT / "miniprogram/dishmodel/matte-weights.js"
    data = ("// Generated by scripts/build-dish-preview.py\nmodule.exports = " +
            json.dumps(layers, separators=(",", ":")) + "\n").encode()
    if len(data) + sum(p.stat().st_size for p in target.parent.rglob("*") if p.is_file() and p != target) >= 2**21:
        raise ValueError("Dish subpackage size limit exceeded")
    runpy.run_path(str(ROOT / "scripts/build-dish-heads.py"))["publish"]({target: data})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--checkpoint", type=Path)
    source.add_argument("--manifest", type=Path)
    parser.add_argument("--teacher", type=Path)
    parser.add_argument("--save", type=Path)
    args = parser.parse_args()
    if args.manifest:
        if not args.teacher:
            parser.error("--manifest requires --teacher")
        model = train(*examples(args.manifest, args.teacher))
    else:
        with np.load(args.checkpoint, allow_pickle=False) as parsed:
            model = dict(parsed)
    if args.save:
        np.savez(args.save, **model)
    export(model)
