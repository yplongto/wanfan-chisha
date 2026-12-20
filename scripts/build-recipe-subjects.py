"""Build offline label vectors. Requires tokenizers and the matching MobileCLIP2-S0 export."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

ROOT = Path(__file__).resolve().parents[1]
# felixhrdyn/mobileclip2-s0-onnx, revision 99ca0cde6c76c0c56fcfeace07eb3a340ba17fc0
HASHES = {
    "text_model.onnx": "df590d47744f2ee9f3ccb67c4414d17419568c05bca0c4d166f2faeedf8b92f3",
    "tokenizer.json": "b556ac8c99757ffb677208af34bc8c6721572114111a6e0aaf5fa69ff0b8d842",
}

DISH_TEMPLATES = (
    "a photo of {}.",
    "a close-up food photo of {}.",
    "a smartphone snapshot of {} on a dining table.",
    "an overhead view of {} ready to eat.",
    "a close-up of {} made at home.",
    "a restaurant photo of {} as served.",
    "a photo of {} in natural indoor light.",
    "a side view of {} at the table.",
)


def subject_prompts(group: str, label: str) -> list[str]:
    if group != "菜品":
        return [f"a photo of {label}.", f"a close up photo of {label}."]
    phrases = [phrase.strip() for phrase in label.split("|")]
    if not all(phrases):
        raise ValueError(f"Empty dish description in {label!r}")
    return [template.format(phrase) for phrase in phrases for template in DISH_TEMPLATES]


def normalized(matrix):
    return matrix / np.linalg.norm(matrix, axis=-1, keepdims=True)


def compute_text_bias(vectors: np.ndarray, cache_paths: list[Path]) -> np.ndarray:
    """Compute balanced training-only mean cosine hubness for each subject prompt.

    Each cache NPZ provides a training pool of 512-d MobileCLIP2 image embeddings
    (e.g. Chinese 203-class training cache + global Food-101 80-class training cache).
    Pools receive equal weight so neither cuisine dominates hubness estimation.
    """
    pool_means = []
    for path in cache_paths:
        with np.load(path, allow_pickle=False) as data:
            emb = data["clip512"].astype(np.float32)
        emb = emb / np.maximum(np.linalg.norm(emb, axis=-1, keepdims=True), 1e-8)
        pool_means.append(emb.mean(axis=0))
    balanced_mean = np.mean(np.stack(pool_means, axis=0), axis=0)
    return (vectors.astype(np.float32) @ balanced_mean).astype(np.float32)


def build(folder: Path, bias_caches: list[Path] | None = None):
    for filename, expected in HASHES.items():
        with (folder / filename).open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                raise ValueError(f"Unexpected {filename} checksum")
    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    tokenizer.enable_padding(length=77, pad_id=0)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    model = ort.InferenceSession(str(folder / "text_model.onnx"), options, providers=["CPUExecutionProvider"])
    names, groups, ingredients, prompts = [], [], [], []
    group = ""
    for line in Path(__file__).with_name("recipe-subjects.tsv").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            group = line.strip("[]")
            continue
        name, label, *items = line.split("\t")
        if not group or name in names:
            raise ValueError(name)
        names.append(name)
        groups.append(group)
        ingredients.append(items[0] if items else "")
        prompts.append(subject_prompts(group, label))
    flat_prompts = [p for group_p in prompts for p in group_p]
    tokens = np.array([x.ids for x in tokenizer.encode_batch(flat_prompts)], dtype=np.int64)
    features = np.concatenate([model.run(None, {"input_ids": tokens[i:i + 16]})[0] for i in range(0, len(tokens), 16)])
    # Give each prompt equal weight and store one unit vector per subject.
    normed = normalized(features)
    vectors = []
    offset = 0
    for group_p in prompts:
        k = len(group_p)
        vectors.append(normed[offset:offset + k].mean(axis=0))
        offset += k
    vectors = normalized(np.stack(vectors, axis=0))
    payload = {
        "names": names,
        "groups": groups,
        "items": ingredients,
        "vectors": vectors.astype(np.float16),
    }
    if bias_caches:
        text_bias = compute_text_bias(vectors, bias_caches)
        payload["text_bias"] = text_bias.astype(np.float32)
        food_mask = np.array([g == "菜品" for g in groups], dtype=bool)
        print(
            f"Computed training-only text_bias from {len(bias_caches)} pools "
            f"(food median={float(np.median(text_bias[food_mask])):.4f}, "
            f"range=[{float(text_bias[food_mask].min()):.4f}, {float(text_bias[food_mask].max()):.4f}])"
        )
    np.savez_compressed(ROOT / "backend/app/data/recipe_subjects.npz", **payload)
    print(f"Built {len(names)} labels ({sum(g == '菜品' for g in groups)} dishes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Local directory with text_model.onnx and tokenizer.json")
    parser.add_argument(
        "--bias-caches", type=Path, nargs="+", default=None,
        help="Optional training-only clip512 NPZ caches for equal-weighted CLIP text hubness debiasing",
    )
    args = parser.parse_args()
    build(args.folder, args.bias_caches)
