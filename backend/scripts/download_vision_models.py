from __future__ import annotations

import argparse
import hashlib
import shutil
import tempfile
import time
from http.client import HTTPException
from pathlib import Path
from urllib.request import Request, urlopen


_HOSTS = ("https://hf-mirror.com", "https://huggingface.co")
_MODELS = (
    (
        "u2netp.onnx",
        "edgetools/u2netp/resolve/main/u2netp.onnx",
        4 * 1024 * 1024,
        "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8",
    ),
    (
        "mobileclip2_s0_vision.onnx",
        "felixhrdyn/mobileclip2-s0-onnx/resolve/main/vision_model.onnx",
        40 * 1024 * 1024,
        "13d20ebfa8a8f63890eb2727fe4dc63009ff970f43e0f7d9d2ed999659f70c8a",
    ),
)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def download_model(destination: Path, source: str, minimum_bytes: int, expected_sha256: str | None = None) -> None:
    if destination.is_file() and destination.stat().st_size >= minimum_bytes:
        if expected_sha256 is None or _file_sha256(destination) == expected_sha256:
            print(f"Using existing {destination.name}", flush=True)
            return

    for host in _HOSTS:
        for attempt in range(3):
            part = None
            try:
                digest = hashlib.sha256()
                with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=destination.name + ".", suffix=".part", delete=False) as output:
                    part = Path(output.name)
                    request = Request(f"{host}/{source}", headers={"User-Agent": "wanfan-chisha/1.0"})
                    with urlopen(request, timeout=60) as response:
                        expected = response.headers.get("Content-Length")
                        while chunk := response.read(1024 * 1024):
                            output.write(chunk)
                            digest.update(chunk)
                    size = output.tell()
                if size < minimum_bytes or (expected is not None and size != int(expected)):
                    raise OSError(f"Incomplete file ({size:,} bytes)")
                if expected_sha256 is not None and digest.hexdigest() != expected_sha256:
                    raise ValueError(f"Checksum mismatch for {destination.name}")
                part.chmod(0o644)
                part.replace(destination)
                print(f"Downloaded {destination.name} from {host} ({size:,} bytes)", flush=True)
                return
            except (OSError, ValueError, HTTPException) as error:
                print(f"{destination.name} from {host} failed on attempt {attempt + 1}: {error}", flush=True)
                if attempt < 2:
                    time.sleep(2**attempt)
            finally:
                if part is not None:
                    part.unlink(missing_ok=True)
    raise RuntimeError(f"Could not download {destination.name} from the configured hosts")


def main() -> None:
    parser = argparse.ArgumentParser(description="Download the ONNX models used for local photo processing.")
    parser.add_argument("--dest", type=Path, required=True)
    dest = parser.parse_args().dest
    dest.mkdir(parents=True, exist_ok=True)
    for filename, source, minimum_bytes, expected_sha256 in _MODELS:
        download_model(dest / filename, source, minimum_bytes, expected_sha256)


if __name__ == "__main__":
    main()
