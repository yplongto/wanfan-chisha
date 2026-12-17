"""Build compact MobileNet food prototypes from a directory of <food name>/*.jpg.

Use the backend Python environment and Node. Only pooled features and class labels
are emitted. Exclude validation photos and use images cropped to the product.
"""

import argparse
import base64
import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
ENCODER = """
const {features, packageView} = require('./miniprogram/vision/grocery')
global.wx = {base64ToArrayBuffer: s => Uint8Array.from(Buffer.from(s, 'base64')).buffer}
const lines = require('node:readline').createInterface({ input: process.stdin })
;(async () => {
  for await (const line of lines) {
    const [type, encoded] = line.split(' ')
    const pixels = Buffer.from(encoded, 'base64')
    console.log(JSON.stringify(await features(type === 'package' ? packageView(pixels) : pixels)))
  }
})().catch(error => { console.error(error); process.exitCode = 1 })
"""


# Portrait cameras add clear bars on either side of the sampled input.
# Include varied distances and backgrounds, without adding new labels.
MOBILE_VIEWS = ((160, 160, 255), (128, 128, 195), (102, 128, 210), (85, 106, 140), (106, 134, 246))


def views(path):
    with Image.open(path) as source:
        rgb = ImageOps.exif_transpose(source).convert("RGB")
        for width, height, gray in MOBILE_VIEWS:
            for angle in (0, -6, 6):
                frame = Image.new("RGB", (160 if width == height else 120, 160), (gray,) * 3)
                obj = ImageOps.contain(rgb, (width, height), Image.Resampling.BILINEAR)
                frame.paste(obj, ((frame.width - obj.width) // 2, (160 - obj.height) // 2))
                frame = frame.rotate(angle, Image.Resampling.BILINEAR, fillcolor=(gray,) * 3)
                pixels = ImageOps.pad(frame.convert("RGBA"), (160, 160), color=(0, 0, 0, 0))
                yield "full " + base64.b64encode(pixels.tobytes()).decode("ascii")
        pixels = ImageOps.pad(rgb.convert("RGBA"), (160, 160), Image.Resampling.BILINEAR, color=(0, 0, 0, 0))
        yield "package " + base64.b64encode(pixels.tobytes()).decode("ascii")


def build_retrieval(files):
    import cv2

    sys.path.insert(0, str(ROOT / "backend"))
    from app import fast_grocery, photo_vision

    names, features, printed = [], [], []
    for file in files:
        with Image.open(file) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
        # A single flag helps decide whether to run OCR. Never reuse a
        # previous package's amount, text or weight for a new photograph.
        label = photo_vision._recognize_package(image)
        pixels = np.asarray(image)
        height, width = pixels.shape[:2]
        side = max(height, width)
        # Camera uploads and later reads of their transparent stickers have
        # different backgrounds and margins. Learn each through the same
        # preprocessing used by the application, only on calibration files.
        png, masked, _ = photo_vision._cutout_png(image.copy(), allow_fast=True, familiar=True)
        samples = [pixels]
        if masked:
            with Image.open(BytesIO(png)) as output:
                sticker = photo_vision._subject_rgb(output.convert("RGBA"))
                if sticker is not None:
                    samples.append(np.asarray(sticker))
        for gray in (185, 230):
            for angle, zoom in ((8, .81), (-8, .81), (0, .65)):
                matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, zoom)
                matrix[:, 2] += [(side - width) / 2, (side - height) / 2]
                samples.append(cv2.warpAffine(pixels, matrix, (side, side), borderValue=(gray,) * 3))
        for sample in samples:
            features.append(fast_grocery.descriptor(sample))
            names.append(file.parent.name)
            printed.append(any(item["amount"] or item["name"] == file.parent.name for item in label))
    output = ROOT / "backend/app/data/grocery_fast.npz"
    np.savez_compressed(output, vectors=np.asarray(features, dtype=np.float16), names=np.array(names), printed=np.array(printed))


def build_cloud(files):
    import onnxruntime as ort

    sys.path.insert(0, str(ROOT / "backend"))
    from app import photo_vision

    path = photo_vision._find_model("mobileclip2_s0_vision.onnx")
    if not path:
        raise FileNotFoundError("Set VISION_MODEL_DIR to the downloaded vision models")
    session = ort.InferenceSession(str(path), sess_options=photo_vision._session_options(), providers=["CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name
    vectors = []
    for file in files:
        with Image.open(file) as source:
            img = ImageOps.pad(ImageOps.exif_transpose(source).convert("RGB"), (512, 512), color="white")
        views = photo_vision._vision_inputs(img, single_subject=True)
        encoded = np.stack([session.run(None, {input_name: x})[0][0] for x in views])
        pooled = (encoded / np.linalg.norm(encoded, axis=1, keepdims=True)).mean(axis=0)
        vectors.append(pooled / np.linalg.norm(pooled))
    output = ROOT / "backend/app/data/grocery_examples.npz"
    np.savez_compressed(output, names=np.array([p.parent.name for p in files]), vectors=np.asarray(vectors, dtype=np.float16))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    files = sorted(p for p in args.folder.glob("*/*") if p.suffix.lower() in {".png", ".jpg", ".jpeg"})
    if len({p.parent.name for p in files}) < 2:
        parser.error("Provide at least two classes")
    build_retrieval(files)
    build_cloud(files)
    labels = [p.parent.name for p in files for _ in MOBILE_VIEWS]
    lines = (line for path in files for line in views(path))
    result = subprocess.run(["node", "-e", ENCODER], input="\n".join(lines), text=True, cwd=ROOT, capture_output=True, check=True)
    features = np.array([json.loads(line) for line in result.stdout.splitlines()])
    grouped = features.reshape(len(files), 3 * len(MOBILE_VIEWS) + 1, -1)
    full = grouped[:, :-1].reshape(len(labels), 3, -1).mean(axis=1)
    centroids = np.concatenate([full, grouped[:, -1]])
    # One byte per pooled channel, decoded and centered on the device.
    vectors = np.clip(np.rint(centroids * 4), 0, 255).astype("uint8")
    encoded = [base64.b64encode(row).decode("ascii") for row in vectors]
    model = [[label, data] for label, data in zip(labels, encoded[:len(labels)], strict=True)]
    model.extend([file.parent.name, data, "package"] for file, data in zip(files, encoded[len(labels):], strict=True))
    output = ROOT / "miniprogram/vision/grocery-model.js"
    output.write_text("// Generated by scripts/build-grocery-model.py\nmodule.exports = " + json.dumps(model, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
