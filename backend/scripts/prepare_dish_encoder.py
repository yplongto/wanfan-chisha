"""Expose pooled texture features on the verified MobileCLIP2-S0 export.

This build step requires onnx. The service only needs onnxruntime.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import onnx
from onnx import TensorProto, helper

FILENAME = "mobileclip2_s0_dishes.onnx"
OPTIMIZED = "mobileclip2_s0_dishes_optimized.onnx"
SOURCE_SHA256 = "13d20ebfa8a8f63890eb2727fe4dc63009ff970f43e0f7d9d2ed999659f70c8a"


def build(source: Path) -> bytes:
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != SOURCE_SHA256:
        raise ValueError("Unexpected MobileCLIP graph. Check feature names before building.")
    model = onnx.load_model_from_string(data)
    graph = model.graph
    names = {name for node in graph.node for name in node.output}
    outputs = [graph.output[0].name]
    for stage, block in [(2, 9), (3, 1)]:
        residual = "Add" if stage == 2 else "Add_1"
        x = f"/trunk/stages.{stage}/blocks/blocks.{block}/{residual}_output_0"
        if x not in names:
            raise ValueError("Missing intermediate activation")

        def add(op, *inputs, suffix="", **attributes):
            name = f"dish_{stage}_{op}{suffix}"
            graph.node.append(helper.make_node(op, inputs, [name], **attributes))
            return name

        mean = add("GlobalAveragePool", x)
        centered = add("Sub", x, mean)
        squared = add("Mul", centered, centered)
        variance = add("GlobalAveragePool", squared, suffix="_variance")
        std = add("Sqrt", variance)
        outputs.append(add("Flatten", add("Concat", mean, std, axis=1), axis=1))

    outputs.append("/trunk/head/global_pool/flatten/Flatten_output_0")
    graph.node.append(helper.make_node("Concat", outputs, ["dish_features"], axis=1))
    graph.output.append(helper.make_tensor_value_info("dish_features", TensorProto.FLOAT, ["batch", 3072]))
    onnx.checker.check_model(model)
    return model.SerializeToString()


def optimize(data: bytes, dest: Path) -> None:
    """Fuse the graph once on the target runtime, without hardware-specific layout passes."""
    import numpy as np
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED
    options.optimized_model_filepath = str(dest)
    providers = ["CPUExecutionProvider"]
    session = ort.InferenceSession(data, sess_options=options, providers=providers)
    probe = np.random.default_rng(938).random((1, 3, 256, 256), dtype=np.float32)
    inputs = {session.get_inputs()[0].name: probe}
    expected = session.run(["dish_features"], inputs)[0]
    del session
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    ready = ort.InferenceSession(str(dest), sess_options=options, providers=providers)
    actual = ready.run(["dish_features"], inputs)[0]
    if actual.shape != (1, 3072) or not np.isfinite(actual).all():
        raise ValueError("Invalid optimized recipe model")
    np.testing.assert_allclose(actual, expected, atol=1e-5, rtol=1e-4)


def prepare(folder: Path, *, optimized: bool = False) -> None:
    data = build(folder / "mobileclip2_s0_vision.onnx")
    with NamedTemporaryFile(dir=folder, delete=False) as stream:
        temp = Path(stream.name)
    try:
        if optimized:
            optimize(data, temp)
        else:
            temp.write_bytes(data)
        temp.chmod(0o644)
        os.replace(temp, folder / (OPTIMIZED if optimized else FILENAME))
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", required=True, type=Path)
    parser.add_argument("--optimize", action="store_true", help="Build inside the target runtime for faster loading")
    args = parser.parse_args()
    prepare(args.dest, optimized=args.optimize)
