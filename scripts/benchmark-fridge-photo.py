"""Measure complete local fridge or recipe uploads from an external directory of <label>/<photo>."""

from __future__ import annotations

import argparse
import base64
import json
import os
import statistics
import sys
import tempfile
import time
from collections import Counter
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps


def packets(path: Path, mode: str):
    if mode == "preview":
        with Image.open(path) as photo:
            thumb = ImageOps.exif_transpose(photo).convert("RGB")
            for side, quality in [(384, 76), (320, 65)]:
                thumb.thumbnail((side, side), Image.Resampling.LANCZOS)
                buffer = BytesIO()
                thumb.save(buffer, format="JPEG", quality=quality)
                encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
                if len(encoded) <= 76000:
                    break
            yield {"mime": "image/jpeg", "data_base64": encoded}
        return
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}[path.suffix.lower()]
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    parts = [data] if len(data) <= 76000 else [data[i:i + 74000] for i in range(0, len(data), 74000)]
    upload_id = uuid4().hex
    for index, part in enumerate(parts):
        body = {"mime": mime, "data_base64": part, "remove_bg": True}
        if len(parts) > 1:
            body.update(upload_id=upload_id, chunk_index=index, total_chunks=len(parts))
        if index == len(parts) - 1:
            body["analyze_mode"] = mode
        yield body


def measure(client, path: Path, mode: str) -> dict:
    bodies = list(packets(path, mode))
    endpoint = "/api/v1/collab/analyze-photo/recipe-preview" if mode == "preview" else "/api/v1/collab/media"
    started = time.perf_counter()
    for body in bodies:
        response = client.post(endpoint, json=body)
        if response.status_code != 200:
            break
    elapsed = (time.perf_counter() - started) * 1000
    result = response.json() if response.status_code == 200 else {}
    item = (result.get("ingredients") or [{}])[0]
    if mode != "fridge":
        item = result.get("subject") or {}
    valid_png = False
    if result.get("cutout") and result.get("mime") == "image/png" and result.get("data_base64"):
        data = base64.b64decode(result["data_base64"], validate=True)
        with Image.open(BytesIO(data), formats=("PNG",)) as photo:
            low, high = photo.convert("RGBA").getchannel("A").getextrema()
            valid_png = low == 0 and high > 128 and len(data) == result["size_bytes"] <= 220 * 1024
    return {
        "expected": path.parent.name, "first": item.get("name"), "hit": item.get("name") == path.parent.name,
        "tentative": item.get("tentative", False), "alternatives": item.get("alternatives", []),
        "amount": item.get("amount"), "unit": item.get("unit"), "cutout": valid_png, "engine": result.get("engine", "none"),
        "status": response.status_code, "packets": len(bodies), "ms": round(elapsed, 3),
    }


def summary(rows: list[dict], *, mode: str = "fridge") -> dict:
    times = [r["ms"] for r in rows]
    return {
        "photos": len(rows), "hits": sum(r["hit"] for r in rows), "valid_png": sum(r["cutout"] for r in rows),
        "top3_hits": sum(r["hit"] or r["expected"] in r["alternatives"][:2] for r in rows),
        "declined": sum(not r["first"] for r in rows),
        "incorrect": sum(bool(r["first"]) and not r["hit"] for r in rows),
        "errors": sum(r["status"] != 200 for r in rows), "engines": dict(Counter(r["engine"] for r in rows)),
        "within_50_ms": sum(r["ms"] <= 50 and r["hit"] and (mode == "preview" or r["cutout"]) for r in rows),
        "p50_ms": round(statistics.median(times), 2),
        "p95_ms": round(statistics.quantiles(times, n=100, method="inclusive")[94] if len(times) > 1 else times[0], 2),
    }


def run(files: list[Path], rounds: int, mode: str) -> dict:
    # Isolate before importing app.main or any cloud snapshot settings.
    with tempfile.TemporaryDirectory(prefix="fridge-bench-") as tmp:
        os.environ.update(DB_PATH=str(Path(tmp) / "test.sqlite"), CLOUDRUN_DB_SYNC="0", WANFAN_REQUIRE_AUTH="true")
        for key in ("WANFAN_TRUSTED_GATEWAY_TOKEN", "WANFAN_GATEWAY_SECRET", "LLM_API_KEY", "VISION_API_KEY"):
            os.environ.pop(key, None)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
        from fastapi.testclient import TestClient

        from app.main import app

        rows = []
        try:
            with TestClient(app, headers={"X-Wx-Openid": "local-benchmark"}) as client:
                client.get("/health").raise_for_status()
                for index in range(rounds):
                    for file in files:
                        rows.append({"round": index + 1, "file": file.name, **measure(client, file, mode)})
        finally:
            if app.state.store is not None:
                app.state.store.close()
    return {
        "first_request_ms": rows[0]["ms"], "all": summary(rows, mode=mode),
        "rounds": [summary(rows[i:i + len(files)], mode=mode) for i in range(0, len(rows), len(files))], "results": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--mode", choices=("fridge", "recipe", "preview"), default="fridge")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--json", type=Path, help="Write detailed local results, including photo names")
    args = parser.parse_args()
    files = sorted(p for p in args.folder.glob("*/*") if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"})
    if not files or args.rounds < 1:
        parser.error("Provide a positive round count and a directory of <expected name>/<photo>.")
    report = run(files, args.rounds, args.mode)
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "results"}, ensure_ascii=False, indent=2))
    totals = report["all"]
    if totals["hits"] < totals["photos"] or (args.mode != "preview" and totals["valid_png"] < totals["photos"]) or totals["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
