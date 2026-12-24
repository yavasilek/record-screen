"""Package the tested one-file executable while allowing shared readers."""
from __future__ import annotations

import hashlib
import sys
import time
import zipfile
from pathlib import Path


def package(exe: Path, target: Path) -> None:
    # An on-access scanner can hold a freshly executed binary for a short time.
    # Recreate only the staging ZIP. Published files are untouched on failure.
    for attempt in range(8):
        try:
            with exe.open("rb") as stream:
                expected = hashlib.file_digest(stream, "sha256").digest()
            with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
                archive.write(exe, arcname=exe.name)
            with zipfile.ZipFile(target) as archive, archive.open(exe.name) as stream:
                if hashlib.file_digest(stream, "sha256").digest() != expected:
                    raise ValueError("Packed executable checksum mismatch")
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(min(0.5 * (attempt + 1), 2))


if __name__ == "__main__":
    package(Path(sys.argv[1]), Path(sys.argv[2]))
