#!/usr/bin/env python3
"""Fit a compact 1024-d multi-plate table guard for on-device FoodNet and inject it into foodnet-weights.js.

Modeled on scripts/build-meal-scene.py. Never serializes image paths into the output weights.
"""
from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import subprocess
import sys
import threading
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WEIGHTS = ROOT / "miniprogram/dishmodel/foodnet-weights.js"
DEFAULT_WASM = ROOT / "miniprogram/utils/vision-kernels.wasm"
DEFAULT_KERNELS_JS = ROOT / "miniprogram/utils/vision-kernels.js"
DEFAULT_FOODNET_JS = ROOT / "miniprogram/dishmodel/foodnet.js"
DEFAULT_MANIFEST = (
    Path.home()
    / "Library/Application Support/wanfan-chisha/vision-research/2026-12-19-local/table.json"
)

NODE_WASM_WORKER = r"""
const fs = require('node:fs');
const path = require('node:path');
const [weightsPath, wasmPath, kernelsPath, foodnetPath] = process.argv.slice(1);
global.wx = { base64ToArrayBuffer: d => Uint8Array.from(Buffer.from(d, 'base64')).buffer };
global.WXWebAssembly = { instantiate: () => WebAssembly.instantiate(fs.readFileSync(wasmPath)) };
const kernels = require(kernelsPath);
const { runJS } = require(foodnetPath);

function unpack(raw) {
  const dec = b => wx.base64ToArrayBuffer(b);
  const lin = o => ({ w: new Int8Array(dec(o.w)), s: new Float32Array(dec(o.s)), b: new Float32Array(dec(o.b)) });
  return {
    names: raw.names,
    layers: raw.layers,
    lastScale: raw.lastScale,
    w: new Int8Array(dec(raw.w)),
    b: new Int32Array(dec(raw.b)),
    s: new Float32Array(dec(raw.s)),
    cls: lin(raw.cls),
    clip: raw.clip ? lin(raw.clip) : null,
    matte: null,
  };
}

(async () => {
  await kernels.warmup();
  const raw = require(path.resolve(weightsPath));
  if (raw?.v !== 2 || !Array.isArray(raw.layers) || !raw.layers.length) {
    throw new Error('Invalid foodnet-weights.js (expected v===2 with layers)');
  }
  const model = unpack(raw);
  const FRAME = 160 * 160 * 4;
  let buf = Buffer.alloc(0);
  for await (const chunk of process.stdin) {
    buf = buf.length ? Buffer.concat([buf, chunk]) : chunk;
    while (buf.length >= FRAME) {
      const rgba = new Uint8Array(buf.buffer, buf.byteOffset, FRAME);
      const out = kernels.foodnetRun(rgba, model, false) || runJS(rgba, model);
      if (!out || !out.gap) throw new Error('FoodNet gap extraction failed');
      const bytes = Buffer.from(out.gap.buffer, out.gap.byteOffset, out.gap.byteLength);
      if (!process.stdout.write(bytes)) {
        await new Promise(resolve => process.stdout.once('drain', resolve));
      }
      buf = buf.subarray(FRAME);
    }
  }
  if (buf.length !== 0) throw new Error('Truncated RGBA frame: ' + buf.length + ' trailing bytes');
})().catch(err => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""


def parse_weights_js(path: Path) -> tuple[str, dict]:
    text = path.read_text(encoding="utf-8")
    marker = "module.exports"
    idx = text.find(marker)
    if idx < 0:
        raise ValueError(f"Could not find module.exports in {path}")
    eq = text.find("=", idx + len(marker))
    if eq < 0:
        raise ValueError(f"Could not find module.exports= assignment in {path}")
    prefix = text[: eq + 1]
    body = text[eq + 1 :].strip()
    if body.endswith(";"):
        body = body[:-1].strip()
    payload = json.loads(body)
    if payload.get("v") != 2 or not isinstance(payload.get("layers"), list) or not payload["layers"]:
        raise ValueError(f"Unsupported FoodNet weights format in {path}")
    return prefix, payload


def load_crop_rgb160(image_path: Path) -> np.ndarray:
    """Match scene.js / meal-scene-features.js 160x160 framing (white-padded letterbox on wide images, 94% center crop otherwise)."""
    try:
        import cv2  # type: ignore

        bgr = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if bgr is None:
            raise ValueError(f"Failed to decode image: {image_path}")
        rgb = bgr[:, :, ::-1]
        h, w = rgb.shape[:2]
        if w > 1.12 * h:
            canvas = np.full((160, 160, 3), 255, dtype=np.uint8)
            nh = max(1, round(h * 160 / w))
            y0 = (160 - nh) // 2
            canvas[y0 : y0 + nh] = cv2.resize(rgb, (160, nh), interpolation=cv2.INTER_AREA)
            return canvas
        side = max(1, round(min(w, h) * 0.94))
        x0, y0 = (w - side) // 2, (h - side) // 2
        return cv2.resize(rgb[y0 : y0 + side, x0 : x0 + side], (160, 160), interpolation=cv2.INTER_AREA)
    except ImportError:
        from PIL import Image, ImageOps  # type: ignore

        with Image.open(image_path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            w, h = im.size
            if w > 1.12 * h:
                canvas = Image.new("RGB", (160, 160), (255, 255, 255))
                nh = max(1, round(h * 160 / w))
                y0 = (160 - nh) // 2
                canvas.paste(im.resize((160, nh), Image.Resampling.BILINEAR), (0, y0))
                return np.asarray(canvas, dtype=np.uint8)
            side = max(1, round(min(w, h) * 0.94))
            x0, y0 = (w - side) // 2, (h - side) // 2
            crop = im.crop((x0, y0, x0 + side, y0 + side)).resize((160, 160), Image.Resampling.BILINEAR)
            return np.asarray(crop, dtype=np.uint8)


def rgb_to_rgba_bytes(rgb: np.ndarray) -> bytes:
    rgba = np.empty((160, 160, 4), dtype=np.uint8)
    rgba[:, :, :3] = rgb
    rgba[:, :, 3] = 255
    return rgba.tobytes()


def read_exact(stream, nbytes: int) -> bytes:
    chunks = []
    remaining = nbytes
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def extract_via_node_wasm(
    records: list[tuple[Path, int, str]],
    weights_path: Path,
    wasm_path: Path,
    out_dim: int,
) -> np.ndarray:
    cmd = [
        "node",
        "-e",
        NODE_WASM_WORKER,
        str(weights_path.resolve()),
        str(wasm_path.resolve()),
        str(DEFAULT_KERNELS_JS.resolve()),
        str(DEFAULT_FOODNET_JS.resolve()),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

    writer_err: list[BaseException] = []

    def feed():
        try:
            for img_path, _, _ in records:
                proc.stdin.write(rgb_to_rgba_bytes(load_crop_rgb160(img_path)))
            proc.stdin.flush()
        except BaseException as exc:  # noqa: BLE001
            writer_err.append(exc)
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    thread = threading.Thread(target=feed, daemon=True)
    thread.start()

    features = np.empty((len(records), out_dim), dtype=np.float32)
    vec_bytes = out_dim * 4
    try:
        for i in range(len(records)):
            raw = read_exact(proc.stdout, vec_bytes)
            if len(raw) != vec_bytes:
                err_txt = proc.stderr.read().decode("utf-8", errors="replace").strip()
                raise RuntimeError(
                    f"Node/WASM worker ended early at image {i}/{len(records)} "
                    f"(got {len(raw)}/{vec_bytes} B): {err_txt}"
                )
            features[i] = np.frombuffer(raw, dtype="<f4")
            if (i + 1) % 500 == 0 or (i + 1) == len(records):
                print(f"[extract:wasm] {i + 1}/{len(records)}", flush=True)
    finally:
        thread.join(timeout=30)
        stderr_out = proc.stderr.read().decode("utf-8", errors="replace").strip()
        rc = proc.wait()

    if writer_err:
        raise RuntimeError(f"Image loader failed: {writer_err[0]}") from writer_err[0]
    if rc != 0:
        raise RuntimeError(f"Node/WASM worker exited with {rc}: {stderr_out}")
    return features


def extract_via_checkpoint(
    records: list[tuple[Path, int, str]],
    ckpt_path: Path,
    device_name: str = "cpu",
    batch_size: int = 64,
) -> np.ndarray:
    import torch

    spec = importlib.util.spec_from_file_location("build_device_foodnet", ROOT / "scripts/build-device-foodnet.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not import scripts/build-device-foodnet.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=False)
    names = ckpt.get("names", [])
    state = ckpt["state_dict"] if "state_dict" in ckpt else ckpt
    num_classes = len(names) if names else int(state["cls_head.weight"].shape[0])

    device = torch.device(device_name)
    model = mod.DeviceFoodNet(num_classes, clip_dim=128, pretrained=False)
    model.load_state_dict(state, strict=False)
    model.to(device).eval()
    model.set_qat(True)

    chunks = []
    with torch.no_grad():
        for start in range(0, len(records), batch_size):
            batch_recs = records[start : start + batch_size]
            imgs = np.stack([load_crop_rgb160(p) for p, _, _ in batch_recs], axis=0)
            x = torch.from_numpy(imgs).permute(0, 3, 1, 2).float().sub_(128.0).div_(128.0).to(device)
            feat_map, _, _, _ = model.forward_features(x)
            gap = feat_map.mean(dim=(2, 3)).cpu().numpy().astype(np.float32)
            chunks.append(gap)
            done = min(start + batch_size, len(records))
            if done % 512 < batch_size or done == len(records):
                print(f"[extract:torch:{device_name}] {done}/{len(records)}", flush=True)
    return np.concatenate(chunks, axis=0)


def fit_table_head(
    splits: np.ndarray,
    labels: np.ndarray,
    x: np.ndarray,
    *,
    ridge: float = 1.5,
    quantile: float = 0.997,
    min_margin: float = 0.08,
) -> tuple[dict, np.ndarray, float]:
    if x.ndim != 2 or x.shape[0] != len(labels) or not np.isfinite(x).all():
        raise ValueError(f"Expected finite 2D feature matrix, got shape {x.shape}")
    if not np.isin(labels, [0, 1]).all():
        raise ValueError("Expected binary labels in {0, 1}")

    dim = x.shape[1]
    x_norm = x.astype(np.float64) / np.maximum(np.linalg.norm(x.astype(np.float64), axis=1, keepdims=True), 1e-6)
    train = np.isin(splits, ["home-train", "ref-train"])
    a = x_norm[train]
    y = labels[train].astype(np.float64)
    if len(np.unique(y)) != 2 or not np.any(splits == "ref-dev"):
        raise ValueError("Both training classes (0 and 1) and ref-dev controls are required")

    weight = np.where(y > 0.5, (len(y) - y.sum()) / y.sum(), 1.0)
    mean = np.average(a, axis=0, weights=weight)
    a_centered = a - mean
    coef = np.linalg.solve((a_centered.T * weight) @ a_centered + ridge * np.eye(dim), (a_centered.T * weight) @ (y - 0.5))
    scale = float(np.max(np.abs(coef))) / 127.0
    if not scale > 0:
        raise ValueError("Features provide no separation")

    q = np.clip(np.rint(coef / scale), -127, 127).astype(np.int8)
    score = (x_norm - mean) @ (q.astype(np.float64) * scale)
    # Cap false alarms on the separate ref-dev controls and reserve a margin above zero.
    threshold = max(min_margin, float(np.quantile(score[splits == "ref-dev"], quantile)))
    raw_threshold = float((mean @ (q.astype(np.float64) * scale) + threshold) / scale)
    table_obj = {
        "w": base64.b64encode(np.ascontiguousarray(q).tobytes()).decode("ascii"),
        "threshold": round(raw_threshold, 6),
    }
    return table_obj, score, threshold


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest_pos", nargs="?", type=Path, help="Optional positional path to table.json manifest")
    parser.add_argument("--manifest", type=Path, help=f"Path to table.json manifest (default: {DEFAULT_MANIFEST})")
    parser.add_argument("--weights", type=Path, default=DEFAULT_WEIGHTS, help="Path to foodnet-weights.js")
    parser.add_argument("--out", type=Path, help="Output JS path (default: update --weights in place)")
    parser.add_argument("--wasm", type=Path, default=DEFAULT_WASM, help="Path to vision-kernels.wasm")
    parser.add_argument("--checkpoint", type=Path, help="Optional PyTorch DeviceFoodNet .pt checkpoint (CPU extraction)")
    parser.add_argument("--device", default="cpu", help="Torch device for --checkpoint mode (default: cpu)")
    parser.add_argument("--features", type=Path, help="Optional pre-extracted JSONL ([split, label, gap_vec])")
    parser.add_argument("--save-features", type=Path, help="Optional JSONL output for extracted features (no paths)")
    parser.add_argument("--ridge", type=float, default=1.5, help="Ridge regularization strength (default: 1.5)")
    parser.add_argument("--quantile", type=float, default=0.997, help="ref-dev quantile cap (default: 0.997)")
    parser.add_argument("--min-margin", type=float, default=0.08, help="Minimum score threshold margin (default: 0.08)")
    parser.add_argument("--dry-run", action="store_true", help="Report metrics without modifying foodnet-weights.js")
    args = parser.parse_args()

    if not args.weights.exists():
        raise FileNotFoundError(f"FoodNet weights not found: {args.weights}")
    prefix, payload = parse_weights_js(args.weights)
    out_dim = int(payload["layers"][-1][2])

    if args.features is not None:
        rows = [json.loads(line) for line in args.features.read_text(encoding="utf-8").splitlines() if line.strip()]
        splits_list, labels_list, x_list = zip(*rows)
        splits = np.asarray(splits_list)
        labels = np.asarray(labels_list, dtype=np.int64)
        x = np.asarray(x_list, dtype=np.float32)
        if x.shape[1] != out_dim:
            raise ValueError(f"Feature dim {x.shape[1]} does not match model gap dim {out_dim}")
    else:
        manifest_path = args.manifest or args.manifest_pos or DEFAULT_MANIFEST
        if not manifest_path.exists():
            raise FileNotFoundError(f"Table manifest not found: {manifest_path}")
        raw_rows = json.loads(manifest_path.read_text(encoding="utf-8"))
        records: list[tuple[Path, int, str]] = []
        for entry in raw_rows:
            img_file, label, split = entry
            if int(label) < 0:
                continue
            p = Path(img_file)
            if not p.is_absolute():
                p = manifest_path.parent / p
            records.append((p, int(label), str(split)))
        if not records:
            raise ValueError(f"No labeled entries found in {manifest_path}")

        if args.checkpoint is not None:
            x = extract_via_checkpoint(records, args.checkpoint, device_name=args.device)
        else:
            x = extract_via_node_wasm(records, args.weights, args.wasm, out_dim)
        splits = np.asarray([r[2] for r in records])
        labels = np.asarray([r[1] for r in records], dtype=np.int64)

        if args.save_features is not None:
            args.save_features.parent.mkdir(parents=True, exist_ok=True)
            with args.save_features.open("w", encoding="utf-8") as fh:
                for sp, lb, vec in zip(splits.tolist(), labels.tolist(), x.tolist()):
                    fh.write(json.dumps([sp, lb, vec]) + "\n")

    table_obj, score, threshold = fit_table_head(
        splits, labels, x, ridge=args.ridge, quantile=args.quantile, min_margin=args.min_margin
    )

    # Verify runtime cosine dot formula matches the fitted threshold cleanly.
    w_q = np.frombuffer(base64.b64decode(table_obj["w"]), dtype=np.int8).astype(np.float64)
    norms = np.linalg.norm(x.astype(np.float64), axis=1)
    runtime_flagged = (norms > 0) & ((x.astype(np.float64) @ w_q) > table_obj["threshold"] * norms)

    for group in np.unique(splits):
        for label in (0, 1):
            mask = (splits == group) & (labels == label)
            s = score[mask]
            if len(s):
                flagged = int(runtime_flagged[mask].sum())
                print(
                    group,
                    "multi" if label else "single",
                    len(s),
                    "flagged",
                    flagged,
                    "p10/50/90",
                    np.round(np.quantile(s, [0.1, 0.5, 0.9]), 3),
                )
    print(f"threshold {threshold:.4f} (raw={table_obj['threshold']:.6f}, dim={out_dim})")

    if args.dry_run:
        return

    before_bytes = args.weights.stat().st_size
    payload["table"] = table_obj
    out_path = args.out or args.weights
    rendered = (prefix + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(rendered)
    after_bytes = len(rendered)
    print(
        f"[Injected table] {out_path}: {before_bytes:,} B -> {after_bytes:,} B "
        f"(+{after_bytes - before_bytes:,} B)"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
