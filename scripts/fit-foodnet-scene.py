#!/usr/bin/env python3
"""Fit a compact 4-class INT8 scene/reject head on DeviceFoodNet's 1024-d GAP
and inject it into miniprogram/dishmodel/foodnet-weights.js (~5.6 KB Base64).

Classes (blind validation and user photos are read only for exclusion fingerprints):
  0: dish       (prepared / plated dishes: round10-all-train + round10-open-clip-20k + r12/r13/r14/r15 dishes)
  1: produce    (raw fruits/vegetables/meat: r12/r13 fresh foods + r15 produce)
  2: grocery    (packaged groceries/beverages/dairy: r12/r13 packaged foods)
  3: nonfood    (household vessels/objects/pets/background: nonfood_neg_512 + r13_duts_objects + r14_objects + r15_hd_objects)

Never serializes any image paths into foodnet-weights.js.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import random
import re
import subprocess
import tempfile
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import BadZipFile

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
VR = Path.home() / "Library/Application Support/wanfan-chisha/vision-research"
OLD_SCRATCH = Path.home() / ".gemini/antigravity/brain/690b5200-ab32-48b4-b651-2a383e7c1582/scratch"
R14_SCRATCH = OLD_SCRATCH.parents[1] / "7c745088-bcf2-459c-b7f5-ad60169aa1f5/scratch"
DEFAULT_WEIGHTS = ROOT / "miniprogram/dishmodel/foodnet-weights.js"
DEFAULT_WASM = ROOT / "miniprogram/utils/vision-kernels.wasm"
DEFAULT_KERNELS_JS = ROOT / "miniprogram/utils/vision-kernels.js"
DEFAULT_FOODNET_JS = ROOT / "miniprogram/dishmodel/foodnet.js"
SCENE_NAMES = ["dish", "produce", "grocery", "nonfood"]
MIN_PER_CLASS = 200

NODE_WASM_WORKER = r"""
const fs = require('node:fs');
const path = require('node:path');
const [weightsPath, wasmPath, kernelsPath, foodnetPath, strictWasm] = process.argv.slice(1);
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
  const model = unpack(raw);
  const FRAME = 160 * 160 * 4;
  let buf = Buffer.alloc(0);
  for await (const chunk of process.stdin) {
    buf = buf.length ? Buffer.concat([buf, chunk]) : chunk;
    while (buf.length >= FRAME) {
      const rgba = new Uint8Array(buf.buffer, buf.byteOffset, FRAME);
      const out = kernels.foodnetRun(rgba, model, false) || (!strictWasm && runJS(rgba, model));
      if (out?.gap?.length !== 1024) throw new Error('FoodNet gap extraction failed');
      const bytes = Buffer.from(out.gap.buffer, out.gap.byteOffset, out.gap.byteLength);
      if (!process.stdout.write(bytes)) {
        await new Promise(resolve => process.stdout.once('drain', resolve));
      }
      buf = buf.subarray(FRAME);
    }
  }
  if (buf.length !== 0) throw new Error('Truncated RGBA frame');
})().catch(err => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""


def parse_weights_js(path: Path) -> tuple[str, dict]:
    text = path.read_text(encoding="utf-8")
    idx = text.find("module.exports")
    eq = text.find("=", idx)
    prefix = text[: eq + 1]
    body = text[eq + 1 :].strip().rstrip(";").strip()
    return prefix, json.loads(body)


def _read_photo(image_path: Path) -> tuple[bytes, np.ndarray] | None:
    try:
        payload = image_path.read_bytes()
        bgr = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
    except (OSError, cv2.error):
        return None
    return (payload, bgr) if bgr is not None else None


def load_crop_rgb160(image_path: Path) -> np.ndarray | None:
    photo = _read_photo(image_path)
    if photo is None:
        return None
    _, bgr = photo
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


def sample_npz(npz_path: Path, n: int, rng: random.Random) -> list[Path]:
    if not npz_path.is_file():
        return []
    with np.load(npz_path, allow_pickle=False) as d:
        paths = d["paths"].tolist()
    base = npz_path.parent
    valid = []
    rng.shuffle(paths)
    for rel in paths:
        p = Path(rel) if Path(rel).is_absolute() else (base / rel)
        if p.is_file():
            valid.append(p)
            if len(valid) >= n:
                break
    return valid


def sample_manifest(manifest_path: Path, n: int, rng: random.Random) -> list[Path]:
    if not manifest_path.is_file():
        return []
    rows = json.loads(manifest_path.read_text())
    base = manifest_path.parent
    rng.shuffle(rows)
    valid = []
    for row in rows:
        rel = row["path"] if isinstance(row, dict) else row[0]
        p = Path(rel) if Path(rel).is_absolute() else (base / rel)
        if p.is_file():
            valid.append(p)
            if len(valid) >= n:
                break
    return valid


# R12 uses English directory names, R13 mostly Chinese. Both use opaque hex filenames.
_PACKAGED = re.compile(
    r"\b(juice|milk|yogh?urt|soyghurt|oatghurt|cream|cheese|butter|dairy|drink|beverage|soda|"
    r"sauce|oil|vinegar|ketchup|condiment|seasoning)\b|果汁|奶|豆浆|豆乳|乳品|饮料|饮品|"
    r"汽水|调味|酱|食用油|蚝油|醋|生抽|老抽"
)
_FRESH = set("""
    amaranth apple asparagus avocado banana beetroot pepper gourd blueberry broccoli cabbage
    cantaloupe carrot cauliflower coconut corn cucumber eggplant fig garlic ginger grapefruit
    grapes jalapeno kiwi leek lemon lettuce lime mango melon mushroom nectarine okra onion
    orange papaya fruit peach pear peas pineapple plum pomegranate potato pumpkin radish
    raspberry satsuma satsumas soybean spinach strawberry tomato turnip watermelon zucchini
    meat fish pork beef chicken shrimp produce
    苹果 番茄 橙子 猕猴桃 彩椒 梨 胡萝卜 土豆 柠檬 香蕉 洋葱 辣椒 白萝卜 黄瓜 菠萝 大蒜 玉米
    芒果 石榴 茄子 包菜 红萝卜 生菜 生姜 牛油果 南瓜 苦瓜 丝瓜 西兰花 葡萄 桃子 豌豆 菠菜 西瓜
    西葫芦 青柠 花菜 草莓 红薯 大葱 蘑菇 芦笋 蓝莓 秋葵 椰子 甜瓜 西柚 油桃 百香果 李子 甜菜根
    木瓜 生鲜 鲜肉 猪肉 牛肉 鸡肉 鱼 虾
""".split())


def mixed_food_records(npz_path: Path) -> list[tuple[Path, int]]:
    if not npz_path.is_file():
        return []
    base = npz_path.parent
    manifest = base / "raw_food_train_manifest.json"
    by_path = {}
    if manifest.is_file():
        for row in json.loads(manifest.read_text(encoding="utf-8")):
            rel, label = (row["path"], row["label"]) if isinstance(row, dict) else row[:2]
            by_path[base / rel] = label
    with np.load(npz_path, allow_pickle=False) as data:
        paths = data["paths"].tolist()
        labels = data["labels"].tolist() if "labels" in data.files else [""] * len(paths)
    if len(paths) != len(labels):
        raise ValueError(f"{npz_path.name}: paths and labels are misaligned")
    records = []
    for rel, label in zip(paths, labels):
        p = base / rel
        classes = set()
        for hint in (label, by_path.get(p, ""), p.parent.name):
            key = re.sub(r"[-_]+", " ", str(hint).strip().lower())
            if _PACKAGED.search(key):
                classes.add(2)
            elif key and key.split()[-1] in _FRESH:
                classes.add(1)
        # Unknown or contradictory metadata cannot supply a reliable target.
        if len(classes) == 1 and p.is_file():
            records.append((p, classes.pop()))
    return records


def _phashes(bgr: np.ndarray) -> set[int]:
    """Full-frame 64-bit DCT pHash for all four rotations and their reflections."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA)
    hashes = set()
    for view in (small, small[:, ::-1]):
        for k in range(4):
            coeff = cv2.dct(np.rot90(view, k))[:8, :8].ravel()
            bits = coeff > np.median(coeff[1:])
            hashes.add(int.from_bytes(np.packbits(bits).tobytes(), "big"))
    return hashes


def _blind_manifests():
    return (
        OLD_SCRATCH / "blind_val_2636_hashes.npz",
        VR / "2026-12-20-user-photos/user_eval_manifest.json",
        VR / "2026-12-20-r12-expanded/fridge_produce_val.json",
        VR / "2026-12-21-r13-expanded/duts_matte_val.json",
        VR / "2026-12-21-r13-expanded/dis_matte_val.json",
        VR / "2026-12-21-r13-expanded/grocery_store_val.json",
        VR / "2026-12-21-r14-expanded/dut_omron_val.json",
        R14_SCRATCH / "grocery_store_val_clean.json",
    )


def _feedback_dirs(sources):
    # Restrict discovery to the known feedback locations and relocated copies of these splits.
    user_roots = {VR / "2026-12-20-user-photos"}
    scratch_roots = {R14_SCRATCH}
    user_roots.update(p.parent for p in sources if p.name == "user_eval_manifest.json")
    scratch_roots.update(p.parent for p in sources if p.name == "grocery_store_val_clean.json")
    for root in sorted(user_roots):
        yield root / "raw_jpg"
    for root in sorted(scratch_roots):
        for name in ("user_heic", "r13_heic", "r13_diag", "r14_inspect"):
            yield root / name
        yield root.parent / ".user_uploaded"
    yield Path.home() / "Desktop/nosh"


def _legacy_blind_hashes(path: Path):
    try:
        with np.load(path, allow_pickle=False) as data:
            sha, ph = data["sha256_hex"], data["phash"]
    except (OSError, KeyError, ValueError, TypeError, EOFError, BadZipFile) as exc:
        raise ValueError(f"Invalid legacy blind hash table ({type(exc).__name__})") from None
    if sha.shape != (2636,) or sha.dtype.kind not in "US":
        raise ValueError("Invalid legacy blind sha256_hex: expected 2636 hex strings")
    if ph.shape != (2636, 8) or ph.dtype != np.uint64:
        raise ValueError("Invalid legacy blind phash: expected uint64 (2636, 8)")
    digests = set()
    for i, value in enumerate(sha.tolist(), 1):
        if isinstance(value, bytes):
            value = value.decode("ascii", errors="replace")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", value):
            raise ValueError(f"Invalid legacy blind sha256_hex at row {i}")
        digests.add(bytes.fromhex(value))
    return digests, set(ph.ravel().tolist())


def _blind_error(category, row, exc):
    error = FileNotFoundError if isinstance(exc, FileNotFoundError) else ValueError
    return error(f"{category} row {row}: {type(exc).__name__}")


def _blind_photo_hashes(path: Path):
    if not path.is_file():
        raise FileNotFoundError
    photo = _read_photo(path)
    if photo is None and path.suffix.lower() in {".heic", ".heif"}:
        # Same offline fallback as the pantry prototypes. SHA-256 always covers the original file.
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "decoded.bmp"
            subprocess.run(["sips", "-s", "format", "bmp", str(path), "--out", str(target)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=True)
            if decoded := _read_photo(target):
                photo = path.read_bytes(), decoded[1]
    if photo is None:
        raise ValueError
    payload, bgr = photo
    return hashlib.sha256(payload).digest(), _phashes(bgr)


def _blind_hashes(sources, *, require_all_manifests: bool):
    """Shared by the cloud, device and scene trainers. Never expose private photo names."""
    digests, hashes = set(), set()
    photos = {}
    for source in sources:
        if source.suffix == ".npz":
            sha, ph = _legacy_blind_hashes(source)
            digests.update(sha)
            hashes.update(ph)
            continue
        try:
            rows = json.loads(source.read_text(encoding="utf-8"))
            if require_all_manifests and (not isinstance(rows, list) or not rows):
                raise ValueError("empty manifest")
        except (OSError, ValueError) as exc:
            raise _blind_error(source.stem, getattr(exc, "lineno", 0), exc) from None
        for i, row in enumerate(rows, 1):
            try:
                rel = row["path"] if isinstance(row, dict) else row[0]
                photos.setdefault((source.parent / rel).resolve(), (source.stem, i))
            except Exception as exc:
                raise _blind_error(source.stem, i, exc) from None
    extensions = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp", ".tiff"}
    found_feedback_dir = False
    for folder in _feedback_dirs(sources):
        i = 0
        try:
            if not folder.is_dir():
                continue
            found_feedback_dir = True
            for i, path in enumerate(sorted(folder.rglob("*")), 1):
                # Empty upload placeholders are optional. Manifest entries remain mandatory.
                if path.suffix.lower() in extensions and path.is_file() and path.stat().st_size:
                    photos.setdefault(path.resolve(), (folder.name, i))
        except Exception as exc:
            raise _blind_error(folder.name, i, exc) from None
    if require_all_manifests and not found_feedback_dir:
        raise FileNotFoundError("Missing all known real-photo feedback exclusion directories")

    def fingerprint(path):
        try:
            return _blind_photo_hashes(path)
        except Exception as exc:
            if require_all_manifests:
                raise _blind_error(*photos[path], exc) from None
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        for result in pool.map(fingerprint, photos):
            if result is not None:
                digest, ph = result
                digests.add(digest)
                hashes.update(ph)
    return digests, hashes


def _load_forbidden_blind_hashes(*, require_all_manifests: bool = True) -> tuple[set[bytes], list[defaultdict[int, list[int]]]]:
    """Load SHA-256 + 8-orientation pHash <= 6 exclusion table for ALL locked blind val & user photos."""
    sources = []
    for source in _blind_manifests():
        if source.is_file():
            sources.append(source)
        elif require_all_manifests:
            raise FileNotFoundError(f"Missing required blind-eval manifest: {source.name}")
    forbid_sha, hashes = _blind_hashes(sources, require_all_manifests=require_all_manifests)
    forbid_bands: list[defaultdict[int, list[int]]] = [defaultdict(list) for _ in range(7)]
    for h in hashes:
        for band, index in enumerate(forbid_bands):
            key = (h >> (9 * band)) & (0x3ff if band == 6 else 0x1ff)
            index[key].append(h)
    return forbid_sha, forbid_bands


def deduplicate_records(records: list[tuple[Path, int]]) -> list[tuple[Path, int]]:
    """Collapse connected duplicate groups, discarding blind-val collisions (pHash <= 6) and conflicting labels."""
    forbid_sha, forbid_bands = _load_forbidden_blind_hashes()
    parents = list(range(len(records)))

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    def hits_forbidden(digest: bytes, phs: set[int]) -> bool:
        if digest in forbid_sha:
            return True
        for h in phs:
            for band, index in enumerate(forbid_bands):
                key = (h >> (9 * band)) & (0x3ff if band == 6 else 0x1ff)
                for other in index.get(key, ()):
                    if (h ^ other).bit_count() <= 6:
                        return True
        return False

    valid = []
    blind_dropped = 0
    by_sha = {}
    # With <=6 bit differences at least one of seven disjoint bands must match.
    bands = [defaultdict(list) for _ in range(7)]
    for i, (path, _) in enumerate(records):
        photo = _read_photo(path)
        if photo is None:
            continue
        payload, bgr = photo
        digest = hashlib.sha256(payload).digest()
        phs = _phashes(bgr)
        if hits_forbidden(digest, phs):
            blind_dropped += 1
            continue
        valid.append(i)
        if digest in by_sha:
            parents[i] = root(by_sha[digest])
            continue
        by_sha[digest] = i
        for h in phs:
            for band, index in enumerate(bands):
                key = (h >> (9 * band)) & (0x3ff if band == 6 else 0x1ff)
                bucket = index[key]
                for other, j in bucket:
                    if (h ^ other).bit_count() <= 6:
                        parents[root(i)] = root(j)
                bucket.append((h, i))

    groups = defaultdict(list)
    for i in valid:
        groups[root(i)].append(records[i])
    kept = [group[0] for group in groups.values() if len({lbl for _, lbl in group}) == 1]
    print(f"[Scene Head] candidates={len(records)} unreadable={len(records) - len(valid) - blind_dropped} "
          f"blind_dropped={blind_dropped} duplicate_rows={len(valid) - len(groups)} conflicting_groups={len(groups) - len(kept)}", flush=True)
    return kept


def _extract_gaps_single(
    records: list[tuple[Path, int]],
    weights_path: Path,
    *,
    strict_wasm: bool = False,
    total_count: int | None = None,
    progress: list | None = None,
) -> tuple[list[tuple[Path, int]], np.ndarray]:
    cmd = [
        "node", "-e", NODE_WASM_WORKER,
        str(weights_path.resolve()), str(DEFAULT_WASM.resolve()),
        str(DEFAULT_KERNELS_JS.resolve()), str(DEFAULT_FOODNET_JS.resolve()),
    ]
    if strict_wasm:
        cmd.append("--strict-wasm")
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    sent = []
    feed_errors = []

    def feed():
        try:
            for record in records:
                rgb = load_crop_rgb160(record[0])
                if rgb is None:
                    continue
                rgba = np.empty((160, 160, 4), dtype=np.uint8)
                rgba[:, :, :3] = rgb
                rgba[:, :, 3] = 255
                proc.stdin.write(rgba.tobytes())
                sent.append(record)
            proc.stdin.flush()
        except Exception as exc:
            feed_errors.append(exc)
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    t = threading.Thread(target=feed, daemon=True)
    t.start()
    feats = np.empty((len(records), 1024), dtype=np.float32)
    nbytes = 1024 * 4
    received = 0
    step = 5000 if (total_count or len(records)) >= 10000 else 1000
    for i in range(len(records)):
        raw = proc.stdout.read(nbytes)
        if len(raw) != nbytes:
            break
        feats[i] = np.frombuffer(raw, dtype="<f4")
        received += 1
        if progress is not None:
            lock, counter = progress
            with lock:
                counter[0] += 1
                done = counter[0]
            if done % step == 0 or done == total_count:
                print(f"  [scene:wasm] {done}/{total_count}", flush=True)
        elif (i + 1) % step == 0 or i + 1 == len(records):
            print(f"  [scene:wasm] {i + 1}/{len(records)}", flush=True)
    t.join()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"WASM worker exited {proc.returncode}: {proc.stderr.read().decode()}")
    if feed_errors:
        raise RuntimeError("Failed to feed WASM worker") from feed_errors[0]
    if received != len(sent):
        raise RuntimeError(f"WASM worker EOF at {received}/{len(sent)}")
    return sent, feats[:received]


def extract_gaps(records: list[tuple[Path, int]], weights_path: Path, *, strict_wasm: bool = False) -> np.ndarray:
    """Keep records aligned with returned rows if a file became unreadable since validation."""
    n = len(records)
    if n == 0:
        return np.empty((0, 1024), dtype=np.float32)
    workers = 1 if n < 1000 else max(1, min(6, (os.cpu_count() or 2) - 2))
    if workers == 1:
        sent, feats = _extract_gaps_single(records, weights_path, strict_wasm=strict_wasm)
        records[:] = sent
        return feats
    chunk_size = (n + workers - 1) // workers
    chunks = [records[i:i + chunk_size] for i in range(0, n, chunk_size)]
    progress = [threading.Lock(), [0]]
    print(f"  [scene:wasm] launching {len(chunks)} parallel Node WASM workers for {n} images...", flush=True)
    with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
        results = list(pool.map(
            lambda chunk: _extract_gaps_single(
                chunk, weights_path, strict_wasm=strict_wasm, total_count=n, progress=progress,
            ),
            chunks,
        ))
    sent = [rec for s, _ in results for rec in s]
    parts = [f for _, f in results if len(f)]
    records[:] = sent
    return np.concatenate(parts, axis=0) if parts else np.empty((0, 1024), dtype=np.float32)


def split_scene_indices(y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each row represents one independent group after global deduplication."""
    rng = np.random.default_rng(2026)
    train, val = [], []
    for c in range(len(SCENE_NAMES)):
        indices = rng.permutation(np.flatnonzero(y == c))
        split = int(len(indices) * 0.85)
        train.extend(indices[:split])
        val.extend(indices[split:])
    return rng.permutation(train), rng.permutation(val)


def fit_softmax_head(X: np.ndarray, y: np.ndarray, num_classes: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """L2-regularized multinomial logistic regression with Adam on L2-normalized GAP features."""
    import torch
    import torch.nn.functional as F

    # L2-normalize GAP vectors so INT8 quantization scale stays tight and stable.
    norms = np.maximum(np.linalg.norm(X, axis=1, keepdims=True), 1e-8)
    Xn = (X / norms).astype(np.float32)

    tr_idx, va_idx = split_scene_indices(y)

    x_tr = torch.from_numpy(Xn[tr_idx])
    y_tr = torch.from_numpy(y[tr_idx]).long()
    x_va = torch.from_numpy(Xn[va_idx])
    y_va = torch.from_numpy(y[va_idx]).long()

    # Slightly upweight nonfood (class 3) to maximize false-food rejection without hurting dish recall.
    cls_w = torch.tensor([1.0, 1.0, 1.0, 1.25], dtype=torch.float32)
    W = torch.zeros((num_classes, 1024), requires_grad=True)
    b = torch.zeros((num_classes,), requires_grad=True)
    opt = torch.optim.AdamW([{"params": [W], "weight_decay": 1.5e-2}, {"params": [b], "weight_decay": 0.0}], lr=0.08)

    best_acc = -1.0
    best_wb = None
    for ep in range(240):
        opt.zero_grad()
        logits = x_tr @ W.T + b
        loss = F.cross_entropy(logits, y_tr, weight=cls_w, label_smoothing=0.03)
        loss.backward()
        opt.step()
        if (ep + 1) % 20 == 0:
            with torch.no_grad():
                v_logits = x_va @ W.T + b
                acc = float((v_logits.argmax(dim=1) == y_va).float().mean().item())
                if acc >= best_acc:
                    best_acc = acc
                    best_wb = (W.detach().numpy().copy(), b.detach().numpy().copy())
    assert best_wb is not None
    w_np, b_np = best_wb
    # Quantize per-row INT8 and evaluate exact INT8 dequantized validation metrics
    scales = np.maximum(np.abs(w_np).max(axis=1) / 127.0, 1e-8).astype("<f4")
    w_q = np.clip(np.rint(w_np / scales[:, None]), -127, 127).astype(np.int8)
    b_f = b_np.astype("<f4")
    q_logits = (Xn[va_idx] @ w_q.astype(np.float32).T) * scales[None, :] + b_f[None, :]
    q_probs = np.exp(q_logits - q_logits.max(axis=1, keepdims=True))
    q_probs /= q_probs.sum(axis=1, keepdims=True)
    q_pred = q_probs.argmax(axis=1)
    print(f"[Scene Head INT8 Val] overall_acc={(q_pred == y[va_idx]).mean()*100:.2f}% (n={len(va_idx)})", flush=True)
    for c, nm in enumerate(SCENE_NAMES):
        m = y[va_idx] == c
        if m.any():
            rec = (q_pred[m] == c).mean() * 100
            nf_p = q_probs[m, 3]
            print(f"  {nm:8s} (n={int(m.sum()):3d}): recall={rec:5.1f}% | p_nonfood q50={np.quantile(nf_p,0.5):.3f} q90={np.quantile(nf_p,0.9):.3f} q95={np.quantile(nf_p,0.95):.3f}", flush=True)
    return w_q, scales, b_f


def _validate_counts(records: list[tuple[Path, int]]) -> dict[str, int]:
    totals = Counter(c for _, c in records)
    counts = {name: totals[c] for c, name in enumerate(SCENE_NAMES)}
    if min(counts.values()) < MIN_PER_CLASS:
        raise ValueError(f"Need at least {MIN_PER_CLASS} independent readable photos per scene class, got {counts}")
    return counts


def prepare_scene_records(per_class: int) -> list[tuple[Path, int]]:
    if per_class < MIN_PER_CLASS:
        raise ValueError(f"--per-class must be at least {MIN_PER_CLASS}")
    rng = random.Random(2026)
    # Leave room for unreadable files and duplicates before applying the final cap.
    n = per_class + per_class // 10
    # Strictly internal training pools only (zero overlap with blind val or real user photos!)
    dish_paths = (
        sample_manifest(VR / "2026-12-18/round10-all-train.json", int(n * 0.40), rng)
        + sample_manifest(VR / "2026-12-18/round10-open-clip-20k.json", int(n * 0.20), rng)
        + sample_npz(VR / "2026-12-21-r14-expanded/r14_chinese_dishes_clip512.npz", int(n * 0.12), rng)
        + sample_npz(VR / "2026-12-21-r14-expanded/r14_food101_clip512.npz", int(n * 0.13), rng)
        + sample_npz(VR / "2026-12-25-r16-expanded/r16_unfamiliar_dishes_clip512.npz", int(n * 0.15), rng)
    )
    mixed = (
        mixed_food_records(VR / "2026-12-20-r12-expanded/r12_raw_food_clip512.npz")
        + mixed_food_records(VR / "2026-12-21-r13-expanded/r13_grocery_clip512.npz")
    )
    rng.shuffle(mixed)
    produce_paths = [p for p, c in mixed if c == 1][:int(n * 0.45)]
    produce_paths += sample_npz(VR / "2026-12-24-r15-expanded/r15_produce_clip512.npz", int(n * 0.55), rng)
    # The packaged subsets share many source images across releases.
    grocery_paths = [p for p, c in mixed if c == 2][:2 * per_class]
    nonfood_paths = (
        sample_npz(OLD_SCRATCH / "nonfood_neg_512.npz", int(n * 0.34), rng)
        + sample_npz(VR / "2026-12-21-r13-expanded/r13_duts_objects_clip512.npz", int(n * 0.16), rng)
        + sample_npz(VR / "2026-12-21-r14-expanded/r14_objects_clip512.npz", int(n * 0.18), rng)
        + sample_npz(VR / "2026-12-24-r15-expanded/r15_hd_objects_clip512.npz", int(n * 0.16), rng)
        + sample_npz(VR / "2026-12-25-r16-expanded/r16_hd_objects_clip512.npz", int(n * 0.16), rng)
    )

    candidates = (
        [(p, 0) for p in dish_paths]
        + [(p, 1) for p in produce_paths]
        + [(p, 2) for p in grocery_paths]
        + [(p, 3) for p in nonfood_paths]
    )
    unique = deduplicate_records(candidates)
    rng.shuffle(unique)
    records = []
    for c in range(len(SCENE_NAMES)):
        records.extend([row for row in unique if row[1] == c][:per_class])
    counts = _validate_counts(records)
    print(f"[Scene Head] Validated {len(records)} train-only photos: {counts}", flush=True)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", type=Path, default=DEFAULT_WEIGHTS)
    parser.add_argument("--per-class", type=int, default=1400)
    args = parser.parse_args()

    records = prepare_scene_records(args.per_class)
    X = extract_gaps(records, args.weights)
    _validate_counts(records)
    y = np.array([lbl for _, lbl in records], dtype=np.int64)
    w_q, scales, b_f = fit_softmax_head(X, y, num_classes=4)

    prefix, payload = parse_weights_js(args.weights)
    old_size = args.weights.stat().st_size
    payload["scene"] = {
        "names": SCENE_NAMES,
        "w": base64.b64encode(np.ascontiguousarray(w_q, dtype=np.int8).tobytes()).decode("ascii"),
        "s": base64.b64encode(np.ascontiguousarray(scales, dtype="<f4").tobytes()).decode("ascii"),
        "b": base64.b64encode(np.ascontiguousarray(b_f, dtype="<f4").tobytes()).decode("ascii"),
    }
    tmp = args.weights.with_suffix(".js.tmp")
    tmp.write_text(prefix + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    tmp.replace(args.weights)
    new_size = args.weights.stat().st_size
    print(f"[Injected scene] {args.weights}: {old_size:,} B -> {new_size:,} B (+{new_size - old_size:,} B)", flush=True)


if __name__ == "__main__":
    main()
