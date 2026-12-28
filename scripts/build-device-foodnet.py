#!/usr/bin/env python3
"""Train & export the End-to-End Fine-Tuned, Cloud-Distilled, Quantization-Aware
On-Device Multi-Task FoodNet (MobileOne-S0 reparameterized @ 160x160 INT8).

Single WASM SIMD128 pass (~8-10 ms) outputs:
  1. logits  [203]   Unified 203-class Chinese dish logits (KL-distilled from Cloud Ensemble)
  2. clip128 [128]   PCA-128 CLIP-aligned open-vocabulary embedding (distilled from MobileCLIP2-S0)
  3. matte   [40x40] Semantic foreground dish/plate segmentation mask (FPN distilled from U2NetP)

An optional RGB residual refines the FPN mask to 80x80 outside WASM.

Zero paid APIs, zero photos serialized into weights.
"""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import importlib.util
import json
import math
import random
import tempfile
import time
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path
from zipfile import BadZipFile

import cv2
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset, default_collate

ROOT = Path(__file__).resolve().parents[1]


@cache
def _cloud_training():
    """Share the teacher loader, matte augmentation and CLIP indexing with the cloud trainer."""
    spec = importlib.util.spec_from_file_location("bcf_mod", ROOT / "scripts/build-cloud-foodnet.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Use the same exclusion table, hash implementation and path bans throughout both trainers.
BlindFilter = _cloud_training().BlindFilter
FOOD101_FORBIDDEN_NAMES = _cloud_training().FOOD101_FORBIDDEN_NAMES


def fake_quant_u8(x: torch.Tensor, clip_max: float) -> torch.Tensor:
    """Differentiable STE uint8 activation quantization matching WASM clamp_u8(round(x * 255 / clip_max))."""
    x_clamped = torch.clamp(x, 0.0, clip_max)
    scale = clip_max / 255.0
    q = torch.round(x_clamped / scale) * scale
    return x_clamped + (q - x_clamped).detach()


def fake_quant_w8_per_channel(w: torch.Tensor) -> torch.Tensor:
    """Differentiable STE symmetric per-output-channel int8 weight quantization."""
    reduce_dims = tuple(range(1, w.ndim))
    max_abs = w.abs().amax(dim=reduce_dims, keepdim=True).clamp(min=1e-6)
    scale = max_abs / 127.0
    q = torch.clamp(torch.round(w / scale), -127.0, 127.0) * scale
    return w + (q - w).detach()


class QConv2d(nn.Module):
    """Plain Conv2d with optional QAT fake quantization + calibrated ReLU clip matching WASM SIMD128."""

    def __init__(self, conv: nn.Conv2d, clip_max: float = 12.0):
        super().__init__()
        self.conv = conv
        self.register_buffer("clip_max_buf", torch.tensor(float(clip_max), dtype=torch.float32))
        self.qat = False

    @property
    def clip_max(self) -> float:
        return float(self.clip_max_buf.item())

    def set_clip_max(self, val: float) -> None:
        self.clip_max_buf.fill_(max(float(val), 1.0))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if self.qat:
            w = fake_quant_w8_per_channel(self.conv.weight)
            y = F.conv2d(x, w, self.conv.bias, self.conv.stride, self.conv.padding, self.conv.dilation, self.conv.groups)
            return fake_quant_u8(y, self.clip_max)
        return F.relu(self.conv(x))


@torch.no_grad()
def calibrate_qat(model: "DeviceFoodNet", loader: DataLoader, device: torch.device, max_batches: int = 4):
    """Calibrate per-layer activation clip_max at p99.92 on real food photos before QAT."""
    model.eval()
    model.set_qat(False)
    peaks = [[] for _ in range(len(model.layers))]
    for bidx, batch in enumerate(loader):
        if bidx >= max_batches:
            break
        x = batch[0]
        if x.dtype == torch.uint8:
            x = x.float().sub_(128.0).div_(128.0)
        x = x.to(device, memory_format=torch.channels_last)
        for i, layer in enumerate(model.layers):
            x = layer(x)
            flat = x.detach().float().reshape(-1)
            # torch.quantile rejects tensors > 2^24 elements; subsample cleanly via CPU numpy.
            step = max(1, flat.numel() // 1_500_000)
            sample = flat[::step].cpu().numpy()
            q = float(np.quantile(sample, 0.9992))
            peaks[i].append(q)
    for i, layer in enumerate(model.layers):
        val = max(1.0, float(np.median(peaks[i])) * 1.08)
        layer.set_clip_max(val)
    print(f"[QAT] Calibrated 43 layer clip_max values (min={min(l.clip_max for l in model.layers):.2f}, max={max(l.clip_max for l in model.layers):.2f})", flush=True)


class DeviceFPNMatte(nn.Module):
    """Ultra-compact FPN decoder on MobileOne-S0 taps: s0 (40x40x48), s1 (20x20x128), s2 (10x10x256)."""

    def __init__(self, mid: int = 16):
        super().__init__()
        self.lat2 = nn.Sequential(nn.Conv2d(256, mid, 1, bias=False), nn.BatchNorm2d(mid), nn.ReLU(inplace=True))
        self.lat1 = nn.Sequential(nn.Conv2d(128, mid, 1, bias=False), nn.BatchNorm2d(mid), nn.ReLU(inplace=True))
        self.lat0 = nn.Sequential(nn.Conv2d(48, mid, 1, bias=False), nn.BatchNorm2d(mid), nn.ReLU(inplace=True))
        self.smooth = nn.Sequential(nn.Conv2d(mid + 2, mid, 3, padding=1, bias=False), nn.BatchNorm2d(mid), nn.ReLU(inplace=True))
        self.out = nn.Conv2d(mid, 1, 1)
        u = (torch.arange(40, dtype=torch.float32) / 19.5 - 1.0).abs()
        gy, gx = torch.meshgrid(u, u, indexing="ij")
        self.register_buffer("coords", torch.stack([gx, gy], dim=0).unsqueeze(0))

    def forward(self, s0: torch.Tensor, s1: torch.Tensor, s2: torch.Tensor) -> torch.Tensor:
        p2 = self.lat2(s2)
        p1 = self.lat1(s1) + F.interpolate(p2, scale_factor=2.0, mode="nearest")
        p0 = self.lat0(s0) + F.interpolate(p1, scale_factor=2.0, mode="nearest")
        coords = self.coords.expand(p0.shape[0], -1, -1, -1).to(dtype=p0.dtype)
        return self.out(self.smooth(torch.cat([p0, coords], dim=1)))


class MatteRefine80(nn.Module):
    """Independent RGB boundary correction. The original 40px WASM output stays intact."""

    def __init__(self):
        super().__init__()
        self.conv1 = nn.Conv2d(4, 8, 3, padding=1)
        self.conv2 = nn.Conv2d(8, 1, 1)
        nn.init.zeros_(self.conv2.weight)
        nn.init.zeros_(self.conv2.bias)
        self.qat = False

    def forward(self, logits_40: torch.Tensor, rgb80: torch.Tensor) -> torch.Tensor:
        # Accept either the network's normalized 160px input or RGB80 already in [-1, 1].
        if rgb80.shape[-2:] == (160, 160):
            rgb80 = (F.avg_pool2d(rgb80, 2) + 1.0) * (128.0 / 127.5) - 1.0
        base = F.interpolate(logits_40, size=(80, 80), mode="bilinear", align_corners=False)
        x = torch.cat([rgb80, base], dim=1)  # preview-matte.js consumes R, G, B, logit in OIHW order
        if self.qat:
            x = F.conv2d(x, fake_quant_w8_per_channel(self.conv1.weight), self.conv1.bias, padding=1)
            delta = F.conv2d(F.relu(x), fake_quant_w8_per_channel(self.conv2.weight), self.conv2.bias)
        else:
            delta = self.conv2(F.relu(self.conv1(x)))
        return base + delta.clamp(-3.0, 3.0)


class ClipAdapter512(nn.Module):
    """2-layer residual MLP (1024 -> 512 -> 512) projecting MobileOne-S0 GAP directly into lossless 512-d CLIP space.

    Lives inside `dishvocab/vocab-weights.js` (which has 1.84 MiB free headroom) and runs in < 1 ms via WASM SIMD128.
    """

    def __init__(self, in_dim: int = 1024, hidden: int = 512, out_dim: int = 512):
        super().__init__()
        self.fc1 = nn.Linear(in_dim, hidden)
        self.fc2 = nn.Linear(hidden, out_dim)

    def forward(self, gap: torch.Tensor, qat: bool = False) -> torch.Tensor:
        if qat:
            w1 = fake_quant_w8_per_channel(self.fc1.weight)
            w2 = fake_quant_w8_per_channel(self.fc2.weight)
            h = F.relu(F.linear(gap, w1, self.fc1.bias))
            y = F.linear(h, w2, self.fc2.bias) + h
        else:
            h = F.relu(self.fc1(gap))
            y = self.fc2(h) + h
        return F.normalize(y, p=2, dim=-1, eps=1e-6)


class DeviceFoodNetTrain(nn.Module):
    """Single-branch 43-layer Conv2d + BatchNorm2d MobileOne-S0 for fast MPS training (143 img/s).

    Collapses mathematically with zero error into the exact 43 Conv2d layers of DeviceFoodNet.
    """

    def __init__(self, num_classes: int, clip_dim: int = 128, pretrained: bool = True):
        super().__init__()
        import timm
        from timm.utils.model import reparameterize_model

        self.clip_dim = clip_dim
        base = timm.create_model("mobileone_s0.apple_in1k", pretrained=pretrained, num_classes=0).eval()
        base = reparameterize_model(base)
        raw_convs = [m for m in base.modules() if isinstance(m, nn.Conv2d)]
        assert len(raw_convs) == 43, f"Expected 43 MobileOne-S0 convs, got {len(raw_convs)}"
        if pretrained:
            mean = torch.tensor([0.485, 0.456, 0.406], dtype=torch.float32)
            std = torch.tensor([0.229, 0.224, 0.225], dtype=torch.float32)
            a = (128.0 / 255.0) / std
            b_in = (128.0 / 255.0 - mean) / std
            stem = raw_convs[0]
            with torch.no_grad():
                w = stem.weight.data
                bias_shift = (w * b_in.view(1, 3, 1, 1)).sum(dim=(1, 2, 3))
                stem.weight.data = w * a.view(1, 3, 1, 1)
                stem.bias.data = stem.bias.data + bias_shift

        self.backbone = nn.ModuleList([
            nn.Sequential(c, nn.BatchNorm2d(c.out_channels), nn.ReLU(inplace=True))
            for c in raw_convs
        ])
        self.drop = nn.Dropout(0.18)
        self.cls_head = nn.Linear(1024, num_classes)
        self.clip_head = ClipAdapter512(1024, 512, 512) if clip_dim == 512 else nn.Linear(1024, clip_dim)

    @torch.no_grad()
    def init_bn_identity(self, loader: DataLoader, device: torch.device, max_batches: int = 3):
        """Initialize each BatchNorm2d to exact identity on real food photo activations so step 0 preserves ImageNet features."""
        self.eval()
        xs = []
        for i, batch in enumerate(loader):
            if i >= max_batches:
                break
            bx = batch[0]
            if bx.dtype == torch.uint8:
                bx = bx.float().sub_(128.0).div_(128.0)
            xs.append(bx.to(device, memory_format=torch.channels_last))
        cur = torch.cat(xs, dim=0)
        for blk in self.backbone:
            conv, bn = blk[0], blk[1]
            y = conv(cur)
            mu = y.mean(dim=(0, 2, 3))
            var = y.var(dim=(0, 2, 3), unbiased=False).clamp(min=1e-4)
            std = (var + bn.eps).sqrt()
            bn.running_mean.copy_(mu)
            bn.running_var.copy_(var)
            bn.weight.copy_(std)
            bn.bias.copy_(mu)
            cur = F.relu(y, inplace=True)
        print(f"[Init] Initialized 43 single-branch BatchNorm2d layers as exact pretrained identity on {len(cur)} photos", flush=True)

    def forward(self, u: torch.Tensor, *, with_matte: bool = False):
        x = u
        for blk in self.backbone:
            x = blk(x)
        gap = x.mean(dim=(2, 3))
        logits = self.cls_head(self.drop(gap))
        clip_emb = self.clip_head(gap) if isinstance(self.clip_head, ClipAdapter512) else F.normalize(self.clip_head(gap), p=2, dim=-1, eps=1e-6)
        return logits, clip_emb


class DeviceFoodNet(nn.Module):
    """Reparameterized MobileOne-S0 (43 pure Conv layers) + 203-cls + 128-d/512-d CLIP + 40x40 FPN matte."""

    def __init__(self, num_classes: int, clip_dim: int = 128, pretrained: bool = True, *,
                 from_train: DeviceFoodNetTrain | None = None):
        super().__init__()
        import timm
        from timm.utils.model import reparameterize_model

        self.clip_dim = clip_dim
        if from_train is not None:
            raw_convs = []
            for blk in from_train.backbone:
                c = copy.deepcopy(blk[0]).cpu()
                bn = blk[1].cpu()
                with torch.no_grad():
                    scale = bn.weight / torch.sqrt(bn.running_var + bn.eps)
                    c.weight.data.mul_(scale.view(-1, 1, 1, 1))
                    b = c.bias.data if c.bias is not None else torch.zeros_like(bn.running_mean)
                    folded_b = (b - bn.running_mean) * scale + bn.bias
                    if c.bias is None:
                        c.bias = nn.Parameter(folded_b)
                    else:
                        c.bias.data.copy_(folded_b)
                raw_convs.append(c)
            assert len(raw_convs) == 43, f"Expected 43 folded convs, got {len(raw_convs)}"
        else:
            base = timm.create_model("mobileone_s0.apple_in1k", pretrained=pretrained, num_classes=0).eval()
            base = reparameterize_model(base)
            raw_convs = [m for m in base.modules() if isinstance(m, nn.Conv2d)]
            assert len(raw_convs) == 43, f"Expected 43 MobileOne-S0 convs, got {len(raw_convs)}"
            if pretrained:
                mean = torch.tensor([0.485, 0.456, 0.406], dtype=torch.float32)
                std = torch.tensor([0.229, 0.224, 0.225], dtype=torch.float32)
                a = (128.0 / 255.0) / std
                b_in = (128.0 / 255.0 - mean) / std
                stem = raw_convs[0]
                with torch.no_grad():
                    w = stem.weight.data
                    bias_shift = (w * b_in.view(1, 3, 1, 1)).sum(dim=(1, 2, 3))
                    stem.weight.data = w * a.view(1, 3, 1, 1)
                    stem.bias.data = stem.bias.data + bias_shift

        self.layers = nn.ModuleList([QConv2d(c, clip_max=6.0) for c in raw_convs])
        # Exact tap indices after Stage 0 (layer 4: 40x40x48), Stage 1 (layer 20: 20x20x128), Stage 2 (layer 40: 10x10x256)
        self.tap_indices = (4, 20, 40)
        self.drop = nn.Dropout(0.18)
        self.cls_head = nn.Linear(1024, num_classes)
        self.clip_head = ClipAdapter512(1024, 512, 512) if clip_dim == 512 else nn.Linear(1024, clip_dim)
        if from_train is not None:
            self.cls_head.load_state_dict(from_train.cls_head.cpu().state_dict())
            self.clip_head.load_state_dict(from_train.clip_head.cpu().state_dict())
        self.matte_head = DeviceFPNMatte(16)
        self.matte80 = MatteRefine80()
        self.matte_uninitialized = True
        self.qat = False

    def load_state_dict(self, state_dict, strict=True, assign=False):
        # Only legacy snapshots lack the *entire* optional residual. Partial heads still fail strict loading.
        if "matte_head.out.weight" in state_dict and not any(k.startswith("matte80.") for k in state_dict):
            nn.init.zeros_(self.matte80.conv2.weight)
            nn.init.zeros_(self.matte80.conv2.bias)
            state_dict = {**state_dict, **self.matte80.state_dict(prefix="matte80.")}
        return super().load_state_dict(state_dict, strict=strict, assign=assign)

    def set_qat(self, enabled: bool):
        self.qat = enabled
        self.matte80.qat = enabled
        for layer in self.layers:
            layer.qat = enabled

    def forward_features(self, x: torch.Tensor, *, matte_only: bool = False):
        taps = {}
        for idx, layer in enumerate(self.layers):
            x = layer(x)
            if idx in self.tap_indices:
                taps[idx] = x
                if matte_only and idx == self.tap_indices[-1]:
                    break
        return x, taps[4], taps[20], taps[40]

    def forward(self, x: torch.Tensor, *, with_matte: bool = False, matte_res: int = 40):
        feat_map, s0, s1, s2 = self.forward_features(x)
        gap = feat_map.mean(dim=(2, 3))
        if self.qat:
            w_cls = fake_quant_w8_per_channel(self.cls_head.weight)
            logits = F.linear(self.drop(gap), w_cls, self.cls_head.bias)
            if isinstance(self.clip_head, ClipAdapter512):
                clip_emb = self.clip_head(gap, qat=True)
            else:
                w_clip = fake_quant_w8_per_channel(self.clip_head.weight)
                clip_emb = F.normalize(F.linear(gap, w_clip, self.clip_head.bias), p=2, dim=-1, eps=1e-6)
        else:
            logits = self.cls_head(self.drop(gap))
            clip_emb = self.clip_head(gap, qat=False) if isinstance(self.clip_head, ClipAdapter512) else F.normalize(self.clip_head(gap), p=2, dim=-1, eps=1e-6)
        if not with_matte:
            return logits, clip_emb
        alpha_logits = self.matte_head(s0, s1, s2)
        if matte_res == 80:
            base40 = alpha_logits
            if self.qat:
                alpha_u8 = (alpha_logits.sigmoid() * 255.0).round()
                base40 = torch.log((alpha_u8 + 0.5) / (255.5 - alpha_u8))
            alpha_logits = self.matte80(base40, x)
        elif matte_res != 40:
            raise ValueError("Device matte_res must be 40 or 80")
        return logits, clip_emb, alpha_logits


def load_stage1_checkpoint(model: DeviceFoodNetTrain, ckpt: dict, labels: list[str]) -> float | None:
    if not isinstance(ckpt, dict) or ckpt.get("names") != labels:
        raise ValueError("Resume checkpoint names must match the manifest labels in order")
    state = ckpt.get("train_state_dict")
    if not isinstance(state, dict):
        raise ValueError("Resume checkpoint has no Stage-1 train_state_dict")
    clip_dim = ckpt.get("clip_dim")
    if "clip_dim" not in ckpt:
        # Legacy Stage-1 snapshots only encoded the dimension in the output layer.
        weight = state.get("clip_head.fc2.weight", state.get("clip_head.weight"))
        clip_dim = weight.shape[0] if isinstance(weight, torch.Tensor) and weight.ndim == 2 else None
    if clip_dim != model.clip_dim:
        raise ValueError(f"Resume clip_dim mismatch: {clip_dim} vs {model.clip_dim}")
    expected = model.state_dict()
    invalid = [k for k, v in expected.items()
               if not isinstance(state.get(k), torch.Tensor) or state[k].shape != v.shape]
    if invalid:
        raise ValueError(f"Resume checkpoint missing or incompatible Stage-1 keys: {invalid[:6]}")
    model.load_state_dict({k: state[k] for k in expected}, strict=True)
    score = ckpt.get("best_top1")
    if score is not None and not 0.0 <= float(score) <= 1.0:
        raise ValueError(f"Invalid resume best_top1: {score}")
    return None if score is None else float(score)


def trained_matte_state(ckpt: dict) -> dict | None:
    if ckpt.get("matte_uninitialized", False):
        return None
    state = ckpt.get("matte_state_dict")
    if state is None:
        state = {k.removeprefix("matte_head."): v for k, v in ckpt.get("state_dict", {}).items()
                 if k.startswith("matte_head.")}
    if not state:
        return None
    expected = DeviceFPNMatte().state_dict()
    # Old QAT snapshots contain a complete random head. Its BN counters are still zero.
    for key, value in expected.items():
        if not isinstance(state.get(key), torch.Tensor) or state[key].shape != value.shape:
            return None
        if key.endswith("num_batches_tracked") and state[key].item() <= 0:
            return None
    return {key: state[key] for key in expected}


def require_trained_matte(matte_uninitialized: bool):
    if matte_uninitialized:
        raise ValueError("Cannot export an uninitialized matte_head. Supply --matte-manifest and "
                         "--teacher-matte or resume a checkpoint with a trained matte_head.")


def _read_image(path: Path) -> np.ndarray | None:
    try:
        return cv2.imread(str(path)) if path.is_file() else None
    except (OSError, cv2.error):
        return None


def _require_image(path: Path) -> np.ndarray:
    img = _read_image(path)
    if img is None:
        raise ValueError("Image became unreadable after pool validation")
    return img


def _near_duplicate_groups(fingerprints):
    """Exact connected components over all eight orientations, including transitive matches."""
    parents = list(range(len(fingerprints)))
    index = _cloud_training().PHashIndex()
    owners = {}

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    for i, hashes in enumerate(fingerprints):
        for h in hashes:
            if h in owners:
                parents[root(i)] = root(owners[h])
                continue
            owners[h] = i
            for other in index.matches(h):
                parents[root(i)] = root(owners[other])
            index.add(h)
    groups = defaultdict(list)
    for i in range(len(parents)):
        groups[root(i)].append(i)
    return list(groups.values())


def split_device_samples(records: list, labels: list[str], base_dir: Path, rng: random.Random, *,
                         blind: BlindFilter | None = None):
    """Keep whole duplicate components together across classes, retaining train data for each."""
    cloud = _cloud_training()
    forbidden_classes = [label for label in labels if cloud._label(label) in cloud.FORBIDDEN_LABELS]
    if forbidden_classes:
        raise ValueError(f"Forbidden zero-shot blind labels in device training manifest: {forbidden_classes}")
    label_to_id = {label: i for i, label in enumerate(labels)}
    blind = blind or BlindFilter([base_dir / "manifest.json"])
    paths = [(base_dir / rel).resolve() for rel, _ in records]
    blind.excluded_paths.update(
        path for (_, label), path in zip(records, paths)
        if cloud._label(label) in cloud.FORBIDDEN_LABELS
    )
    fingerprints, seen = {}, set()
    samples = []
    for (rel, label), path, ok in zip(records, paths, blind.allowed(paths, fingerprints=fingerprints)):
        if not ok or label not in label_to_id:
            continue
        digest, _ = fingerprints[path]
        if digest not in seen:
            seen.add(digest)
            samples.append((rel, label_to_id[label], path))
    counts = Counter(cid for _, cid, _ in samples)
    empty = [label for cid, label in enumerate(labels) if not counts[cid]]
    if empty:
        raise ValueError(f"No readable training photos for classes: {empty[:6]}")
    groups = _near_duplicate_groups([fingerprints[path][1] for _, _, path in samples])
    print(f"[Split] {len(samples)} unique photos in {len(groups)} connected groups", flush=True)
    rng.shuffle(groups)
    remaining = {cid: min(n - 1, 8, max(2, n // 20)) for cid, n in counts.items()}
    dev_indices = set()
    # Prefer groups fitting the per-class quota. Allow an oversized group if otherwise
    # the class would have no dev data. Never break a component to fill the quota.
    deferred = []
    for group in groups:
        sizes = Counter(samples[i][1] for i in group)
        if all(n <= remaining[cid] for cid, n in sizes.items()):
            dev_indices.update(group)
            for cid, n in sizes.items():
                remaining[cid] -= n
        elif all(remaining[cid] > 0 for cid in sizes):
            deferred.append((group, sizes))
    represented = {samples[i][1] for i in dev_indices}
    for group, sizes in sorted(deferred, key=lambda item: len(item[0])):
        if not represented.intersection(sizes) and all(n < counts[cid] for cid, n in sizes.items()):
            dev_indices.update(group)
            represented.update(sizes)
    if not dev_indices:
        raise ValueError("No independent validation photos after near-duplicate grouping")
    train_paths = {cid: [] for cid in range(len(labels))}
    dev_samples = []
    for i, (rel, cid, _) in enumerate(samples):
        if i in dev_indices:
            dev_samples.append((rel, cid))
        else:
            train_paths[cid].append(rel)
    blind.exclude_holdout((samples[i][2], fingerprints[samples[i][2]]) for i in sorted(dev_indices))
    return train_paths, dev_samples


def filter_aux_samples(groups: dict, vectors: np.ndarray | None, base_dir: Path, dev_paths: set[Path], *,
                       blind: BlindFilter | None = None):
    """Keep the original vector index, including offsets from earlier NPZ files."""
    blind = blind or BlindFilter([base_dir / "manifest.json"])
    blind.excluded_paths.update(p.resolve() for p in dev_paths)
    rows = [(key, row) for key, items in groups.items() for row in items]
    paths = [(base_dir / row[0]).resolve() for _, row in rows]
    cloud = _cloud_training()
    blind.excluded_paths.update(p for (key, _), p in zip(rows, paths)
                                if cloud._label(key) in cloud.FORBIDDEN_LABELS)
    kept = defaultdict(list)
    for (key, row), ok in zip(rows, blind.allowed(paths)):
        if ok:
            if vectors is None or not 0 <= row[2] < len(vectors):
                raise ValueError(f"Invalid auxiliary CLIP index: {row[2]}")
            kept[key].append(row)
    return dict(kept)


def _eval_crop(rgb: np.ndarray, res: int) -> np.ndarray:
    # Match phone square center crop (94% short side on portrait/square, full width on wide).
    h, w = rgb.shape[:2]
    if w > 1.12 * h:
        canvas = np.full((res, res, 3), 255, dtype=np.uint8)
        nh = max(1, round(h * res / w))
        y0 = (res - nh) // 2
        canvas[y0:y0 + nh] = cv2.resize(rgb, (res, nh), interpolation=cv2.INTER_AREA)
        return canvas
    side = max(1, round(min(w, h) * 0.94))
    x0, y0 = (w - side) // 2, (h - side) // 2
    return cv2.resize(rgb[y0:y0 + side, x0:x0 + side], (res, res), interpolation=cv2.INTER_AREA)


class DeviceDataset(Dataset):
    def __init__(self, base_dir: Path, samples: list[tuple[str, int, int]], *,
                 teacher_logits: np.ndarray | None = None, teacher_clip128: np.ndarray | None = None,
                 aux_clip128: np.ndarray | None = None, aux_base_dir: Path | None = None,
                 train: bool = True, res: int = 160):
        self.base_dir = base_dir
        self.samples = samples
        self.teacher_logits = teacher_logits
        self.teacher_clip128 = teacher_clip128
        self.aux_clip128 = aux_clip128
        self.aux_base_dir = aux_base_dir or base_dir
        self.train = train
        self.res = res

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        sample = self.samples[idx]
        # The fourth field marks auxiliary open-CLIP samples.  Three-field
        # samples remain valid for all existing callers and checkpoints.
        if len(sample) >= 4:
            rel, label, tidx, is_aux = sample[:4]
        else:
            rel, label, tidx = sample[:3]
            is_aux = False
        image_root = self.aux_base_dir if is_aux else self.base_dir
        bgr = _read_image(image_root / rel)
        if bgr is None:
            # The collator removes this sentinel before the forward pass.
            zero = torch.zeros((3, self.res, self.res), dtype=torch.float32)
            return zero, -1, -1, (1 if is_aux else 0)
        rgb = bgr[:, :, ::-1]
        h, w = rgb.shape[:2]
        if self.train:
            scale = random.uniform(0.65, 1.0)
            ratio = random.uniform(0.84, 1.19)
            area = h * w * scale
            cw = max(16, min(w, int(round(math.sqrt(area * ratio)))))
            ch = max(16, min(h, int(round(math.sqrt(area / ratio)))))
            y0 = random.randint(0, max(0, h - ch))
            x0 = random.randint(0, max(0, w - cw))
            crop = cv2.resize(rgb[y0:y0 + ch, x0:x0 + cw], (self.res, self.res), interpolation=cv2.INTER_LINEAR)
            if random.random() < 0.5:
                crop = np.ascontiguousarray(crop[:, ::-1])
            if random.random() < 0.65:
                alpha = random.uniform(0.84, 1.16)
                beta = random.uniform(-14.0, 14.0)
                crop = np.clip(crop.astype(np.float32) * alpha + beta, 0, 255).astype(np.uint8)
            if random.random() < 0.30:
                hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV).astype(np.float32)
                hsv[:, :, 1] = np.clip(hsv[:, :, 1] * random.uniform(0.82, 1.20), 0, 255)
                crop = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)
        else:
            crop = _eval_crop(rgb, self.res)

        # Input normalized to [-1, +1) matching WASM (u8 - 128) / 128
        tensor = torch.from_numpy(np.ascontiguousarray(crop.transpose(2, 0, 1))).float().sub_(128.0).div_(128.0)
        return tensor, int(label), int(tidx), (1 if is_aux else 0)


def collate_device_batch(batch):
    # Auxiliary samples have label=-1 and uncached supervised samples have tidx=-1.
    valid = [row for row in batch if not (row[1] == -1 and row[2] == -1)]
    return default_collate(valid) if valid else None


def lookup_teacher_batch(y_cpu: torch.Tensor, tidx_cpu: torch.Tensor, is_aux_cpu: torch.Tensor,
                         t_logits: np.ndarray, t_clip: np.ndarray,
                         aux_clip: np.ndarray | None, device: torch.device):
    b = len(y_cpu)
    t_dim = t_logits.shape[1]
    c_dim = t_clip.shape[1]
    tl = np.zeros((b, t_dim), dtype=np.float32)
    tc = np.zeros((b, c_dim), dtype=np.float32)
    y_np = y_cpu.numpy()
    ti_np = tidx_cpu.numpy()
    ax_np = is_aux_cpu.numpy()
    has_cls = (y_np >= 0).astype(np.float32)
    has_clip = np.zeros(b, dtype=np.float32)
    sup_m = (ax_np == 0) & (ti_np >= 0)
    if sup_m.any():
        idx = ti_np[sup_m]
        tl[sup_m] = t_logits[idx].astype(np.float32)
        tc[sup_m] = t_clip[idx].astype(np.float32)
        has_clip[sup_m] = 1.0
    if aux_clip is not None:
        aux_m = (ax_np == 1) & (ti_np >= 0) & (ti_np < len(aux_clip))
        if aux_m.any():
            tc[aux_m] = aux_clip[ti_np[aux_m]].astype(np.float32)
            has_clip[aux_m] = 1.0
    return (
        torch.from_numpy(tl).to(device),
        torch.from_numpy(tc).to(device),
        torch.from_numpy(has_cls).to(device),
        torch.from_numpy(has_clip).to(device),
    )


class _TeacherImgDS(Dataset):
    def __init__(self, base, paths):
        self.base, self.paths = base, paths

    def __len__(self):
        return len(self.paths)

    def __getitem__(self, i):
        bgr = _require_image(self.base / self.paths[i])
        h, w = bgr.shape[:2]
        rgb = cv2.resize(bgr[:, :, ::-1], (224, 224), interpolation=cv2.INTER_AREA if max(h, w) > 224 else cv2.INTER_LINEAR)
        return torch.from_numpy(np.ascontiguousarray(rgb.transpose(2, 0, 1))).float().div_(255.0)


def _file_stamp(path: Path | None):
    if path is None:
        return None
    path = path.resolve()
    try:
        stat = path.stat()
    except FileNotFoundError:
        return {"path": str(path), "missing": True}
    return {"path": str(path), "mtime_ns": stat.st_mtime_ns, "size": stat.st_size}


def _json_hash(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _cache_matches(path: Path, fingerprint: dict, required: set[str]) -> bool:
    try:
        with np.load(path, allow_pickle=False) as data:
            missing = (required | {"fingerprint"}) - set(data.files)
            if missing:
                reason = f"missing {sorted(missing)}"
            else:
                old = json.loads(data["fingerprint"].item())
                if old == fingerprint:
                    return True
                changed = [key for key in fingerprint if old.get(key) != fingerprint[key]]
                reason = f"fingerprint changed ({', '.join(changed) or 'schema'})"
    except (OSError, ValueError, TypeError, AttributeError, EOFError, BadZipFile) as exc:
        reason = f"cannot read cache ({type(exc).__name__})"
    print(f"[Teacher] Rebuilding {path.name}: {reason}", flush=True)
    return False


def _fit_train_pca(train_clip512: np.ndarray):
    if len(train_clip512) < 128:
        raise ValueError("PCA-128 requires at least 128 training CLIP vectors")
    indices = np.linspace(0, len(train_clip512) - 1, min(6000, len(train_clip512)), dtype=int)
    fit_mat = train_clip512[indices].astype(np.float32, copy=False)
    mean = fit_mat.mean(axis=0)
    _, _, vt = np.linalg.svd(fit_mat - mean, full_matrices=False)
    return mean, vt[:128]


def _project_clip(vectors: np.ndarray, mean: np.ndarray, proj: np.ndarray) -> np.ndarray:
    projected = (vectors - mean) @ proj.T
    return projected / np.maximum(np.linalg.norm(projected, axis=1, keepdims=True), 1e-8)


def _check_cloud_ckpt(cloud_ckpt: Path | None):
    if cloud_ckpt is not None and not cloud_ckpt.is_file():
        raise FileNotFoundError(f"--cloud-ckpt not found: {cloud_ckpt}")


def _select_aux_clip(cache_path: Path, manifest: Path | None, dev_paths: set[Path], limit: int | None, *,
                     blind=None):
    """Resolve photos against the manifest first and keep the NPZ row as the vector index."""
    if not cache_path.is_file():
        raise RuntimeError("--aux-clip-cache does not exist or is not a file")
    if limit is not None and limit <= 0:
        raise ValueError("--max-aux-photos must be positive when using --aux-clip-cache")
    bcf = _cloud_training()
    blind = blind or bcf.BlindFilter([manifest, cache_path])
    blind.excluded_paths.update(p.resolve() for p in dev_paths)
    try:
        with np.load(cache_path, allow_pickle=False) as data:
            count = len(data["paths"])
            if not count:
                raise RuntimeError("--aux-clip-cache yielded 0 valid photos (empty paths)")
            clip = data["clip512"]
            rows = bcf.primary_aux_rows(data, cache_path, manifest, blind)
    except (OSError, ValueError, EOFError, KeyError, BadZipFile) as exc:
        raise RuntimeError("Cannot read paths and clip512 from --aux-clip-cache") from exc
    if clip.shape != (count, 512):
        raise ValueError(f"Expected ({count}, 512) auxiliary CLIP vectors, got {clip.shape}")

    groups = defaultdict(list)
    for i, rel, label in rows:
        groups[label].append((i, rel, label))
    if not groups:
        raise RuntimeError("--aux-clip-cache yielded 0 valid photos after path, label and blind filtering")
    if limit is None:
        limit = len(rows)

    # Round-robin without replacement. Keep every valid row when below the cap,
    # even when the smallest class has only one readable photo.
    rng = random.Random(2026)
    pools = list(groups.values())
    for pool in pools:
        rng.shuffle(pool)
    selected = []
    while pools and len(selected) < limit:
        for pool in pools:
            selected.append(pool.pop())
            if len(selected) == limit:
                break
        pools = [pool for pool in pools if pool]
    selected.sort()
    indices, paths, labels = zip(*selected)
    print(f"[Teacher] Auxiliary CLIP: {len(rows)} valid, {count - len(rows)} excluded, "
          f"selected {len(indices)} across {len(groups)} classes", flush=True)
    return list(paths), list(labels), clip[list(indices)].astype(np.float32)


def compute_teacher_cache(cloud_onnx: Path, manifest: Path, clip_pca_out: Path,
                          teacher_cache: Path, recipe_subjects_npz: Path, per_class: int = 300, *,
                          labels: list[str] | None = None, train_paths: dict[int, list[str]] | None = None,
                          cloud_ckpt: Path | None = None, clip_cache: Path | None = None,
                          unified_clip: Path | None = None,
                          aux_clip_manifest: Path | None = None,
                          aux_clip_cache: Path | None = None,
                          aux_clip_npz: list[Path] | None = None,
                          dev_paths: set[Path] | None = None,
                          clip_dim: int = 128,
                          max_aux_photos: int | None = 6000,
                          blind=None):
    """Run our trained CloudFoodNet (explicit checkpoint on MPS/CPU, otherwise ONNX) on balanced
    training photos and ENSEMBLE with MobileCLIP2-S0 unified head + TRUE MobileCLIP2 clip512
    to generate super-strong soft teacher logits + 128-d/512-d CLIP targets!
    """
    _check_cloud_ckpt(cloud_ckpt)
    bcf = _cloud_training()
    blind = blind or bcf.BlindFilter([manifest, aux_clip_manifest, aux_clip_cache, *(aux_clip_npz or [])])
    manifest_records = json.loads(manifest.read_text())
    blind.register_training_sources(manifest, aux_clip_manifest, aux_clip_cache, aux_clip_npz or [],
                                    records=manifest_records)
    if labels is None or train_paths is None:
        labels = sorted({lbl for _, lbl in manifest_records})
        train_paths, held_out = split_device_samples(manifest_records, labels, manifest.parent, random.Random(2026), blind=blind)
        dev_paths = (dev_paths or set()) | {(manifest.parent / rel).resolve() for rel, _ in held_out}
    blind.excluded_paths.update(p.resolve() for p in dev_paths or ())
    if any(bcf._label(label) in bcf.FORBIDDEN_LABELS for label in labels):
        raise ValueError("Forbidden zero-shot blind labels in teacher classes")
    train_rels = {rel for pool in train_paths.values() for rel in pool}
    if not all(blind.allowed([(manifest.parent / rel).resolve() for rel in train_rels])):
        raise ValueError("Teacher training split contains excluded or unreadable photos")
    use_mps = cloud_ckpt is not None and torch.backends.mps.is_available()
    teacher_path = cloud_ckpt if cloud_ckpt is not None else cloud_onnx
    with teacher_path.open("rb") as source:
        teacher_sha256 = hashlib.file_digest(source, "sha256").hexdigest()[:16]
    if cloud_ckpt is None:
        meta_path = cloud_onnx.with_name(cloud_onnx.stem + "_meta.npz")
        if meta_path.is_file():
            with np.load(meta_path, allow_pickle=False) as meta:
                if meta["names"].tolist() != labels:
                    raise ValueError("Cloud ONNX class order does not match training labels")
    aux_path_lists = []
    for aux_path in [aux_clip_cache, *(aux_clip_npz or [])]:
        if aux_path and aux_path.exists():
            try:
                with np.load(aux_path, allow_pickle=False) as aux_data:
                    if "paths" in aux_data.files:
                        aux_path_lists.append([str(p) for p in aux_data["paths"].tolist()])
            except (OSError, ValueError, EOFError, BadZipFile):
                aux_path_lists.append([])
    fingerprint = {
        "version": 5, "clip_dim": clip_dim, "per_class": per_class, "max_aux_photos": max_aux_photos,
        "blind_filter": blind.fingerprint,
        "forbidden_labels": sorted(bcf.FORBIDDEN_LABELS),
        "excluded_paths_hash": _json_hash(sorted(map(str, blind.excluded_paths))),
        "teacher_sha256": teacher_sha256, "teacher_labels": list(labels),
        "teacher": _file_stamp(teacher_path), "use_checkpoint": cloud_ckpt is not None, "use_mps": use_mps,
        "labels_hash": _json_hash(labels), "manifest": _file_stamp(manifest), "train_hash": _json_hash(train_paths),
        "manifest_paths_hash": _json_hash([str(row[0]) for row in manifest_records]),
        "dev_paths_hash": _json_hash(sorted(str(p) for p in (dev_paths or set()))),
        "aux_paths_hash": _json_hash(aux_path_lists),
        "clip_cache": _file_stamp(clip_cache), "unified_clip": _file_stamp(unified_clip),
        "recipe_subjects": _file_stamp(recipe_subjects_npz), "aux_manifest": _file_stamp(aux_clip_manifest),
        "aux_cache": _file_stamp(aux_clip_cache), "aux_clip_npz": [_file_stamp(p) for p in aux_clip_npz or []],
    }
    teacher_keys = {"paths", "logits", f"clip{clip_dim}"}
    if aux_clip_cache:
        teacher_keys.update({"aux_paths", "aux_labels", f"aux_clip{clip_dim}"})
    teacher_ok = _cache_matches(teacher_cache, fingerprint, teacher_keys)
    pca_keys = {"clip_dim"} if clip_dim == 512 else {
        "mean", "proj", "vocab_names", "vocab_groups", "vocab_items", "vocab_vec128",
    }
    pca_ok = _cache_matches(clip_pca_out, fingerprint, pca_keys)
    if teacher_ok and pca_ok:
        with np.load(teacher_cache, allow_pickle=False) as data:
            teacher_ok = train_rels.issuperset(data["paths"].astype(str).tolist())
            if aux_clip_cache:
                root = aux_clip_manifest.parent if aux_clip_manifest else aux_clip_cache.parent
                paths = [(root / rel).resolve() for rel in data["aux_paths"].astype(str)]
                cached_labels = [bcf._label(label) for label in data["aux_labels"].astype(str)]
                teacher_ok = (teacher_ok and bool(paths) and len(paths) == len(cached_labels)
                              and all(label and label not in bcf.FORBIDDEN_LABELS for label in cached_labels)
                              and all(blind.allowed(paths)))
            elif "aux_paths" in data.files:
                teacher_ok = False
    if teacher_ok and pca_ok:
        print(f"Loading existing teacher distillation cache: {teacher_cache}", flush=True)
        return

    if aux_clip_cache:
        aux_selected_paths, aux_selected_labels, aux_selected_clip512 = _select_aux_clip(
            aux_clip_cache, aux_clip_manifest, dev_paths or set(), max_aux_photos, blind=blind)
    elif aux_clip_manifest:
        print("[Teacher] Auxiliary manifest supplied without --aux-clip-cache", flush=True)

    rng = random.Random(2026)
    rels = []
    for cid in range(len(labels)):
        pool = train_paths[cid]
        rels.extend(rng.sample(pool, min(per_class, len(pool))))
    # CLIP caches may also contain held-out photos. Only join them via train_paths.
    clip_logits_map = {}
    clip_vec_map = {}
    if clip_cache and clip_cache.exists():
        cd = np.load(clip_cache, allow_pickle=False)
        c_paths = cd["paths"].tolist()
        c_512 = cd["clip512"].astype(np.float32)
        if c_512.shape != (len(c_paths), 512):
            raise ValueError(f"Expected ({len(c_paths)}, 512) CLIP vectors, got {c_512.shape}")
        for i, p in enumerate(c_paths):
            clip_vec_map[p] = c_512[i]
        if unified_clip and unified_clip.exists() and "features" in cd:
            import sys as _sys
            _sys.path.insert(0, str(ROOT / "backend"))
            from app import dish_detail
            u = np.load(unified_clip, allow_pickle=False)
            if u["names"].tolist() == labels:
                feats = cd["features"].astype(np.float32)
                center = u["center"].astype(np.float32)
                hidden = u["hidden"].astype(np.float32)
                shift = u["shift"].astype(np.float32)
                output = u["output"].astype(np.float32)
                bias = u["bias"].astype(np.float32)
                chunks = []
                for s0 in range(0, len(feats), 2048):
                    xp, _ = dish_detail.prepare(feats[s0:s0 + 2048], center)
                    h = xp @ hidden.T + shift
                    h *= 0.5 * (1.0 + np.tanh(0.79788456 * (h + 0.044715 * h ** 3)))
                    chunks.append((h @ output.T + bias).astype(np.float32))
                all_c_logits = np.concatenate(chunks, axis=0)
                for i, p in enumerate(c_paths):
                    clip_logits_map[p] = all_c_logits[i]
        print(f"[Teacher] Loaded {len(clip_vec_map)} true MobileCLIP2 clip512 & {len(clip_logits_map)} unified CLIP logits", flush=True)

    selected = set(rels)
    rels.extend(rel for pool in train_paths.values() for rel in pool if rel in clip_vec_map and rel not in selected)
    t0 = time.time()

    if cloud_ckpt is not None:
        device = torch.device("mps" if use_mps else "cpu")
        ckpt = torch.load(cloud_ckpt, map_location="cpu", weights_only=False)
        if ckpt["names"] != labels:
            raise ValueError(f"Cloud checkpoint class mismatch: {len(ckpt['names'])} vs {len(labels)}")
        cnet = bcf.CloudFoodNet(len(ckpt["names"]), pretrained=False)
        bcf.load_cloud_state(cnet, ckpt)
        cnet = cnet.to(device, memory_format=torch.channels_last).eval()

        print(f"[Teacher] Running CloudFoodNet {device.type.upper()} checkpoint on {len(rels)} photos...", flush=True)
        loader = DataLoader(_TeacherImgDS(manifest.parent, rels), batch_size=128, shuffle=False, num_workers=4)
        logits_parts, clip_parts = [], []
        done = 0
        with torch.no_grad():
            for bx in loader:
                bx = bx.to(device, memory_format=torch.channels_last)
                lo, ce = cnet(bx, with_matte=False)
                logits_parts.append(lo.float().cpu().numpy())
                clip_parts.append(ce.float().cpu().numpy())
                done += len(bx)
                if done % 10240 < 128 or done == len(rels):
                    print(f"  [Teacher {device.type.upper()}] {done}/{len(rels)} ({done / max(1e-3, time.time() - t0):.1f} img/s, {time.time() - t0:.1f}s)", flush=True)
        logits_f32 = np.concatenate(logits_parts, axis=0)
        clip512 = np.concatenate(clip_parts, axis=0)
    else:
        import onnxruntime as ort
        print(f"[Teacher] Running {cloud_onnx.name} on {len(rels)} photos...", flush=True)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
        sess = ort.InferenceSession(str(cloud_onnx), sess_options=opts, providers=["CPUExecutionProvider"])
        inp = sess.get_inputs()[0].name
        logits_list, clip_list = [], []
        for i, rel in enumerate(rels):
            bgr = _require_image(manifest.parent / rel)
            rgb = cv2.resize(bgr[:, :, ::-1], (224, 224), interpolation=cv2.INTER_AREA)
            x = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None], dtype=np.float32) / 255.0
            lo, ce = sess.run(["logits", "clip_emb"], {inp: x})
            logits_list.append(lo[0].astype(np.float32))
            clip_list.append(ce[0].astype(np.float32))
            if (i + 1) % 4000 == 0 or (i + 1) == len(rels):
                print(f"  [Teacher ONNX] {i + 1}/{len(rels)} ({(i + 1) / max(1e-3, time.time() - t0):.1f} img/s)", flush=True)
        logits_f32 = np.stack(logits_list, axis=0)
        clip512 = np.stack(clip_list, axis=0)

    # Fuse CloudFoodNet + MobileCLIP2 unified ensemble logits & prefer TRUE MobileCLIP2 clip512!
    fused = 0
    for i, rel in enumerate(rels):
        if rel in clip_vec_map:
            clip512[i] = clip_vec_map[rel]
        if rel in clip_logits_map:
            f_row = logits_f32[i]
            c_row = clip_logits_map[rel]
            f_z = (f_row - f_row.mean()) / max(float(f_row.std()), 1e-5)
            c_z = (c_row - c_row.mean()) / max(float(c_row.std()), 1e-5)
            logits_f32[i] = (0.58 * f_z + 0.42 * c_z) * 2.5
            fused += 1
        else:
            f_row = logits_f32[i]
            logits_f32[i] = (f_row - f_row.mean()) / max(float(f_row.std()), 1e-5) * 2.5
    print(f"[Teacher] Ensembled {fused}/{len(rels)} photos with MobileCLIP2-S0 unified head + true CLIP-512!", flush=True)

    metadata = json.dumps(fingerprint, sort_keys=True)
    cache_arrays = {
        "fingerprint": metadata, "paths": np.array(rels),
        "logits": logits_f32.astype(np.float16), "clip512": clip512.astype(np.float16),
    }
    if aux_clip_cache:
        cache_arrays["aux_paths"] = np.array(aux_selected_paths)
        cache_arrays["aux_labels"] = np.array(aux_selected_labels)
        cache_arrays["aux_clip512"] = aux_selected_clip512.astype(np.float16)
    if clip_dim == 128:
        # Only supervised TRAIN images fit the projection. Text and auxiliary vectors use it frozen.
        mean, proj = _fit_train_pca(clip512)
        cache_arrays["clip128"] = _project_clip(clip512, mean, proj).astype(np.float16)
        if aux_clip_cache:
            cache_arrays["aux_clip128"] = _project_clip(aux_selected_clip512, mean, proj).astype(np.float16)
        clip_pca_out.parent.mkdir(parents=True, exist_ok=True)
        with np.load(recipe_subjects_npz, allow_pickle=False) as rs:
            text128 = _project_clip(rs["vectors"].astype(np.float32), mean, proj)
            np.savez(clip_pca_out, fingerprint=metadata, mean=mean, proj=proj,
                     vocab_names=rs["names"], vocab_groups=rs["groups"], vocab_items=rs["items"],
                     vocab_vec128=text128)
    else:
        # v3 keeps the PCA path as a fingerprinted provenance marker for callers that share cache paths.
        clip_pca_out.parent.mkdir(parents=True, exist_ok=True)
        np.savez(clip_pca_out, fingerprint=metadata, clip_dim=np.array(clip_dim, dtype=np.int32))
    teacher_cache.parent.mkdir(parents=True, exist_ok=True)
    np.savez(teacher_cache, **cache_arrays)
    print(f"[Teacher] Saved distillation cache ({len(rels)} training samples, clip{clip_dim})", flush=True)


def _prototype_ranking_kl(student: torch.Tensor, teacher: torch.Tensor, protos: torch.Tensor) -> torch.Tensor:
    """Match the full bank and sharpen the teacher's best match against its nearest rivals."""
    t_scores = teacher.detach() @ protos.T
    s_scores = student @ protos.T
    global_kl = F.kl_div(F.log_softmax(s_scores * 22.0, dim=1),
                         F.softmax(t_scores * 22.0, dim=1), reduction="batchmean")
    k = min(12, protos.shape[0])
    if k < 2:
        return global_kl
    top_scores, top_indices = t_scores.topk(k, dim=1)
    local_teacher = F.softmax(top_scores * 36.0, dim=1)
    local_student = F.log_softmax(s_scores.gather(1, top_indices) * 36.0, dim=1)
    # An ambiguous or flat teacher should not force an arbitrary local ordering.
    confidence = ((local_teacher[:, 0] - 1.0 / k) / (1.0 - 1.0 / k)).clamp(0.0, 1.0)
    local_kl = F.kl_div(local_student, local_teacher, reduction="none").sum(dim=1)
    return global_kl + 0.5 * (confidence * local_kl).mean()


def foodnet_distillation_loss(logits: torch.Tensor, emb: torch.Tensor, y: torch.Tensor,
                              teacher_logits: torch.Tensor, teacher_clip: torch.Tensor,
                              has_cls: torch.Tensor, has_clip: torch.Tensor,
                              temperature: float, *,
                              dish_protos: torch.Tensor | None = None,
                              pantry_protos: torch.Tensor | None = None) -> torch.Tensor:
    """Compute masked supervised/KD loss without ever reducing an empty mask.

    Auxiliary open-CLIP rows have ``y < 0`` and ``has_cls == 0``.  They only
    contribute global CLIP cosine + frozen text-prototype ranking KL distillation,
    so they sharpen unfamiliar dishes & fridge produce without corrupting the 203
    supervised classes through cross entropy or teacher logits.
    """
    supervised = (y >= 0) & (has_cls > 0.5)
    supervised_clip = supervised & (has_clip > 0.5)
    auxiliary = (y < 0) & (has_cls <= 0.5) & (has_clip > 0.5)
    terms = []
    weights = []
    cos_w = 2.8 if emb.shape[-1] == 512 else 2.2
    aux_w = 3.4 if emb.shape[-1] == 512 else 2.4
    if supervised.any():
        ce = F.cross_entropy(logits[supervised], y[supervised], label_smoothing=0.04)
        if supervised_clip.any():
            p_t = F.softmax(teacher_logits[supervised_clip] / temperature, dim=1)
            kd = F.kl_div(
                F.log_softmax(logits[supervised_clip] / temperature, dim=1),
                p_t, reduction="batchmean",
            ) * (temperature * temperature)
            cos_l = (1.0 - (emb[supervised_clip] * teacher_clip[supervised_clip]).sum(dim=-1)).mean()
        else:
            kd = logits.new_zeros(())
            cos_l = logits.new_zeros(())
        terms.append(0.40 * ce + 0.60 * kd + cos_w * cos_l)
        weights.append(supervised.float().sum())
    if auxiliary.any():
        aux_cos_l = (1.0 - (emb[auxiliary] * teacher_clip[auxiliary]).sum(dim=-1)).mean()
        terms.append(aux_w * aux_cos_l)
        weights.append(auxiliary.float().sum())
    if not terms:
        return logits.sum() * 0.0
    total = sum(term * weight for term, weight in zip(terms, weights)) / torch.stack(weights).sum()
    valid_clip = supervised_clip | auxiliary
    if emb.shape[-1] == 512 and valid_clip.any():
        total = total + _clip_ranking_loss(emb[valid_clip], teacher_clip[valid_clip], dish_protos, pantry_protos)
    return total


def _clip_ranking_loss(ev, tv, dish_protos, pantry_protos):
    total = ev.new_zeros(())
    if dish_protos is not None and len(dish_protos):
        total = total + 0.48 * _prototype_ranking_kl(ev, tv, dish_protos)
    if pantry_protos is not None and len(pantry_protos):
        total = total + 0.62 * _prototype_ranking_kl(ev, tv, pantry_protos)
    if len(ev) >= 8:
        sim_mat = (ev @ tv.T) * 10.0
        target_idx = torch.arange(len(ev), device=ev.device)
        total = total + 0.24 * F.cross_entropy(sim_mat, target_idx, label_smoothing=0.10)
    return total


def refine_adapter(model, labels, train_by_class, train_root, train_clip, aux_by_class, aux_root, aux_clip,
                   dish_protos, pantry_protos, device, *, epochs, batch_size):
    """Fit only the existing v3 MLP on exact INT8 features from this run's frozen backbone."""
    if not isinstance(model.clip_head, ClipAdapter512) or not model.qat:
        raise ValueError("Adapter refinement requires a 512-d QAT checkpoint")
    if dish_protos is None or pantry_protos is None:
        raise ValueError("Adapter refinement requires both text prototype banks")
    model.eval().requires_grad_(False)
    records, targets = [], []
    for groups, root, vectors in ((train_by_class, train_root, train_clip), (aux_by_class, aux_root, aux_clip)):
        for rows in groups.values():
            for rel, _, index, *_ in rows:
                if vectors is None or not 0 <= index < len(vectors):
                    raise ValueError("Missing teacher target for adapter refinement")
                records.append((root / rel, len(targets)))
                targets.append(vectors[index])
    targets = np.asarray(targets, dtype=np.float32)
    if (not records or targets.shape != (len(records), 512) or not np.isfinite(targets).all()
            or np.any(np.linalg.norm(targets, axis=1) < 1e-6)):
        raise ValueError("Invalid CLIP targets for adapter refinement")
    with tempfile.TemporaryDirectory() as folder:
        weights = Path(folder) / "foodnet-weights.js"
        weights.write_bytes(_weights_js(_device_model_payload(copy.deepcopy(model).cpu(), labels)))
        gaps = _cloud_training()._scene.extract_gaps(records, weights, strict_wasm=True)
    if gaps.shape != (len(targets), 1024) or not np.isfinite(gaps).all():
        raise ValueError("Missing or invalid WASM GAP features for adapter refinement")
    x = torch.from_numpy(gaps)
    y = F.normalize(torch.from_numpy(targets), dim=1)
    adapter = model.clip_head.train().requires_grad_(True)
    opt = torch.optim.AdamW(adapter.parameters(), lr=3e-4, weight_decay=0.01)
    for epoch in range(epochs):
        opt.param_groups[0]["lr"] = 3e-4 * (0.1 + 0.9 * math.cos(math.pi * epoch / (2 * epochs)) ** 2)
        total = 0.0
        for idx in torch.randperm(len(x)).split(batch_size):
            teacher = y[idx].to(device)
            student = adapter(x[idx].to(device), qat=True)
            loss = 3.4 * (1.0 - (student * teacher).sum(dim=1)).mean()
            loss = loss + _clip_ranking_loss(student, teacher, dish_protos, pantry_protos)
            value = loss.item()
            if not math.isfinite(value):
                raise FloatingPointError("Non-finite adapter refinement loss")
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(adapter.parameters(), 2.0, error_if_nonfinite=True)
            opt.step()
            total += value * len(idx)
        print(f"[Adapter] epoch {epoch + 1}/{epochs}, n={len(x)}, loss={total / len(x):.4f}", flush=True)
    adapter.eval()


def evaluate(model: DeviceFoodNet, loader: DataLoader, device: torch.device):
    model.eval()
    c1 = c3 = total = 0
    with torch.no_grad():
        for batch in loader:
            x, y = batch[0], batch[1]
            if x.dtype == torch.uint8:
                x = x.float().sub_(128.0).div_(128.0)
            x = x.to(device, memory_format=torch.channels_last)
            y = y.to(device)
            logits, _ = model(x, with_matte=False)
            top3 = logits.topk(3, dim=1).indices
            c1 += (top3[:, 0] == y).sum().item()
            c3 += (top3 == y[:, None]).any(1).sum().item()
            total += len(y)
    return c1 / max(1, total), c3 / max(1, total)


def preload_eval_loader(base_dir: Path, samples: list[tuple], name: str, res: int = 160, batch_size: int = 128) -> DataLoader:
    """Decode fixed validation or calibration crops once into RAM."""
    t0 = time.time()
    n = len(samples)
    xs = torch.empty((n, 3, res, res), dtype=torch.uint8)
    ys = torch.empty((n,), dtype=torch.long)
    for idx, sample in enumerate(samples):
        rel, label = sample[:2]
        crop = _eval_crop(_require_image(base_dir / rel)[:, :, ::-1], res)
        xs[idx] = torch.from_numpy(np.ascontiguousarray(crop.transpose(2, 0, 1)))
        ys[idx] = int(label)
    print(f"[{name}] Preloaded {n} photos ({xs.numel() / 1048576:.1f} MB, {time.time() - t0:.1f}s)", flush=True)
    return DataLoader(torch.utils.data.TensorDataset(xs, ys), batch_size=batch_size, shuffle=False, num_workers=0)


def preload_dev_loader(base_dir: Path, dev_samples: list[tuple], res: int = 160, batch_size: int = 128) -> DataLoader:
    """Compatibility wrapper for callers that used the former validation-loader name."""
    return preload_eval_loader(base_dir, dev_samples, "Dev", res=res, batch_size=batch_size)


def _covers_center(fg: np.ndarray) -> bool:
    h, w = fg.shape
    center = fg[2 * h // 5:3 * h // 5 + 1, 2 * w // 5:3 * w // 5 + 1]
    return bool(fg[h // 2, w // 2]) and float(center.mean()) >= 0.5


def device_cutout(rgb: np.ndarray, mask: np.ndarray, side: int = 160) -> np.ndarray | None:
    """Build one compact premultiplied RGBA donor before any RGB downsampling."""
    if mask.shape != rgb.shape[:2]:
        mask = cv2.resize(mask, (rgb.shape[1], rgb.shape[0]), interpolation=cv2.INTER_NEAREST)
    fg = (mask > 127).astype(np.uint8)
    area = cv2.countNonZero(fg)
    if not 0.03 <= area / fg.size <= 0.76:
        return None
    if not _covers_center(fg):
        return None
    _, components, stats, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
    main = 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())
    x, y, w, h, count = map(int, stats[main])
    subject = components[y:y + h, x:x + w] == main
    if count < 0.80 * area:
        return None
    alpha = mask[y:y + h, x:x + w].astype(np.float32) * subject
    layer = np.empty((h, w, 4), dtype=np.float32)
    layer[:, :, :3] = rgb[y:y + h, x:x + w] * (alpha[:, :, None] / 255.0)
    layer[:, :, 3] = alpha
    if max(h, w) > side:
        scale = side / max(h, w)
        shape = (max(1, round(w * scale)), max(1, round(h * scale)))
        layer = cv2.resize(layer, shape, interpolation=cv2.INTER_AREA)
    return np.rint(layer).astype(np.uint8)


def device_matte_pool(images: list, masks: list, cutouts: dict, clutter_prob: float):
    """Reuse the cloud sampler and distractor placement with device-specific source layers."""
    class DeviceMattePool(_cloud_training().MattePool):
        def _warp_layer(self, i, size, cx, cy):
            layer = cutouts[i].astype(np.float32) / 255.0
            h, w = layer.shape[:2]
            scale = size * self.side / max(w, h)
            tx = cx * self.side - scale * w / 2
            ty = cy * self.side - scale * h / 2
            transform = np.array([[scale, 0, tx], [0, scale, ty]], dtype=np.float32)
            layer = cv2.warpAffine(layer, transform, (self.side, self.side), flags=cv2.INTER_LINEAR)
            return cv2.GaussianBlur(layer, (3, 3), 0.8)

        def _composite(self, i, *, with_negatives=False):
            sample = super()._composite(i, with_negatives=with_negatives)
            # Random shifts can move even a good donor away from the center.
            if not _covers_center(sample[1] > 0.5):
                image = self._get_img(i).astype(np.float32) / 255.0
                target = self._get_mask(i).astype(np.float32) / 255.0
                return (image, target, np.zeros_like(target)) if with_negatives else (image, target)
            return sample

    pool = DeviceMattePool(images, masks, 0.0)
    pool.prob = clutter_prob
    pool.boxes = cutouts if len(images) > 1 else {}
    pool.clean = list(pool.boxes)
    return pool


def train_device_matte(model: DeviceFoodNet, matte_manifest: Path | None, teacher_onnx: Path | None,
                       device: torch.device, epochs: int = 24, human_matte_manifests: list[Path] | None = None,
                       max_human_masks: int = 30000, clutter_prob: float = 0.38, *, blind=None):
    blind = blind or _cloud_training().BlindFilter([matte_manifest, *(human_matte_manifests or [])])
    imgs, masks, cutouts = [], [], {}

    def add_pair(rgb, mask):
        h, w = rgb.shape[:2]
        if mask.shape != (h, w):
            mask = cv2.resize(mask, (w, h), interpolation=cv2.INTER_LINEAR)
        if clutter_prob:
            layer = device_cutout(rgb, mask)
            if layer is not None:
                cutouts[len(imgs)] = layer
        # Match actual on-device viewfinder framing (94% center square on portrait/square,
        # white letterbox on wide images) so device FPN trains on real inference geometry!
        if w > 1.12 * h:
            canvas_img = np.full((160, 160, 3), 255, dtype=np.uint8)
            canvas_msk = np.zeros((160, 160), dtype=np.uint8)
            nh = max(1, round(h * 160 / w))
            y0 = (160 - nh) // 2
            canvas_img[y0:y0 + nh] = cv2.resize(rgb, (160, nh), interpolation=cv2.INTER_AREA)
            canvas_msk[y0:y0 + nh] = cv2.resize(mask, (160, nh), interpolation=cv2.INTER_AREA)
            image, mask = canvas_img, canvas_msk
        else:
            side = max(1, round(min(w, h) * 0.94))
            x0, y0 = (w - side) // 2, (h - side) // 2
            image = cv2.resize(rgb[y0:y0 + side, x0:x0 + side], (160, 160), interpolation=cv2.INTER_AREA)
            mask = mask[y0:y0 + side, x0:x0 + side]
        # 55k raw RGB frames alone would take over 4 GB on a shared-memory device.
        # Keep the 80px target lossless and derive the 40px target after augmentation.
        image, mask = _cloud_training()._encode_matte_pair(image, cv2.resize(mask, (80, 80), interpolation=cv2.INTER_AREA))
        imgs.append(image)
        masks.append(mask)

    if matte_manifest and teacher_onnx:
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 3
        sess = ort.InferenceSession(str(teacher_onnx), sess_options=opts, providers=["CPUExecutionProvider"])
        inp = sess.get_inputs()[0].name
        mean = np.array([0.485, 0.456, 0.406], np.float32)
        std = np.array([0.229, 0.224, 0.225], np.float32)
        rows = blind.manifest_rows(matte_manifest)
        for rel, _ in rows:
            bgr = cv2.imread(str(matte_manifest.parent / rel))
            if bgr is None:
                continue
            rgb = bgr[:, :, ::-1]
            r256 = cv2.resize(rgb, (256, 256), interpolation=cv2.INTER_LINEAR)
            x = (r256.astype(np.float32) / 255.0 - mean) / std
            m = sess.run(None, {inp: np.ascontiguousarray(x.transpose(2, 0, 1)[None])})[0][0, 0]
            lo, hi = float(m.min()), float(m.max())
            if hi - lo < 1e-5:
                continue
            norm = (m - lo) / (hi - lo)
            z = np.clip((norm - 0.18) / 0.44, 0.0, 1.0)
            soft = z * z * (3.0 - 2.0 * z)
            if 0.05 < float((soft > 0.5).mean()) < 0.96:
                add_pair(rgb, np.rint(soft * 255.0).astype(np.uint8))

    for m_idx, hm in enumerate(human_matte_manifests or []):
        if not hm or not hm.exists():
            continue
        hrows = blind.manifest_rows(hm, masks=True)
        hrng = random.Random(2026 + m_idx)
        if len(hrows) > max_human_masks:
            hrows = hrng.sample(hrows, max_human_masks)
        h_kept = 0
        for row in hrows:
            img_rel, mask_rel = row[0], row[1]
            img_p = Path(img_rel) if Path(img_rel).is_absolute() else hm.parent / img_rel
            msk_p = Path(mask_rel) if Path(mask_rel).is_absolute() else hm.parent / mask_rel
            bgr = cv2.imread(str(img_p))
            msk = cv2.imread(str(msk_p), cv2.IMREAD_GRAYSCALE)
            if bgr is None or msk is None:
                continue
            fg = float((msk > 127).mean())
            if 0.003 < fg < 0.94:
                add_pair(bgr[:, :, ::-1], msk)
                h_kept += 1
        print(f"[Device Matte] Added {h_kept} human foreground masks from {hm.name}", flush=True)

    if not imgs:
        raise RuntimeError("No valid training masks collected for device matte training")

    pool = device_matte_pool(imgs, masks, cutouts, clutter_prob)
    n = len(imgs)
    print(f"[Device Matte] Training 40px FPN + 80px RGB residual on {n} masks ({epochs} epochs)...", flush=True)
    for p in model.parameters():
        p.requires_grad_(False)
    model.eval()
    model.matte_head.train().requires_grad_(True)
    model.matte80.train().requires_grad_(True)
    matte_loss = _cloud_training().matte_loss
    opt = torch.optim.AdamW([*model.matte_head.parameters(), *model.matte80.parameters()],
                            lr=4.8e-3, weight_decay=1e-2)
    t_dm0 = time.time()
    for ep in range(epochs):
        lr = 4.8e-3 * (0.05 + 0.95 * math.cos(ep / epochs * math.pi / 2) ** 2)
        for g in opt.param_groups:
            g["lr"] = lr
        perm = np.random.permutation(n)
        tot = 0.0
        steps = 0
        for s in range(0, n, 128):
            idx = perm[s:s + 128]
            bx, by80, bg80 = pool.batch(idx, with_negatives=True)
            bx = bx.mul_(255.0).sub_(128.0).div_(128.0).to(device)
            by80, bg80 = by80.to(device), bg80.to(device)
            if random.random() < 0.5:
                bx, by80, bg80 = bx.flip(3), by80.flip(3), bg80.flip(3)
            with torch.no_grad():
                _, s0, s1, s2 = model.forward_features(bx, matte_only=True)
            opt.zero_grad(set_to_none=True)
            pred40 = model.matte_head(s0.float(), s1.float(), s2.float())
            loss40 = matte_loss(pred40, F.avg_pool2d(by80, 2), F.avg_pool2d(bg80, 2),
                                kernel=3, edge_weight=2.2, grad_weight=0.50)
            base40 = pred40
            if model.qat:
                # JS reconstructs logits from the quantized WASM alpha. Use STE for joint training.
                alpha_u8 = (pred40.detach().sigmoid() * 255.0).round()
                recovered = torch.log((alpha_u8 + 0.5) / (255.5 - alpha_u8))
                base40 = pred40 + (recovered - pred40.detach())
            pred80 = model.matte80(base40, bx)
            loss = loss40 + 0.75 * matte_loss(pred80, by80, bg80, kernel=3, grad_weight=0.85)
            loss_value = loss.item()
            if not math.isfinite(loss_value):
                raise FloatingPointError("Non-finite device matte loss")
            loss.backward()
            opt.step()
            tot += loss_value
            steps += 1
        if (ep + 1) % 4 == 0 or ep == epochs - 1:
            print(f"  [Device Matte] ep {ep + 1}/{epochs}: loss={tot / max(1, steps):.4f} ({time.time() - t_dm0:.1f}s)", flush=True)
    if epochs > 0 and n > 0:
        if not (torch.count_nonzero(model.matte80.conv2.weight) or torch.count_nonzero(model.matte80.conv2.bias)):
            raise RuntimeError("matte80.conv2 remained all-zero after device matte training")
        model.matte_uninitialized = False


def pack_i8(lin: nn.Linear | nn.Conv2d):
    # Flatten per output channel, keeping the RGB residual convolutions in OIHW.
    w = lin.weight.detach().flatten(1).contiguous().numpy()
    b = lin.bias.detach().contiguous().numpy()
    s_w = np.maximum(np.abs(w).max(axis=1), 1e-6) / 127.0
    w_q = np.clip(np.rint(w / s_w[:, None]), -127, 127).astype(np.int8)
    return {
        "w": base64.b64encode(np.ascontiguousarray(w_q).tobytes()).decode("ascii"),
        "s": base64.b64encode(np.ascontiguousarray(s_w, dtype="<f4").tobytes()).decode("ascii"),
        "b": base64.b64encode(np.ascontiguousarray(b, dtype="<f4").tobytes()).decode("ascii"),
    }


def _device_model_payload(model: DeviceFoodNet, labels: list[str]) -> dict:
    """One quantizer and byte layout for both WASM training features and published weights."""
    is_v3 = isinstance(model.clip_head, ClipAdapter512)
    # Pack all 43 backbone convs sequentially in binary blobs:
    # weights_bin: concatenated int8 weights (NHWC-friendly layout!)
    #   - stem (layer 0): [out, 3, 3, 3] -> [out, 27]
    #   - dw3x3: [c, 1, 3, 3] -> [9, c]  (so 8 contiguous channels per tap!)
    #   - pw1x1: [out, c, 1, 1] -> [out, c]
    # biases_bin: concatenated int32 biases
    # scales_bin: concatenated float32 output quantization scales (s_in * s_w[k] / s_out)
    weights_chunks = []
    bias_chunks = []
    scale_chunks = []
    layer_meta = []

    s_in = 1.0 / 128.0
    w_off = 0
    b_off = 0

    for idx, ql in enumerate(model.layers):
        conv = ql.conv
        w = conv.weight.detach().contiguous().numpy()  # [out, in/g, kh, kw]
        b = conv.bias.detach().contiguous().numpy()    # [out]
        out_c = w.shape[0]
        is_dw = conv.groups == out_c and out_c > 1
        stride = conv.stride[0]
        s_out = ql.clip_max / 255.0

        # Per-output-channel symmetric int8 quantization (guard dead channels)
        w_flat = w.reshape(out_c, -1)
        w_max = np.abs(w_flat).max(axis=1)
        s_w = np.maximum(w_max, 1e-5) / 127.0  # [out]
        w_q = np.clip(np.rint(w_flat / s_w[:, None]), -127, 127).astype(np.int8)
        w_q[w_max < 1e-6] = 0

        if idx == 0:
            # Stem [48, 3, 3, 3] -> [kh, kw, 3, out] so inner loop is SIMD128 over out (48 = 6x8)!
            w_packed = w_q.reshape(out_c, 3, 3, 3).transpose(2, 3, 1, 0).reshape(-1)
            in_c = 3
            kind = 0
        elif is_dw:
            # Depthwise [c, 1, 3, 3] -> [kh, kw, c] so inner loop is contiguous over c (multiple of 8)!
            w_packed = w_q.reshape(out_c, 9).T.reshape(-1)
            in_c = out_c
            kind = 1
        else:
            # Pointwise [out, in, 1, 1] -> [out, in]
            w_packed = w_q.reshape(-1)
            in_c = w.shape[1]
            kind = 2

        eff_in_scale = s_in * s_w
        b_int = np.clip(np.rint(b / np.maximum(eff_in_scale, 1e-8)), -2_000_000_000, 2_000_000_000).astype(np.int32)
        out_scale = (eff_in_scale / s_out).astype(np.float32)

        weights_chunks.append(np.ascontiguousarray(w_packed, dtype=np.int8).tobytes())
        bias_chunks.append(np.ascontiguousarray(b_int, dtype="<i4").tobytes())
        scale_chunks.append(np.ascontiguousarray(out_scale, dtype="<f4").tobytes())

        layer_meta.append([kind, in_c, out_c, stride, w_off, b_off])
        w_off += len(w_packed)
        b_off += out_c
        s_in = s_out

    last_s_in = s_in  # scale of layer 42 uint8 outputs (6.0 / 255.0)

    # Fold BN in DeviceFPNMatte and export compact float/int8 weights
    def fold_conv_bn(seq: nn.Sequential):
        c, bn = seq[0], seq[1]
        scale = bn.weight.detach().contiguous().numpy() / np.sqrt(bn.running_var.detach().contiguous().numpy() + 1e-5)
        w = c.weight.detach().contiguous().numpy() * scale[:, None, None, None]
        b = bn.bias.detach().contiguous().numpy() - bn.running_mean.detach().contiguous().numpy() * scale
        # Pack as NHWC-friendly [out, kh, kw, in] int8 per-channel
        out_c = w.shape[0]
        w_nhwc = np.ascontiguousarray(w.transpose(0, 2, 3, 1))
        s_w = np.maximum(np.abs(w_nhwc.reshape(out_c, -1)).max(axis=1), 1e-6) / 127.0
        w_q = np.clip(np.rint(w_nhwc / s_w[:, None, None, None]), -127, 127).astype(np.int8)
        return {
            "w": base64.b64encode(w_q.tobytes()).decode("ascii"),
            "s": base64.b64encode(np.ascontiguousarray(s_w, dtype="<f4").tobytes()).decode("ascii"),
            "b": base64.b64encode(np.ascontiguousarray(b, dtype="<f4").tobytes()).decode("ascii"),
        }

    mh = model.matte_head
    matte_blob = {
        "lat2": fold_conv_bn(mh.lat2),
        "lat1": fold_conv_bn(mh.lat1),
        "lat0": fold_conv_bn(mh.lat0),
        "smooth": fold_conv_bn(mh.smooth),
        "out": base64.b64encode(np.r_[mh.out.weight.detach().numpy().ravel(), mh.out.bias.detach().numpy()].astype("<f4").tobytes()).decode("ascii"),
        "tapScales": [model.layers[i].clip_max / 255.0 for i in model.tap_indices],
    }

    w_bin = b"".join(weights_chunks)
    b_bin = b"".join(bias_chunks)
    s_bin = b"".join(scale_chunks)

    model_payload = {
        "v": 2,
        "names": labels,
        "layers": layer_meta,
        "lastScale": round(float(last_s_in), 8),
        "w": base64.b64encode(w_bin).decode("ascii"),
        "b": base64.b64encode(b_bin).decode("ascii"),
        "s": base64.b64encode(s_bin).decode("ascii"),
        "cls": pack_i8(model.cls_head),
        "clip": None if is_v3 else pack_i8(model.clip_head),
        "matte": matte_blob,
    }
    # A legacy checkpoint's zero residual is exactly the 40px path and needs no extension.
    if torch.count_nonzero(model.matte80.conv2.weight) or torch.count_nonzero(model.matte80.conv2.bias):
        model_payload["matte80"] = {
            f"{key}{i}": value
            for i, conv in enumerate((model.matte80.conv1, model.matte80.conv2), 1)
            for key, value in pack_i8(conv).items()
        }
    return model_payload


def _weights_js(payload: dict) -> bytes:
    return ("// Generated by scripts/build-device-foodnet.py\nmodule.exports=" +
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def export_miniprogram(model: DeviceFoodNet, labels: list[str], pca_npz: Path | None,
                       out_model_js: Path, out_vocab_js: Path,
                       class_centers: np.ndarray, class_limits: np.ndarray, *,
                       recipe_subjects_npz: Path | None = None,
                       ingredient_embeddings_npz: Path | None = None,
                       global_center: np.ndarray | None = None,
                       debias_beta: float = 0.0,
                       pantry_debias_beta: float = 0.55):
    """Pack quantized INT8 MobileOne-S0 + heads + FPN matte into compact JS modules (< 2 MiB each)."""
    require_trained_matte(model.matte_uninitialized)
    model = model.cpu().eval()
    model.set_qat(True)
    is_v3 = isinstance(model.clip_head, ClipAdapter512)

    model_payload = _device_model_payload(model, labels)
    same_backbone = False
    if out_model_js.is_file():
        _, old_model = _cloud_training()._scene.parse_weights_js(out_model_js)
        same_backbone = all(old_model.get(k) == model_payload[k]
                            for k in ("v", "layers", "lastScale", "w", "b", "s"))
        if same_backbone:
            # Independently fitted GAP heads remain valid after matte or adapter refinement.
            for key in ("table", "scene"):
                if key in old_model:
                    model_payload[key] = old_model[key]
    js_model = _weights_js(model_payload)
    out_model_js.parent.mkdir(parents=True, exist_ok=True)
    stage_model = out_model_js.with_suffix(".js.stage")
    stage_model.write_bytes(js_model)
    model_bytes = stage_model.stat().st_size
    if model_bytes != len(js_model):
        raise IOError(f"foodnet export size changed while writing: {len(js_model)} -> {model_bytes} bytes")
    print(f"[Device Export] staged {out_model_js.name}: exact_bytes={model_bytes} ({model_bytes/1048576:.3f} MiB)", flush=True)

    # Export open-vocab prototypes (v3: lossless 512-d + 2-layer MLP adapter; v2: PCA-128) into dishvocab!
    if is_v3:
        assert recipe_subjects_npz is not None and recipe_subjects_npz.exists()
        rs = np.load(recipe_subjects_npz, allow_pickle=False)
        v_names = rs["names"].tolist()
        v_groups = rs["groups"].tolist()
        v_items = [x.split() if x else [] for x in rs["items"].tolist()]
        v_vec = rs["vectors"].astype(np.float32)  # [V, 512]
        if "text_bias" in rs.files:
            raw_bias = rs["text_bias"].astype(np.float32)
            food_mask = np.array([g == "菜品" for g in v_groups], dtype=bool)
            food_med = float(np.median(raw_bias[food_mask])) if food_mask.any() else 0.0
            v_bias = np.where(food_mask, raw_bias - food_med, 0.0).astype(np.float32)
        else:
            v_bias = None
    else:
        pca = np.load(pca_npz, allow_pickle=False)
        v_names = pca["vocab_names"].tolist()
        v_groups = pca["vocab_groups"].tolist()
        v_items = [x.split() if x else [] for x in pca["vocab_items"].tolist()]
        v_vec = pca["vocab_vec128"].astype(np.float32)  # [V, 128]
        v_bias = None

    v_s = np.maximum(np.abs(v_vec).max(axis=1), 1e-6) / 127.0
    v_q = np.clip(np.rint(v_vec / v_s[:, None]), -127, 127).astype(np.int8)

    c_s = np.maximum(np.abs(class_centers).max(axis=1), 1e-6) / 127.0
    c_q = np.clip(np.rint(class_centers / c_s[:, None]), -127, 127).astype(np.int8)

    items_map = {n: it for n, it in zip(v_names, v_items) if it}
    vocab_payload = {
        "v": 3 if is_v3 else 2,
        "pRankBeta": 0.0,
        "dim": int(v_vec.shape[1]),
        "names": labels,
        "items": items_map,
        "vNames": v_names,
        "vGroups": v_groups,
        "vW": base64.b64encode(np.ascontiguousarray(v_q).tobytes()).decode("ascii"),
        "vS": base64.b64encode(np.ascontiguousarray(v_s, dtype="<f4").tobytes()).decode("ascii"),
        "cW": base64.b64encode(np.ascontiguousarray(c_q).tobytes()).decode("ascii"),
        "cS": base64.b64encode(np.ascontiguousarray(c_s, dtype="<f4").tobytes()).decode("ascii"),
        "cLim": base64.b64encode(np.ascontiguousarray(class_limits, dtype="<f4").tobytes()).decode("ascii"),
    }
    if is_v3:
        mlp1 = pack_i8(model.clip_head.fc1)
        mlp1.update({"inDim": int(model.clip_head.fc1.in_features), "outDim": int(model.clip_head.fc1.out_features)})
        mlp2 = pack_i8(model.clip_head.fc2)
        mlp2.update({"inDim": int(model.clip_head.fc2.in_features), "outDim": int(model.clip_head.fc2.out_features), "res": True})
        vocab_payload["mlp1"] = mlp1
        vocab_payload["mlp2"] = mlp2
        if v_bias is not None and len(v_bias) == len(v_names):
            vocab_payload["vB"] = base64.b64encode(np.ascontiguousarray(v_bias, dtype="<f4").tobytes()).decode("ascii")
            vocab_payload["debiasBeta"] = float(debias_beta)
        if global_center is not None:
            vocab_payload["gCenter"] = base64.b64encode(np.ascontiguousarray(global_center, dtype="<f4").tobytes()).decode("ascii")
        if ingredient_embeddings_npz is not None and ingredient_embeddings_npz.exists():
            ing = np.load(ingredient_embeddings_npz, allow_pickle=False)
            p_names = ing["names"].tolist()
            p_units = ing["units"].tolist()
            p_emb = ing["embeddings"].astype(np.float32)
            p_s = np.maximum(np.abs(p_emb).max(axis=1), 1e-6) / 127.0
            p_q = np.clip(np.rint(p_emb / p_s[:, None]), -127, 127).astype(np.int8)
            vocab_payload["pNames"] = p_names
            vocab_payload["pUnits"] = p_units
            vocab_payload["pW"] = base64.b64encode(np.ascontiguousarray(p_q).tobytes()).decode("ascii")
            vocab_payload["pS"] = base64.b64encode(np.ascontiguousarray(p_s, dtype="<f4").tobytes()).decode("ascii")
            if "text_bias" in ing.files:
                raw_pb = ing["text_bias"].astype(np.float32)
                household = {
                    "水杯", "保温杯", "吸管杯", "马克杯", "玻璃杯", "杯子", "热水壶", "保温壶", "茶壶", "冷水壶",
                    "油壶", "喷雾瓶", "消毒液", "酒精喷雾", "鼠标", "键盘",
                    "保鲜盒", "收纳盒", "餐盒", "调料罐", "碗", "盘子", "厨房秤", "电饭煲", "空气炸锅", "咖啡机",
                    "榨汁机", "锅", "矿泉水瓶", "砧板", "菜板", "菜刀", "筷子", "勺子", "抹布", "洗碗海绵",
                    "保鲜膜", "锡纸", "烘焙纸", "厨房纸", "抽纸", "垃圾袋", "密封袋", "一次性手套", "湿巾",
                    "洗洁精", "洗碗块", "洗衣液", "洗发水", "沐浴露", "洗手液", "护肤品", "面膜", "牙膏", "药品", "冰袋",
                }
                food_mask = np.array([n not in household for n in p_names], dtype=bool)
                p_med = float(np.median(raw_pb[food_mask])) if food_mask.any() else float(np.median(raw_pb))
                vocab_payload["pB"] = base64.b64encode(np.ascontiguousarray(raw_pb - p_med, dtype="<f4").tobytes()).decode("ascii")
                vocab_payload["pDebiasBeta"] = float(pantry_debias_beta)
            print(f"[Device Export] Packed {len(p_names)} pantry 512-d prototypes into vocab-weights.js", flush=True)
    if is_v3 and same_backbone and out_vocab_js.is_file():
        _, old_vocab = _cloud_training()._scene.parse_weights_js(out_vocab_js)
        if all(old_vocab.get(k) == vocab_payload.get(k) for k in ("dim", "mlp1", "mlp2", "pNames")):
            for key in ("pVisIdx", "pVisW", "pVisS", "pVisCenter"):
                if key in old_vocab:
                    vocab_payload[key] = old_vocab[key]
        elif "pVisW" in old_vocab:
            print("[Device Export] Adapter or catalog changed. Rebuild visual prototypes with --inject-device.", flush=True)
    js_vocab = _weights_js(vocab_payload)
    out_vocab_js.parent.mkdir(parents=True, exist_ok=True)
    stage_vocab = out_vocab_js.with_suffix(".js.stage")
    stage_vocab.write_bytes(js_vocab)
    vocab_bytes = stage_vocab.stat().st_size
    if vocab_bytes != len(js_vocab):
        raise IOError(f"vocab export size changed while writing: {len(js_vocab)} -> {vocab_bytes} bytes")
    # Swap model + vocab with backup-and-rollback so an OSError between swaps cannot leave mixed versions.
    bak_model = out_model_js.with_suffix(".js.prev")
    if out_model_js.exists():
        import shutil as _shutil
        _shutil.copy2(out_model_js, bak_model)
    stage_model.replace(out_model_js)
    try:
        stage_vocab.replace(out_vocab_js)
    except OSError:
        if bak_model.exists():
            bak_model.replace(out_model_js)
        raise
    finally:
        bak_model.unlink(missing_ok=True)
    print(f"[Device Export] Atomically published {out_model_js.name} + {out_vocab_js.name}: vocab_bytes={vocab_bytes} ({vocab_bytes/1048576:.3f} MiB) | vocab={len(v_names)} dim={v_vec.shape[1]}", flush=True)


def _finish_device(args, model, labels, best_state, best_top1, best_q, train_by_class, rng, blind, device):
    # Train Device FPN Matte Head (backbone frozen, QAT active so features match WASM!)
    if (args.matte_manifest or args.human_matte_manifest) and args.matte_epochs > 0:
        train_device_matte(model, args.matte_manifest, args.teacher_matte, device, epochs=args.matte_epochs,
                           human_matte_manifests=args.human_matte_manifest,
                           max_human_masks=args.max_masks_per_manifest, clutter_prob=args.clutter_prob, blind=blind)
        if not (torch.count_nonzero(model.matte80.conv2.weight) or torch.count_nonzero(model.matte80.conv2.bias)):
            raise RuntimeError("Refusing to export: matte80.conv2 is all-zero after matte training")

    if not args.skip_export:
        require_trained_matte(model.matte_uninitialized)
    args.save.parent.mkdir(parents=True, exist_ok=True)
    save_payload = {"names": labels, "clip_dim": args.clip_dim, "best_top1": best_top1, "best_qat": best_q,
                    "matte_uninitialized": model.matte_uninitialized,
                    "state_dict": {k: v.cpu() for k, v in model.state_dict().items()}}
    # Keep the best pre-reparameterization state so a future --resume-train
    # invocation can continue Stage 1 without attempting to reverse 43 convs.
    if best_state is not None:
        save_payload["train_state_dict"] = {k: v.cpu() for k, v in best_state.items()}
    torch.save(save_payload, args.save)

    if args.skip_export:
        return

    # Compute per-class prototypes for on-device OOD detection
    proto_samples = []
    for cid in sorted(train_by_class):
        pool = train_by_class[cid]
        proto_samples.extend(rng.sample(pool, min(80, len(pool))))
    ploader = DataLoader(DeviceDataset(args.manifest.parent, proto_samples, train=False), batch_size=128,
                         num_workers=4, collate_fn=collate_device_batch)
    model.eval()
    embs_by = defaultdict(list)
    with torch.no_grad():
        for x, y, _, _ in filter(None, ploader):
            x = x.to(device, memory_format=torch.channels_last)
            _, emb = model(x, with_matte=False)
            for row, cid in zip(emb.cpu().numpy(), y.numpy()):
                embs_by[int(cid)].append(row)
    centers = np.zeros((len(labels), args.clip_dim), dtype=np.float32)
    limits = np.zeros((3, len(labels)), dtype=np.float32)
    for cid in range(len(labels)):
        mat = np.stack(embs_by[cid], axis=0)
        c = mat.mean(axis=0)
        c /= max(float(np.linalg.norm(c)), 1e-8)
        centers[cid] = c
        sims = mat @ c
        limits[0, cid] = float(np.quantile(sims, 0.15))
        limits[1, cid] = float(np.quantile(sims, 0.50))
        limits[2, cid] = float(np.quantile(sims, 0.85))
    g_center = centers.mean(axis=0)
    g_center /= max(float(np.linalg.norm(g_center)), 1e-8)

    export_miniprogram(
        model, labels, args.pca_cache,
        ROOT / "miniprogram/dishmodel/foodnet-weights.js",
        ROOT / "miniprogram/dishvocab/vocab-weights.js",
        centers, limits,
        recipe_subjects_npz=args.recipe_subjects,
        ingredient_embeddings_npz=args.ingredient_embeddings,
        global_center=g_center,
        debias_beta=args.debias_beta,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--cloud-onnx", type=Path, default=ROOT / "backend/app/data/dish_fast.onnx")
    parser.add_argument("--cloud-ckpt", type=Path, help="Use this CloudFoodNet .pt teacher on MPS or CPU instead of ONNX")
    parser.add_argument("--clip-cache", type=Path, help="Optional clip_cache_203.npz for true MobileCLIP2 clip512 + ensemble")
    parser.add_argument("--aux-clip-manifest", type=Path,
                        help="Optional JSON [[relative_path, label], ...] for disjoint Food-101 CLIP samples")
    parser.add_argument("--aux-clip-cache", type=Path,
                        help="Optional NPZ with auxiliary paths and MobileCLIP2-S0 clip512 vectors")
    parser.add_argument("--unified-clip", type=Path, default=ROOT / "backend/app/data/dish_unified_clip.npz")
    parser.add_argument("--recipe-subjects", type=Path, default=ROOT / "backend/app/data/recipe_subjects.npz")
    parser.add_argument("--ingredient-embeddings", type=Path, default=ROOT / "backend/app/data/ingredient_embeddings.npz")
    parser.add_argument("--teacher-cache", type=Path)
    parser.add_argument("--pca-cache", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--matte-only", action="store_true", help="Train only the 40px and 80px matte heads")
    modes.add_argument("--refine-adapter-only", action="store_true",
                       help="Train only ClipAdapter512 from a frozen QAT checkpoint on exact WASM GAPs")
    parser.add_argument("--resume-qat", type=Path, help="Final QAT checkpoint for either head-only mode")
    parser.add_argument("--adapter-epochs", type=int,
                        help="Refine after QAT (default off, or 4 epochs with --refine-adapter-only)")
    parser.add_argument("--skip-export", action="store_true", help="Save checkpoint without publishing JS weights")
    parser.add_argument("--matte-manifest", type=Path)
    parser.add_argument("--human-matte-manifest", type=Path, action="append", default=[])
    parser.add_argument("--matte-epochs", type=int, default=26, help="Device FPN matte training epochs")
    parser.add_argument("--max-masks-per-manifest", type=int, default=30000, help="Max human masks per manifest")
    parser.add_argument("--clutter-prob", type=float, default=0.38, help="Clutter synthesis probability per clean mask")
    parser.add_argument("--teacher-matte", type=Path)
    parser.add_argument("--save", type=Path, required=True)
    parser.add_argument("--per-class", type=int, default=240)
    parser.add_argument("--epochs", type=int, default=10)
    parser.add_argument("--qat-epochs", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--amp", choices=("none", "bf16", "fp16"), default="none",
                        help="Optional MPS/CUDA autocast dtype for Stage-1 float training (QAT stays fp32)")
    parser.add_argument("--clip-dim", type=int, default=512, choices=(128, 512),
                        help="128 (v2 PCA linear in dishmodel) or 512 (v3 full 512-d 2-layer MLP in dishvocab)")
    parser.add_argument("--max-aux-photos", type=int, default=6000)
    parser.add_argument("--aux-ratio", type=float, default=0.17)
    parser.add_argument("--debias-beta", type=float, default=0.50)
    parser.add_argument("--aux-clip-npz", "--extra-aux-clip-cache", type=Path, action="append", default=[],
                        help="Optional extra NPZ(s) with absolute or cache-relative paths + clip512 (e.g. user real photos, non-food negatives)")
    parser.add_argument("--resume-train", nargs="?", const="__SAVE__", default=None, metavar="CHECKPOINT",
                        help="Resume Stage-1 weights from CHECKPOINT, or from --save when supplied without a path")
    args = parser.parse_args()
    head_only = args.matte_only or args.refine_adapter_only
    if args.resume_qat and (not head_only or args.resume_train):
        parser.error("--resume-qat requires a head-only mode and cannot be combined with --resume-train")
    if head_only and not (args.resume_qat or args.resume_train):
        parser.error("Head-only training requires --resume-qat CHECKPOINT")
    if args.adapter_epochs is None:
        args.adapter_epochs = 4 if args.refine_adapter_only else 0
    if args.adapter_epochs < 0 or (args.refine_adapter_only and not args.adapter_epochs):
        parser.error("Expected a positive --adapter-epochs for adapter refinement")
    if args.adapter_epochs and (args.matte_only or args.clip_dim != 512):
        parser.error("Adapter refinement requires --clip-dim 512 and cannot run with --matte-only")
    if args.adapter_epochs and any(not p.is_file() for p in args.aux_clip_npz):
        parser.error("Missing --aux-clip-npz input for adapter refinement")
    has_matte_src = bool(args.matte_manifest or args.human_matte_manifest)
    if args.matte_only and (not has_matte_src or args.matte_epochs <= 0):
        parser.error("--matte-only requires masks or a matte teacher and positive --matte-epochs")
    if args.refine_adapter_only and has_matte_src:
        parser.error("--refine-adapter-only does not train matte heads")
    if not args.matte_only and not (args.teacher_cache and args.pca_cache):
        parser.error("--teacher-cache and --pca-cache are required for teacher distillation")
    if args.matte_only and not args.skip_export and args.clip_dim == 128 and not args.pca_cache:
        parser.error("Exporting a 128-d model requires --pca-cache")
    if args.teacher_cache and args.teacher_cache.suffix != ".npz":
        args.teacher_cache = args.teacher_cache.with_name(args.teacher_cache.name + ".npz")
    if args.pca_cache and args.pca_cache.suffix != ".npz":
        args.pca_cache = args.pca_cache.with_name(args.pca_cache.name + ".npz")
    if not args.matte_only:
        _check_cloud_ckpt(args.cloud_ckpt)
    if not 0.0 <= args.clutter_prob <= 1.0:
        parser.error("--clutter-prob must be in [0, 1]")
    if bool(args.matte_manifest) ^ bool(args.teacher_matte):
        parser.error("--matte-manifest and --teacher-matte must be supplied together")

    torch.manual_seed(2026)
    random.seed(2026)
    np.random.seed(2026)
    device = torch.device("mps" if torch.backends.mps.is_available() else "cpu")

    records = json.loads(args.manifest.read_text())
    labels = sorted({lbl for _, lbl in records})
    resume_arg = args.resume_qat or args.resume_train
    resume_path = args.save if resume_arg == "__SAVE__" else (Path(resume_arg) if resume_arg else None)
    best_top1 = 0.0
    best_state = matte_state = matte80_state = None
    if head_only:
        payload = torch.load(resume_path, map_location="cpu", weights_only=False)
        if (payload.get("names") != labels or payload.get("clip_dim", args.clip_dim) != args.clip_dim
                or not isinstance(payload.get("state_dict"), dict)):
            raise ValueError("Expected a QAT state_dict with matching class order and clip_dim")
        model = DeviceFoodNet(len(labels), clip_dim=args.clip_dim, pretrained=False)
        model.load_state_dict(payload["state_dict"], strict=True)
        model.set_qat(True)
        model.to(device, memory_format=torch.channels_last).eval()
        matte_state = trained_matte_state(payload)
        model.matte_uninitialized = matte_state is None
        best_top1, best_q = payload.get("best_top1"), payload.get("best_qat")
        best_state = payload.get("train_state_dict")
        del payload
    elif resume_path:
        if not resume_path.is_file():
            raise ValueError(f"Resume checkpoint not found: {resume_path}")
        payload = torch.load(resume_path, map_location="cpu", weights_only=False)
        train_model = DeviceFoodNetTrain(len(labels), clip_dim=args.clip_dim, pretrained=False)
        best_top1 = load_stage1_checkpoint(train_model, payload, labels)
        best_state = {k: v.detach().clone() for k, v in train_model.state_dict().items()}
        matte_state = trained_matte_state(payload)
        if matte_state is not None:
            matte80_state = payload.get("matte80_state_dict") or {
                k.removeprefix("matte80."): v for k, v in payload.get("state_dict", {}).items()
                if k.startswith("matte80.")
            }
        del payload
        print(f"[Resume] Loaded Stage-1 checkpoint {resume_path}, best_top1={best_top1}", flush=True)
    if not args.skip_export and not (has_matte_src and args.matte_epochs > 0):
        require_trained_matte(matte_state is None)

    blind = _cloud_training().training_filter(args, records=records)
    rng = random.Random(2026)
    train_paths, dev_samples = split_device_samples(records, labels, args.manifest.parent, rng, blind=blind)
    dev_paths = {(args.manifest.parent / rel).resolve() for rel, _ in dev_samples}
    if args.matte_only:
        train_by_class = {cid: [(rel, cid, -1) for rel in paths] for cid, paths in train_paths.items()}
        return _finish_device(args, model, labels, best_state, best_top1, best_q, train_by_class, rng, blind, device)
    # A refinement pass needs a target for every train row, including rows outside
    # the ordinary balanced epoch and rows absent from the MobileCLIP cache.
    teacher_per_class = max(map(len, train_paths.values())) if args.adapter_epochs else args.per_class
    compute_teacher_cache(
        args.cloud_onnx, args.manifest, args.pca_cache, args.teacher_cache, args.recipe_subjects,
        labels=labels, train_paths=train_paths, aux_clip_npz=args.aux_clip_npz, dev_paths=dev_paths,
        per_class=teacher_per_class, cloud_ckpt=args.cloud_ckpt, clip_cache=args.clip_cache, unified_clip=args.unified_clip,
        aux_clip_manifest=args.aux_clip_manifest, aux_clip_cache=args.aux_clip_cache,
        clip_dim=args.clip_dim, max_aux_photos=None if args.adapter_epochs else args.max_aux_photos, blind=blind,
    )

    with np.load(args.teacher_cache, allow_pickle=False) as tcache:
        t_logits = tcache["logits"]
        t_clip = tcache[f"clip{args.clip_dim}"]
        path_to_t = {p: i for i, p in enumerate(tcache["paths"].tolist())}
        aux_key = f"aux_clip{args.clip_dim}"
        aux_paths = tcache["aux_paths"].tolist() if "aux_paths" in tcache.files else []
        aux_labels = tcache["aux_labels"].tolist() if "aux_labels" in tcache.files else []
        aux_clip = tcache[aux_key] if aux_key in tcache.files else None
    if t_logits.shape != (len(path_to_t), len(labels)) or t_clip.shape != (len(path_to_t), args.clip_dim):
        raise ValueError("Teacher cache paths, logits and CLIP vectors are misaligned")
    train_by_class = {cid: [(rel, cid, path_to_t.get(rel, -1)) for rel in paths]
                      for cid, paths in train_paths.items()}

    aux_base_dir = (args.aux_clip_manifest.parent if args.aux_clip_manifest
                    else (args.aux_clip_cache.parent if args.aux_clip_cache else args.manifest.parent))
    if args.aux_clip_cache and not aux_paths:
        raise RuntimeError("--aux-clip-cache yielded 0 valid photos")
    if aux_paths and (len(aux_labels) != len(aux_paths) or aux_clip is None or
                      aux_clip.shape != (len(aux_paths), args.clip_dim)):
        raise ValueError(f"Teacher cache aux_paths, aux_labels and {aux_key} vectors are misaligned")
    aux_by_class = defaultdict(list)
    for aux_idx, (aux_rel, label) in enumerate(zip(aux_paths, aux_labels)):
        # Labels balance sampling only. No auxiliary row receives supervised CE/KD.
        aux_by_class[label].append((aux_rel, -1, aux_idx, True))
    if args.aux_clip_npz:
        aux_clip = _cloud_training().append_aux_clip_caches(
            args.aux_clip_npz, aux_clip, aux_by_class, bucket_size=150, max_buckets=12,
            pca_cache=args.pca_cache if args.clip_dim == 128 else None, blind=blind,
        )
    if aux_by_class:
        aux_by_class = filter_aux_samples(aux_by_class, aux_clip, aux_base_dir, dev_paths, blind=blind)
        if args.aux_clip_cache and not any(row[2] < len(aux_paths)
                                           for group in aux_by_class.values() for row in group):
            raise RuntimeError("--aux-clip-cache yielded 0 valid photos at training time")
        kept = sum(map(len, aux_by_class.values()))
        print(f"[Train] Auxiliary open-CLIP pool: {kept} photos across {len(aux_by_class)} classes", flush=True)

    def sample_epoch_samples() -> list[tuple]:
        epoch_samples = []
        for cid, items in train_by_class.items():
            # Prioritize teacher-cached photos (~85%) so nearly every supervised sample receives
            # full CloudFoodNet+MobileCLIP2 ensemble soft logits and true MobileCLIP2 CLIP targets,
            # while reserving ~15% for extra uncached diversity photos.
            cached = [it for it in items if it[2] >= 0]
            uncached = [it for it in items if it[2] < 0]
            want_cached = min(len(cached), int(round(args.per_class * 0.85))) if uncached else min(len(cached), args.per_class)
            picked = rng.sample(cached, want_cached) if want_cached else []
            rem = args.per_class - len(picked)
            if rem > 0 and uncached:
                take_u = min(len(uncached), rem)
                picked.extend(rng.sample(uncached, take_u))
                rem -= take_u
            if rem > 0:
                leftover = [it for it in cached if it not in picked]
                if len(leftover) >= rem:
                    picked.extend(rng.sample(leftover, rem))
                else:
                    picked.extend(leftover)
                    rem -= len(leftover)
                    if rem > 0:
                        picked.extend(rng.choices(cached or items, k=rem))
            epoch_samples.extend(picked)
        ratio = max(0.0, min(0.45, args.aux_ratio))
        aux_target = int(round(len(epoch_samples) * ratio / max(0.1, 1.0 - ratio))) if aux_by_class and ratio > 0 else 0
        if aux_target:
            aux_groups = list(aux_by_class.values())
            for i in range(aux_target):
                group = aux_groups[i % len(aux_groups)]
                epoch_samples.append(rng.choice(group))
        rng.shuffle(epoch_samples)
        return epoch_samples

    # Frozen text prototype banks for 512-d open-vocab dish + pantry ranking-geometry KL distillation
    dish_protos = pantry_protos = None
    if args.clip_dim == 512:
        if args.recipe_subjects and args.recipe_subjects.exists():
            with np.load(args.recipe_subjects, allow_pickle=False) as rs:
                dish_protos = torch.from_numpy(rs["vectors"].astype(np.float32)).to(device)
        if args.ingredient_embeddings and args.ingredient_embeddings.exists():
            with np.load(args.ingredient_embeddings, allow_pickle=False) as ie:
                pantry_protos = torch.from_numpy(ie["embeddings"].astype(np.float32)).to(device)
        print(f"[Proto-KL] Device 512-d text-prototype KL enabled (dish={0 if dish_protos is None else len(dish_protos)}, pantry={0 if pantry_protos is None else len(pantry_protos)})", flush=True)

    def run_adapter(net):
        refine_adapter(net, labels, train_by_class, args.manifest.parent, t_clip,
                       aux_by_class, aux_base_dir, aux_clip, dish_protos, pantry_protos, device,
                       epochs=args.adapter_epochs, batch_size=args.batch_size)

    if args.refine_adapter_only:
        run_adapter(model)
        return _finish_device(args, model, labels, best_state, best_top1, best_q, train_by_class, rng, blind, device)

    dev_loader = preload_eval_loader(args.manifest.parent, dev_samples, "Dev")
    pool = [sample for items in train_by_class.values() for sample in items]
    calibration = random.Random(2026).sample(pool, min(5 * 128, len(pool)))
    cal_loader = preload_eval_loader(args.manifest.parent, calibration, "Calibration")

    # Phase 1: Train single-branch 43-conv+BN MobileOne-S0 (folds exactly to 43 Conv2d).
    if not resume_path:
        train_model = DeviceFoodNetTrain(len(labels), clip_dim=args.clip_dim, pretrained=True)
    train_model.to(device, memory_format=torch.channels_last)
    if not resume_path:
        train_model.init_bn_identity(cal_loader, device, max_batches=3)
    elif best_top1 is None:
        best_top1, _ = evaluate(train_model, dev_loader, device)
        print(f"[Resume] Legacy checkpoint without best_top1, measured {best_top1:.4f}", flush=True)
    if resume_path and args.epochs > 0:
        # Select the best epoch of this fine-tune run so new aux data & Prototype-KL
        # updates are never silently rolled back to the older checkpoint.
        print(f"[Resume] Fine-tuning {args.epochs} epochs from prev best_top1={best_top1*100:.2f}%", flush=True)
        best_top1 = 0.0
    base_bb_lr = 5.5e-4 if resume_path else 1.6e-3
    base_cls_lr = 1.2e-3 if resume_path else 3.5e-3
    base_clip_lr = 3.5e-3
    opt = torch.optim.AdamW([
        {"params": train_model.backbone.parameters(), "lr": base_bb_lr, "weight_decay": 0.025},
        {"params": train_model.cls_head.parameters(), "lr": base_cls_lr, "weight_decay": 0.015},
        {"params": train_model.clip_head.parameters(), "lr": base_clip_lr, "weight_decay": 0.012},
    ])
    ema = copy.deepcopy(train_model).eval()
    T = 2.5
    global_step = 0
    warmup_steps = 120
    stage1_ckpt = args.save.with_name(args.save.stem + "_stage1.pt")
    amp_dtype = {"bf16": torch.bfloat16, "fp16": torch.float16}.get(args.amp)
    use_amp = amp_dtype is not None and device.type in ("mps", "cuda")
    if use_amp:
        print(f"[AMP] Stage-1 enabled {device.type} autocast ({args.amp}), batch_size={args.batch_size}", flush=True)

    for ep in range(args.epochs):
        t0 = time.time()
        ep_samples = sample_epoch_samples()

        loader = DataLoader(
            DeviceDataset(args.manifest.parent, ep_samples, aux_base_dir=aux_base_dir, train=True),
            batch_size=args.batch_size, shuffle=True, num_workers=4, drop_last=True,
            collate_fn=collate_device_batch,
        )
        n_steps = len(loader)
        total_steps = max(1, args.epochs * n_steps)

        train_model.train()
        tot_loss = 0.0
        for step, (x, y_cpu, tidx_cpu, is_aux_cpu) in enumerate(filter(None, loader)):
            global_step += 1
            progress = global_step / total_steps
            cos_mult = 0.05 + 0.95 * 0.5 * (1.0 + math.cos(math.pi * min(1.0, progress)))
            bb_warm = min(1.0, 0.05 + 0.95 * (global_step / warmup_steps)) if warmup_steps > 0 else 1.0
            opt.param_groups[0]["lr"] = base_bb_lr * cos_mult * bb_warm
            opt.param_groups[1]["lr"] = base_cls_lr * cos_mult
            opt.param_groups[2]["lr"] = base_clip_lr * cos_mult

            x = x.to(device, memory_format=torch.channels_last)
            y = y_cpu.to(device)
            tl, tc, has_cls, has_clip = lookup_teacher_batch(
                y_cpu, tidx_cpu, is_aux_cpu, t_logits, t_clip, aux_clip, device,
            )
            opt.zero_grad(set_to_none=True)
            with torch.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
                logits, emb = train_model(x, with_matte=False)
            logits = logits.float()
            emb = emb.float()
            loss = foodnet_distillation_loss(
                logits, emb, y, tl, tc, has_cls, has_clip, T,
                dish_protos=dish_protos, pantry_protos=pantry_protos,
            )
            loss_value = loss.item()
            if not math.isfinite(loss_value):
                raise FloatingPointError(f"Non-finite Stage-1 loss at epoch {ep + 1}, step {step + 1}")
            loss.backward()
            torch.nn.utils.clip_grad_norm_(train_model.parameters(), 2.0, error_if_nonfinite=True)
            opt.step()
            tot_loss += loss_value
            with torch.no_grad():
                decay = min(0.994, (1.0 + global_step) / (10.0 + global_step))
                for ep_p, mp_p in zip(ema.parameters(), train_model.parameters()):
                    ep_p.mul_(decay).add_(mp_p, alpha=1.0 - decay)
                for eb, mb in zip(ema.buffers(), train_model.buffers()):
                    eb.copy_(mb)
            if (step + 1) % 100 == 0:
                rate = (step + 1) * args.batch_size / max(1e-3, time.time() - t0)
                print(f"  [Ep {ep + 1}/{args.epochs}] step {step + 1}/{n_steps} loss={tot_loss/(step+1):.4f} ({rate:.1f} img/s, {time.time()-t0:.1f}s)", flush=True)

        t1, t3 = evaluate(train_model, dev_loader, device)
        e1, e3 = evaluate(ema, dev_loader, device)
        print(f"[Ep {ep + 1}/{args.epochs}] raw={t1*100:.2f}%/{t3*100:.2f}% | ema={e1*100:.2f}%/{e3*100:.2f}% ({time.time()-t0:.1f}s)", flush=True)
        winner, score = (ema, e1) if e1 >= t1 else (train_model, t1)
        if score >= best_top1:
            best_top1 = score
            best_state = {k: v.detach().cpu().clone() for k, v in winner.state_dict().items()}
            args.save.parent.mkdir(parents=True, exist_ok=True)
            torch.save({"names": labels, "clip_dim": args.clip_dim, "train_state_dict": best_state,
                        "best_top1": best_top1, "epoch": ep + 1, "matte_state_dict": matte_state,
                        "matte80_state_dict": matte80_state, "matte_uninitialized": matte_state is None}, stage1_ckpt)

    # Phase 2: Collapse single-branch Conv+BN MobileOne-S0 -> exact 43 Conv2d layers + Calibrate + QAT!
    if best_state is not None:
        train_model.load_state_dict(best_state)
    train_model.eval()
    model = DeviceFoodNet(len(labels), clip_dim=args.clip_dim, pretrained=False, from_train=train_model).to(device, memory_format=torch.channels_last)
    if matte_state is not None:
        model.matte_head.load_state_dict(matte_state)
        if matte80_state:
            model.matte80.load_state_dict(matte80_state)
        model.matte_uninitialized = False
    # Verify exact mathematical reparameterization equivalence before QAT
    with torch.no_grad():
        test_x = torch.rand(2, 3, 160, 160, device=device).sub_(0.5).mul_(2.0).to(memory_format=torch.channels_last)
        ref_l, _ = train_model.to(device)(test_x)
        rep_l, _ = model.eval()(test_x)
        diff = float((ref_l - rep_l).abs().max().item())
        print(f"[Reparam] 43-conv+BN -> 43-conv max logit diff = {diff:.2e} (pre-QAT dev_top1={best_top1*100:.2f}%)", flush=True)
    del train_model, ema

    calibrate_qat(model, cal_loader, device, max_batches=5)
    del cal_loader
    model.set_qat(True)
    q1, q3 = evaluate(model, dev_loader, device)
    print(f"[QAT Init (PTQ)] dev top1={q1*100:.2f}% top3={q3*100:.2f}%", flush=True)

    model.matte_head.requires_grad_(False)
    model.matte80.requires_grad_(False)
    qopt = torch.optim.AdamW([
        {"params": model.layers.parameters(), "lr": 1.2e-4, "weight_decay": 0.01},
        {"params": list(model.cls_head.parameters()) + list(model.clip_head.parameters()), "lr": 3.5e-4, "weight_decay": 0.01},
    ])
    qema = copy.deepcopy(model).eval()
    best_q = q1
    best_q_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
    q_step = 0

    for qep in range(args.qat_epochs):
        t0 = time.time()
        ep_samples = sample_epoch_samples()
        loader = DataLoader(
            DeviceDataset(args.manifest.parent, ep_samples, aux_base_dir=aux_base_dir, train=True),
            batch_size=args.batch_size, shuffle=True, num_workers=4, drop_last=True,
            collate_fn=collate_device_batch,
        )
        mult = 0.1 + 0.9 * 0.5 * (1.0 + math.cos(math.pi * qep / max(1, args.qat_epochs)))
        qopt.param_groups[0]["lr"] = 1.2e-4 * mult
        qopt.param_groups[1]["lr"] = 3.5e-4 * mult
        model.train()
        model.matte_head.eval()
        tot_loss = 0.0
        for step, (x, y_cpu, tidx_cpu, is_aux_cpu) in enumerate(filter(None, loader)):
            q_step += 1
            x = x.to(device, memory_format=torch.channels_last)
            y = y_cpu.to(device)
            tl, tc, has_cls, has_clip = lookup_teacher_batch(
                y_cpu, tidx_cpu, is_aux_cpu, t_logits, t_clip, aux_clip, device,
            )
            qopt.zero_grad(set_to_none=True)
            logits, emb = model(x, with_matte=False)
            loss = foodnet_distillation_loss(
                logits, emb, y, tl, tc, has_cls, has_clip, T,
                dish_protos=dish_protos, pantry_protos=pantry_protos,
            )
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            qopt.step()
            tot_loss += loss.item()
            with torch.no_grad():
                qdecay = min(0.994, (1.0 + q_step) / (10.0 + q_step))
                for ep_p, mp_p in zip(qema.parameters(), model.parameters()):
                    ep_p.mul_(qdecay).add_(mp_p, alpha=1.0 - qdecay)
                for eb, mb in zip(qema.buffers(), model.buffers()):
                    eb.copy_(mb)
            if (step + 1) % 100 == 0:
                rate = (step + 1) * args.batch_size / max(1e-3, time.time() - t0)
                print(f"  [QAT {qep + 1}/{args.qat_epochs}] step {step + 1}/{len(loader)} loss={tot_loss/(step+1):.4f} ({rate:.1f} img/s, {time.time()-t0:.1f}s)", flush=True)
        t1, t3 = evaluate(model, dev_loader, device)
        e1, e3 = evaluate(qema, dev_loader, device)
        print(f"[QAT {qep + 1}/{args.qat_epochs}] raw={t1*100:.2f}%/{t3*100:.2f}% | ema={e1*100:.2f}%/{e3*100:.2f}% ({time.time()-t0:.1f}s)", flush=True)
        winner, score = (qema, e1) if e1 >= t1 else (model, t1)
        if score >= best_q:
            best_q = score
            best_q_state = {k: v.detach().cpu().clone() for k, v in winner.state_dict().items()}
            args.save.parent.mkdir(parents=True, exist_ok=True)
            torch.save({"names": labels, "clip_dim": args.clip_dim, "state_dict": best_q_state,
                        "train_state_dict": best_state, "best_top1": best_top1, "best_qat": best_q,
                        "matte_uninitialized": model.matte_uninitialized}, args.save)

    model.load_state_dict(best_q_state)
    model.to(device, memory_format=torch.channels_last)
    model.set_qat(True)

    if args.adapter_epochs:
        run_adapter(model)
    _finish_device(args, model, labels, best_state, best_top1, best_q, train_by_class, rng, blind, device)


if __name__ == "__main__":
    main()
