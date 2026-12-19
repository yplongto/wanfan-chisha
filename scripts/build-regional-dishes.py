"""Train a compact spatial classifier from frozen phone features and local teacher scores.

Run build-dish-detail.py first. This offline build uses only the training
manifest, including for distillation. Evaluation photos never enter the loader.
"""
import argparse
import json
import math
from pathlib import Path
import runpy

import numpy as np

SCRIPTS = Path(__file__).resolve().parent
TEXTURE = runpy.run_path(str(SCRIPTS / "build-dish-texture.py"))


def fit(maps, pooled, names, teacher, *, alternate=None, resume=None):
    import torch as t
    from torch import nn
    from torch.nn import functional as F

    class Regional(nn.Module):
        def __init__(self, count):
            super().__init__()
            self.prepare = nn.Sequential(nn.BatchNorm2d(256), nn.Conv2d(256, 192, 1),
                                         nn.BatchNorm2d(192), nn.ReLU())
            self.nearby = nn.Sequential(nn.Conv2d(192, 192, 3, padding=1, groups=192),
                                        nn.BatchNorm2d(192), nn.ReLU())
            self.combine = nn.Sequential(nn.Conv2d(384, 320, 1), nn.BatchNorm2d(320), nn.ReLU())
            self.join = nn.Sequential(nn.BatchNorm1d(1152), nn.Dropout(.28), nn.Linear(1152, 384),
                                      nn.BatchNorm1d(384), nn.ReLU(), nn.Dropout(.34), nn.Linear(384, count))

        def forward(self, patches, vector):
            x = patches.float().reshape(-1, 10, 10, 256).permute(0, 3, 1, 2)
            x = self.prepare(F.dropout2d(x, .06, self.training))
            x = self.combine(t.cat([x, self.nearby(x)], 1))
            rms = (x.square().mean((2, 3)) + 1e-5).sqrt()
            return self.join(t.cat([x.mean((2, 3)), rms, vector], 1))

    labels, ids = np.unique(names, return_inverse=True)
    if resume is not None and not np.array_equal(resume["names"], labels):
        raise ValueError("The checkpoint has a different label order")
    if teacher.shape != (len(names), len(labels)) or not np.isfinite(teacher).all():
        raise ValueError("Invalid distillation scores")
    t.manual_seed(34)
    device = "mps" if t.backends.mps.is_available() else "cpu"
    targets = t.tensor(teacher, device=device).div(2.2).softmax(dim=1)
    x = t.from_numpy(maps).to(device)
    m = t.from_numpy(pooled).to(device)
    y = t.tensor(ids, dtype=t.long, device=device)
    model = Regional(len(labels)).to(device, memory_format=t.channels_last)
    rate, epochs, weights = .003, 22, None
    if resume is not None:
        model.load_state_dict({key: t.from_numpy(resume[key]) for key in model.state_dict()})
        rate, epochs = .00095, 10
        weights = t.tensor((np.bincount(ids).mean() / np.bincount(ids)) ** .55, dtype=t.float32, device=device)
    if alternate is not None:
        close, close_pooled = (t.from_numpy(array).to(device) for array in alternate)
        if close.shape != x.shape or close_pooled.shape != m.shape:
            raise ValueError("Mismatched crops")
    opt = t.optim.AdamW(model.parameters(), lr=rate, weight_decay=.035)
    for epoch in range(epochs):
        for group in opt.param_groups:
            group["lr"] = rate * (.08 + .92 * math.cos(epoch / epochs * math.pi / 2) ** 2)
        for batch in t.randperm(len(y), device=device).split(256):
            if len(batch) < 2:
                continue
            opt.zero_grad(set_to_none=True)
            # A single crop per example per epoch keeps compute bounded.
            # Both crops learn from the same whole-photo teacher.
            if alternate is None:
                prediction = model(x[batch], m[batch])
            else:
                cut = round(.6 * len(batch))
                prediction = model(t.cat([x[batch[:cut]], close[batch[cut:]]]),
                                   t.cat([m[batch[:cut]], close_pooled[batch[cut:]]]))
            loss = (.55 * F.cross_entropy(prediction, y[batch], weight=weights, label_smoothing=.02)
                    + .45 * 2.2**2 * F.cross_entropy(prediction / 2.2, targets[batch]))
            loss.backward()
            opt.step()
    return dict(names=labels, **{key: v.detach().cpu().numpy() for key, v in model.state_dict().items()})


def teacher_scores(features, labels, checkpoint):
    """Use the unmerged full-precision teacher that saw the new examples."""
    import torch
    from app.dish_detail import prepare

    with np.load(checkpoint, allow_pickle=False) as net:
        if not np.array_equal(net["names"], labels):
            raise ValueError("Teacher label order differs from the training manifest")
        scale = net["2.weight"] / np.sqrt(net["2.running_var"] + 1e-5)
        inputs, _ = prepare(features, net["center"])
        hidden = (inputs @ net["1.weight"].T + net["1.bias"] - net["2.running_mean"]) * scale + net["2.bias"]
        values = torch.nn.functional.gelu(torch.from_numpy(hidden)).numpy()
        return values @ net["5.weight"].T + net["5.bias"]


def train(manifest, encoder, *, resume=None, teacher_path=None):
    detail = runpy.run_path(str(SCRIPTS / "build-dish-detail.py"))
    from app.dish_detail import scores
    matrix, names = detail["extract"](manifest, encoder)
    labels = np.unique(names)
    teacher = (teacher_scores(matrix, labels, teacher_path) if teacher_path is not None
               else scores(matrix, labels.tolist()))
    if teacher is None:
        raise ValueError("Rebuild the matching dish detail model before distillation")
    del matrix
    maps, pooled, phone_names = TEXTURE["extract"](manifest)
    if names != phone_names:
        raise ValueError("Manifest changed between teacher and phone feature extraction")
    alternate = None
    if resume is not None:
        close, close_pooled, close_names = TEXTURE["extract"](manifest, detail=True)
        if names != close_names:
            raise ValueError("Manifest changed during crop extraction")
        alternate = close, close_pooled
    return fit(maps, pooled, names, teacher, alternate=alternate, resume=resume)


def interpolate(previous, updated, fraction):
    """Keep some of the previous classifier when adapting to unbalanced additions."""
    if not 0 <= fraction <= 1 or not np.array_equal(previous["names"], updated["names"]):
        raise ValueError("Invalid adaptation ratio or label order")
    result = {}
    for key in updated:
        a, b = previous[key], updated[key]
        if a.shape != b.shape:
            raise ValueError("Incompatible regional model dimensions")
        result[key] = (1 - fraction) * a + fraction * b if a.dtype.kind == "f" else b
    return result


def export(net):
    def normalization(key):
        scale = net[key + ".weight"] / np.sqrt(net[key + ".running_var"] + 1e-5)
        return scale, net[key + ".bias"] - scale * net[key + ".running_mean"]

    def normalize(key):
        scale, offset = normalization(key)
        return dict(scale=TEXTURE["pack"](scale.astype("<f4")), bias=TEXTURE["pack"](offset.astype("<f4")))

    def folded(key, *, after=None):
        bias = net[key + ".bias"].copy()
        weight = net[key + ".weight"].reshape(len(bias), -1)
        if after:
            scale, offset = normalization(after)
            bias = bias * scale + offset
            weight = weight * scale[:, None]
        return TEXTURE["dense"](weight, bias)

    folder = SCRIPTS.parent / "miniprogram/dishmodel"
    names = net["names"].tolist()
    if names != json.loads((folder / "weights.js").read_text().split("module.exports =", 1)[1])["names"]:
        raise ValueError("The regional and pooled classifiers require the same labels in the same order")
    params = dict(names=names, pixels=normalize("prepare.0"), prepare=folded("prepare.1", after="prepare.2"),
                  nearby=folded("nearby.0", after="nearby.1"), combine=folded("combine.0", after="combine.1"),
                  features=normalize("join.0"), join=folded("join.2", after="join.3"), output=folded("join.6"))
    js = "// Generated by scripts/build-regional-dishes.py\nmodule.exports = "
    payload = (js + json.dumps(params, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    runpy.run_path(str(SCRIPTS / "build-dish-heads.py"))["publish"]({folder / "region-weights.js": payload})
    print(f"Exported {len(names)} classes, {len(payload)} bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("encoder", type=Path)
    parser.add_argument("--resume", type=Path, help="Fine-tune the previous checkpoint on both camera crops")
    parser.add_argument("--save", type=Path, help="Save the full precision checkpoint for the next update")
    parser.add_argument("--teacher", type=Path, help="Use the unmerged back-end checkpoint before export")
    parser.add_argument("--adapt", type=float, default=1., help="Fraction of updated weights to export")
    args = parser.parse_args()
    if not 0 <= args.adapt <= 1 or (args.adapt != 1 and not args.resume):
        parser.error("--adapt must be between 0 and 1 and requires a starting checkpoint")
    initial = None
    if args.resume:
        with np.load(args.resume, allow_pickle=False) as data:
            initial = dict(data)
    net = train(args.manifest, args.encoder, resume=initial, teacher_path=args.teacher)
    if args.save:
        np.savez(args.save, **net)
    export(interpolate(initial, net, args.adapt) if args.adapt != 1 else net)
