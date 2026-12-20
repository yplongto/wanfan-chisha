#!/usr/bin/env python3
"""Build a leakage-safe, balanced Food-101 photo cache for CLIP distillation.

The script reads local Food-101 parquet shards, excludes the blind classes by
default, removes exact and perceptual duplicates found in existing data, and
writes JPEGs plus a small ``[[relative_path, food101_name], ...]`` manifest.
Feature extraction is deliberately optional because it requires the local
MobileCLIP ONNX model and can be expensive.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import io
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Iterator

# These are loaded after argument parsing so ``--help`` remains usable in a
# minimal Python environment.  They are part of the runtime dependency set for
# actual sampling or feature extraction.
cv2 = None
np = None
Image = None


FOOD101_NAMES = (
    "apple_pie", "baby_back_ribs", "baklava", "beef_carpaccio", "beef_tartare",
    "beet_salad", "beignets", "bibimbap", "bread_pudding", "breakfast_burrito",
    "bruschetta", "caesar_salad", "cannoli", "caprese_salad", "carrot_cake",
    "ceviche", "cheesecake", "cheese_plate", "chicken_curry", "chicken_quesadilla",
    "chicken_wings", "chocolate_cake", "chocolate_mousse", "churros", "clam_chowder",
    "club_sandwich", "crab_cakes", "creme_brulee", "croque_madame", "cup_cakes",
    "deviled_eggs", "donuts", "dumplings", "edamame", "eggs_benedict", "escargots",
    "falafel", "filet_mignon", "fish_and_chips", "foie_gras", "french_fries",
    "french_onion_soup", "french_toast", "fried_calamari", "fried_rice", "frozen_yogurt",
    "garlic_bread", "gnocchi", "greek_salad", "grilled_cheese_sandwich", "grilled_salmon",
    "guacamole", "gyoza", "hamburger", "hot_and_sour_soup", "hot_dog", "huevos_rancheros",
    "hummus", "ice_cream", "lasagna", "lobster_bisque", "lobster_roll_sandwich",
    "macaroni_and_cheese", "macarons", "miso_soup", "mussels", "nachos", "omelette",
    "onion_rings", "oysters", "pad_thai", "paella", "pancakes", "panna_cotta",
    "peking_duck", "pho", "pizza", "pork_chop", "poutine", "prime_rib",
    "pulled_pork_sandwich", "ramen", "ravioli", "red_velvet_cake", "risotto", "samosa",
    "sashimi", "scallops", "seaweed_salad", "shrimp_and_grits", "spaghetti_bolognese",
    "spaghetti_carbonara", "spring_rolls", "steak", "strawberry_shortcake", "sushi",
    "tacos", "takoyaki", "tiramisu", "tuna_tartare", "waffles",
)

# This intentionally contains all 21 names in the supplied blind-class list.
DEFAULT_EXCLUDE = (
    "ramen", "tiramisu", "cheesecake", "waffles", "steak", "hamburger", "sashimi",
    "takoyaki", "macarons", "donuts", "greek_salad", "caesar_salad", "pho", "pad_thai",
    "club_sandwich", "grilled_salmon", "spring_rolls", "hot_dog", "pancakes", "onion_rings",
    "french_onion_soup",
)

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


def _load_image_dependencies() -> None:
    global Image, cv2, np
    if Image is not None and cv2 is not None and np is not None:
        return
    try:
        import cv2 as cv2_module
        import numpy as numpy_module
        from PIL import Image as image_module
    except ImportError as exc:
        raise RuntimeError("sampling requires numpy, cv2, and Pillow") from exc
    cv2 = cv2_module
    np = numpy_module
    Image = image_module


def _split_exclusions(values: list[str] | None) -> set[str]:
    if not values:
        return set(DEFAULT_EXCLUDE)
    result: set[str] = set()
    for value in values:
        result.update(part.strip().lower() for part in value.split(",") if part.strip())
    return result


def _decode_image(payload: bytes) -> Image.Image:
    with Image.open(io.BytesIO(payload)) as image:
        image.load()
        return image.convert("RGB")


def _valid_photo(image: Image.Image) -> bool:
    width, height = image.size
    if min(width, height) < 120:
        return False
    return max(width / height, height / width) <= 3.0


def _orientations(image: Image.Image) -> Iterator[Image.Image]:
    transpose = getattr(Image, "Transpose", Image)
    yield image
    yield image.transpose(transpose.ROTATE_90)
    yield image.transpose(transpose.ROTATE_180)
    yield image.transpose(transpose.ROTATE_270)
    yield image.transpose(transpose.FLIP_LEFT_RIGHT)
    yield image.transpose(transpose.FLIP_TOP_BOTTOM)
    yield image.transpose(transpose.TRANSPOSE)
    yield image.transpose(transpose.TRANSVERSE)


def _dhash(image: Image.Image) -> int:
    gray = np.asarray(image.convert("L"), dtype=np.uint8)
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    bits = small[:, 1:] > small[:, :-1]
    return int.from_bytes(np.packbits(bits.reshape(-1), bitorder="big").tobytes(), "big")


def _phash(image: Image.Image) -> int:
    gray = np.asarray(image.convert("L"), dtype=np.float32)
    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA)
    coeff = cv2.dct(small)[:8, :8].reshape(-1)
    median = float(np.median(coeff[1:]))
    bits = coeff > median
    return int.from_bytes(np.packbits(bits, bitorder="big").tobytes(), "big")


def _hashes(payload: bytes, image: Image.Image) -> tuple[bytes, list[int], list[int]]:
    dhashes: list[int] = []
    phashes: list[int] = []
    for oriented in _orientations(image):
        dhashes.append(_dhash(oriented))
        phashes.append(_phash(oriented))
    return hashlib.sha256(payload).digest(), dhashes, phashes


def _hamming(left: int, right: int) -> int:
    distance = left ^ right
    bit_count = getattr(distance, "bit_count", None)
    return bit_count() if bit_count is not None else bin(distance).count("1")


class _HammingTable:
    """Vectorized 64-bit Hamming-distance index using NumPy bitwise_count."""

    def __init__(self, initial_capacity: int = 4096) -> None:
        self._buf = np.empty(initial_capacity, dtype=np.uint64)
        self._size = 0

    def add_many(self, values: Iterable[int]) -> None:
        vals = list(values)
        if not vals:
            return
        need = self._size + len(vals)
        if need > len(self._buf):
            new_cap = max(need, len(self._buf) * 2)
            grown = np.empty(new_cap, dtype=np.uint64)
            if self._size:
                grown[:self._size] = self._buf[:self._size]
            self._buf = grown
        self._buf[self._size:need] = np.asarray(vals, dtype=np.uint64)
        self._size = need

    def any_within_any(self, queries: Iterable[int], limit: int) -> bool:
        if self._size == 0:
            return False
        q = np.asarray(list(queries), dtype=np.uint64)
        if q.size == 0:
            return False
        view = self._buf[:self._size]
        if q.size == 1:
            return bool(np.any(np.bitwise_count(view ^ q[0]) <= limit))
        return bool(np.any(np.bitwise_count(view[:, None] ^ q[None, :]) <= limit))


class _HashIndex:
    def __init__(self, *, store_all_orientations: bool = False) -> None:
        self.sha256: set[bytes] = set()
        self.dhash = _HammingTable()
        self.phash = _HammingTable()
        self.store_all_orientations = store_all_orientations
        self.items = 0

    def is_duplicate(
        self,
        hashes: tuple[bytes, list[int], list[int]],
        hamming: int = 6,
        *,
        check_dhash: bool = True,
    ) -> bool:
        digest, dhashes, phashes = hashes
        if digest in self.sha256:
            return True
        if self.store_all_orientations:
            q_ph = [phashes[0]]
            q_dh = [dhashes[0]]
        else:
            q_ph = list(dict.fromkeys(phashes))
            q_dh = list(dict.fromkeys(dhashes))
        if self.phash.any_within_any(q_ph, hamming):
            return True
        if check_dhash and self.dhash.any_within_any(q_dh, hamming):
            return True
        return False

    def add_raw(self, digest: bytes | None, dhashes: Iterable[int], phashes: Iterable[int]) -> None:
        if digest is not None:
            self.sha256.add(digest)
        dh_list = list(dict.fromkeys(int(v) for v in dhashes))
        ph_list = list(dict.fromkeys(int(v) for v in phashes))
        if self.store_all_orientations:
            self.dhash.add_many(dh_list)
            self.phash.add_many(ph_list)
        else:
            if dh_list:
                self.dhash.add_many([dh_list[0]])
            if ph_list:
                self.phash.add_many([ph_list[0]])
        self.items += 1

    def add(self, hashes: tuple[bytes, list[int], list[int]]) -> None:
        digest, dhashes, phashes = hashes
        self.add_raw(digest, dhashes, phashes)


def _looks_like_image_ref(value: str, base: Path) -> Path | None:
    if not value or value.startswith(("http://", "https://", "data:")):
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base / path
    if path.is_file() and (path.suffix.lower() in IMAGE_SUFFIXES or "." not in path.name):
        return path
    return None


def _paths_from_manifest(value: Any, base: Path) -> Iterator[Path]:
    if isinstance(value, str):
        path = _looks_like_image_ref(value, base)
        if path is not None:
            yield path
        return
    if isinstance(value, (list, tuple)):
        if value and isinstance(value[0], str):
            path = _looks_like_image_ref(value[0], base)
            if path is not None:
                yield path
                # A two-item [path, label] record ends here.  A list of paths
                # continues when the next string is also an existing image.
                if len(value) == 1 or _looks_like_image_ref(str(value[1]), base) is None:
                    return
                for item in value[1:]:
                    yield from _paths_from_manifest(item, base)
                return
        for item in value:
            yield from _paths_from_manifest(item, base)
        return
    if isinstance(value, dict):
        for key in ("path", "image", "file", "filename"):
            if key in value:
                yield from _paths_from_manifest(value[key], base)
        for key in ("paths", "images", "records", "manifest", "data"):
            if key in value:
                yield from _paths_from_manifest(value[key], base)


def _iter_existing_paths(source: Path) -> Iterator[Path]:
    if source.is_dir():
        for path in sorted(source.rglob("*")):
            if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
                yield path
        return
    if not source.is_file():
        print(f"warning: dedup source does not exist: {source}", file=sys.stderr)
        return
    if source.suffix.lower() in IMAGE_SUFFIXES:
        yield source
        return
    try:
        if source.suffix.lower() == ".json":
            yield from _paths_from_manifest(json.loads(source.read_text(encoding="utf-8")), source.parent)
            return
    except (OSError, ValueError, TypeError) as exc:
        print(f"warning: could not parse manifest {source}: {exc}", file=sys.stderr)
    try:
        for line in source.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            first = re.split(r"[\t,]", line, maxsplit=1)[0].strip()
            path = _looks_like_image_ref(first, source.parent)
            if path is not None:
                yield path
    except OSError as exc:
        print(f"warning: could not read manifest {source}: {exc}", file=sys.stderr)


def _load_existing_hashes(sources: Iterable[Path]) -> _HashIndex:
    index = _HashIndex()
    paths_seen: set[Path] = set()
    for source in sources:
        for path in _iter_existing_paths(source):
            if path in paths_seen:
                continue
            paths_seen.add(path)
            try:
                payload = path.read_bytes()
                image = _decode_image(payload)
                index.add(_hashes(payload, image))
            except (OSError, ValueError, SyntaxError, EOFError) as exc:
                print(f"warning: skipped unreadable dedup image {path}: {exc}", file=sys.stderr)
    return index


def _metadata_label_names(metadata: dict[bytes, bytes] | None) -> list[str] | None:
    if not metadata:
        return None
    for raw in metadata.values():
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        found = _find_101_names(value)
        if found is not None:
            return found
    return None


def _find_101_names(value: Any) -> list[str] | None:
    if isinstance(value, dict):
        names = value.get("names")
        if isinstance(names, list) and len(names) == 101 and all(isinstance(item, str) for item in names):
            return names
        for item in value.values():
            found = _find_101_names(item)
            if found is not None:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _find_101_names(item)
            if found is not None:
                return found
    return None


def _image_bytes(value: Any) -> bytes | None:
    if isinstance(value, dict):
        value = value.get("bytes")
    if value is None:
        return None
    if isinstance(value, bytes):
        return value
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    return None


def _iter_parquet_images(parquet_dir: Path) -> Iterator[tuple[bytes, str]]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError("pyarrow is required to read Food-101 parquet shards") from exc

    shards = sorted(parquet_dir.rglob("*.parquet"))
    if not shards:
        raise RuntimeError(f"no parquet shards found under {parquet_dir}")
    for shard in shards:
        parquet = pq.ParquetFile(shard)
        names = _metadata_label_names(parquet.schema_arrow.metadata) or list(FOOD101_NAMES)
        try:
            image_index = parquet.schema_arrow.get_field_index("image")
            label_index = parquet.schema_arrow.get_field_index("label")
        except (KeyError, ValueError, AttributeError) as exc:
            raise RuntimeError(f"{shard} must contain image and label columns") from exc
        if image_index < 0 or label_index < 0:
            raise RuntimeError(f"{shard} must contain image and label columns")
        for batch in parquet.iter_batches(columns=["image", "label"], batch_size=256):
            images = batch.column(image_index).to_pylist()
            labels = batch.column(label_index).to_pylist()
            for image_value, label in zip(images, labels):
                payload = _image_bytes(image_value)
                if payload is None or label is None:
                    continue
                if isinstance(label, str):
                    name = label
                else:
                    label_id = int(label)
                    if label_id < 0 or label_id >= len(names):
                        continue
                    name = names[label_id]
                yield payload, str(name)


def _safe_class_name(name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._")
    return safe or "unknown"


def _load_val_hash_cache(cache_path: Path, index: _HashIndex) -> int:
    data = np.load(cache_path, allow_pickle=False)
    shas = data["sha256_hex"].tolist()
    phashes = data["phash"]
    dhashes = data["dhash"]
    for sha_hex, dh_row, ph_row in zip(shas, dhashes, phashes):
        digest = bytes.fromhex(str(sha_hex))
        index.add_raw(digest, [int(v) for v in dh_row], [int(v) for v in ph_row])
    return len(shas)


def _format_rel_path(path: Path, manifest_root: Path, out_dir: Path) -> str:
    try:
        return path.resolve().relative_to(manifest_root.resolve()).as_posix()
    except ValueError:
        return path.resolve().relative_to(out_dir.resolve()).as_posix()


def _parse_jpeg_index(path: Path) -> int:
    match = re.fullmatch(r"(\d+)", path.stem)
    return int(match.group(1)) if match else -1


def _extract_clip_parallel(
    records: list[list[str]],
    base_dir: Path,
    out_dir: Path,
    encoder: Path,
    clip_out: Path,
    workers: int,
    *,
    reuse_clip: Path | None = None,
    intra_threads: int = 1,
    batch_size: int = 1,
    opt_level: str = "enable",
) -> None:
    if not records:
        raise RuntimeError("manifest is empty, so CLIP extraction has no inputs")

    reused_map: dict[str, np.ndarray] = {}
    if reuse_clip is not None and reuse_clip.is_file():
        cached = np.load(reuse_clip, allow_pickle=False)
        c_paths = [str(p) for p in cached["paths"].tolist()]
        c_vecs = cached["clip512"].astype(np.float32)
        c_norms = np.linalg.norm(c_vecs, axis=1)
        for rel, vec, norm in zip(c_paths, c_vecs, c_norms):
            if norm >= 0.5:
                reused_map[rel] = vec / norm

    clip512 = np.zeros((len(records), 512), dtype=np.float32)
    todo_indices: list[int] = []
    todo_rels: list[str] = []
    reused_count = 0
    for idx, (rel, _) in enumerate(records):
        vec = reused_map.get(rel)
        if vec is not None:
            clip512[idx] = vec
            reused_count += 1
        else:
            todo_indices.append(idx)
            todo_rels.append(rel)

    print(
        f"CLIP extraction plan: total={len(records)}, reused={reused_count}, "
        f"to_infer={len(todo_rels)} (workers={workers}, intra_threads={intra_threads}, "
        f"batch={batch_size}, opt={opt_level})",
        flush=True,
    )

    if todo_rels:
        chunk_size = max(32, batch_size * 8)
        chunks = [todo_rels[index:index + chunk_size] for index in range(0, len(todo_rels), chunk_size)]
        t0 = time.time()
        done = 0
        offset = 0
        with cf.ProcessPoolExecutor(
            max_workers=workers,
            initializer=_init_clip_worker,
            initargs=(str(encoder), str(base_dir), str(out_dir), intra_threads, batch_size, opt_level),
        ) as executor:
            for part in executor.map(_extract_clip_chunk, chunks):
                for row in part:
                    clip512[todo_indices[offset]] = row
                    offset += 1
                done += len(part)
                if done % 1024 < len(part) or done == len(todo_rels):
                    elapsed = max(1e-3, time.time() - t0)
                    print(
                        f"  [CLIP] {done}/{len(todo_rels)} ({done / elapsed:.1f} img/s, {elapsed:.1f}s)",
                        flush=True,
                    )

    norms = np.linalg.norm(clip512, axis=1)
    zero_rows = int((norms < 0.5).sum())
    if zero_rows != 0:
        raise RuntimeError(f"Found {zero_rows} zero/missing CLIP vectors!")

    clip_f16 = clip512.astype(np.float16)
    paths_arr = np.asarray([record[0] for record in records], dtype=str)
    names_arr = np.asarray([record[1] for record in records], dtype=str)
    assert len(paths_arr) == len(names_arr) == clip_f16.shape[0] == len(records)

    clip_out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        clip_out,
        paths=paths_arr,
        names=names_arr,
        clip512=clip_f16,
    )


_CLIP_SESSION = None
_CLIP_INPUT = None
_CLIP_OUTPUT = None
_CLIP_BASE: Path | None = None
_CLIP_FALLBACK_BASE: Path | None = None
_CLIP_BATCH_SIZE: int = 1


def _init_clip_worker(
    encoder: str,
    base_dir: str,
    fallback_dir: str,
    intra_threads: int,
    batch_size: int,
    opt_level: str,
) -> None:
    global _CLIP_SESSION, _CLIP_INPUT, _CLIP_OUTPUT, _CLIP_BASE, _CLIP_FALLBACK_BASE, _CLIP_BATCH_SIZE
    _load_image_dependencies()
    cv2.setNumThreads(1)
    import onnxruntime as ort

    cv2.setNumThreads(1)
    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, int(intra_threads))
    options.inter_op_num_threads = 1
    if options.intra_op_num_threads > 1:
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.graph_optimization_level = (
        ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        if opt_level == "enable"
        else ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    )
    _CLIP_SESSION = ort.InferenceSession(encoder, sess_options=options, providers=["CPUExecutionProvider"])
    _CLIP_INPUT = _CLIP_SESSION.get_inputs()[0].name
    _CLIP_OUTPUT = _CLIP_SESSION.get_outputs()[0].name
    _CLIP_BASE = Path(base_dir)
    _CLIP_FALLBACK_BASE = Path(fallback_dir)
    _CLIP_BATCH_SIZE = max(1, int(batch_size))


def _extract_clip_chunk(relative_paths: list[str]) -> np.ndarray:
    assert _CLIP_SESSION is not None and _CLIP_INPUT is not None and _CLIP_OUTPUT is not None
    assert _CLIP_BASE is not None and _CLIP_FALLBACK_BASE is not None
    output = np.empty((len(relative_paths), 512), dtype=np.float32)
    bs = _CLIP_BATCH_SIZE
    for start in range(0, len(relative_paths), bs):
        sub = relative_paths[start:start + bs]
        xs = []
        for relative_path in sub:
            path = _CLIP_BASE / relative_path
            if not path.is_file():
                path = _CLIP_FALLBACK_BASE / relative_path
            bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if bgr is None:
                raise RuntimeError(f"could not read selected JPEG {relative_path}")
            rgb = cv2.resize(bgr[:, :, ::-1], (256, 256), interpolation=cv2.INTER_CUBIC)
            xs.append(rgb.transpose(2, 0, 1))
        tensor = np.ascontiguousarray(np.stack(xs, axis=0), dtype=np.float32) / 255.0
        features = np.asarray(_CLIP_SESSION.run([_CLIP_OUTPUT], {_CLIP_INPUT: tensor})[0], dtype=np.float32)
        if features.ndim == 1:
            features = features[None, :]
        if features.shape[1] < 512:
            raise RuntimeError(f"encoder output has {features.shape[1]} values, expected at least 512")
        clip = features[:, :512]
        norms = np.maximum(np.linalg.norm(clip, axis=1, keepdims=True), 1e-8)
        output[start:start + len(sub)] = clip / norms
    return output


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parquet-dir", type=Path, required=True, help="Directory containing local Food-101 parquet shards")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for balanced JPEG photos")
    parser.add_argument("--manifest", type=Path, help="Manifest JSON path (default: OUT_DIR/manifest.json)")
    parser.add_argument("--manifest-root", type=Path, help="Root directory for relative paths in manifest/NPZ (default: OUT_DIR)")
    parser.add_argument("--existing-manifest", type=Path, help="Preserve existing JPEGs listed in this manifest and append new ones")
    parser.add_argument("--per-class", type=int, default=120, help="Number of JPEGs per retained Food-101 class")
    parser.add_argument("--allow-partial", action="store_true", help="Warn instead of failing when a class has fewer than --per-class clean photos")
    parser.add_argument(
        "--exclude-food101", nargs="+", metavar="NAME[,NAME...]", default=None,
        help="Food-101 classes to exclude, repeat or comma-separate (default: 21 blind classes)",
    )
    parser.add_argument(
        "--train-dirs", nargs="+", type=Path, default=[],
        help="Existing train image directories or manifests used for deduplication",
    )
    parser.add_argument(
        "--val-dirs", nargs="+", type=Path, default=[],
        help="Existing validation image directories or manifests used for deduplication",
    )
    parser.add_argument(
        "--val-hash-cache", type=Path, default=None,
        help="Optional precomputed blind-validation hash NPZ (sha256_hex, phash, dhash)",
    )
    parser.add_argument("--extract-clip", action="store_true", help="Extract unit-normalized MobileCLIP clip512 features")
    parser.add_argument("--clip-only", action="store_true", help="Skip parquet sampling and extract clip512 from existing --manifest")
    parser.add_argument("--reuse-clip", type=Path, default=None, help="Existing clip512 NPZ to reuse for unchanged paths")
    parser.add_argument(
        "--encoder", type=Path,
        default=Path("backend/models/mobileclip2_s0_vision.onnx"),
        help="MobileCLIP ONNX encoder used with --extract-clip",
    )
    parser.add_argument("--clip-out", type=Path, help="Output NPZ for --extract-clip (default: OUT_DIR/clip512.npz)")
    parser.add_argument("--workers", type=int, default=4, help="ONNX extraction worker processes (default: 4)")
    parser.add_argument("--intra-threads", type=int, default=1, help="ONNX intra-op threads per worker (default: 1)")
    parser.add_argument("--batch-size", type=int, default=1, help="Batch size per ONNX call (default: 1)")
    parser.add_argument("--opt-level", choices=("enable", "disable"), default="enable", help="ONNX graph optimization level")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.per_class <= 0:
        raise SystemExit("--per-class must be positive")
    if args.workers <= 0:
        raise SystemExit("--workers must be positive")
    if not args.parquet_dir.is_dir():
        raise SystemExit(f"--parquet-dir is not a directory: {args.parquet_dir}")
    _load_image_dependencies()
    cv2.setNumThreads(1)
    excluded = _split_exclusions(args.exclude_food101)
    manifest_path = args.manifest or args.out_dir / "manifest.json"
    manifest_root = args.manifest_root or args.out_dir
    clip_out = args.clip_out or args.out_dir / "clip512.npz"

    if args.clip_only:
        if not manifest_path.is_file():
            raise SystemExit(f"--clip-only requires existing --manifest: {manifest_path}")
        if not args.encoder.is_file():
            raise SystemExit(f"--encoder does not exist: {args.encoder}")
        records = json.loads(manifest_path.read_text(encoding="utf-8"))
        print(f"Loaded {len(records)} records from {manifest_path}; extracting clip512 with {args.workers} workers...", flush=True)
        _extract_clip_parallel(
            records,
            manifest_root,
            args.out_dir,
            args.encoder,
            clip_out,
            args.workers,
            reuse_clip=args.reuse_clip,
            intra_threads=args.intra_threads,
            batch_size=args.batch_size,
            opt_level=args.opt_level,
        )
        print(f"Wrote CLIP cache {clip_out}", flush=True)
        return 0

    print("Loading blind-validation exact + 8-orientation perceptual dedup index...", flush=True)
    val_index = _HashIndex(store_all_orientations=True)
    if args.val_hash_cache is not None:
        cached_val = _load_val_hash_cache(args.val_hash_cache, val_index)
        print(f"Loaded {cached_val} blind-val hashes from cache {args.val_hash_cache}", flush=True)
    if args.val_dirs:
        for source in args.val_dirs:
            for path in _iter_existing_paths(source):
                try:
                    payload = path.read_bytes()
                    val_index.add(_hashes(payload, _decode_image(payload)))
                except (OSError, ValueError, SyntaxError, EOFError) as exc:
                    print(f"warning: skipped unreadable dedup image {path}: {exc}", file=sys.stderr)
        print(f"Loaded blind-val index with {val_index.items} items", flush=True)

    seen_index = _load_existing_hashes(args.train_dirs) if args.train_dirs else _HashIndex(store_all_orientations=False)
    print(f"Dedup index ready: val={val_index.items}, train_prior={seen_index.items}", flush=True)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    counts: dict[str, int] = {}
    next_index: dict[str, int] = {}
    records: list[list[str]] = []
    preserved_existing = 0
    existing_val_collisions = 0

    if args.existing_manifest is not None:
        if not args.existing_manifest.is_file():
            raise SystemExit(f"--existing-manifest does not exist: {args.existing_manifest}")
        existing_rows = json.loads(args.existing_manifest.read_text(encoding="utf-8"))
        for row in existing_rows:
            if not isinstance(row, (list, tuple)) or len(row) < 2:
                continue
            rel, name = str(row[0]), str(row[1]).strip()
            if name.lower() in excluded:
                continue
            src = args.existing_manifest.parent / rel
            if not src.is_file():
                src = args.out_dir / rel
            if not src.is_file():
                print(f"warning: existing manifest entry missing on disk: {rel}", file=sys.stderr)
                continue
            payload = src.read_bytes()
            image = _decode_image(payload)
            hashes = _hashes(payload, image)
            if val_index.is_duplicate(hashes):
                existing_val_collisions += 1
                print(f"warning: dropping existing entry colliding with blind val: {rel}", file=sys.stderr)
                continue
            seen_index.add(hashes)
            formatted_rel = _format_rel_path(src, manifest_root, args.out_dir)
            records.append([formatted_rel, name])
            counts[name] = counts.get(name, 0) + 1
            parsed = _parse_jpeg_index(src)
            next_index[name] = max(next_index.get(name, 0), parsed + 1, counts[name])
            preserved_existing += 1
        print(
            f"Preserved {preserved_existing} existing JPEGs across {len(counts)} classes "
            f"(blind-val collisions dropped: {existing_val_collisions})",
            flush=True,
        )

    seen_source = 0
    added_new = 0
    rejected_val_dup = 0
    rejected_self_dup = 0
    rejected_invalid = 0
    for payload, name in _iter_parquet_images(args.parquet_dir):
        seen_source += 1
        name = name.strip()
        if name.lower() in excluded or counts.get(name, 0) >= args.per_class:
            continue
        try:
            image = _decode_image(payload)
        except (OSError, ValueError, SyntaxError, EOFError):
            rejected_invalid += 1
            continue
        if not _valid_photo(image):
            rejected_invalid += 1
            continue
        hashes = _hashes(payload, image)
        if val_index.is_duplicate(hashes, check_dhash=True):
            rejected_val_dup += 1
            continue
        if seen_index.is_duplicate(hashes, check_dhash=False):
            rejected_self_dup += 1
            continue
        safe_cls = _safe_class_name(name)
        file_idx = next_index.get(name, counts.get(name, 0))
        while (args.out_dir / f"{safe_cls}/{file_idx:04d}.jpg").exists():
            file_idx += 1
        destination = args.out_dir / f"{safe_cls}/{file_idx:04d}.jpg"
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            image.save(destination, format="JPEG", quality=95, optimize=True)
        except (OSError, ValueError) as exc:
            print(f"warning: failed to save {destination}: {exc}", file=sys.stderr)
            rejected_invalid += 1
            continue
        seen_index.add(hashes)
        counts[name] = counts.get(name, 0) + 1
        next_index[name] = file_idx + 1
        added_new += 1
        records.append([_format_rel_path(destination, manifest_root, args.out_dir), name])

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    retained_names = [name for name in FOOD101_NAMES if name.lower() not in excluded]
    missing = {name: args.per_class - counts.get(name, 0) for name in retained_names if counts.get(name, 0) < args.per_class}
    print(
        f"Scanned {seen_source} source images: preserved={preserved_existing}, added={added_new}, "
        f"total={len(records)} across {len(counts)} classes "
        f"(skipped val_dup={rejected_val_dup}, self_dup={rejected_self_dup}, invalid={rejected_invalid})",
        flush=True,
    )
    print(f"Wrote manifest {manifest_path} with {len(records)} records", flush=True)
    if missing:
        preview = ", ".join(f"{name}={counts.get(name, 0)}/{args.per_class}" for name in sorted(missing))
        msg = f"{len(missing)} retained classes below --per-class {args.per_class}: {preview}"
        if args.allow_partial:
            print(f"note: {msg}", flush=True)
        else:
            raise RuntimeError(msg)

    if args.extract_clip:
        if not args.encoder.is_file():
            raise SystemExit(f"--encoder does not exist: {args.encoder}")
        print(f"Extracting clip512 with {args.workers} workers...", flush=True)
        _extract_clip_parallel(
            records,
            manifest_root,
            args.out_dir,
            args.encoder,
            clip_out,
            args.workers,
            reuse_clip=args.reuse_clip,
            intra_threads=args.intra_threads,
            batch_size=args.batch_size,
            opt_level=args.opt_level,
        )
        print(f"Wrote CLIP cache {clip_out}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        raise SystemExit(1)
