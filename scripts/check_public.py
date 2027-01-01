"""Inspect files in the Git index. Findings never print matched secrets."""

from io import BytesIO
from pathlib import PurePosixPath
import re
import subprocess

import yaml


PRIVATE = {
    ".local",
    "state",
    "work",
    "reference",
    "traces",
    "dataset",
    "datasets",
    "replay",
    "replays",
    "runs",
    ".venv",
    ".venv-capture",
}
IMAGES = {
    "docs/Framework.png",
    "docs/Framework-Layers.png",
    "docs/Framework-Games.png",
    "docs/Framework-Training.png",
} | {f"docs/{name}-Control-Flow.png" for name in ("Genshin", "Wuthering", "StarRail", "ZZZ")}
IMAGES.update(
    {
        f"docs/{name}.png"
        for name in (
            "StarRail-IA-States",
            "Wuthering-IA-States",
            "ZZZ-IA-States",
            "ZZZ-IA-Routes",
            "NTE-Control-Flow",
        )
    }
)
# Only deterministic diagrams emitted by scripts.render_hsm belong here.
IMAGES.update(
    f"docs/hsm/{game}-{index:02}.png"
    for game, last in (
        ("StarRail", 6),
        ("Wuthering", 6),
        ("ZZZ", 4),
        ("Genshin", 3),
        ("NTE", 3),
        ("SilverPalace", 0),
    )
    for index in range(last + 1)
)
SENSITIVE = re.compile(
    r"(?i)(?:[a-z]:[\\/]+users[\\/]+|/(?:home|users)/[^/\s]+/|"
    r"\b[\w.+-]{1,64}@[\w.-]{1,253}\.[a-z]{2,}\b|(?:github_pat_|ghp_|sk-)[\w-]{18,}|"
    r"-----BEGIN (?:\w+ )*PRIVATE KEY-----|\buid\s*[=:]\s*\d{6,})"
)


def inspect(name, data):
    path = PurePosixPath(name)
    if (
        PRIVATE.intersection(path.parts)
        or path.name.startswith((".env", "replay"))
        or path.suffix in {".log", ".jsonl", ".jpeg", ".jpg", ".mp4", ".key", ".pem", ".pfx"}
    ):
        return "private file type or location"
    if path.suffix == ".png":
        return None if name in IMAGES else "unreviewed image"
    if path.suffix == ".npz":
        import numpy as np

        if path.parts[0] != "models":
            return "unexpected model location"
        with np.load(BytesIO(data), allow_pickle=False) as bank:
            for key in bank:
                if key in {
                    "hashes",
                    "runs",
                    "region",
                    "ENTRY_1",
                    "GOLD_0",
                    "GOLD_1",
                } or key.startswith("counts_"):
                    return "session or account-specific model field"
                if path.parts[1] == "starrail" and key.endswith("0"):
                    labels = bank[key].tolist()
                    if labels != sorted(labels):
                        return "unsorted source glyphs"
                if bank[key].dtype.kind == "U" and SENSITIVE.search(str(bank[key].tolist())):
                    return "sensitive model label"
        return None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        return "unreviewed binary"
    if SENSITIVE.search(text):
        return "possible private value"
    if path.parts[0] == "profiles" and path.suffix == ".yaml":
        config = yaml.safe_load(text)
        for field in ("executable", "launcher", "icon"):
            if field in config and not config[field].startswith("C:\\Example\\"):
                return "non-example installation path"
    return None


def main():
    # One batch reads exactly the staged objects, even for modified working files.
    index = subprocess.check_output(["git", "ls-files", "-s", "-z"])
    entries = []
    for row in filter(None, index.split(b"\0")):
        info, name = row.split(b"\t", 1)
        mode, oid, stage = info.split()
        if stage != b"0" or mode not in (b"100644", b"100755"):
            raise SystemExit("Unresolved entry, link or nested repository")
        entries.append((oid, name.decode("utf8")))
    request = b"".join(oid + b"\n" for oid, _ in entries)
    stream = BytesIO(subprocess.check_output(["git", "cat-file", "--batch"], input=request))
    errors = []
    for oid, name in entries:
        actual, kind, size = stream.readline().split()
        if actual != oid or kind != b"blob":
            raise SystemExit("Unexpected Git object")
        data = stream.read(int(size))
        if stream.read(1) != b"\n":
            raise SystemExit("Truncated Git object")
        result = inspect(name, data)
        if result:
            errors.append(f"{name}: {result}")
    if errors:
        raise SystemExit("\n".join(errors))
    print("Public index checks passed. Review new model features and diagrams manually.")


if __name__ == "__main__":
    main()
