#!/usr/bin/env python3
"""Train & export the fast multi-task Cloud Food Backbone (RepViT-M0.9 reparameterized @ 224x224).

Single ONNX pass (~11ms Mac 3-thread / ~25ms Linux 1-thread, ~13MB FP32) outputs:
  1. logits   [B, N]       Unified end-to-end fine-tuned logits across ALL N supervised Chinese dishes
  2. clip_emb [B, 512]     L2-normalized embedding distilled to MobileCLIP2-S0 CLIP space
  3. alpha    [B, 1, 112, 112] Center-subject foreground mask (four-stage RepViT FPN)

Zero paid APIs, zero external runtime dependencies beyond onnxruntime + numpy + PIL/cv2.
No photos or paths are serialized into exported artifacts.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import random
import time
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset

ROOT = Path(__file__).resolve().parents[1]


class FPNMatteHead(nn.Module):
    """112x112 foreground decoder on all four RepViT stages (56, 28, 14, 7) + 112x112 RGB edge skip."""

    def __init__(self, c0: int = 48, c1: int = 96, c2: int = 192, c3: int = 384,
                 mid: int = 32, out_res: int = 112):
        super().__init__()
        self.out_res = out_res
        self.lat3 = nn.Sequential(nn.Conv2d(c3, mid, 1, bias=False), nn.BatchNorm2d(mid), nn.ReLU(inplace=True))
        self.lat2 = nn.Sequential(nn.Conv2d(c2, mid, 1, bias=False), nn.BatchNorm2d(mid), nn.ReLU(inplace=True))
        self.lat1 = nn.Sequential(nn.Conv2d(c1, mid, 1, bias=False), nn.BatchNorm2d(mid), nn.ReLU(inplace=True))
        self.lat0 = nn.Sequential(nn.Conv2d(c0, mid, 1, bias=False), nn.BatchNorm2d(mid), nn.ReLU(inplace=True))
        self.smooth2 = nn.Sequential(nn.Conv2d(mid, mid, 3, padding=1, bias=False), nn.BatchNorm2d(mid), nn.ReLU(inplace=True))
        self.smooth1 = nn.Sequential(nn.Conv2d(mid, mid, 3, padding=1, bias=False), nn.BatchNorm2d(mid), nn.ReLU(inplace=True))
        self.fuse = nn.Sequential(
            nn.Conv2d(mid + 3, 24, 3, padding=1, bias=False),
            nn.BatchNorm2d(24),
            nn.ReLU(inplace=True),
            nn.Conv2d(24, 16, 3, padding=1, bias=False),
            nn.BatchNorm2d(16),
            nn.ReLU(inplace=True),
        )
        if out_res == 112:
            self.rgb_skip = nn.Sequential(
                nn.Conv2d(3, 12, 3, stride=2, padding=1, bias=False),
                nn.BatchNorm2d(12),
                nn.ReLU(inplace=True),
                nn.Conv2d(12, 12, 3, padding=1, groups=12, bias=False),
                nn.Conv2d(12, 12, 1, bias=False),
                nn.BatchNorm2d(12),
                nn.ReLU(inplace=True),
            )
            self.up_refine = nn.Sequential(
                nn.Conv2d(28, 28, 3, padding=1, groups=28, bias=False),
                nn.Conv2d(28, 16, 1, bias=False),
                nn.BatchNorm2d(16),
                nn.ReLU(inplace=True),
                nn.Conv2d(16, 16, 3, padding=1, groups=16, bias=False),
                nn.Conv2d(16, 16, 1, bias=False),
                nn.BatchNorm2d(16),
                nn.ReLU(inplace=True),
                nn.Conv2d(16, 1, 1),
            )
        else:
            self.rgb_skip = None
            self.up_refine = nn.Conv2d(16, 1, 1)
        u = torch.linspace(-1.0, 1.0, 56, dtype=torch.float32)
        dy, dx = torch.meshgrid(u, u, indexing="ij")
        self.register_buffer("coords", torch.stack([dx, dy, (dx.square() + dy.square()).sqrt()]).unsqueeze(0))

    def forward(self, f0: torch.Tensor, f1: torch.Tensor, f2: torch.Tensor, f3: torch.Tensor,
                rgb_norm: torch.Tensor | None = None) -> torch.Tensor:
        p3 = self.lat3(f3)
        p2 = self.smooth2(self.lat2(f2) + F.interpolate(p3, scale_factor=2.0, mode="bilinear", align_corners=False))
        p1 = self.smooth1(self.lat1(f1) + F.interpolate(p2, scale_factor=2.0, mode="bilinear", align_corners=False))
        p0 = self.lat0(f0) + F.interpolate(p1, scale_factor=2.0, mode="bilinear", align_corners=False)
        coords = self.coords.expand(p0.shape[0], -1, -1, -1).to(dtype=p0.dtype)
        feat = self.fuse(torch.cat([p0, coords], dim=1))
        if self.out_res == 112:
            feat = F.interpolate(feat, scale_factor=2.0, mode="bilinear", align_corners=False)
            if self.rgb_skip is not None:
                if rgb_norm is None:
                    rgb_feat = feat.new_zeros((feat.shape[0], 12, 112, 112))
                else:
                    rgb_feat = self.rgb_skip(rgb_norm)
                feat = torch.cat([feat, rgb_feat], dim=1)
        return self.up_refine(feat)


class CloudFoodNet(nn.Module):
    def __init__(self, num_classes: int, pretrained: bool = True):
        super().__init__()
        import timm

        # Keep BatchNorm / multi-branch blocks intact during training for rock-solid gradient flow.
        # Call reparameterize_model(self.backbone) right before ONNX export!
        self.backbone = timm.create_model("repvit_m0_9.dist_450e_in1k", pretrained=pretrained, features_only=True)
        # Baked-in ImageNet normalization so ONNX takes raw [0, 1] RGB tensor
        self.register_buffer("img_mean", torch.tensor([0.485, 0.456, 0.406], dtype=torch.float32).view(1, 3, 1, 1))
        self.register_buffer("img_std", torch.tensor([0.229, 0.224, 0.225], dtype=torch.float32).view(1, 3, 1, 1))

        # Multi-scale pooled feature: f3 avg (384) + f3 std (384) + f2 avg (192) = 960
        # CRITICAL: RepViT f3/f2 are uncentered residual sums (pairwise cos ~0.95);
        # BatchNorm1d whitens per-channel means just like RepViT's native BN_Linear head.
        feat_dim = 384 + 384 + 192
        self.feat_norm = nn.BatchNorm1d(feat_dim)
        self.cls_head = nn.Sequential(
            nn.Dropout(0.22),
            nn.Linear(feat_dim, 512),
            nn.GELU(),
            nn.Dropout(0.18),
            nn.Linear(512, num_classes),
        )
        self.clip_head = nn.Linear(feat_dim, 512)
        self.matte_head = FPNMatteHead()

    def forward(self, image: torch.Tensor, *, with_matte: bool = True):
        x = (image - self.img_mean) / self.img_std
        f0, f1, f2, f3 = self.backbone(x)
        f3_avg = f3.mean(dim=(2, 3))
        f3_std = (f3.var(dim=(2, 3), unbiased=False) + 1e-5).sqrt()
        f2_avg = f2.mean(dim=(2, 3))
        feat = self.feat_norm(torch.cat([f3_avg, f3_std, f2_avg], dim=1))
        logits = self.cls_head(feat)
        clip_emb = F.normalize(self.clip_head(feat), p=2, dim=-1)
        if not with_matte:
            return logits, clip_emb
        alpha = self.matte_head(f0, f1, f2, f3, x).sigmoid()
        return logits, clip_emb, alpha


def load_cloud_state(model: CloudFoodNet, checkpoint: dict) -> bool:
    """Restore the matte head atomically. Return True if it still needs training."""
    state = checkpoint["state_dict"]
    expected = {f"matte_head.{k}": v.shape for k, v in model.matte_head.state_dict().items()}
    saved = {k: v.shape for k, v in state.items() if k.startswith("matte_head.")}
    if saved != expected:
        state = {k: v for k, v in state.items() if not k.startswith("matte_head.")}
    missing, unexpected = model.load_state_dict(state, strict=False)
    bad_missing = [k for k in missing if not k.startswith("matte_head.")]
    if bad_missing:
        raise ValueError(f"Cloud checkpoint missing model keys: {bad_missing[:6]}")
    if missing or unexpected:
        print(f"Loaded partial state_dict (missing={len(missing)}, unexpected={len(unexpected)})", flush=True)
    return saved != expected or bool(checkpoint.get("matte_uninitialized", False))


class DishDataset(Dataset):
    def __init__(self, base_dir: Path, samples: list[tuple], *,
                 aux_base_dir: Path | None = None,
                 train: bool = True, res: int = 224):
        self.base_dir = base_dir
        self.aux_base_dir = aux_base_dir or base_dir
        self.samples = samples  # (rel_path, class_idx, clip_row_idx or -1[, is_aux])
        self.train = train
        self.res = res

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        sample = self.samples[idx]
        if len(sample) >= 4:
            rel, label, clip_idx, is_aux = sample[:4]
        else:
            rel, label, clip_idx = sample[:3]
            is_aux = False
        root = self.aux_base_dir if is_aux else self.base_dir
        img = cv2.imread(str(root / rel))
        if img is None:
            # Never feed black images with real supervised labels; zero-mask out label & CLIP target.
            return torch.zeros((3, self.res, self.res), dtype=torch.float32), -1, -1, (1 if is_aux else 0)
        rgb = img[:, :, ::-1]
        h, w = rgb.shape[:2]
        if self.train:
            scale = random.uniform(0.62, 1.0)
            ratio = random.uniform(0.82, 1.22)
            area = h * w * scale
            cw = max(16, min(w, int(round(math.sqrt(area * ratio)))))
            ch = max(16, min(h, int(round(math.sqrt(area / ratio)))))
            y0 = random.randint(0, max(0, h - ch))
            x0 = random.randint(0, max(0, w - cw))
            crop = rgb[y0:y0 + ch, x0:x0 + cw]
            crop = cv2.resize(crop, (self.res, self.res), interpolation=cv2.INTER_LINEAR)
            if random.random() < 0.5:
                crop = np.ascontiguousarray(crop[:, ::-1])
            if random.random() < 0.7:
                alpha = random.uniform(0.84, 1.16)
                beta = random.uniform(-14.0, 14.0)
                crop = np.clip(crop.astype(np.float32) * alpha + beta, 0, 255).astype(np.uint8)
            if random.random() < 0.35:
                hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV).astype(np.float32)
                hsv[:, :, 1] = np.clip(hsv[:, :, 1] * random.uniform(0.80, 1.22), 0, 255)
                hsv[:, :, 0] = (hsv[:, :, 0] + random.uniform(-4.0, 4.0)) % 180.0
                crop = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)
        else:
            crop = cv2.resize(rgb, (self.res, self.res), interpolation=cv2.INTER_AREA if max(h, w) > self.res else cv2.INTER_LINEAR)
        tensor = torch.from_numpy(np.ascontiguousarray(crop.transpose(2, 0, 1))).float().div_(255.0)
        return tensor, int(label), int(clip_idx), (1 if is_aux else 0)


def lookup_cloud_targets(y_cpu: torch.Tensor, cidx_cpu: torch.Tensor, is_aux_cpu: torch.Tensor,
                         clip_targets: np.ndarray | None, teacher_logits: np.ndarray | None,
                         aux_clip512: np.ndarray | None, device: torch.device):
    b = len(y_cpu)
    y_np = y_cpu.numpy()
    ci_np = cidx_cpu.numpy()
    ax_np = is_aux_cpu.numpy()
    clip_t = np.zeros((b, 512), dtype=np.float32)
    t_dim = teacher_logits.shape[1] if teacher_logits is not None else 1
    t_log = np.zeros((b, t_dim), dtype=np.float32)
    has_cls = (y_np >= 0).astype(np.float32)
    has_clip = np.zeros(b, dtype=np.float32)
    has_kd = np.zeros(b, dtype=np.float32)
    if clip_targets is not None:
        sup_m = (ax_np == 0) & (ci_np >= 0)
        if sup_m.any():
            idx = ci_np[sup_m]
            clip_t[sup_m] = clip_targets[idx].astype(np.float32)
            has_clip[sup_m] = 1.0
            if teacher_logits is not None:
                t_log[sup_m] = teacher_logits[idx].astype(np.float32)
                has_kd[sup_m] = 1.0
    if aux_clip512 is not None:
        aux_m = (ax_np == 1) & (ci_np >= 0) & (ci_np < len(aux_clip512))
        if aux_m.any():
            clip_t[aux_m] = aux_clip512[ci_np[aux_m]].astype(np.float32)
            has_clip[aux_m] = 1.0
    return (
        torch.from_numpy(clip_t).to(device),
        torch.from_numpy(t_log).to(device),
        torch.from_numpy(has_cls).to(device),
        torch.from_numpy(has_clip).to(device),
        torch.from_numpy(has_kd).to(device),
    )


def sample_balanced(by_class: dict[int, list[tuple]], per_class: int, rng: random.Random,
                    aux_by_class: dict[str, list[tuple]] | None = None, aux_ratio: float = 0.16):
    epoch_samples = []
    for cid, items in by_class.items():
        cached = [it for it in items if it[2] >= 0]
        uncached = [it for it in items if it[2] < 0]
        want_cached = min(len(cached), int(round(per_class * 0.70))) if uncached else min(len(cached), per_class)
        picked = rng.sample(cached, want_cached) if want_cached else []
        rem = per_class - len(picked)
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
                    picked.extend(rng.choices(items, k=rem))
        epoch_samples.extend(picked)
    if aux_by_class and aux_ratio > 0:
        aux_target = int(round(len(epoch_samples) * aux_ratio / max(0.05, 1.0 - aux_ratio)))
        aux_groups = list(aux_by_class.values())
        for i in range(aux_target):
            epoch_samples.append(rng.choice(aux_groups[i % len(aux_groups)]))
    rng.shuffle(epoch_samples)
    return epoch_samples


def preload_dev_loader(base_dir: Path, dev_samples: list[tuple], res: int = 224, batch_size: int = 64) -> DataLoader:
    t0 = time.time()
    n = len(dev_samples)
    xs = torch.empty((n, 3, res, res), dtype=torch.uint8)
    ys = torch.empty((n,), dtype=torch.long)
    for i, sample in enumerate(dev_samples):
        rel, label = sample[0], sample[1]
        img = cv2.imread(str(base_dir / rel))
        if img is None:
            crop = np.zeros((res, res, 3), dtype=np.uint8)
        else:
            rgb = img[:, :, ::-1]
            h, w = rgb.shape[:2]
            crop = cv2.resize(rgb, (res, res), interpolation=cv2.INTER_AREA if max(h, w) > res else cv2.INTER_LINEAR)
        xs[i] = torch.from_numpy(np.ascontiguousarray(crop.transpose(2, 0, 1)))
        ys[i] = int(label)
    print(f"[Dev] Preloaded {n} validation images in RAM ({xs.numel() / 1048576:.1f} MB, {time.time() - t0:.1f}s)", flush=True)
    return DataLoader(torch.utils.data.TensorDataset(xs, ys), batch_size=batch_size, shuffle=False, num_workers=0)


def evaluate(model: nn.Module, loader: DataLoader, device: torch.device) -> tuple[float, float]:
    model.eval()
    correct1 = correct3 = total = 0
    with torch.no_grad():
        for batch in loader:
            x, y = batch[0], batch[1]
            if x.dtype == torch.uint8:
                x = x.float().div_(255.0)
            x = x.to(device, memory_format=torch.channels_last)
            y = y.to(device)
            logits, _ = model(x, with_matte=False)
            top3 = logits.topk(3, dim=1).indices
            correct1 += (top3[:, 0] == y).sum().item()
            correct3 += (top3 == y[:, None]).any(dim=1).sum().item()
            total += len(y)
    return correct1 / max(1, total), correct3 / max(1, total)


class MattePool:
    """Keep compact uint8 arrays or encoded JPEG/PNG bytes; materialize only the current batch."""

    def __init__(self, images: list, masks: list, clutter_prob: float):
        if not images or len(images) != len(masks):
            raise ValueError("Matte training needs valid image/mask pairs")
        if not 0.0 <= clutter_prob <= 1.0:
            raise ValueError("--clutter-prob must be in [0, 1]")
        self.images, self.masks = images, masks
        self.prob = clutter_prob
        self.side = self._get_img(0).shape[0]
        self.res = self._get_mask(0).shape[0]
        self.boxes = {}
        if clutter_prob and len(images) > 1:
            for i in range(len(masks)):
                mask = self._get_mask(i)
                fg = (mask > 127).astype(np.uint8)
                if 0.03 <= cv2.countNonZero(fg) / fg.size <= 0.76:
                    self.boxes[i] = cv2.boundingRect(fg)
        self.clean = list(self.boxes)

    def _get_img(self, i: int) -> np.ndarray:
        item = self.images[i]
        if isinstance(item, np.ndarray):
            return item
        bgr = cv2.imdecode(np.frombuffer(item, dtype=np.uint8), cv2.IMREAD_COLOR)
        return bgr[:, :, ::-1]

    def _get_mask(self, i: int) -> np.ndarray:
        item = self.masks[i]
        if isinstance(item, np.ndarray):
            return item
        return cv2.imdecode(np.frombuffer(item, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)

    def _paste(self, canvas: np.ndarray, i: int, size: float, cx: float, cy: float) -> np.ndarray:
        # Scale the foreground bounding box (long side), preserving its aspect ratio.
        # Masks are stored at full 224x224 resolution so thin handles & meshes survive compositing!
        x, y, w, h = self.boxes[i]
        mask_u8 = self._get_mask(i)
        img_u8 = self._get_img(i)
        mask_h = mask_u8.shape[0]
        scale = size * mask_h / max(w, h)
        tx = self.side * (cx - scale * (x + w / 2) / mask_h)
        ty = self.side * (cy - scale * (y + h / 2) / mask_h)
        transform = np.array([[scale, 0, tx], [0, scale, ty]], dtype=np.float32)
        shape = (self.side, self.side)
        alpha = mask_u8.astype(np.float32) * (1.0 / 255.0)
        if alpha.shape != shape:
            alpha = cv2.resize(alpha, shape, interpolation=cv2.INTER_LINEAR)
        alpha = np.clip((alpha - 0.08) / 0.84, 0.0, 1.0)
        # Warp premultiplied RGB and alpha together so feathering cannot import old background.
        rgba = np.empty((*shape, 4), dtype=np.float32)
        rgba[:, :, :3] = img_u8 * (alpha[:, :, None] / 255.0)
        rgba[:, :, 3] = alpha
        layer = cv2.warpAffine(rgba, transform, shape, flags=cv2.INTER_LINEAR)
        layer = cv2.GaussianBlur(layer, (3, 3), 0.45)
        canvas *= 1.0 - layer[:, :, 3:4]
        canvas += layer[:, :, :3]
        return layer[:, :, 3]

    def _composite(self, i: int) -> tuple[np.ndarray, np.ndarray]:
        bg = random.randrange(len(self.images) - 1)
        bg += int(bg >= i)
        canvas = self._get_img(bg).astype(np.float32) / 255.0
        if random.random() < 0.70:
            count = random.randint(1, 2)
            # Sample a few spare indices to exclude the subject and background in O(1).
            candidates = random.sample(self.clean, min(len(self.clean), count + 2))
            donors = [j for j in candidates if j != i and j != bg][:count]
            anchors = [(0.50, 0.16), (0.19, 0.20), (0.81, 0.20), (0.15, 0.50), (0.85, 0.50), (0.24, 0.80), (0.76, 0.80)]
            for j, (cx, cy) in zip(donors, random.sample(anchors, len(donors))):
                self._paste(canvas, j, random.uniform(0.28, 0.78),
                            cx + random.uniform(-0.09, 0.09), cy + random.uniform(-0.09, 0.09))
        # Only the last layer owns the target. All visible distractors are negatives.
        alpha = self._paste(canvas, i, random.uniform(0.30, 0.86),
                            random.uniform(0.36, 0.64), random.uniform(0.36, 0.64))
        target = cv2.resize(alpha, (self.res, self.res), interpolation=cv2.INTER_AREA)
        return np.clip(canvas, 0.0, 1.0), np.clip(target, 0.0, 1.0)

    def _sample_one(self, i: int, flip_vertical: bool) -> tuple[np.ndarray, np.ndarray]:
        if i in self.boxes and random.random() < self.prob:
            return self._composite(int(i))
        img_f = self._get_img(i).astype(np.float32) / 255.0
        m_raw = self._get_mask(i).astype(np.float32) / 255.0
        m_out = cv2.resize(m_raw, (self.res, self.res), interpolation=cv2.INTER_AREA) if m_raw.shape[0] != self.res else m_raw
        if flip_vertical:
            img_f, m_out = img_f[::-1].copy(), m_out[::-1].copy()
        return img_f, m_out

    def batch(self, indices: np.ndarray, *, flip_vertical: bool = False, executor=None) -> tuple[torch.Tensor, torch.Tensor]:
        idx_list = [int(i) for i in indices]
        if executor is not None:
            pairs = list(executor.map(lambda i: self._sample_one(i, flip_vertical), idx_list))
        else:
            pairs = [self._sample_one(i, flip_vertical) for i in idx_list]
        images = np.stack([p[0] for p in pairs])
        masks = np.stack([p[1] for p in pairs])
        return torch.from_numpy(images).permute(0, 3, 1, 2), torch.from_numpy(masks).unsqueeze(1)


def _encode_matte_pair(rgb_224: np.ndarray, mask_224: np.ndarray) -> tuple[bytes, bytes]:
    ok_i, buf_i = cv2.imencode(".jpg", rgb_224[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 92])
    ok_m, buf_m = cv2.imencode(".png", mask_224, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    if not (ok_i and ok_m):
        raise RuntimeError("Failed encoding compact matte pair")
    return buf_i.tobytes(), buf_m.tobytes()


def train_matte(model: CloudFoodNet, matte_manifest: Path, teacher_onnx: Path, device: torch.device,
                epochs: int = 24, human_matte_manifests: list[Path] | None = None,
                max_per_manifest: int = 30000, clutter_prob: float = 0.40):
    import onnxruntime as ort

    out_res = getattr(model.matte_head, "out_res", 56)
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 3
    sess = ort.InferenceSession(str(teacher_onnx), sess_options=opts, providers=["CPUExecutionProvider"])
    inp_name = sess.get_inputs()[0].name
    mean = np.array([0.485, 0.456, 0.406], np.float32)
    std = np.array([0.229, 0.224, 0.225], np.float32)
    rows = json.loads(matte_manifest.read_text())
    print(f"[Matte {out_res}x{out_res}] Preparing teacher masks from {len(rows)} photos...", flush=True)
    imgs_224, masks_out = [], []
    for i, (rel, _) in enumerate(rows):
        bgr = cv2.imread(str(matte_manifest.parent / rel))
        if bgr is None:
            continue
        rgb = bgr[:, :, ::-1]
        r256 = cv2.resize(rgb, (256, 256), interpolation=cv2.INTER_LINEAR)
        x = (r256.astype(np.float32) / 255.0 - mean) / std
        m = sess.run(None, {inp_name: np.ascontiguousarray(x.transpose(2, 0, 1)[None])})[0][0, 0]
        lo, hi = float(m.min()), float(m.max())
        if hi - lo < 1e-5:
            continue
        norm = (m - lo) / (hi - lo)
        z = np.clip((norm - 0.18) / 0.44, 0.0, 1.0)
        soft = z * z * (3.0 - 2.0 * z)
        if 0.05 < float((soft > 0.5).mean()) < 0.96:
            ib, mb = _encode_matte_pair(
                cv2.resize(rgb, (224, 224), interpolation=cv2.INTER_AREA),
                np.rint(cv2.resize(soft, (224, 224), interpolation=cv2.INTER_AREA) * 255.0).astype(np.uint8),
            )
            imgs_224.append(ib)
            masks_out.append(mb)
        if (i + 1) % 1000 == 0:
            print(f"  [Matte] Teacher masks {i + 1}/{len(rows)} (kept {len(imgs_224)})", flush=True)

    for m_idx, hm in enumerate(human_matte_manifests or []):
        if not hm or not hm.exists():
            continue
        hrows = json.loads(hm.read_text())
        hrng = random.Random(2026 + m_idx)
        if len(hrows) > max_per_manifest:
            hrows = hrng.sample(hrows, max_per_manifest)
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
            if 0.025 < fg < 0.94:
                ib, mb = _encode_matte_pair(
                    cv2.resize(bgr[:, :, ::-1], (224, 224), interpolation=cv2.INTER_AREA),
                    cv2.resize(msk, (224, 224), interpolation=cv2.INTER_AREA),
                )
                imgs_224.append(ib)
                masks_out.append(mb)
                h_kept += 1
        print(f"[Matte] Added {h_kept} human foreground masks from {hm.name}", flush=True)

    pool = MattePool(imgs_224, masks_out, clutter_prob)
    pool.res = out_res
    n = len(imgs_224)
    mem_mb = sum(len(x) for x in imgs_224) / 1048576 + sum(len(x) for x in masks_out) / 1048576
    print(f"[Matte] Training {out_res}x{out_res} FPN matte head on {n} masks ({mem_mb:.1f} MB compact RAM, {epochs} epochs)...", flush=True)

    for p in model.parameters():
        p.requires_grad_(False)
    for p in model.matte_head.parameters():
        p.requires_grad_(True)
    model.eval()
    model.matte_head.train()

    import concurrent.futures as _cf
    opt = torch.optim.AdamW(model.matte_head.parameters(), lr=4.0e-3, weight_decay=1e-2)
    t_m0 = time.time()
    with _cf.ThreadPoolExecutor(max_workers=4) as batch_exec:
        for epoch in range(epochs):
            lr = 4.0e-3 * (0.05 + 0.95 * math.cos(epoch / epochs * math.pi / 2) ** 2)
            for g in opt.param_groups:
                g["lr"] = lr
            perm = np.random.permutation(n)
            total_loss = 0.0
            steps = 0
            for start in range(0, n, 128):
                idx = perm[start:start + 128]
                bx, by = pool.batch(idx, flip_vertical=random.random() < 0.25, executor=batch_exec)
                bx, by = bx.to(device), by.to(device)
                if random.random() < 0.5:
                    bx, by = bx.flip(3), by.flip(3)
                with torch.no_grad():
                    xn = (bx - model.img_mean) / model.img_std
                    with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=device.type in ("mps", "cuda")):
                        f0, f1, f2, f3 = model.backbone(xn)
                opt.zero_grad(set_to_none=True)
                pred_logits = model.matte_head(f0.float(), f1.float(), f2.float(), f3.float(), xn.float())
                prob = pred_logits.sigmoid()
                # Edge-aware boundary weight (3.5x on outline pixels) + solid-interior hole guard
                avg_by = F.avg_pool2d(by, kernel_size=5, stride=1, padding=2)
                edge_w = 1.0 + 2.6 * (by - avg_by).abs() + 0.5 * ((by > 0.85).float() * (1.0 - prob.detach()))
                bce = (F.binary_cross_entropy_with_logits(pred_logits, by, reduction="none") * edge_w).mean()
                dice = 1.0 - (2.0 * (prob * by).sum((2, 3)) + 1.0) / (prob.sum((2, 3)) + by.sum((2, 3)) + 1.0)
                # Boundary gradient L1 loss sharpens edge transitions directly
                gx_p = (prob[:, :, :, 1:] - prob[:, :, :, :-1]).abs()
                gx_t = (by[:, :, :, 1:] - by[:, :, :, :-1]).abs()
                gy_p = (prob[:, :, 1:, :] - prob[:, :, :-1, :]).abs()
                gy_t = (by[:, :, 1:, :] - by[:, :, :-1, :]).abs()
                grad_loss = F.l1_loss(gx_p, gx_t) + F.l1_loss(gy_p, gy_t)
                loss = bce + dice.mean() + 0.6 * grad_loss
                loss_value = loss.item()
                if not math.isfinite(loss_value):
                    raise FloatingPointError("Non-finite cloud matte loss")
                loss.backward()
                opt.step()
                total_loss += loss_value
                steps += 1
            if (epoch + 1) % 2 == 0 or epoch == epochs - 1:
                print(f"  [Matte] Epoch {epoch + 1}/{epochs}: loss={total_loss / max(1, steps):.4f} ({time.time() - t_m0:.1f}s)", flush=True)


def export_onnx(model: CloudFoodNet, labels: list[str], out_onnx: Path, out_meta: Path, *,
                prototypes: np.ndarray | None = None, limits: np.ndarray | None = None,
                global_center: np.ndarray | None = None):
    import onnx
    import onnxruntime as ort
    from timm.utils.model import reparameterize_model

    model = copy.deepcopy(model).cpu().eval()
    model.backbone = reparameterize_model(model.backbone)
    dummy = torch.rand(1, 3, 224, 224, dtype=torch.float32)
    with torch.no_grad():
        ref_logits, ref_clip, ref_alpha = model(dummy, with_matte=True)

    class _ExportWrap(nn.Module):
        def __init__(self, inner):
            super().__init__()
            self.inner = inner

        def forward(self, image):
            return self.inner(image, with_matte=True)

    out_onnx.parent.mkdir(parents=True, exist_ok=True)
    tmp_onnx = out_onnx.with_suffix(".tmp.onnx")
    stage_onnx = out_onnx.with_suffix(".stage.onnx")
    torch.onnx.export(
        _ExportWrap(model),
        dummy,
        str(tmp_onnx),
        opset_version=17,
        input_names=["image"],
        output_names=["logits", "clip_emb", "alpha"],
        dynamo=False,
    )
    onnx_model = onnx.load(str(tmp_onnx))
    onnx.checker.check_model(onnx_model)

    # Optimize graph to staged file and verify equivalence BEFORE atomically replacing live files
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED
    opts.optimized_model_filepath = str(stage_onnx)
    _ = ort.InferenceSession(str(tmp_onnx), sess_options=opts, providers=["CPUExecutionProvider"])
    tmp_onnx.unlink(missing_ok=True)

    check_opts = ort.SessionOptions()
    check_opts.intra_op_num_threads = 3
    check_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    sess = ort.InferenceSession(str(stage_onnx), sess_options=check_opts, providers=["CPUExecutionProvider"])
    o_logits, o_clip, o_alpha = sess.run(None, {"image": dummy.numpy()})
    err_l = float(np.abs(o_logits - ref_logits.numpy()).max())
    err_c = float(np.abs(o_clip - ref_clip.numpy()).max())
    err_a = float(np.abs(o_alpha - ref_alpha.numpy()).max())
    print(f"[Export] {out_onnx.name}: {stage_onnx.stat().st_size / 1e6:.2f} MB | max_err logits={err_l:.2e} clip={err_c:.2e} alpha={err_a:.2e}", flush=True)
    if not (err_l < 1e-3 and err_c < 1e-3 and err_a < 1e-3):
        raise RuntimeError(f"ONNX export mismatch: logits={err_l:.2e}, clip={err_c:.2e}, alpha={err_a:.2e}")

    # Speed benchmark
    ts = []
    for _ in range(15):
        t0 = time.perf_counter()
        sess.run(None, {"image": dummy.numpy()})
        ts.append((time.perf_counter() - t0) * 1000)
    print(f"[Export] 3-thread CPU p50={np.median(ts):.2f}ms", flush=True)

    # Stage meta npz then swap both ONNX + meta with rollback backup if second swap fails
    save_dict = {"names": np.array(labels)}
    if prototypes is not None:
        save_dict["centers"] = prototypes.astype(np.float16)
    if limits is not None:
        save_dict["limits"] = limits.astype(np.float32)
    if global_center is not None:
        save_dict["global_center"] = global_center.astype(np.float32)
    stage_meta = out_meta.with_name(out_meta.stem + ".stage.npz")
    np.savez_compressed(stage_meta, **save_dict)
    bak_onnx = out_onnx.with_name(out_onnx.stem + ".prev.onnx")
    if out_onnx.exists():
        import shutil as _shutil
        _shutil.copy2(out_onnx, bak_onnx)
    stage_onnx.replace(out_onnx)
    try:
        stage_meta.replace(out_meta)
    except OSError:
        if bak_onnx.exists():
            bak_onnx.replace(out_onnx)
        raise
    finally:
        bak_onnx.unlink(missing_ok=True)
    print(f"[Export] Atomically published {out_onnx.name} + {out_meta.name} ({len(labels)} classes)", flush=True)


def compute_prototypes(model: CloudFoodNet, base_dir: Path, by_class: dict[int, list], device: torch.device):
    """Compute per-class CLIP embedding prototypes and cosine similarity quantiles for OOD detection."""
    rng = random.Random(42)
    samples = []
    for cid in sorted(by_class):
        pool = by_class[cid]
        picked = rng.sample(pool, min(120, len(pool)))
        samples.extend(picked)
    ds = DishDataset(base_dir, samples, train=False)
    loader = DataLoader(ds, batch_size=64, shuffle=False, num_workers=4)
    model.eval()
    embs_by_cls = defaultdict(list)
    with torch.no_grad():
        for x, y, _, _ in loader:
            x = x.to(device, memory_format=torch.channels_last)
            _, emb = model(x, with_matte=False)
            emb_np = emb.float().cpu().numpy()
            for row, cid in zip(emb_np, y.numpy()):
                embs_by_cls[int(cid)].append(row)
    num_classes = len(by_class)
    centers = np.zeros((num_classes, 512), dtype=np.float32)
    limits = np.zeros((3, num_classes), dtype=np.float32)
    for cid in range(num_classes):
        mat = np.stack(embs_by_cls[cid], axis=0)
        c = mat.mean(axis=0)
        c /= max(float(np.linalg.norm(c)), 1e-8)
        centers[cid] = c
        sims = mat @ c
        limits[0, cid] = float(np.quantile(sims, 0.15))
        limits[1, cid] = float(np.quantile(sims, 0.50))
        limits[2, cid] = float(np.quantile(sims, 0.85))
    gc = centers.mean(axis=0)
    gc /= max(float(np.linalg.norm(gc)), 1e-8)
    return centers, limits, gc


def append_aux_clip_caches(paths: list[Path], vectors: np.ndarray | None, groups: dict[str, list],
                           *, bucket_size: int = 200, max_buckets: int = 14,
                           pca_cache: Path | None = None) -> np.ndarray | None:
    """Keep image paths and vector offsets aligned across independent cache roots."""
    if not paths:
        return vectors
    if pca_cache is not None:
        with np.load(pca_cache, allow_pickle=False) as pca:
            mean, proj = pca["mean"], pca["proj"]
    parts = [] if vectors is None else [vectors]
    offset = 0 if vectors is None else len(vectors)
    for idx, path in enumerate(paths):
        if not path.exists():
            continue
        with np.load(path, allow_pickle=False) as data:
            names = data["paths"].tolist()
            clip = data["clip512"]
        if clip.shape != (len(names), 512):
            raise ValueError(f"{path.name}: expected ({len(names)}, 512) clip512 vectors, got {clip.shape}")
        if not names:
            continue
        if pca_cache is not None:
            clip = (clip.astype(np.float32) - mean) @ proj.T
            clip /= np.maximum(np.linalg.norm(clip, axis=1, keepdims=True), 1e-8)
        parts.append(clip.astype(np.float16, copy=False))
        buckets = max(1, min(max_buckets, len(names) // bucket_size))
        root = path.parent.resolve()
        added = 0
        skipped = 0
        for j, name in enumerate(names):
            full = root / str(name)
            if not full.is_file():
                skipped += 1
                continue
            groups[f"__extra_{idx}_{j % buckets}__"].append((str(full), -1, offset + j, True))
            added += 1
        offset += len(names)
        msg = f"Added {added} auxiliary CLIP photos from {path.name} ({buckets} buckets)"
        if skipped:
            msg += f" (skipped {skipped} missing)"
        print(msg, flush=True)
    if len(parts) <= 1:
        return parts[0] if parts else None
    return np.concatenate(parts, axis=0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path, help="Training manifest JSON [[rel_path, label], ...]")
    parser.add_argument("--clip-cache", type=Path, help="Optional NPZ with paths + clip512 embeddings for distillation")
    parser.add_argument("--aux-clip-manifest", type=Path, help="Optional JSON [[rel_path, label], ...] for global open-CLIP alignment")
    parser.add_argument("--aux-clip-cache", type=Path, help="Optional NPZ with paths + clip512 for auxiliary global open-CLIP")
    parser.add_argument("--aux-clip-npz", "--extra-aux-clip-cache", type=Path, action="append", default=[],
                        help="Optional extra NPZ(s) with paths + clip512 (Asian dishes, raw produce, user real photos, non-food negatives)")
    parser.add_argument("--aux-ratio", type=float, default=0.22, help="Auxiliary open-CLIP sampling ratio per epoch")
    parser.add_argument("--unified-clip", type=Path, help="Optional dish_unified_clip.npz for soft logit distillation")
    parser.add_argument("--recipe-subjects", type=Path, default=ROOT / "backend/app/data/recipe_subjects.npz",
                        help="Frozen open-vocab text prototypes for prototype-distribution KL distillation")
    parser.add_argument("--ingredient-embeddings", type=Path, default=ROOT / "backend/app/data/ingredient_embeddings.npz",
                        help="Frozen pantry text prototypes for fridge prototype-distribution KL distillation")
    parser.add_argument("--matte-manifest", type=Path, help="Matte training manifest JSON")
    parser.add_argument("--human-matte-manifest", type=Path, action="append", default=[],
                        help="Optional human foreground mask manifest JSON(s) [[img, mask], ...]")
    parser.add_argument("--matte-epochs", type=int, default=26, help="FPN matte training epochs")
    parser.add_argument("--max-masks-per-manifest", type=int, default=30000, help="Max human masks per manifest")
    parser.add_argument("--clutter-prob", type=float, default=0.40, help="Clutter synthesis probability per clean mask")
    parser.add_argument("--teacher-matte", type=Path, help="u2netp_recipe_256.onnx path")
    parser.add_argument("--save", type=Path, required=True, help="Save PyTorch checkpoint (.pt)")
    parser.add_argument("--resume", type=Path, help="Optional resume checkpoint (.pt)")
    parser.add_argument("--per-class", type=int, default=200, help="Balanced samples per class per epoch")
    parser.add_argument("--epochs", type=int, default=7, help="Full fine-tune epochs")
    parser.add_argument("--batch-size", type=int, default=64, help="Mini-batch size")
    parser.add_argument("--workers", type=int, default=4, help="DataLoader worker processes")
    parser.add_argument("--amp", choices=("none", "bf16", "fp16"), default="none", help="Optional MPS/CUDA autocast dtype")
    parser.add_argument("--skip-export", action="store_true", help="Skip ONNX export after training")
    parser.add_argument("--export-dir", type=Path, default=ROOT / "backend/app/data")
    args = parser.parse_args()
    if not 0.0 <= args.clutter_prob <= 1.0:
        parser.error("--clutter-prob must be in [0, 1]")

    torch.manual_seed(2026)
    random.seed(2026)
    np.random.seed(2026)
    device = torch.device("mps" if torch.backends.mps.is_available() else "cpu")

    records = json.loads(args.manifest.read_text())
    labels = sorted({lbl for _, lbl in records})
    label_to_id = {lbl: i for i, lbl in enumerate(labels)}
    print(f"Loaded {len(records)} training records across {len(labels)} classes on {device}", flush=True)

    # Optional CLIP embedding + soft logit distillation cache
    clip_targets = None
    teacher_logits = None
    path_to_clip = {}
    if args.clip_cache and args.clip_cache.exists():
        data = np.load(args.clip_cache, allow_pickle=False)
        clip_targets = data["clip512"]
        for i, p in enumerate(data["paths"].tolist()):
            path_to_clip[p] = i
        print(f"Loaded {len(path_to_clip)} cached CLIP-512 targets for distillation", flush=True)
        if args.unified_clip and args.unified_clip.exists() and "features" in data:
            import sys as _sys
            _sys.path.insert(0, str(ROOT / "backend"))
            from app import dish_detail
            u = np.load(args.unified_clip, allow_pickle=False)
            if u["names"].tolist() == labels:
                feats = data["features"].astype(np.float32)
                center = u["center"].astype(np.float32)
                hidden = u["hidden"].astype(np.float32)
                shift = u["shift"].astype(np.float32)
                output = u["output"].astype(np.float32)
                bias = u["bias"].astype(np.float32)
                t_chunks = []
                for s0 in range(0, len(feats), 2048):
                    x_p, _ = dish_detail.prepare(feats[s0:s0 + 2048], center)
                    h = x_p @ hidden.T + shift
                    h *= 0.5 * (1.0 + np.tanh(0.79788456 * (h + 0.044715 * h ** 3)))
                    t_chunks.append((h @ output.T + bias).astype(np.float16))
                teacher_logits = np.concatenate(t_chunks, axis=0)
                print(f"Precomputed {len(teacher_logits)} MobileCLIP2 unified soft-logit targets!", flush=True)

    # Hold out a tiny internal dev split (8 imgs/class) strictly from training for early-stopping monitoring
    rng = random.Random(2026)
    all_by_class = defaultdict(list)
    for rel, lbl in records:
        cid = label_to_id[lbl]
        all_by_class[cid].append((rel, cid, path_to_clip.get(rel, -1)))

    train_by_class = {}
    dev_samples = []
    for cid, items in all_by_class.items():
        items = list(items)
        rng.shuffle(items)
        n_dev = min(8, max(2, len(items) // 20))
        dev_samples.extend(items[:n_dev])
        train_by_class[cid] = items[n_dev:]

    aux_clip512 = None
    aux_base_dir = args.manifest.parent
    aux_by_class: dict[str, list[tuple]] = defaultdict(list)
    if args.aux_clip_cache and args.aux_clip_cache.exists():
        ad = np.load(args.aux_clip_cache, allow_pickle=False)
        aux_paths = [str(p) for p in ad["paths"].tolist()]
        aux_clip512 = ad["clip512"]
        aux_base_dir = args.aux_clip_manifest.parent if args.aux_clip_manifest else args.aux_clip_cache.parent
        aux_labels = {}
        if args.aux_clip_manifest and args.aux_clip_manifest.exists():
            for row in json.loads(args.aux_clip_manifest.read_text()):
                if isinstance(row, (list, tuple)) and len(row) >= 2:
                    aux_labels[str(row[0])] = str(row[1])
        for i, rel in enumerate(aux_paths):
            aux_by_class[aux_labels.get(rel, "__aux__")].append((rel, -1, i, True))
        print(f"Loaded {len(aux_paths)} auxiliary open-CLIP photos across {len(aux_by_class)} classes", flush=True)
    dev_paths = {(args.manifest.parent / rel).resolve() for rel, _, _ in dev_samples}
    aux_clip512 = append_aux_clip_caches(args.aux_clip_npz, aux_clip512, aux_by_class)
    if aux_by_class:
        filtered_aux: dict[str, list[tuple]] = {}
        dropped_dev = 0
        for gname, rows in aux_by_class.items():
            kept = []
            for row in rows:
                p = Path(row[0]) if Path(row[0]).is_absolute() else (aux_base_dir / row[0])
                if p.resolve() in dev_paths:
                    dropped_dev += 1
                    continue
                kept.append(row)
            if kept:
                filtered_aux[gname] = kept
        aux_by_class = filtered_aux
        if dropped_dev:
            print(f"[Aux] Filtered {dropped_dev} dev-overlapping paths from auxiliary pool", flush=True)

    dev_loader = preload_dev_loader(args.manifest.parent, dev_samples, res=224, batch_size=64)

    # Frozen text prototype banks for zero-cost ranking-geometry KL distillation
    dish_protos = pantry_protos = None
    if args.recipe_subjects and args.recipe_subjects.exists():
        with np.load(args.recipe_subjects, allow_pickle=False) as rs:
            dish_protos = torch.from_numpy(rs["vectors"].astype(np.float32)).to(device)
    if args.ingredient_embeddings and args.ingredient_embeddings.exists():
        with np.load(args.ingredient_embeddings, allow_pickle=False) as ie:
            pantry_protos = torch.from_numpy(ie["embeddings"].astype(np.float32)).to(device)
    if dish_protos is not None or pantry_protos is not None:
        print(f"[Proto-KL] Enabled frozen text prototype distillation (dish={0 if dish_protos is None else len(dish_protos)}, pantry={0 if pantry_protos is None else len(pantry_protos)})", flush=True)

    model = CloudFoodNet(len(labels), pretrained=args.resume is None).to(device, memory_format=torch.channels_last)
    best_top1 = 0.0
    best_state = None
    prev_top1 = 0.0
    matte_uninitialized = True
    if args.resume:
        ckpt = torch.load(args.resume, map_location="cpu", weights_only=False)
        saved_names = ckpt.get("names")
        if saved_names is not None and list(saved_names) != list(labels):
            raise ValueError(f"Resume checkpoint class names mismatch ({len(saved_names)} vs {len(labels)})")
        matte_uninitialized = load_cloud_state(model, ckpt)
        prev_top1 = float(ckpt.get("dev_top1", 0.0))
        if prev_top1 <= 0.0:
            prev_top1, _ = evaluate(model, dev_loader, device)
        # When fine-tuning new epochs (e.g. with expanded aux data or Prototype-KL),
        # select the best epoch from this run rather than silently reverting to the
        # pre-fine-tune checkpoint if supervised dev_top1 shifts by ~0.1-0.5%.
        best_top1 = 0.0 if args.epochs > 0 else prev_top1
        best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        print(f"Resumed from {args.resume} (prev dev_top1={prev_top1*100:.2f}%)", flush=True)

    # Stage 1: Warmup heads (1 epoch, backbone frozen)
    if not args.resume:
        for p in model.backbone.parameters():
            p.requires_grad_(False)
        for p in model.matte_head.parameters():
            p.requires_grad_(False)
        opt = torch.optim.AdamW(
            [p for p in model.parameters() if p.requires_grad], lr=2.5e-3, weight_decay=0.02
        )
        warm_samples = sample_balanced(train_by_class, min(90, args.per_class), rng, aux_by_class=aux_by_class)
        warm_loader = DataLoader(
            DishDataset(args.manifest.parent, warm_samples, aux_base_dir=aux_base_dir, train=True),
            batch_size=args.batch_size, shuffle=True, num_workers=args.workers, persistent_workers=False, drop_last=True,
        )
        t0 = time.time()
        model.train()
        model.backbone.eval()
        for step, (x, y_cpu, cidx_cpu, is_aux_cpu) in enumerate(warm_loader):
            x = x.to(device, memory_format=torch.channels_last)
            y = y_cpu.to(device)
            clip_t, t_log, has_cls, has_clip, has_kd = lookup_cloud_targets(
                y_cpu, cidx_cpu, is_aux_cpu, clip_targets, teacher_logits, aux_clip512, device,
            )
            opt.zero_grad(set_to_none=True)
            logits, emb = model(x, with_matte=False)
            sup = has_cls > 0.5
            loss = logits.sum() * 0.0
            if sup.any():
                loss = F.cross_entropy(logits[sup], y[sup], label_smoothing=0.05)
            if has_clip.sum() > 0:
                cos_loss = ((1.0 - (emb * clip_t).sum(dim=-1)) * has_clip).sum() / (has_clip.sum() + 1e-6)
                loss = loss + 1.8 * cos_loss
            if has_kd.sum() > 0:
                mask = has_kd > 0.5
                T = 2.5
                kd = F.kl_div(F.log_softmax(logits[mask] / T, dim=1), F.softmax(t_log[mask] / T, dim=1), reduction="batchmean") * (T * T)
                loss = 0.80 * loss + 0.20 * kd
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            opt.step()
            if (step + 1) % 100 == 0:
                print(f"  [Warmup] step {step + 1}/{len(warm_loader)} loss={loss.item():.4f} ({time.time() - t0:.1f}s)", flush=True)
        t1, t3 = evaluate(model, dev_loader, device)
        print(f"[Warmup Done] dev top1={t1*100:.2f}% top3={t3*100:.2f}% ({time.time() - t0:.1f}s)", flush=True)

    # Stage 2: Full End-to-End Fine-Tuning with EMA + MixUp + Global CLIP Alignment + Cosine LR
    for p in model.backbone.parameters():
        p.requires_grad_(True)
    for p in model.matte_head.parameters():
        p.requires_grad_(False)

    head_params = list(model.feat_norm.parameters()) + list(model.cls_head.parameters()) + list(model.clip_head.parameters())
    backbone_params = list(model.backbone.parameters())
    base_bb_lr = 1.6e-4 if args.resume else 4.5e-4
    base_hd_lr = 1.0e-3 if args.resume else 1.8e-3
    opt = torch.optim.AdamW([
        {"params": backbone_params, "lr": base_bb_lr, "weight_decay": 0.03},
        {"params": head_params, "lr": base_hd_lr, "weight_decay": 0.02},
    ])

    ema_model = copy.deepcopy(model).eval()
    aux_ratio = max(0.0, min(0.40, float(args.aux_ratio)))
    est_ep_size = int(round(args.per_class * len(labels) / (1.0 - aux_ratio if aux_by_class else 1.0)))
    total_steps = args.epochs * max(1, est_ep_size // args.batch_size)
    gstep = 0

    amp_dtype = {"bf16": torch.bfloat16, "fp16": torch.float16}.get(args.amp)
    use_amp = amp_dtype is not None and device.type in ("mps", "cuda")
    if use_amp:
        print(f"[AMP] Enabled {device.type} autocast ({args.amp})", flush=True)

    for epoch in range(args.epochs):
        t0 = time.time()
        ep_samples = sample_balanced(train_by_class, args.per_class, rng, aux_by_class=aux_by_class, aux_ratio=aux_ratio)
        loader = DataLoader(
            DishDataset(args.manifest.parent, ep_samples, aux_base_dir=aux_base_dir, train=True),
            batch_size=args.batch_size, shuffle=True, num_workers=args.workers, drop_last=True,
        )
        model.train()
        model.matte_head.eval()
        running_loss = 0.0
        for step, (x, y_cpu, cidx_cpu, is_aux_cpu) in enumerate(loader):
            progress = min(1.0, gstep / max(1, total_steps))
            lr_mult = 0.05 + 0.95 * 0.5 * (1.0 + math.cos(math.pi * progress))
            opt.param_groups[0]["lr"] = base_bb_lr * lr_mult
            opt.param_groups[1]["lr"] = base_hd_lr * lr_mult
            gstep += 1

            x = x.to(device, memory_format=torch.channels_last)
            y = y_cpu.to(device)
            clip_t, t_log, has_cls, has_clip, has_kd = lookup_cloud_targets(
                y_cpu, cidx_cpu, is_aux_cpu, clip_targets, teacher_logits, aux_clip512, device,
            )

            # Apply MixUp strictly within the supervised subset of the batch so MixUp works even at aux_ratio=0.30!
            sup = has_cls > 0.5
            aux = (~sup) & (has_clip > 0.5)
            sup_idx = torch.nonzero(sup, as_tuple=False).squeeze(1)
            use_mixup = (len(sup_idx) >= 8) and (random.random() < 0.25)
            if use_mixup:
                lam = float(np.random.beta(0.25, 0.25))
                perm = sup_idx[torch.randperm(len(sup_idx), device=device)]
                x = x.clone()
                x[sup_idx] = lam * x[sup_idx] + (1.0 - lam) * x[perm]
                y2_sup = y[perm]

            opt.zero_grad(set_to_none=True)
            with torch.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
                logits, emb = model(x, with_matte=False)
            logits = logits.float()
            emb = emb.float()
            loss = logits.sum() * 0.0
            if sup.any():
                if use_mixup:
                    loss = lam * F.cross_entropy(logits[sup_idx], y[sup_idx], label_smoothing=0.05) + \
                           (1.0 - lam) * F.cross_entropy(logits[sup_idx], y2_sup, label_smoothing=0.05)
                else:
                    ce = F.cross_entropy(logits[sup], y[sup], label_smoothing=0.05)
                    if has_kd.sum() > 0:
                        mask = has_kd > 0.5
                        T = 2.5
                        kd = F.kl_div(F.log_softmax(logits[mask] / T, dim=1), F.softmax(t_log[mask] / T, dim=1), reduction="batchmean") * (T * T)
                        loss = 0.72 * ce + 0.28 * kd
                    else:
                        loss = ce
            if has_clip.sum() > 0:
                # Stronger CLIP alignment + frozen text-prototype ranking KL (skip mixed supervised rows for CLIP)
                sup_clip = sup & (has_clip > 0.5) & (not use_mixup)
                if sup_clip.any():
                    loss = loss + 2.0 * (1.0 - (emb[sup_clip] * clip_t[sup_clip]).sum(dim=-1)).mean()
                if aux.any():
                    loss = loss + 2.6 * (1.0 - (emb[aux] * clip_t[aux]).sum(dim=-1)).mean()
                valid_c = aux if use_mixup else (has_clip > 0.5)
                ev, tv = emb[valid_c], clip_t[valid_c]
                if len(ev) >= 4:
                    if dish_protos is not None:
                        pt_d = F.softmax((tv @ dish_protos.T) * 20.0, dim=-1)
                        loss = loss + 0.35 * F.kl_div(F.log_softmax((ev @ dish_protos.T) * 20.0, dim=-1), pt_d, reduction="batchmean")
                    if pantry_protos is not None:
                        pt_p = F.softmax((tv @ pantry_protos.T) * 20.0, dim=-1)
                        loss = loss + 0.45 * F.kl_div(F.log_softmax((ev @ pantry_protos.T) * 20.0, dim=-1), pt_p, reduction="batchmean")
                if len(ev) >= 8:
                    sim_mat = (ev @ tv.T) * 10.0
                    loss = loss + 0.18 * F.cross_entropy(sim_mat, torch.arange(len(ev), device=device), label_smoothing=0.10)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            opt.step()
            running_loss += loss.item()

            # EMA update
            decay = min(0.995, (1 + gstep) / (15 + gstep))
            with torch.no_grad():
                for ep, mp in zip(ema_model.parameters(), model.parameters()):
                    ep.mul_(decay).add_(mp, alpha=1.0 - decay)
                for eb, mb in zip(ema_model.buffers(), model.buffers()):
                    eb.copy_(mb)

            if (step + 1) % 150 == 0:
                rate = (step + 1) * args.batch_size / max(1e-3, time.time() - t0)
                print(f"  [Ep {epoch + 1}/{args.epochs}] step {step + 1}/{len(loader)} loss={running_loss / (step + 1):.4f} ({rate:.1f} img/s, {time.time() - t0:.1f}s)", flush=True)

        t1, t3 = evaluate(model, dev_loader, device)
        e1, e3 = evaluate(ema_model, dev_loader, device)
        print(f"[Ep {epoch + 1}/{args.epochs}] raw={t1*100:.2f}%/{t3*100:.2f}% | ema={e1*100:.2f}%/{e3*100:.2f}% ({time.time() - t0:.1f}s)", flush=True)
        winner, score = (ema_model, e1) if e1 >= t1 else (model, t1)
        if score >= best_top1:
            best_top1 = score
            best_state = {k: v.detach().cpu().clone() for k, v in winner.state_dict().items()}
            args.save.parent.mkdir(parents=True, exist_ok=True)
            torch.save({"names": labels, "state_dict": best_state, "dev_top1": best_top1,
                        "matte_uninitialized": matte_uninitialized}, args.save)

    if best_state is not None:
        model.load_state_dict(best_state)
        model.to(device, memory_format=torch.channels_last)

    # Stage 3: Train multi-task 112x112 HD FPN Matte Head (backbone frozen)
    if args.matte_manifest and args.teacher_matte and args.matte_epochs > 0:
        train_matte(model, args.matte_manifest, args.teacher_matte, device, epochs=args.matte_epochs,
                    human_matte_manifests=args.human_matte_manifest, max_per_manifest=args.max_masks_per_manifest,
                    clutter_prob=args.clutter_prob)
        matte_uninitialized = False
        best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        args.save.parent.mkdir(parents=True, exist_ok=True)
        torch.save({"names": labels, "state_dict": best_state, "dev_top1": best_top1,
                    "matte_uninitialized": matte_uninitialized}, args.save)

    if args.skip_export:
        print("Skipping ONNX export (--skip-export).", flush=True)
        return
    if matte_uninitialized:
        raise RuntimeError(
            "Refusing to export ONNX with an uninitialized 112x112 matte head. "
            "Pass --matte-manifest, --teacher-matte and a positive --matte-epochs to train it first."
        )

    # Compute per-class prototypes & export ONNX
    centers, limits, gc = compute_prototypes(model, args.manifest.parent, train_by_class, device)
    export_onnx(
        model, labels,
        args.export_dir / "dish_fast.onnx",
        args.export_dir / "dish_fast_meta.npz",
        prototypes=centers, limits=limits, global_center=gc,
    )


if __name__ == "__main__":
    main()
