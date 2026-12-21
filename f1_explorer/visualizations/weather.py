import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import pandas as pd
from fastf1.core import Session
from opentelemetry import trace

from f1_explorer.session_quality import loaded_attribute
from f1_explorer.visualizations.output import WarningLoggerLike, save_matplotlib

tracer = trace.get_tracer(__name__)


@tracer.start_as_current_span("execute")
def execute(session: Session, log: WarningLoggerLike, dir_path: str):
    data = loaded_attribute(session, "weather_data")
    if not isinstance(data, pd.DataFrame):
        log.warning("Weather data unavailable; skipping weather charts")
        return
    if "Time" not in data or data["Time"].isna().all():
        log.warning("No weather observation times; skipping weather charts")
        return
    plot_weather(session, log, 'AirTemp', f"{dir_path}/air_temp.png")
    plot_weather(session, log, 'TrackTemp', f"{dir_path}/track_temp.png")
    plot_weather(session, log, 'WindSpeed', f"{dir_path}/wind_speed.png")
    plot_weather(session, log, 'Rainfall', f"{dir_path}/rainfall.png")


@tracer.start_as_current_span("plot_weather")
def plot_weather(session: Session, log: WarningLoggerLike, key: str, filepath: str):
    """気象情報をプロット
    Args:
        session: セッション
        log: ロガー
        key: キー
        filepath: 保存先のパス
    """
    weather = session.weather_data.dropna(subset=["Time"]).sort_values("Time")
    values = pd.to_numeric(weather[key], errors="coerce") if key in weather else None
    if values is None or values.isna().all():
        log.warning(f"Weather data missing {key}; skipping chart")
        return
    # Weather Time is elapsed since stream zero, including pre-session observations.
    origin = loaded_attribute(session, "t0_date")
    if pd.isna(origin):
        log.warning(f"Missing UTC time origin for {key}, skipping chart")
        return
    fig, ax = plt.subplots(figsize=(12.8, 7.2), dpi=150, layout='tight')
    try:
        plt.tight_layout()
        x = list((origin + weather.Time).values)
        y = values.to_numpy(dtype=float, na_value=float("nan"))
        ax.plot(x, y)
        ax.set_xlabel("Time [UTC, HH:MM]")
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        ax.set_ylabel({
            "AirTemp": "Air Temperature [°C]",
            "TrackTemp": "Track Temperature [°C]",
            "WindSpeed": "Wind Speed [m/s]",
            "Rainfall": "Rainfall [0 = dry, 1 = raining]",
        }.get(key, key))
        if key == "Rainfall":
            ax.set_yticks([0, 1], ["0 (dry)", "1 (raining)"])
        plt.gcf().autofmt_xdate()
        ax.grid(True)
        save_matplotlib(fig, filepath, log)
    finally:
        plt.close(fig)
