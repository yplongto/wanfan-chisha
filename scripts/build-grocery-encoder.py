"""Export 23 layers for grocery retrieval or 27 for dish feature extraction.

Run with Node and the build-only Python dependency onnx. No download is needed.
The original quantized weights and license are in miniprogram/vision.
"""

import base64
import json
import subprocess
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

ROOT = Path(__file__).resolve().parents[1]


def build(recipe=False, *, texture=False):
    side, depth = (160, 27) if recipe else (96, 23)
    script = 'console.log(JSON.stringify(require("./miniprogram/vision/weights")))'
    source = json.loads(subprocess.check_output(["node", "-e", script], cwd=ROOT))
    buffer = base64.b64decode(source["bytes"])
    nodes, tensors = [], []

    def const(name, value, dtype=np.float32):
        tensors.append(numpy_helper.from_array(np.asarray(value, dtype=dtype), name))
        return name

    prev, channels = "pixels", 3
    low, high = const("min", 0), const("max", 255)
    for i, (offset, zero, bias, out, stride, scale) in enumerate(source["layers"][:depth]):
        depthwise = i % 2
        kernel = 3 if i == 0 or depthwise else 1
        shape = (1, kernel, kernel, out) if depthwise else (out, kernel, kernel, channels)
        weights = np.frombuffer(buffer, np.uint8, np.prod(shape), offset).reshape(shape)
        weights = weights.transpose(3, 0, 1, 2) if depthwise else weights.transpose(0, 3, 1, 2)
        inputs = [const(f"q{i}", weights, np.uint8), const(f"scale{i}", scale), const(f"zero{i}", zero, np.uint8)]
        nodes.append(helper.make_node("DequantizeLinear", inputs, [f"w{i}"]))
        b = np.frombuffer(buffer, "<i4", out, bias)
        pads = [(kernel - stride) // 2] * 2 + [kernel // 2] * 2
        nodes.append(helper.make_node(
            "Conv", [prev, f"w{i}", const(f"bias{i}", b * scale)], [f"sum{i}"],
            group=out if depthwise else 1, pads=pads, strides=[stride] * 2, kernel_shape=[kernel] * 2,
        ))
        nodes.append(helper.make_node("Clip", [f"sum{i}", low, high], [f"clipped{i}"]))
        nodes.append(helper.make_node("Round", [f"clipped{i}"], [f"output{i}"]))
        prev, channels = f"output{i}", out
    nodes.append(helper.make_node("GlobalAveragePool", [prev], ["embedding"]))
    graph = helper.make_graph(
        nodes, "GroceryMobile", [helper.make_tensor_value_info("pixels", TensorProto.FLOAT, [1, 3, side, side])],
        [helper.make_tensor_value_info("embedding", TensorProto.FLOAT, [1, channels, 1, 1])], tensors,
    )
    model = helper.make_model(graph, ir_version=8, opset_imports=[helper.make_opsetid("", 13)])
    model.doc_string = f"Google Coral MobileNet V1 0.5, Apache-2.0. Modified for {side}px feature extraction. See miniprogram/vision/about.wxml."
    if texture:
        if not recipe:
            raise ValueError("The 10x10 texture output requires the 160px recipe input")
        model.graph.output.append(helper.make_tensor_value_info("output22", TensorProto.FLOAT, [1, 256, 10, 10]))
    onnx.checker.check_model(model)
    return model


if __name__ == "__main__":
    onnx.save(build(), ROOT / "backend/app/data/grocery_mobile.onnx")
