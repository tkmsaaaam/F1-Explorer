"""Explicitly invoked end-to-end report checks against a trusted FastF1 cache.

Each case runs the real entrypoint in a temporary directory and reads the
written HTML back, so wiring, serialization, and page assembly are covered.
"""

import json
from pathlib import Path
import shutil

import fastf1
import pytest

import analyze_practice
import analyze_qualifying
import analyze_race
import analyze_season
from f1_explorer import config as config_module
from f1_explorer.analysis_state import manifest_path

from .inputs import input_identity
from .report_metrics import report_metrics, season_metrics

BASELINE = Path(__file__).with_name("expected_reports.json")
CASES = json.loads(BASELINE.read_text(encoding="utf-8"))
ENTRYPOINTS = {
    "FP1": analyze_practice, "SQ": analyze_qualifying, "Q": analyze_qualifying, "R": analyze_race,
}


@pytest.fixture
def workspace(offline_cache, tmp_path, monkeypatch):
    """Run in an empty directory so no local config, image, or report is touched."""
    # Entry points configure ./cache, which would replace the offline session.
    monkeypatch.setattr(config_module, "fast_f1", lambda: None)
    # Cached circuit data varies on the encodings requested when it was stored,
    # and allows only ten minutes of staleness.
    session = fastf1.Cache._requests_session_cached
    session.headers["Accept-Encoding"] = "gzip, deflate"
    session.settings.cache_control = False
    source = Path("cache").resolve()

    def prepare(weekend: str, code: str) -> tuple[dict[str, str], int]:
        path = Path("2026") / weekend
        folder = shutil.copytree(source / path, offline_cache / path)
        event = fastf1.get_event(2026, weekend[11:].replace("_", " "), exact_match=True)
        round_number = int(event.RoundNumber)
        monkeypatch.chdir(tmp_path)
        # Fixed distances: offline runs cannot estimate mini-segment boundaries.
        Path("config.json").write_text(json.dumps({
            "Year": 2026, "Round": round_number, "Session": code, "separator": [1000, 2000, 3000, 4000]}))
        return input_identity(folder), round_number

    return prepare


def _written_html(pattern: str) -> str:
    path, = Path("reports/2026").glob(pattern)
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("case", [case for case in CASES if CASES[case]["session"] != "season"])
def test_session_report(case, workspace):
    baseline = CASES[case]
    code = baseline["session"]
    identity, _ = workspace(baseline["path"], code)
    assert identity == baseline["input"], f"{case}: cache or dependency version changed"
    assert ENTRYPOINTS[code].main() == 0
    html = _written_html("*/*/report.html")
    assert report_metrics(html) == baseline["expected"]
    assert ">確定（Ends）" in html
    # The manifest must identify the same inputs when they are loaded again.
    report, = Path("reports/2026").glob("*/*/report.html")
    assert manifest_path(report.parent).is_file()
    written_at = report.stat().st_mtime_ns
    assert ENTRYPOINTS[code].main() == 0
    assert report.stat().st_mtime_ns == written_at, f"{case}: unchanged report was not reused"


@pytest.mark.parametrize("case", [case for case in CASES if CASES[case]["session"] == "season"])
def test_season_report(case, workspace, monkeypatch):
    baseline = CASES[case]
    identity, round_number = workspace(baseline["path"], "R")
    assert identity == baseline["input"], f"{case}: cache or dependency version changed"
    schedule = fastf1.get_event_schedule(2026, include_testing=False)
    monkeypatch.setattr(fastf1, "get_event_schedule",
                        lambda *args, **kwargs: schedule[schedule["RoundNumber"] == round_number])
    getattr(analyze_season, "__main")()
    assert season_metrics(_written_html("season.html")) == baseline["expected"]
