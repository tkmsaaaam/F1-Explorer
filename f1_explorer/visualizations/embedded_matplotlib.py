"""Translate the single-axis session charts into offline Plotly figure data.

Only the artists used by session reports are supported. No raster image is
rendered, and unsupported artists fail explicitly instead of disappearing.
"""

from __future__ import annotations

import matplotlib.colors as colors
import matplotlib.dates as dates
from matplotlib.collections import LineCollection, PathCollection
from matplotlib.patches import Rectangle
from matplotlib.ticker import FixedLocator
from matplotlib.text import Annotation
from matplotlib.figure import Figure
from matplotlib.typing import ColorType
import numpy as np
import plotly.graph_objects as go


def _color(value: ColorType | np.ndarray) -> str:
    if isinstance(value, np.ndarray):
        if value.shape == (1, 4):
            value = value[0]
        if value.shape == (3,):
            value = (float(value[0]), float(value[1]), float(value[2]))
        elif value.shape == (4,):
            value = (float(value[0]), float(value[1]), float(value[2]), float(value[3]))
        else:
            raise ValueError("A chart color must have three or four channels")
    red, green, blue, alpha = colors.to_rgba(value)
    return f"rgba({round(red * 255)},{round(green * 255)},{round(blue * 255)},{alpha})"


def embed_matplotlib(fig: Figure) -> go.Figure:
    """Preserve data, limits, labels, and map annotations without writing PNG."""
    if len(fig.axes) != 1:
        raise ValueError("Embedded session charts require a single axis")
    ax = fig.axes[0]
    if ax.images:
        raise ValueError("Raster artists cannot be embedded as graph data")
    result = go.Figure()
    x_dates = (isinstance(ax.xaxis.get_major_formatter(), dates.DateFormatter)
               or isinstance(ax.xaxis.get_major_locator(), dates.DateLocator))
    dash = {"--": "dash", ":": "dot", "-.": "dashdot", "-": "solid"}
    legend = ax.get_legend()
    labels: set[str] = set()

    def x_values(values):
        array = np.asarray(values)
        if x_dates and np.issubdtype(array.dtype, np.number):
            return [dates.num2date(value).isoformat() for value in array]
        return array.tolist()

    for line in ax.lines:
        label = line.get_label()
        if not isinstance(label, str):
            raise TypeError("Embedded line labels must be strings")
        linestyle = line.get_linestyle()
        visible_label = legend is not None and not label.startswith("_") and label not in labels
        labels.add(label)
        x = line.get_xdata(orig=False)
        y = line.get_ydata(orig=False)
        if line.get_transform() == ax.get_xaxis_transform():
            low, high = ax.get_ylim()
            y = low + np.asarray(y) * (high - low)
        elif line.get_transform() == ax.get_yaxis_transform():
            low, high = ax.get_xlim()
            x = low + np.asarray(x) * (high - low)
        circles = line.get_marker() == "o"
        result.add_trace(go.Scatter(
            x=x_values(x), y=np.asarray(y).tolist(), name=label,
            mode="lines+markers" if circles else "lines",
            marker=dict(size=line.get_markersize(), color=_color(line.get_color())) if circles else None,
            showlegend=visible_label,
            line=dict(color=_color(line.get_color()), width=line.get_linewidth(),
                      dash=dash.get(linestyle, "solid") if isinstance(linestyle, str) else "solid"),
        ))

    for collection in ax.collections:
        if isinstance(collection, LineCollection):
            segments = collection.get_segments()
            palette = collection.get_colors()
            widths = collection.get_linewidths()
            for index, segment in enumerate(segments):
                result.add_trace(go.Scatter(
                    x=x_values(segment[:, 0]), y=segment[:, 1].tolist(), mode="lines",
                    showlegend=False,
                    line=dict(color=_color(palette[index % len(palette)]),
                              width=float(widths[index % len(widths)])),
                ))
        elif isinstance(collection, PathCollection):
            points = np.asarray(collection.get_offsets())
            faces = collection.get_facecolors()
            edges = collection.get_edgecolors()
            sizes = collection.get_sizes()
            widths = collection.get_linewidths()
            result.add_trace(go.Scatter(
                x=x_values(points[:, 0]), y=points[:, 1].tolist(), mode="markers", showlegend=False,
                marker=dict(
                    size=[float(np.sqrt(sizes[i % len(sizes)])) for i in range(len(points))],
                    color=[_color(faces[i % len(faces)]) for i in range(len(points))],
                    line=dict(color=[_color(edges[i % len(edges)]) for i in range(len(points))],
                              width=float(widths[0])),
                ),
            ))
        else:
            raise ValueError(f"Unsupported session chart collection: {type(collection).__name__}")

    # Assign shapes and annotations together to avoid repeated layout coercion.
    shapes: list[dict[str, object]] = []
    for patch in ax.patches:
        if not isinstance(patch, Rectangle):
            raise ValueError(f"Unsupported session chart patch: {type(patch).__name__}")
        shapes.append(dict(
            type="rect", x0=patch.get_x(), x1=patch.get_x() + patch.get_width(),
            y0=patch.get_y(), y1=patch.get_y() + patch.get_height(),
            fillcolor=_color(patch.get_facecolor()),
            line=dict(color=_color(patch.get_edgecolor()), width=patch.get_linewidth()),
            layer="below",
        ))

    annotations: list[dict[str, object]] = []
    for text in ax.texts:
        x, y = text.xy if isinstance(text, Annotation) else text.get_position()
        anncoords = text.anncoords if isinstance(text, Annotation) else None
        offset_points = isinstance(anncoords, str) and anncoords == "offset points"
        annotations.append(dict(
            x=x_values([x])[0], y=y, text=text.get_text(), showarrow=False,
            font=dict(size=text.get_fontsize(), color=_color(text.get_color()),
                      weight=700 if text.get_fontweight() == "bold" else 400),
            xanchor={"left": "left", "right": "right"}.get(text.get_ha(), "center"),
            yanchor={"top": "top", "bottom": "bottom"}.get(text.get_va(), "middle"),
            xshift=text.get_position()[0] if offset_points else 0,
            yshift=text.get_position()[1] if offset_points else 0,
        ))

    # Include explicitly supplied legend handles, e.g. tyre compounds and N/U.
    if legend is not None:
        for handle, text in zip(legend.legend_handles, legend.get_texts()):
            label = text.get_text()
            if label in labels:
                continue
            color = handle.get_facecolor() if isinstance(handle, Rectangle) else handle.get_color()
            result.add_trace(go.Scatter(x=[None], y=[None], name=label,
                                       mode="markers", marker=dict(color=_color(color))))

    result.update_layout(
        title=ax.get_title(), template="plotly_white",
        shapes=shapes, annotations=annotations,
        legend=dict(title=dict(text=legend.get_title().get_text() if legend is not None else "")),
        xaxis=dict(title=ax.get_xlabel(), range=list(x_values(ax.get_xlim())),
                   visible=ax.axison, showgrid=any(line.get_visible() for line in ax.get_xgridlines())),
        yaxis=dict(title=ax.get_ylabel(), range=list(ax.get_ylim()),
                   visible=ax.axison, showgrid=any(line.get_visible() for line in ax.get_ygridlines())),
    )
    if x_dates:
        result.update_xaxes(type="date", tickformat="%H:%M")
    for name, axis in (("xaxis", ax.xaxis), ("yaxis", ax.yaxis)):
        if isinstance(axis.get_major_locator(), FixedLocator):
            result.layout[name].update(tickmode="array", tickvals=list(axis.get_ticklocs()),
                                       ticktext=[text.get_text() for text in axis.get_ticklabels()])
    if ax.get_aspect() == 1.0:
        result.update_yaxes(scaleanchor="x", scaleratio=1)
        result.update_layout(meta=dict(f1ExplorerKind="trackMap"))
    return result
