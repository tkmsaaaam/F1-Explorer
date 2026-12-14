from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from analyze_batch import AnalysisJob, command_for, parse_plan, run_jobs, write_config


def test_parse_plan_expands_order_and_deduplicates() -> None:
    jobs = parse_plan([
        {"year": 2026, "gp": [
            {"number": 13, "sessions": ["fp1", "Q", "Q"]},
            {"round": 14, "sessions": ["S", "R"]},
        ]},
    ])
    assert jobs == [
        AnalysisJob(2026, 13, "FP1"),
        AnalysisJob(2026, 13, "Q"),
        AnalysisJob(2026, 14, "S"),
        AnalysisJob(2026, 14, "R"),
    ]


def test_parse_plan_rejects_unknown_session() -> None:
    with pytest.raises(ValueError, match="unsupported session"):
        parse_plan([{"year": 2026, "gp": [{"number": 1, "sessions": ["X"]}]}])


def test_command_routes_sessions_and_only_refreshes_supported_analyzers() -> None:
    assert command_for(
        AnalysisJob(2026, 1, "FP2"), python="python", force=True, refresh_separators=True
    ) == ["python", "analyze_practice.py", "--force", "--refresh-separators"]
    assert command_for(
        AnalysisJob(2026, 1, "R"), python="python", refresh_separators=True
    ) == ["python", "analyze_race.py"]


def test_run_jobs_updates_sequentially_and_restores_only_selection(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "Year": 2025,
        "Round": 1,
        "Session": "FP1",
        "separator": [500],
        "separators": {"2025": {"Suzuka": [42]}},
        "custom": {"keep": True},
    }), encoding="utf-8")
    observed = []

    def run(command, cwd, check):
        current = json.loads(config_path.read_text())
        observed.append((current["Year"], current["Round"], current["Session"], command))
        current["separators"].setdefault(str(current["Year"]), {})[current["Session"]] = [123.4]
        config_path.write_text(json.dumps(current), encoding="utf-8")
        return SimpleNamespace(returncode=0)

    jobs = [AnalysisJob(2026, 13, "FP1"), AnalysisJob(2026, 13, "Q")]
    with patch("analyze_batch.subprocess.run", side_effect=run):
        assert run_jobs(
            jobs,
            config_path=config_path,
            repo_root=tmp_path,
            python="python",
        ) == 0

    assert [(year, rnd, session) for year, rnd, session, _ in observed] == [
        (2026, 13, "FP1"),
        (2026, 13, "Q"),
    ]
    restored = json.loads(config_path.read_text())
    assert (restored["Year"], restored["Round"], restored["Session"]) == (2025, 1, "FP1")
    assert restored["custom"] == {"keep": True}
    assert config_path.read_bytes().endswith(b"\n")
    assert restored["separator"] == [500]
    assert restored["separators"]["2025"] == {"Suzuka": [42]}
    assert restored["separators"]["2026"] == {"FP1": [123.4], "Q": [123.4]}


def test_failed_job_returns_one_and_fail_fast_stops(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    original = {"Year": 2025, "Round": 1, "Session": "R"}
    config_path.write_text(json.dumps(original), encoding="utf-8")

    def run(*args, **kwargs):
        return SimpleNamespace(returncode=7)

    with patch("analyze_batch.subprocess.run", side_effect=run) as run_mock:
        result = run_jobs(
            [AnalysisJob(2026, 1, "FP1"), AnalysisJob(2026, 1, "Q")],
            config_path=config_path,
            repo_root=tmp_path,
            fail_fast=True,
        )
    assert result == 1
    assert run_mock.call_count == 1
    assert json.loads(config_path.read_text()) == original


def test_batch_continues_after_failure_and_reports_nonzero(tmp_path: Path, capsys) -> None:
    config_path = tmp_path / "config.json"
    original = {"Year": 2025, "Round": 1, "Session": "R", "custom": "keep"}
    config_path.write_text(json.dumps(original), encoding="utf-8")
    jobs = [AnalysisJob(2026, 1, code) for code in ("FP1", "Q", "R")]
    with patch("analyze_batch.subprocess.run", side_effect=[
        SimpleNamespace(returncode=1), SimpleNamespace(returncode=0), SimpleNamespace(returncode=0),
    ]) as run_mock:
        assert run_jobs(jobs, config_path=config_path, repo_root=tmp_path) == 1
    assert run_mock.call_count == 3
    assert "Completed with 1 failed job(s)." in capsys.readouterr().err
    assert json.loads(config_path.read_text()) == original


def test_run_jobs_restores_config_when_subprocess_raises(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    original = {"Year": 2025, "Round": 1, "Session": "R"}
    config_path.write_text(json.dumps(original), encoding="utf-8")

    def run(*args, **kwargs):
        raise RuntimeError("runner stopped")

    with patch("analyze_batch.subprocess.run", side_effect=run), pytest.raises(RuntimeError):
        run_jobs([AnalysisJob(2026, 1, "FP1")], config_path=config_path, repo_root=tmp_path)

    assert json.loads(config_path.read_text()) == original


def test_write_config_replace_failure_preserves_original_and_removes_temporary_file(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.json"
    original_bytes = b'{"Year":2025,"custom":"preserve"}\n'
    config_path.write_bytes(original_bytes)

    def fail_replace(source, target):
        assert Path(source).parent == config_path.parent
        assert Path(target) == config_path
        raise OSError("replacement failed")

    with patch.object(os, "replace", side_effect=fail_replace), pytest.raises(
        OSError, match="replacement failed"
    ):
        write_config(config_path, {"Year": 2026, "custom": "updated"})

    assert config_path.read_bytes() == original_bytes
    assert list(tmp_path.iterdir()) == [config_path]
