"""Plotly table whose dropdown swaps the cells between comparison variants."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import plotly.graph_objects as go

Columns = list[list[str]]


def variant_table_figure(
        header: Sequence[str],
        variants: Sequence[tuple[str, Columns]],
        meta: dict[str, Any],
        *,
        active: int = 0,
        column_widths: Sequence[float] | None = None,
        show_single_menu: bool = False,
) -> go.Figure:
    """Build the table showing ``variants[active]`` with one menu entry per variant.

    The menu is omitted for a single variant unless ``show_single_menu`` is set,
    which suits labels that carry information of their own.
    """
    figure = go.Figure(data=[go.Table(
        columnwidth=list(column_widths) if column_widths is not None else None,
        header=go.table.Header(
            values=list(header), fill=go.table.header.Fill(color="lightgrey"), align="center"),
        cells=go.table.Cells(values=variants[active][1], align="center"),
    )])
    figure.update_layout(autosize=True, margin=go.layout.Margin(autoexpand=True), meta=meta)
    if len(variants) > 1 or show_single_menu:
        figure.update_layout(updatemenus=[{
            # Plotly reads the outer list as one entry per trace, so the columns are nested.
            # Setting ``active`` explicitly also stops Plotly from inferring the entry from
            # the cells, which picks the wrong label when two variants hold the same rows.
            "buttons": [
                {"label": label, "method": "update", "args": [{"cells.values": [columns]}, {"updatemenus[0].active": index}]}
                for index, (label, columns) in enumerate(variants)
            ],
            "type": "dropdown", "direction": "down", "x": 0, "y": 1.14, "xanchor": "left", "active": active,
        }])
    return figure


__all__ = ["Columns", "variant_table_figure"]
