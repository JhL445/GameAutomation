"""Install just the reviewed ONNX file from a local model or a RapidOCR wheel."""

import argparse
import hashlib
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from visual_processing.l3_ocr import DEFAULT, SHA256, WEIGHT


def install(source=None):
    if source:
        data = source.read_bytes()
    else:
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "download",
                    "--only-binary=:all:",
                    "--no-deps",
                    "--dest",
                    folder,
                    "rapidocr==3.10.1",
                ],
                check=True,
            )
            (wheel,) = Path(folder).glob("rapidocr-*.whl")
            with zipfile.ZipFile(wheel) as archive:
                data = archive.read("rapidocr/models/" + WEIGHT)
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("Unexpected OCR weight digest")
    DEFAULT.parent.mkdir(parents=True, exist_ok=True)
    if DEFAULT.exists() and DEFAULT.read_bytes() == data:
        return
    with DEFAULT.open("xb") as f:
        f.write(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-file", type=Path)
    install(parser.parse_args().from_file)
    print("Verified", WEIGHT, SHA256)
