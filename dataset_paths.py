"""Local trace/model storage. No filesystem writes or game dependencies on import."""

import json
import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
SETTING = "GAMEAUTOMATION_DATASET"


def dataset_root(project=PROJECT, env=os.environ):
    """Resolve once per process. An unavailable configured drive must not split a run."""
    config = project / ".local" / "dataset.json"
    if SETTING in env:
        value = env[SETTING]
    else:
        try:
            raw = config.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return project / "traces"
        value = json.loads(raw)["root"]
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError(f"{SETTING} or {config} must specify an absolute directory")
    path = Path(value).resolve(strict=True)
    if not path.is_dir() or path == path.parent or path == project.resolve():
        raise ValueError("Choose a dedicated dataset directory")
    return path


DATASET = dataset_root()


def dataset_path(value):
    """Keep legacy CLI examples using traces/… usable after relocation."""
    path = Path(value)
    if path.parts and path.parts[0] == "traces" and ".." not in path.parts:
        return DATASET.joinpath(*path.parts[1:])
    return path


if __name__ == "__main__":
    print(DATASET)
