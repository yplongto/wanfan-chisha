"""Build the optional 256 px recipe mask on the target CPU runtime."""
import argparse
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import onnx
import onnxruntime as ort

SOURCE_SHA256 = "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8"


def prepare(folder: Path) -> None:
    raw = (folder / "u2netp.onnx").read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        raise ValueError("Unexpected U2Net model")
    graph = onnx.load_model_from_string(raw)
    # This graph derives every resize from the skip connection's shape.
    # Retain the fused mask only. All convolutions and weights are unchanged.
    del graph.graph.output[1:]
    del graph.graph.value_info[:]
    for value in (graph.graph.input[0], graph.graph.output[0]):
        for axis in (2, 3):
            value.type.tensor_type.shape.dim[axis].dim_value = 256
    onnx.checker.check_model(graph)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    with NamedTemporaryFile(dir=folder, delete=False) as fp:
        temp = Path(fp.name)
    try:
        temp.write_bytes(graph.SerializeToString())
        session = ort.InferenceSession(str(temp), sess_options=options, providers=["CPUExecutionProvider"])
        probe = np.random.default_rng(819).normal(size=(1, 3, 256, 256)).astype(np.float32)
        mask = session.run(None, {session.get_inputs()[0].name: probe})[0]
        if mask.shape != (1, 1, 256, 256) or not np.isfinite(mask).all():
            raise ValueError("Invalid recipe mask output")
        temp.chmod(0o644)
        os.replace(temp, folder / "u2netp_recipe_256.onnx")
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", required=True, type=Path)
    prepare(parser.parse_args().dest)
