"""Train or export a small CPU dish segmentation model from local U²-Net masks.

Training uses the same 80 px RGB photos and teacher masks as build-dish-preview.py.
The exported model has no photo content, and inference needs only ONNX Runtime.
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path
import runpy

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def train(images, masks):
    import torch
    from torch import nn
    from torch.nn import functional as F

    def layer(n, m, stride=1):
        return nn.Sequential(nn.Conv2d(n, m, 3, stride=stride, padding=1, bias=False),
                             nn.BatchNorm2d(m), nn.ReLU())

    class Plate(nn.Module):
        def __init__(self):
            super().__init__()
            self.down0 = layer(5, 12)
            self.down1 = nn.Sequential(layer(12, 20, 2), layer(20, 20))
            self.down2 = nn.Sequential(layer(20, 32, 2), layer(32, 32))
            self.down3 = nn.Sequential(layer(32, 48, 2), layer(48, 48))
            self.down4 = nn.Sequential(layer(48, 64, 2), layer(64, 64))
            self.up3 = layer(112, 32)
            self.up2 = layer(64, 20)
            self.up1 = layer(40, 12)
            self.up0 = layer(24, 8)
            self.out = nn.Conv2d(8, 1, 1)

        def forward(self, x):
            def link(a, b):
                return torch.cat((a, F.interpolate(b, scale_factor=2, mode="nearest")), 1)
            a = self.down0(x)
            b = self.down1(a)
            c = self.down2(b)
            d = self.down3(c)
            e = self.down4(d)
            f = self.up3(link(d, e))
            g = self.up2(link(c, f))
            h = self.up1(link(b, g))
            return self.out(self.up0(link(a, h)))

    torch.manual_seed(981)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    x = torch.tensor(images, device=device)
    y = torch.tensor(masks, device=device)[:, None].float() / 255
    model = Plate().to(device, memory_format=torch.channels_last)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.0035, weight_decay=.02)
    u = (torch.arange(80, device=device, dtype=torch.float32) / 39.5 - 1).abs()
    # Retain the epoch-15 checkpoint of a 30-epoch cosine schedule.
    for epoch in range(15):
        for group in optimizer.param_groups:
            group["lr"] = .0035 * (.06 + .94 * math.cos(epoch / 30 * math.pi / 2)**2)
        for i, batch in enumerate(torch.randperm(len(y), device=device).split(64)):
            a, b = x[batch], y[batch]
            if i % 2:
                a, b = a.flip(2), b.flip(3)
            if i % 4 == 0:
                a, b = a.flip(1), b.flip(2)
            xx = u.view(1, 1, 1, 80).expand(len(a), 1, 80, 80)
            z = torch.cat([a.float().permute(0, 3, 1, 2) / 128 - 1, xx, xx.transpose(2, 3)], 1)
            z[:, :3] += torch.empty(len(z), 1, 1, 1, device=device).uniform_(-.085, .085)
            optimizer.zero_grad(set_to_none=True)
            logits = model(z)
            val = logits.sigmoid()
            dice = 1 - (2 * (val * b).sum((2, 3)) + 1) / (val.sum((2, 3)) + b.sum((2, 3)) + 1)
            loss = F.binary_cross_entropy_with_logits(logits, b) + dice.mean()
            loss.backward()
            optimizer.step()
    return {key: value.detach().cpu().numpy() for key, value in model.state_dict().items()}


def export(params):
    import onnx
    from onnx import TensorProto, helper, numpy_helper
    import onnxruntime as ort

    nodes, constants = [], []

    def constant(name, array):
        if not np.isfinite(array).all():
            raise ValueError("Invalid segmentation parameters")
        constants.append(numpy_helper.from_array(np.asarray(array, dtype=np.float32), name))
        return name

    def layer(source, name, stride=1):
        bn = name + ".1."
        scale = params[bn + "weight"] / np.sqrt(params[bn + "running_var"] + 1e-5)
        w = params[name + ".0.weight"] * scale[:, None, None, None]
        b = params[bn + "bias"] - params[bn + "running_mean"] * scale
        inputs = [source, constant(name + "_w", w), constant(name + "_b", b)]
        nodes.append(helper.make_node("Conv", inputs, [name + "_conv"], pads=[1] * 4, strides=[stride] * 2))
        nodes.append(helper.make_node("Relu", [name + "_conv"], [name]))
        return name

    skip = [layer("image", "down0")]
    for i in range(1, 5):
        stage = layer(skip[-1], f"down{i}.0", 2)
        skip.append(layer(stage, f"down{i}.1"))
    source = skip.pop()
    scales = constant("scales", [1, 1, 2, 2])
    for i in range(3, -1, -1):
        key = f"up{i}"
        nodes.append(helper.make_node("Resize", [source, "", scales], [key + "_resize"],
                                      mode="nearest", coordinate_transformation_mode="asymmetric", nearest_mode="floor"))
        nodes.append(helper.make_node("Concat", [skip[i], key + "_resize"], [key + "_input"], axis=1))
        source = layer(key + "_input", key)
    final = [source, constant("out_w", params["out.weight"]), constant("out_b", params["out.bias"])]
    nodes.extend([helper.make_node("Conv", final, ["logits"]), helper.make_node("Sigmoid", ["logits"], ["alpha"])])
    graph = helper.make_graph(nodes, "plate", [helper.make_tensor_value_info("image", TensorProto.FLOAT, [1, 5, 80, 80])],
                              [helper.make_tensor_value_info("alpha", TensorProto.FLOAT, [1, 1, 80, 80])], constants)
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)], ir_version=8)
    onnx.checker.check_model(model)
    data = model.SerializeToString()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    session = ort.InferenceSession(data, sess_options=options, providers=["CPUExecutionProvider"])
    out = session.run(None, {"image": np.zeros((1, 5, 80, 80), np.float32)})[0]
    if out.shape != (1, 1, 80, 80) or not np.isfinite(out).all():
        raise ValueError("Invalid plate model")
    runpy.run_path(str(ROOT / "scripts/build-dish-heads.py"))["publish"]({
        ROOT / "backend/app/data/plate_matte.onnx": data,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--checkpoint", type=Path)
    source.add_argument("--manifest", type=Path)
    parser.add_argument("--teacher", type=Path)
    parser.add_argument("--save", type=Path)
    args = parser.parse_args()
    if args.checkpoint:
        with np.load(args.checkpoint, allow_pickle=False) as checkpoint:
            params = dict(checkpoint)
    else:
        if not args.teacher:
            parser.error("--manifest requires --teacher")
        examples = runpy.run_path(str(ROOT / "scripts/build-dish-preview.py"))["examples"]
        params = train(*examples(args.manifest, args.teacher))
    if args.save:
        np.savez(args.save, **params)
    export(params)
