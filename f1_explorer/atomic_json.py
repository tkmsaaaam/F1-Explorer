"""Replace JSON files atomically within their destination directory."""

import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping


def write_json_atomic(target: Path, config: Mapping[str, Any]) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as file:
            temporary = Path(file.name)
            json.dump(dict(config), file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(Path(file.name), target)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
