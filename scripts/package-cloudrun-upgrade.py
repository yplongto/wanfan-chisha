"""Build a production upgrade archive from the current commit, never from local data."""

from __future__ import annotations

import argparse
import hashlib
import io
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = "deploy/Dockerfile"


def package(destination: Path, *, allow_dirty: bool = True) -> None:
    dirty = subprocess.check_output(
        ["git", "status", "--porcelain", "backend/app", "backend/scripts", "backend/pyproject.toml", DOCKERFILE],
        cwd=ROOT,
        text=True,
    ).strip()
    if dirty:
        msg = (
            "Working tree has uncommitted/untracked changes under backend/ or deploy/Dockerfile.\n"
            "This script packages `git archive HEAD` only — commit new/edited files first (or pass --allow-dirty)!\n"
            + dirty
        )
        if not allow_dirty:
            raise SystemExit("ERROR: " + msg)
        print("WARNING: " + msg, file=sys.stderr)
    source = subprocess.check_output([
        "git", "archive", "--format=zip", "HEAD", "backend/app", "backend/scripts", "backend/pyproject.toml", DOCKERFILE,
    ], cwd=ROOT)
    with ZipFile(io.BytesIO(source)) as src:
        if b"CLOUDRUN_SNAPSHOT_GUARD" not in src.read("backend/app/db_sync.py"):
            raise ValueError("Commit does not support guarded upgrades")
        dockerfile = src.read(DOCKERFILE)
        if dockerfile.count(b"\nUSER 10001:10001") != 1:
            raise ValueError("Review the changed container entry point")
        marker = b"ENV CLOUDRUN_SNAPSHOT_GUARD=" + src.comment
        dockerfile = dockerfile.replace(b"\nUSER 10001:10001", b"\n" + marker + b"\nUSER 10001:10001")
        with ZipFile(destination, "x") as output:
            output.comment = src.comment
            for info in src.infolist():
                data = dockerfile if info.filename == DOCKERFILE else src.read(info)
                info.create_system = 3
                if info.is_dir():
                    info.external_attr = (0o40755 << 16) | 0x10
                else:
                    mode = 0o100755 if ((info.external_attr >> 16) & 0o111) else 0o100644
                    info.external_attr = mode << 16
                output.writestr(info, data)
            # Also mirror guarded Dockerfile at archive root so CloudRun zip uploads
            # default to root build context instead of auto-filling buildDir=backend.
            root_df = ZipInfo("Dockerfile")
            root_df.create_system = 3
            root_df.external_attr = 0o100644 << 16
            output.writestr(root_df, dockerfile)
        backup_key = hashlib.sha256(b"collab-state/wanfan_chisha.db.gz:" + src.comment).hexdigest()
        print("Commit:", src.comment.decode())
        print("Snapshot copy for default storage path: collab-state/backups/" + backup_key + ".db.gz")
        print("Archive SHA-256:", hashlib.sha256(destination.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--allow-dirty", action="store_true", help="Allow packaging HEAD while backend/ or Dockerfile has uncommitted changes.")
    parsed = parser.parse_args()
    package(parsed.destination, allow_dirty=parsed.allow_dirty)
