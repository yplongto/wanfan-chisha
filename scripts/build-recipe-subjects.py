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


def normalized(matrix):
    return matrix / np.linalg.norm(matrix, axis=-1, keepdims=True)


def build(folder: Path):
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
        prompts.extend([f"a photo of {label}.", f"a close up photo of {label}."])
    tokens = np.array([x.ids for x in tokenizer.encode_batch(prompts)], dtype=np.int64)
    features = np.concatenate([model.run(None, {"input_ids": tokens[i:i + 16]})[0] for i in range(0, len(tokens), 16)])
    vectors = normalized(normalized(features).reshape(len(names), 2, 512).mean(axis=1))
    np.savez_compressed(ROOT / "backend/app/data/recipe_subjects.npz", names=names, groups=groups,
                        items=ingredients, vectors=vectors.astype(np.float16))
    print(f"Built {len(names)} labels")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Local directory with text_model.onnx and tokenizer.json")
    build(parser.parse_args().folder)
