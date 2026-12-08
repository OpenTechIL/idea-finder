import os
from pathlib import Path


def secret(name: str) -> str | None:
    path = os.getenv(f"{name}_FILE")
    if path:
        return Path(path).read_text(encoding="utf-8").strip() or None
    return os.getenv(name)
