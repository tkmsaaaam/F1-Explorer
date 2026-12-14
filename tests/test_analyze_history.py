from unittest.mock import Mock, patch

import plotly.graph_objects as go
import pytest

import analyze_history


@pytest.mark.parametrize("save_table, filename, heading, columns", [
    (analyze_history.__save_count, "count.png", "Driver", [
        ["Zed", "Amy", "Cy", None], [2, 2, 1, 1], [0, 2, 0, 0], [2, 0, 1, 1],
    ]),
    (analyze_history.__save_team_count, "team_count.png", "Team", [
        ["Zulu", "Amber", "Red", None], [2, 2, 1, 1], [0, 1, 0, 1], [2, 1, 1, 0],
    ]),
])
def test_win_tables_rank_all_cached_years_by_total_then_first_seen(
    tmp_path, monkeypatch, save_table, filename, heading, columns,
):
    monkeypatch.chdir(tmp_path)
    cache = {
        "2021": {
            "1": {"winner": "Cy", "team": "Red"},
            "2": {"winner": "Zed", "team": "Zulu"},
            "3": {"winner": "Zed", "team": "Amber"},
            "4": {"team": "Zulu"},
        },
        "2020": {
            "1": {"winner": "Amy", "team": "Amber"},
            "2": {"winner": "Amy"},
        },
    }
    monkeypatch.setattr(analyze_history, "load_gp_data", lambda: cache)
    with patch.object(go.Figure, "write_image", autospec=True) as write_image:
        save_table(Mock(), start_year=1990, end_year=1991)

    figure = write_image.call_args.args[0]
    write_image.assert_called_once_with(
        figure, f"./images/winners-1990-1991/{filename}", width=1920, height=2160,
    )
    table = figure.data[0]
    assert list(table.header.values) == [heading, "Total", "2020", "2021"]
    assert [list(column) for column in table.cells.values] == columns
    stripes = ["#ffffff", "#f9f9f9", "#ffffff", "#f9f9f9"]
    assert [list(colors) for colors in table.cells.fill.color] == [stripes] * 4
