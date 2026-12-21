"""Explicitly invoked local tests against a trusted FastF1 cache."""

import hashlib
import json
from pathlib import Path
import shutil
import socket
from tempfile import TemporaryDirectory

import fastf1
import pandas as pd
import pytest

from .metrics import session_metrics

BASELINE = Path(__file__).with_name("expected.json")
CASES = json.loads(BASELINE.read_text(encoding="utf-8"))


@pytest.fixture
def offline_cache():
    def blocked(*args, **kwargs):
        pytest.fail("Network access attempted during offline regression")

    with TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket.socket, "connect", blocked)
        patch.setattr(socket.socket, "connect_ex", blocked)
        patch.setattr(socket, "getaddrinfo", blocked)
        cache = Path(tmp)
        source = Path("cache")
        shutil.copyfile(source / "fastf1_http_cache.sqlite", cache / "fastf1_http_cache.sqlite")
        fastf1.Cache.configure(cache_dir=str(cache))
        fastf1.Cache.offline_mode(True)
        yield cache


@pytest.mark.parametrize("case", CASES)
def test_session(case, offline_cache):
    baseline = CASES[case]
    path = Path("2026") / baseline["path"]
    folder = shutil.copytree(Path("cache") / path, offline_cache / path)
    digest = hashlib.sha256()
    for file in sorted(folder.glob("*.ff1pkl")):
        digest.update(file.name.encode())
        with file.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    inputs = {"fastf1": fastf1.__version__, "pandas": pd.__version__, "sha256": digest.hexdigest()}
    assert inputs == baseline["input"], f"{case}: cache or dependency version changed"

    event = path.parent.name[11:].replace("_", " ")
    name = path.name[11:].replace("_", " ")
    session = fastf1.get_session(2026, event, name, backend="fastf1", exact_match=True)
    assert session.api_path == f"/static/{path}/"
    # Weather timestamps need the stream origin derived from telemetry.
    session.load(telemetry=(folder / "car_data.ff1pkl").is_file())
    actual = session_metrics(session, offline_cache)
    if case == "FP2":
        assert actual["best_lap_ms"]["PIA"] == 86055
    assert actual == baseline["expected"]
