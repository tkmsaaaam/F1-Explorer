"""Explicitly invoked local tests against a trusted FastF1 cache."""

import json
from pathlib import Path
import shutil

import fastf1
import pytest

from .inputs import input_identity
from .metrics import session_metrics

BASELINE = Path(__file__).with_name("expected.json")
CASES = json.loads(BASELINE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES)
def test_session(case, offline_cache):
    baseline = CASES[case]
    path = Path("2026") / baseline["path"]
    folder = shutil.copytree(Path("cache") / path, offline_cache / path)
    assert input_identity(folder) == baseline["input"], f"{case}: cache or dependency version changed"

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
