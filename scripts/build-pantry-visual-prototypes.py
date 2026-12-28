#!/usr/bin/env python3
"""Build MobileCLIP2-S0 pantry prototypes from locked, deduplicated training pools.

Run with backend/.venv/bin/python. --check validates without publishing artifacts.
--inject-device additionally projects the installed DeviceFoodNet GAPs through the
installed vocab adapter. No image names or paths are stored in either artifact.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

# Share the scene head's exact 8-way pHash, device image preprocessing and GAP worker.
_spec = importlib.util.spec_from_file_location("foodnet_scene", Path(__file__).with_name("fit-foodnet-scene.py"))
scene = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scene)

DATA = scene.ROOT / "backend/app/data"
VOCAB = scene.ROOT / "miniprogram/dishvocab/vocab-weights.js"
R12 = scene.VR / "2026-12-20-r12-expanded"
R13 = scene.VR / "2026-12-21-r13-expanded"
R14 = scene.VR / "2026-12-21-r14-expanded"
R17 = scene.VR / "2026-12-26-r17-expanded"
R18 = scene.VR / "2026-12-27-r18-expanded"
USER_PHOTOS = scene.VR / "2026-12-20-user-photos"
R14_SCRATCH = scene.OLD_SCRATCH.parents[1] / "7c745088-bcf2-459c-b7f5-ad60169aa1f5/scratch"
LOCKS = (
    R12 / "fridge_produce_val.json", R13 / "grocery_store_val.json",
    R14_SCRATCH / "grocery_store_val_clean.json", R13 / "duts_matte_val.json",
    R13 / "dis_matte_val.json", R14 / "dut_omron_val.json", USER_PHOTOS / "user_eval_manifest.json",
)
PHOTO_DIRS = (
    USER_PHOTOS / "raw_jpg", R14_SCRATCH / "user_heic", R14_SCRATCH / "r13_heic",
    R14_SCRATCH / "r13_diag", R14_SCRATCH / "r14_inspect", R14_SCRATCH.parent / ".user_uploaded",
    Path.home() / "Desktop/nosh",
)
MIN_COUNT = 8
# Only whole class names. Never infer from substrings, neighboring classes or image similarity.
TRANSLATIONS = {
    "apple": "苹果", "asparagus": "芦笋", "avocado": "牛油果", "banana": "香蕉",
    "bell pepper": "彩椒", "bitter gourd": "苦瓜", "bitter melon": "苦瓜", "blueberry": "蓝莓",
    "broccoli": "西兰花", "cabbage": "包菜", "cantaloupe": "哈密瓜", "carrot": "胡萝卜",
    "cauliflower": "花菜", "chili pepper": "辣椒", "coconut": "椰子", "corn": "玉米",
    "cucumber": "黄瓜", "dragon fruit": "火龙果", "eggplant": "茄子", "fig": "无花果",
    "garlic": "大蒜", "ginger": "生姜", "grapes": "葡萄", "kiwi": "猕猴桃",
    "lemon": "柠檬", "lettuce": "生菜", "lime": "青柠", "mango": "芒果", "melon": "甜瓜",
    "milk": "牛奶", "muskmelon": "甜瓜", "nectarine": "油桃", "oat milk": "燕麦奶",
    "okra": "秋葵", "onion": "洋葱",
    "orange": "橙子", "papaya": "木瓜", "passion fruit": "百香果", "peach": "桃子", "pear": "梨",
    "peas": "豌豆", "pineapple": "菠萝", "plum": "李子", "pomegranate": "石榴", "potato": "土豆",
    "pumpkin": "南瓜", "red grapefruit": "西柚", "grapefruit": "西柚", "satsuma": "橘子",
    "satsumas": "橘子", "soy milk": "豆浆", "soybean": "黄豆", "spinach": "菠菜",
    "sponge gourd": "丝瓜", "ridge gourd": "丝瓜", "strawberry": "草莓", "sweet potato": "红薯",
    "tomato": "番茄", "watermelon": "西瓜", "yoghurt": "酸奶", "yogurt": "酸奶",
    "natural yogurt": "酸奶", "zucchini": "西葫芦",
    "beetroot": "甜菜根", "radish": "白萝卜", "white radish": "白萝卜", "raddish": "白萝卜",
    "turnip": "白萝卜", "daikon": "白萝卜", "jalapeno": "辣椒", "jalapeño": "辣椒",
    "chilli pepper": "辣椒", "chilli": "辣椒", "chili": "辣椒", "green chilli": "辣椒",
    "sweetcorn": "玉米", "sweet corn": "玉米", "bellpepper": "彩椒", "capsicum": "彩椒",
    "green bell pepper": "青椒", "green pepper": "青椒", "red bell pepper": "彩椒",
    "yellow bell pepper": "彩椒", "soy beans": "黄豆", "soybeans": "黄豆", "soy bean": "黄豆",
    "dragonfruit": "火龙果", "egg plant": "茄子", "aubergine": "茄子", "brinjal": "茄子",
    "green beans": "豆角", "green bean": "豆角", "string beans": "豆角", "snow peas": "荷兰豆",
    "spring onion": "小葱", "spring onions": "小葱", "scallion": "小葱", "scallions": "小葱",
    "green onion": "小葱", "celery": "芹菜", "mushroom": "蘑菇", "mushrooms": "蘑菇",
    "shiitake": "香菇", "enoki mushroom": "金针菇", "oyster mushroom": "平菇",
    "cherry": "樱桃", "cherries": "樱桃", "grape": "葡萄", "green grapes": "青提",
    "kiwifruit": "猕猴桃", "kiwi fruit": "猕猴桃", "passionfruit": "百香果",
    "persimmon": "柿子", "durian": "榴莲", "mangosteen": "山竹", "kumquat": "金桔",
    "mandarin": "橘子", "tangerine": "橘子", "pomelo": "柚子", "blueberries": "蓝莓",
    "chinese cabbage": "大白菜", "napa cabbage": "大白菜", "red cabbage": "紫甘蓝",
    "purple cabbage": "紫甘蓝", "coriander": "香菜", "cilantro": "香菜", "edamame": "毛豆",
    "bean sprouts": "豆芽", "lotus root": "莲藕", "bamboo shoot": "竹笋", "winter melon": "冬瓜",
    "taro": "芋头", "taro roots": "芋头", "chinese yam": "山药", "yam": "山药",
    "wax gourd": "冬瓜", "brown cap mushroom": "口蘑",
    "豆乳酸奶": "酸奶", "燕麦酸奶": "酸奶", "酸奶油": "淡奶油",
    "sweetpotato": "红薯", "courgette": "西葫芦",
    "lady finger": "秋葵", "ladyfinger": "秋葵", "peanuts": "花生", "chestnut": "板栗",
}


def _rows(path):
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"Empty or invalid manifest: {path.name}")
    for row in rows:
        rel, label = (row["path"], row.get("label")) if isinstance(row, dict) else row[:2]
        yield (path.parent / rel).resolve(), label


def _label(value, *, filename=False):
    # R17/R18 labels contain source filenames, e.g. bitter_gourd_012.jpg, or
    # are empty for unlabeled LVIS images. Never use the hashed training path.
    key = str(value).strip().casefold()
    if filename:
        source = Path(key)
        key = re.sub(r"[ _-]*\d+$", "", source.stem)
        if source.parent.name and key and _label(source.parent.name) != _label(key):
            return ""  # Do not resolve contradictory source-class hints by guessing.
        key = key or source.parent.name
    key = re.sub(r"[\s_-]+", " ", key).strip()
    return TRANSLATIONS.get(key, key)


def training_rows(catalog):
    manifest = {}
    for p, label in _rows(R12 / "raw_food_train_manifest.json"):
        if manifest.setdefault(p, label) != label:
            raise ValueError("Conflicting R12 training manifest labels")
    pools = [
        (R12 / "r12_raw_food_clip512.npz", ("raw_food_train",)),
        (R13 / "r13_grocery_clip512.npz", ("grocery_store_train",)),
    ]
    for root, version in ((R17, "r17"), (R18, "r18")):
        optional = root / f"{version}_produce_clip512.npz"
        if optional.is_file():
            pools.append((optional, (f"produce_{version}", f"lvis_produce_{version}")))
    indices = {name: i for i, name in enumerate(catalog)}
    records, vectors = [], []
    for pool, folders in pools:
        filename = pool.parent in (R17, R18)
        with np.load(pool, allow_pickle=False) as data:
            paths, x = data["paths"].astype(str).tolist(), data["clip512"].astype(np.float32)
            labels = data["labels"].astype(str).tolist() if "labels" in data else None
            if filename and "filename" in data:
                hints = data["filename"].astype(str).tolist()
                if labels is None:
                    labels = hints
                else:
                    labels = [a or b if not a or not b or _label(a, filename=True) == _label(b, filename=True)
                              else "" for a, b in zip(labels, hints, strict=True)]
        if x.shape != (len(paths), 512) or not np.isfinite(x).all():
            raise ValueError(f"Invalid features: {pool.name}")
        if labels is None and pool.parent != R12:
            raise ValueError(f"Missing labels: {pool.name}")
        before = len(records)
        for rel, supplied, vector in zip(paths, labels if labels is not None else [None] * len(paths), x, strict=True):
            path = (pool.parent / rel).resolve()
            if not any(path.is_relative_to(pool.parent / d) for d in folders):
                raise ValueError(f"Path outside training split: {pool.name}")
            if pool.parent == R12:
                if path not in manifest or (supplied is not None and supplied != manifest[path]):
                    raise ValueError("R12 manifest and embedding labels do not agree")
                supplied = manifest[path]
            label = _label(supplied, filename=filename)
            if label in indices:
                records.append((path, indices[label]))
                vectors.append(vector)
        print(f"{pool.name}: mapped={len(records) - before}/{len(paths)}", flush=True)
    return records, np.asarray(vectors, dtype=np.float32)


def _fingerprint(path):
    photo = scene._read_photo(path)
    if photo is None and path.suffix.lower() in {".heic", ".heif"}:
        # macOS system decoder, offline. Hash original bytes, not the conversion.
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "decoded.bmp"
            try:
                result = subprocess.run(["sips", "-s", "format", "bmp", str(path), "--out", str(target)],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            except (subprocess.TimeoutExpired, OSError):
                raise ValueError("Cannot decode a locked HEIC photo") from None
            if result.returncode == 0 and (decoded := scene._read_photo(target)):
                photo = path.read_bytes(), decoded[1]
    if photo is None:
        raise ValueError("Unreadable locked or training image")
    payload, bgr = photo
    return hashlib.sha256(payload).digest(), scene._phashes(bgr)


def _locked_fingerprints():
    with np.load(scene.OLD_SCRATCH / "blind_val_2636_hashes.npz", allow_pickle=False) as data:
        sha, ph = data["sha256_hex"], data["phash"]
        if sha.shape != (2636,) or ph.shape != (2636, 8) or ph.dtype != np.uint64:
            raise ValueError("Incomplete legacy blind hash table")
        for digest, hashes in zip(sha, ph, strict=True):
            yield bytes.fromhex(str(digest)), set(hashes.tolist())
    paths = {p for manifest in LOCKS for p, _ in _rows(manifest)}
    for folder in PHOTO_DIRS:
        # Upload folders can contain zero-byte placeholders with no image data.
        # Manifest entries always go through _fingerprint, including empty files.
        photos = {p.resolve() for p in folder.rglob("*") if p.is_file() and p.stat().st_size
                  and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp", ".tiff"}}
        if not photos:
            raise ValueError("Missing or empty real-photo exclusion directory")
        paths.update(photos)
    for path in sorted(paths):
        yield _fingerprint(path)


def deduplicate(records):
    """Connect all duplicates before filtering. Group 0 taints even transitive blind matches."""
    parents = list(range(len(records) + 1))
    by_sha = {}
    bands = [defaultdict(list) for _ in range(7)]

    def root(i):
        while i != parents[i]:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    def add(i, digest, hashes):
        if len(digest) != 32 or not hashes:
            raise ValueError("Invalid image fingerprint")
        if digest in by_sha:
            parents[i] = root(by_sha[digest])
            return
        by_sha[digest] = i
        for h in hashes:
            # At <=6 differing bits, at least one of the seven bands matches exactly.
            for k, index in enumerate(bands):
                bucket = index[(h >> (9 * k)) & (0x3ff if k == 6 else 0x1ff)]
                if i:
                    for other, j in bucket:
                        if (h ^ other).bit_count() <= 6:
                            a, b = root(i), root(j)
                            parents[max(a, b)] = min(a, b)
                bucket.append((h, i))

    for digest, hashes in _locked_fingerprints():
        add(0, digest, hashes)
    print(f"Locked SHA-256 digests={len(by_sha)}", flush=True)
    for i, (path, _) in enumerate(records, 1):
        add(i, *_fingerprint(path))
    groups = defaultdict(list)
    for i in range(len(records)):
        groups[root(i + 1)].append(i)
    blocked = len(groups.pop(0, []))
    keep = [g[0] for g in groups.values() if len({records[i][1] for i in g}) == 1]
    print(f"blind={blocked} conflicts={len(groups)-len(keep)} retained={len(keep)}/{len(records)}", flush=True)
    return keep


def _unit(x):
    norms = np.linalg.norm(x, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or np.any(norms < 1e-6):
        raise ValueError("Invalid feature norm")
    return x / norms


def prototypes(catalog, records, vectors):
    if vectors.shape != (len(records), 512) or not records:
        raise ValueError("Empty or misaligned training pool")
    x = _unit(vectors.astype(np.float32, copy=False))
    labels = np.array([i for _, i in records])
    counts = np.bincount(labels, minlength=len(catalog))
    indices = np.flatnonzero(counts >= MIN_COUNT)
    if not len(indices):
        raise ValueError("No class has eight independent samples")
    means = np.stack([x[labels == i].mean(axis=0) for i in indices])
    return dict(names=np.asarray(catalog)[indices], indices=indices.astype(np.int32),
                vectors=_unit(means), global_center=x[counts[labels] >= MIN_COUNT].mean(axis=0),
                counts=counts[indices].astype(np.int32), version=np.int32(1))


PROJECT = """
const fs = require('node:fs')
global.wx = {base64ToArrayBuffer: s => Uint8Array.from(Buffer.from(s, 'base64')).buffer}
global.WXWebAssembly = {instantiate: () => WebAssembly.instantiate(fs.readFileSync('./utils/vision-kernels.wasm'))}
const kernels = require('./utils/vision-kernels')
;(async () => {
  await kernels.warmup()
  const voc = require('./dishvocab/vocab').load()
  const buf = fs.readFileSync(0)
  if (buf.length % 4096) throw Error('truncated GAP')
  const out = new Float32Array(buf.length / 8)
  for (let i = 0; i < buf.length; i += 4096) {
    const vec = kernels.vocabProject512(new Float32Array(buf.buffer, buf.byteOffset+i, 1024), voc)
    if (vec?.length !== 512) throw Error('missing v3 vocabulary adapter')
    out.set(vec, i / 8)
  }
  process.stdout.write(Buffer.from(out.buffer))
})().catch(e => { console.error(e.message); process.exitCode = 1 })
"""


def device_payload(catalog, records):
    prefix, vocab = scene.parse_weights_js(VOCAB)
    if vocab.get("pNames") != catalog or vocab.get("dim") != 512:
        raise ValueError("Device pantry index mismatch")
    records = records.copy()
    gaps = scene.extract_gaps(records, scene.DEFAULT_WEIGHTS)
    projected = subprocess.run(["node", "-e", PROJECT], cwd=scene.ROOT / "miniprogram",
                               input=gaps.astype("<f4", copy=False).tobytes(), stdout=subprocess.PIPE, check=True)
    bank = prototypes(catalog, records, np.frombuffer(projected.stdout, dtype="<f4").reshape(-1, 512))

    def encode(arr):
        return base64.b64encode(arr.tobytes()).decode("ascii")

    def serialize(data):
        return (prefix + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode()

    for key in ("pVisIdx", "pVisW", "pVisS", "pVisCenter"):
        vocab.pop(key, None)
    base = len(serialize(vocab))
    other = sum(p.stat().st_size for p in VOCAB.parent.rglob("*") if p.is_file() and p != VOCAB)
    order = np.argsort(-bank["counts"], kind="stable")
    for n in range(len(order), 0, -1):
        rows = np.sort(order[:n])
        # The JS reader centers the query and directly dots the INT8 rows.
        vectors = _unit(bank["vectors"][rows] - bank["global_center"])
        scales = np.abs(vectors).max(axis=1) / 127
        vocab.update(pVisIdx=bank["indices"][rows].tolist(),
                     pVisW=encode(np.rint(vectors / scales[:, None]).astype(np.int8)),
                     pVisS=encode(scales.astype("<f4")), pVisCenter=encode(bank["global_center"].astype("<f4")))
        payload = serialize(vocab)
        if len(payload) - base <= 115_000 and other + len(payload) < 2_097_152:
            print(f"Device classes={n} extra_bytes={len(payload)-base} package_bytes={other+len(payload)}")
            return payload
    raise ValueError("Device prototype budget exceeded")


def _publish(path, payload):
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        staged = Path(folder) / path.name
        staged.write_bytes(payload)
        staged.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inject-device", action="store_true")
    parser.add_argument("--check", action="store_true", help="Run the build without writing either artifact")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    with np.load(DATA / "ingredient_embeddings.npz", allow_pickle=False) as data:
        catalog = data["names"].tolist()
        if len(catalog) != 330 or len(set(catalog)) != 330 or data["embeddings"].shape != (330, 512):
            raise ValueError("Unexpected pantry catalog")
    records, x = training_rows(catalog)
    keep = deduplicate(records)
    records = [records[i] for i in keep]
    bank = prototypes(catalog, records, x[keep])
    output = io.BytesIO()
    np.savez_compressed(output, **bank)
    print(f"Cloud classes={len(bank['names'])} samples={bank['counts'].sum()} bytes={output.tell()}", flush=True)
    if args.inject_device:
        original = VOCAB.read_bytes(), scene.DEFAULT_WEIGHTS.read_bytes()
    device = device_payload(catalog, records) if args.inject_device else None
    if args.inject_device and original != (VOCAB.read_bytes(), scene.DEFAULT_WEIGHTS.read_bytes()):
        raise RuntimeError("Device weights changed during extraction. Rebuild with a matching pair.")
    if not args.check:
        _publish(DATA / "pantry_visual_prototypes.npz", output.getvalue())
        if device is not None:
            _publish(VOCAB, device)


if __name__ == "__main__":
    main()
