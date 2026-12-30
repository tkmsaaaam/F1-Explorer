"""Identity of the cached inputs behind a regression baseline."""

import hashlib
from pathlib import Path

import fastf1
import pandas as pd


def input_identity(folder: Path) -> dict[str, str]:
    """Digest every parsed cache file below ``folder`` with the library versions."""
    digest = hashlib.sha256()
    for file in sorted(folder.rglob("*.ff1pkl")):
        digest.update(file.relative_to(folder).as_posix().encode())
        with file.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return {"fastf1": fastf1.__version__, "pandas": pd.__version__, "sha256": digest.hexdigest()}
