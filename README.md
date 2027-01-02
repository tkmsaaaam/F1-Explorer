# F1-Explorer

F1-Explorer is a data analysis and visualization toolkit for Formula 1 data, leveraging the FastF1 library. It provides
tools for both historical session analysis and real-time telemetry tracking during live race sessions.

## Data sources

* [FastF1](https://docs.fastf1.dev/) provides session results, lap timing, and telemetry used by the analysis tools.
* The [Formula 1 Live Timing archive (2025 season index)](https://livetiming.formula1.com/static/2025/Index.json) provides timing data used to estimate mini-segment boundaries. The code selects the season index for the year being analyzed.

---

## Project Structure

The repository is organized into the following components:

### Analysis entrypoints

* **[analyze_practice.py](analyze_practice.py)**: Script for analyzing Free Practice sessions. It focuses on long-run
  pace and consistency.
* **[analyze_qualifying.py](analyze_qualifying.py)**: Script for analyzing Qualifying sessions, including flying lap
  comparisons.
* **[analyze_race.py](analyze_race.py)**: Generates Race and Sprint reports. The lap table shows official lap times and
  observed interval breakdowns around pit stops. See the [race report specification](specs/RACE.md) for timing and
  missing-data rules.
* **[analyze_season.py](analyze_season.py)**: Script for visualizing season-long trends, such as championship points
  transitions.
* **[f1_explorer/](f1_explorer/)**: Shared configuration, analysis state, constants and separator logic.
* **[f1_explorer/visualizations/](f1_explorer/visualizations/)**: A directory containing core visualization methods. The analysis scripts above
  call functions from
  this directory to generate plots.
* **[segment_analysis.py](f1_explorer/visualizations/segment_analysis.py)**: Segment layouts, maps, and tables. Numerical metrics remain in segment_metrics.py.
* **[templates/template.html](templates/template.html)**: Shared HTML layout for session reports; the browser runtime in [templates/report_runtime/](templates/report_runtime/) is inlined into each offline report.

### Live tracking

* **[live.py](live.py)**: Subscribes to the live data stream during race sessions, receiving JSON-like text information.
* **[tracker/](tracker)**: Contains tools to parse the data received by live.py and visualize it as graphs in real-time.
  Driver labels, colors and line styles follow the year of the received timestamps, so replays keep their own season.
  Cars missing from `f1_explorer/constants.py` are drawn as solid gray lines labeled with the car number.

---

## Setup

Use [mise](https://mise.jdx.dev/) to manage Python 3.15 and the standard
library's `venv` to isolate dependencies in `.venv`. The repository pins
Python 3.15.3 in [`.python-version`](.python-version) and FastF1 3.10.0
and pandas 3.1.2 in [`requirements.txt`](requirements.txt).
FastF1 3.10 requires pandas 3.x on Python 3.15.

Run these commands from the repository root in a fresh shell. If you have
a Python 3.14 virtual environment, move it aside before creating the new one.

```bash
mise install "python@$(cat .python-version)"
mise exec "python@$(cat .python-version)" -- python -m venv .venv
source .venv/bin/activate
python -m pip install --only-binary=cryptography -r requirements.txt
python -m pip check
```

The explicit version also works when mise's automatic `.python-version`
detection is disabled. On Intel Macs the binary option avoids a local Rust
build of FastF1's `cryptography` dependency. In subsequent shells, run
`source .venv/bin/activate` before using the `python` commands below.

### F1 account sign-in

Before downloading live timing data, sign in from an interactive terminal
with the virtual environment active. Enter your email and password at the
prompts. Keep credentials out of `config.json` and the repository.

```bash
python -m fastf1 auth f1tv --authenticate
python -m fastf1 auth f1tv --status
```

FastF1 reuses the stored token for session downloads and the official timing
archive used for mini-segment estimation. Check the token expiry and subscription
status if a fresh download fails. Cached sessions may still work without sign-in.

## Tests and coverage

Node.js must be available on PATH for the report HTML JavaScript tests.
Those tests are skipped when Node.js is unavailable.

Run a focused test or the full suite through Coverage.py, then print the summary:

```bash
.venv/bin/python -m pytest tests/test_report.py -q -W error::DeprecationWarning
.venv/bin/python -m coverage run -m pytest tests -q -W error::DeprecationWarning
.venv/bin/python -m coverage report -m
```

To generate a detailed HTML coverage report, run:

```bash
.venv/bin/python -m coverage html
```

Open `htmlcov/index.html` in a browser to view it. The `-W` option makes
deprecation warnings fail the test run.

### Local offline regression tests

Run these suites in their own processes from the repository root. Ordinary
pytest discovery excludes them. Use only a trusted FastF1 cache because FastF1
reads pickled data. Stop cache writers before copying and allow about 2 GB of
temporary disk space per process for the current snapshot.

```bash
MPLBACKEND=Agg .venv/bin/python -m pytest tests/real_data/regression.py -q -W error::DeprecationWarning
MPLBACKEND=Agg .venv/bin/python -m pytest tests/real_data/reports.py -q -W error::DeprecationWarning
```

Each case copies the HTTP database and the cached sessions it needs from
`cache/` into a fresh temporary directory. The fixture enables FastF1 offline
mode and blocks DNS lookups and socket connections. Missing cache inputs fail
the check. No personal `config.json` is needed.

`regression.py` checks metric calculations. Its
[expected results](tests/real_data/expected.json) pair the FastF1 and pandas
versions and parsed cache SHA-256 with report metrics. The 2026 Abu Dhabi
weekend covers deleted laps and personal bests, including PIA's valid FP2
1:26.055. Practice and qualifying use fixed distance boundaries to check
interpolated segment times. Weather checks compare plotted UTC timestamps
and values before conversion to Plotly. The cached Abu Dhabi race lacks weather,
so it checks chart omission. The Dutch Sprint covers rain and the Italian
race covers red flags, SC/VSC, lapped cars and retirements.

`reports.py` runs the real entrypoints in a temporary directory and reads the
written HTML back. It takes several minutes; add `-k "Miami and Race"` or
another case name to split the run across processes. Its
[expected results](tests/real_data/expected_reports.json) hold the headline
metrics, every card with its trace count, and the cells of R-18, R-20, R-21,
P-32 and Q-27 for each menu entry: the leading rows plus a SHA-256 of all rows.
R-19 is sampled for two pairs. The 2026 Miami weekend covers practice,
qualifying with a disqualified car, the race, and the season page's teammate
comparison; Singapore Sprint Qualifying covers outdated official times. Each
session case also runs its entrypoint again and requires the unchanged report
to be reused.
Mini-segment boundaries are fixed because they cannot be estimated offline, so
their estimation is not covered. PNG export needs the local Chrome that Kaleido
uses.

If the input version changes, review the cache changes and the new metrics
before updating the corresponding baseline together. Keep raw caches local.

### Local browser tests

The Node.js tests replace Plotly with a small mock. This suite opens reports in
headless Chrome with the bundled Plotly instead, and is also excluded from
ordinary discovery. It needs the Chrome that Kaleido uses, but no FastF1 cache.

```bash
MPLBACKEND=Agg .venv/bin/python -m pytest tests/browser/controls.py -q -W error::DeprecationWarning
```

It builds reports from small synthetic sessions and covers R-18 to R-21, P-32
and Q-27. Menus and buttons are clicked with real mouse events, so an entry
that is off screen or covered fails the check. The drawn cells, menu labels,
pair markers and Y-range sliders are compared with the data embedded in the
report. It also covers sorting, CSV download, restoring a shared URL in a new
tab, and changing the URL of an open page. Any script error fails the test.
Run it after changing `templates/report_runtime/`, a menu, or the Plotly version.

## Configuration

Before running the scripts, create a local configuration file:

1. Locate the [sample.config.json](sample.config.json) file in the root directory.
2. Create a copy of it and rename it to [config.json](config.json).
3. Set `Year`, `Round`, and `Session` in `config.json` for the session you want to analyze.

```bash
cp sample.config.json config.json
```

To compare two seasons, set `RoundName` in `config.json` to a Grand Prix name
that FastF1 recognizes in both years. With the sample settings, the following
command compares FP1 in Australia for 2026 and 2025. It uses the same
`RoundName` and `Session` even if the round number changes between seasons.
The single-session analysis scripts use the numeric `Round` field.

```bash
python compare.py
```

Set `F1_LOG_LEVEL` to a Python logging level such as `DEBUG`, `INFO`, or
`WARNING` to control standard Python logging, including FastF1, Kaleido, and
Choreographer. This does not change the application's structlog output. Without this
environment variable, FastF1, Kaleido, and Choreographer logs default to
`WARNING`.

## Usage

### Historical Data Analysis

Run entrypoints from the repository root so relative paths for `config.json`, `cache/`, and outputs resolve correctly. Historical analysis creates `cache/` on first use.

```bash
# For Free Practice analysis
python analyze_practice.py

# For Qualifying analysis
python analyze_qualifying.py

# For Race or Sprint analysis
python analyze_race.py

# For Season points and trends
python analyze_season.py

# Run multiple sessions from a JSON plan
python analyze_batch.py sample.analysis-plan.json
```

Season analysis is written as a self-contained offline report at
`reports/<year>/season.html`. Interactive charts and the points/events table
images are embedded in that single HTML file.
The points table retains the sprint points total and lists points for each venue
below it in sprint calendar order. The championship total includes both race and sprint points,
including sprint points for drivers whose race results are unavailable.

The season report also includes recorded completed-lap counts for FP1–FP3,
SQ, S, Q and R, plus estimated qualifying-attack attempts for each practice
and qualifying segment. Attack estimates compare a driver's laps and first
sector against that driver's best accurate lap and first sector on the same
compound. In practice, four or more consecutive representative laps are
marked as purpose-uncertain to avoid counting a long run as repeated attacks.
Deleted laps and partial laps can count when their timing supports an attempt.
These estimates do not identify every aborted lap; their thresholds are
documented in [specs/SEASON.md](specs/SEASON.md). The report distinguishes
missing data, non-participation, and provisional totals. If a driver has both
known and unknown tyre compounds, the attack count shows the estimate from
usable compounds with an asterisk. A missing lap-number or end-time column
makes the completed-lap count unavailable.

The teammate section compares the two cars of every team in the configured year,
with separate totals for Qualifying, Sprint Qualifying, Race and Sprint.
Qualifying uses the last segment in which both drivers set a time. Race
head-to-heads count only events both drivers finished; retirements, non-starts,
disqualifications, cars running but not classified and missing results are listed
separately. Race pace is
compared on the same lap and compound with tyre ages within three laps.
Substitutions and mid-season moves form separate pairs. Set `Year` in
`config.json` to generate another season.

Race and Sprint gap tables use actual lap numbers from 1 through the last
recorded lap across all drivers. Missing laps or comparison cars display `---`;
the leader's gap to the car ahead is also `---`, while its gap to the leader is zero.
All four Race/Sprint gap charts and tables follow the official session result
order. Drivers without a result rank follow in fastest-lap order, computed
excluding deleted laps; ties and drivers without either rank are ordered by
driver-number string.

A lap that records a number stays eligible even when its lap time,
session-elapsed time, or position is missing. Each chart shows the laps whose
own required values exist and never substitutes zero or interpolated times:
missing positions leave a line gap in the lap-position history, laps missing
only their lap time still appear in position and gap charts, and laps without
a session-elapsed time or position provide no gap value (`---` in the tables,
line gaps in the graphs).

When every Race or Sprint lap time is missing, the report omits R-02, R-07,
R-18, and R-20; R-19 is omitted when fewer than two cars have valid crossing
times (`Laps.Time`). Other charts and race logs continue, and the incomplete
output is ineligible for reuse.

R-18 compares race pace for each driver, stint, and compound using adopted lap
count, median, best, interquartile range (IQR), and the median difference from
the race winner on the same compound and comparison conditions. A positive
difference means slower than the reference car. Start lap, pit in/out, deleted
and inaccurate laps, SC/VSC, red and yellow flags, other non-green track
statuses, and missing values are excluded with their reasons recorded in the
card's collapsible evidence. By default the card aligns lap numbers (drivers
covering at least half the recorded lap distance) and tyre life (stints with
three or more candidate laps on the same compound). A dropdown switches between
three alignment levels and optional traffic exclusion, where a lap is flagged
when its same-lap crossing gap to the car ahead is under 1.000 seconds. Sort and
CSV export follow the selected variant. Fuel, track evolution, and weather are
not corrected, so these figures are not a pure tyre-degradation measurement.

R-19 plots the same-lap crossing-time difference (`A−B` in seconds) between
any two cars selected from two dropdowns, initially the first two drivers in
official result order. A positive value means A crossed that lap later than B;
a negative value means A was ahead. It uses the same `GapObservation` basis as
R-03–06, not the on-track distance or official live gap, and keeps missing
timestamps as labelled gaps rather than zeros. Pit stops, tyre changes,
steward penalties (imposed and served), and running-position reversals are
overlaid as distinct markers; session-wide red flags, safety cars, and virtual
safety cars appear as shaded lap bands. The collapsible note lists the symbol
legend, missing-reason codes, flag spans, and events for the initially selected
pair. Selecting the same car in both menus swaps the other menu to a different
car, updates the Y-axis range and slider to the selected pair, and restores both
selections from the URL fragment's `tab` entries.

P-32 (Practice) and R-20 (Race/Sprint) report each stint's pace change against
tyre usage as a least-squares slope [s/lap] with a two-sided 95% t confidence
interval, sample count, and excluded-lap count. P-32 uses the same laps as the
P-07 long-run selection; R-20 uses the same base exclusions and optional 1.000 s
traffic estimate as R-18. Excluded laps and their reason codes are listed in
each card's collapsible note, and R-20's exclusion menu is saved in the URL
fragment's `tab` entries. Because fuel consumption, track evolution, weather,
and traffic are not corrected, these slopes are observed stint pace changes,
not pure tyre degradation.

R-21 compares pit-window pairs where one car (A) stops first and the other (B)
follows 1–6 laps later. It measures the same-lap crossing difference `A−B [s]`
from the lap before A's in-lap to B's out-lap and partitions each car's elapsed
time into old-tyre laps, in-lap drive, pit-lane transit, out-lap drive, and
new-tyre laps without overlap, so the five phase differences sum to the net
change. Negative net values mean A gained (undercut); positive values mean B
gained (overcut). Pit-lane transit is R-09's entry-to-exit time, not net pit
loss or stationary work time. SC/VSC/flag laps and the R-18 traffic estimate
are annotated rather than corrected, incomplete windows are listed with reason
codes, and the stop-gap menu is restored from the URL fragment's `tab` entries.

Q-27 (Qualifying/Sprint Qualifying) measures how complete each car's attack
laps were within Q1, Q2, and Q3. An attack is a timed lap without pit in/out
within 107% of the car's own fastest such lap in that segment. The table shows
valid and deleted attacks, the gap from the segment's theoretical best split by
sector, the change on the final attack, per-sector repeatability (median minus
best), and the gap to the slowest advancing time. Segment times come from
undeleted laps, with session results as a fallback and for cars without any
deletion data, so ranks can differ from the classification after a
disqualification or penalty. Excluded laps, cutlines, and missing-cutline
reasons are listed in the collapsible note. Track evolution, tow, fuel, and
tyres are not corrected.

Session analyses write independent offline reports to
`reports/<year>/<round>_<location>/<session>/report.html`. Open
`reports/index.html` to select a year, Grand Prix, and session. The index is
updated when a session report is written. To rebuild it from existing reports,
run `python -m f1_explorer.visualizations.report_index` from the repository root.

#### Session data quality

The **データ品質** panel above the navigation shows the last session status,
deleted laps, cars with nonempty telemetry and position data, timed weather
observations, and the source of mini-segment boundaries. The session is marked
確定 when its status sequence ends with `Finalised`, or with `Ends` directly
after `Finished` or `Finalised`. A last status of `Finished` is also 確定 except
in Qualifying and Sprint Qualifying, where Q1 and Q2 end with the same status
before the next segment starts. Anything else, including a red flag or a break
that was the last recorded status, is 未確定. This describes session timing, not
the outcome of subsequent steward decisions. Race and Sprint do not use boundaries.

The header gives the HTML generation time. The panel shows when FastF1
finished loading the session (including cache reads) in UTC, plus Python,
FastF1 and pandas versions. Reusing an existing report retains both timestamps.
Rebuilding from PNGs alone does not reconstruct session diagnostics.

Expand the lists for missing data, deleted laps, FastF1-generated laps and
tyre stint repairs, accuracy flags, or omitted figures. Entries identify the
car and lap when available. FastF1 3.10 reports stint repairs by car only.
If FastF1 warnings are disabled, the panel marks the repair log as unavailable.
Missing or blank race control messages or entirely unknown deletion flags display
判定不可. Partial deletion counts show the number of undecided laps.
Lap numbers come from FastF1's `LapNumber`. The original `DeletedReason`
text can refer to a different lap.
A missing figure with no recorded explanation is marked 原因未記録.

Weather charts use the UTC start of the timing stream (`session.t0_date`)
plus each observation's elapsed `Time`. The stream can begin before the
scheduled start. If its UTC origin is unavailable, the report omits the
weather charts and explains why in the panel.

#### Report navigation and reusable state

A freshly loaded session also shows a **主要指標** panel with the fastest valid
lap (driver, time and lap number), race winner when results are available,
timed-lap count versus total laps, number of drivers, pit-in count, and best
sector times. Deleted laps and invalid or missing times never contribute;
laps with an unknown deletion flag are reported separately. The panel sits
between the data-quality panel and the navigation, and is not counted as a
figure card.

A **同じ開催** bar links to other `report.html` files in the same event
directory in session order (FP1–FP3, SQ, Sprint, Q, Race), with the current
session marked `aria-current="page"`, plus `../../index.html` when present.
Directory names are URL-encoded, so reports work offline with spaces in event
names.

Each plain table card has a sort selector (`並び替え`), an ascending/descending
toggle, and a `CSV出力` button. Sorting handles numeric values, `m:ss.sss`
times, text and missing markers (`—`, `---`, `削除`, blank), keeping missing cells
last; cell colors and rows stay aligned. CSV export uses UTF-8 with BOM and
CRLF, strips HTML markup, and reflects the currently displayed columns and
row order (including the Race/Sprint driver filter). Tabbed best-lap result
cards keep their own Plotly menus instead of table controls.

Selections are encoded in the URL fragment so a shared link restores the
view. The format is
`#<anchor>&drivers=<numbers>&lap=<label>&tab=<anchor>:<menu>:<button>&sort=<anchor>:<column>:<asc|desc>`:

- `drivers`: comma-separated car numbers for R-02 and R-08 (`none` clears all;
  omitted means all).
- `lap`: button label for lap/sector menus (`ラップ`, `S1`, `Q1`, …); a label
  such as `Q1` matches `Q1 · ラップ`.
- `tab`: menu selection on a card, using its `figure-card` id, a zero-based
  menu index, and a zero-based button index; repeatable.
- `sort`: sorted column index and direction for one table card; repeatable.

In-page anchor links preserve these parameters and `hashchange` reapplies
them, so navigating within a report does not discard the selected cars or
tabs. Fragment parameters are ignored when they do not match a control on the
current page.

To preview a selection of session reports under the GitHub Pages project path,
start with an empty directory and rebuild the index there. Replace the example
path with a report you have generated. Run these commands from the repository
root with the virtual environment active.

```bash
preview=$(mktemp -d)
site="$preview/F1-Explorer"
session='2026/21_Las Vegas/Qualifying'
mkdir -p "$site/$session"
cp "reports/$session/report.html" "$site/$session/"
python -c 'import sys; from f1_explorer.visualizations.report_index import build_index; build_index(sys.argv[1])' "$site"
du -sh "$site"
find "$site" -type f
python -m http.server 8000 --bind 127.0.0.1 --directory "$preview"
```

Open `http://127.0.0.1:8000/F1-Explorer/` and follow the report link. For an
offline check, open the staged `index.html` directly with networking disabled
and toggle a chart legend. Repeat the copy step for each selected session
before rebuilding the index. Keep only the new index and the selected HTML
files. Review embedded data before sharing. The preview does not publish
anything. For [branch-based GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site),
put the contents of `$site` at the root of a dedicated `gh-pages` branch and
select that branch and `/(root)` in Settings → Pages. GitHub supplies the
`/F1-Explorer/` prefix.

The pit-time table counts stops with matching consecutive laps and complete,
chronologically ordered pit-in, lap-start, and pit-out timestamps. With no valid
stops, it shows count 0 and `—` for the mean, minimum, and maximum. Missing lap
times are shown as `—` while valid pit durations remain in the statistics.

Optional flat-out and ideal-best charts omit drivers whose telemetry or sector
times do not contain the required finite, positive measurements. Missing telemetry
samples are not bridged to calculate flat-out ratios. Circuit-dependent charts are
skipped when the fastest lap has no finite, positive distance sample; the report
continues without those charts.

Session analyses save only `laptime_table.png` for every session and
`laptime_graph.png` for Sprint/Race.
These PNGs are written directly to `images/<year>/` as
`<round>_<session>_laptime_table.png` and
`<round>_<session>_laptime_graph.png`. Session names use the directory
names with spaces removed, for example `images/2026/15_Practice1_laptime_table.png`
and `images/2026/15_Race_laptime_graph.png`.

All other charts, including weather,
segment maps, and race tyre history, are embedded as interactive Plotly figure
data without generating PNGs. Images can be downloaded from the charts'
camera button while viewing the report offline. Visualization calls outside a
session report save their images to disk. Weather charts omit rows
without observation times and show gaps for missing values. If a metric has
no usable measurements, the report skips its chart and logs a warning.

When rebuilding a report from PNGs, the weekend tyre card uses the event
directory's `tyres.png` (one level above the session). Sprint and Race use the
session directory's `tyres.png` for the separate race tyre history. The
rebuild also checks the current session's retained lap-time PNGs in the year
directory. If a scanned PNG matches a chart already registered with interactive
data, the report keeps the interactive chart.

When adding a report figure that needs chart-specific behavior, set
`layout.meta.f1ExplorerKind`. For example, the telemetry comparison figure
defines its five tabs and sets `telemetryComparison` so the report skips the
generic line-chart range sliders.
The report applies table styling when the figure contains a Plotly table trace.

At the top of each Race and Sprint report, select drivers or teams to filter
the interactive lap-time chart (R-02) and table (R-08) by car number. Each
card links back to these controls. All drivers start selected. A missing
abbreviation appears as the car number alone. Duplicate abbreviations include
car numbers in the chart legend and table headers. Team checkboxes show when
only some drivers are selected. Drivers with unknown teams can still be
selected individually.

Clear all (全解除) hides every trace and leaves the lap column and a prompt.
Select all (全選択) restores the original trace and column order. Selections
also apply to figures that have yet to render. R-02's legend toggles traces
just on the chart. The next change to the shared controls resets that
override. The controls work offline, and saved PNGs retain all drivers.

In Qualifying and Sprint Qualifying, the lap-time table and time-axis chart
show laps from Q1-Q3 (SQ1-SQ3) and leave out pit-in and pit-out laps. If the
periods cannot be determined, both charts use every non-pit lap in the session
instead, and the per-period choices in the best-time and speed charts show no
valid time.

In Practice, Qualifying, and Sprint Qualifying, the best-time comparison
rescales the vertical axis when switching between seconds and percentages.
Selecting a lap, sector, or qualifying period restores the time view.
In Practice, unavailable timing or speed measurements leave only the
corresponding choice empty.

The two ideal-best charts in Practice, Qualifying, and Sprint Qualifying show
the same drivers in session order. A driver needs a valid fastest lap and a
valid time for each sector among their accurate laps. Both charts are empty
when accuracy flags, personal-best flags, or lap times are unavailable for
the entire session.

Practice, Qualifying, and Sprint Qualifying telemetry comparisons, track maps,
and segment tables include every driver with a valid personal fastest lap,
without a session-wide lap-time cutoff. Selection follows FastF1's default
`pick_fastest()` rules and requires a finite, positive lap time. Drivers appear
in personal-fastest order, with ties ordered by driver-number string. Missing
telemetry omits the affected series or leaves table cells missing; it does not
change the fastest-lap reference to another driver.

Corner and mini-segment maps and tables use the last finite, positive distance
sample (in metres) from the session's fastest lap as the lap endpoint.
Only distinct boundaries strictly between 0 m and that endpoint divide the lap.
If no separator falls inside the lap, configured corner offsets are used.
Filtering leaves saved separators unchanged. If the circuit information,
fastest lap, or a valid endpoint is unavailable, the report skips these maps
and tables and continues with the telemetry comparison and other charts.

The five-tab telemetry comparison for Practice, Qualifying, and Sprint Qualifying
interpolates time deltas on the fastest lap's distance grid, starting at 0 m in
5 m steps and stopping before its last valid distance. Deltas appear only within
both drivers' measured distance ranges; unobserved ends remain gaps. Nonfinite
samples are removed and duplicate distances keep their first sample. Backward
distance or time progress, or fewer than two comparable grid points, omits only
that driver's delta. An unavailable reference leaves all deltas unavailable;
other channels remain usable. These are interpolated telemetry differences,
not official sector times, and lap endpoints are not adjusted to match lap times.

Practice, Qualifying, and Sprint Qualifying track maps show one driver at a time.
Switching speed/gear keeps the selected driver when data is available, and changing
drivers keeps the selected metric. Each metric has its own driver list; switching
to an unavailable combination selects the first valid driver, or displays
“有効なデータなし” when the metric has no data.

Existing Python scripts can still call `f1_explorer.visualizations.short_runs`
for individual track maps and distance plots. `plot_time_distance_comparison`
is a legacy standalone helper, not used by the report generators; it writes
`time_distance_delta.png` and grouped PNGs directly, so pointing it at a report
output directory overwrites the report's chart of the same name. Unlike the
gap-based five-tab comparison above, it clamps samples outside a car's measured
distance range to that car's first or last recorded time, so it shows a delta
even when ranges do not overlap — a comparison at distances the other car never
reached. Grouped PNGs use the group's fastest lap; the Plotly figure uses the
fastest lap among all quicklap drivers.

### Batch analysis

`analyze_batch.py` accepts a JSON array of years, rounds and sessions. It
updates only `Year`, `Round` and `Session` in `config.json`, runs each analyzer
sequentially, and restores those three fields afterwards. Circuit separators
saved by an analyzer stay in the configuration.

```json
[
  {
    "year": 2026,
    "gp": [
      {"number": 13, "sessions": ["FP1", "FP2", "Q", "R"]}
    ]
  }
]
```

Supported session names are `FP1`, `FP2`, `FP3`, `Q`, `SQ`, `S` and `R`.
Useful options are `--dry-run`, `--force`, `--refresh-separators`,
`--fail-fast` and `--keep-last-config`.

The batch exits with code 1 if any analyzer fails. It continues with the next
job by default. `--fail-fast` stops at the first failure. Normal skips count as
successful jobs. In either case, the original session selection is restored
unless `--keep-last-config` is specified.

### Session exit status and report reuse

The Practice, Qualifying (including SQ), and Race (including Sprint) commands
exit with code 0 after successful analysis or a normal skip (a future session
or an unchanged report). Future sessions are skipped before loading lap data,
using the selected session's scheduled UTC start. In 2023, `SQ` selects the
session FastF1 calls Sprint Shootout. For an existing session, each command
loads FastF1 data before checking whether the report can be reused.
A report is reusable only when the loaded session is 確定 as described in
[Session data quality](#session-data-quality), its normalized event/results/laps/weather/status/
track-status/car/position inputs and timing stream origin match the successful
manifest, and every recorded output still exists. Reuse also requires matching analysis source,
Python and installed dependency versions, and the year/round/session/entrypoint
identity. Practice and Qualifying also compare effective configuration. All
sessions include race-control messages in the input comparison because
FastF1 uses them to identify deleted laps. Reuse also requires matching tyre
stint repair warnings and whether those warnings were available. Git commit
and dirty state are diagnostic information only.

On every run, including batch jobs, the analyzer checks the weekend tyre input
from the Grand Prix sessions that have started. It uses the selected session
already in memory and loads lap data for the other started sessions through
FastF1. Report reuse requires matching started session codes, fresh tyre
records, driver column order, and set allocations. When a started session's
tyre input cannot be verified, the analyzer regenerates the report with the
available records and does not create a reusable success manifest.

Missing or unsupported inputs and sessions that are not 確定 are analyzed
again and do not create a reusable success manifest. Input comparison covers
the data FastF1 returned; it cannot detect upstream corrections that FastF1 has
not fetched, and offline use cannot fetch them. `--force` always re-analyzes the
loaded data but does not refresh FastF1's upstream cache or guarantee corrected
data. When refreshed source data is required, follow
[Refreshing source data](#refreshing-source-data) below before `--force`.
Invalid configuration, the wrong session category, and session lookup failures
exit with code 1. Unhandled loading, analysis, or report/manifest write errors
also exit nonzero. A load failure or the start of regeneration invalidates the
success manifest. A success manifest records the report, required PNGs, and any
Race or Sprint logs written by that run. Existing chart files remain on disk
for explicit report rebuilds. Optional chart omissions and separator-save
warnings are recoverable. If Practice or Qualifying uses estimated boundaries
and the save fails or is skipped because another value was saved, the report
remains available. The analyzer omits the success manifest so the next run
regenerates the report with the current settings. It also omits the manifest
when circuit information was unavailable while drawing the charts, so the next
run can add the corner annotations, maps and tables that were left out.

### Refreshing source data

FastF1 3.10.0 stores HTTP responses in a
stage 1 SQLite cache and parsed API data in stage 2 `.ff1pkl` files. Normal
loading can reuse both. The HTTP cache uses a 12-hour expiry,
cache-control, and stale responses on request errors. Cache file timestamps,
sizes, and report creation times do not establish upstream freshness.

`fastf1.Cache.configure(cache_dir=..., force_renew=True)` immediately clears
the entire stage 1 cache at that location. While enabled in that Python
process, it also bypasses existing stage 2 entries and overwrites them when
their data is loaded. It is not limited to one session. The analysis entrypoints
configure `./cache`, so setting `FASTF1_CACHE` alone does not isolate them.
Use a temporary project copy with an empty cache to preserve local data.

From the repository root, with the project's dependencies installed in `.venv`:

```bash
F1_REFRESH_ROOT="$PWD"
F1_REFRESH_COPY="$(mktemp -d)/F1-Explorer"
mkdir -p "$F1_REFRESH_COPY"
rsync -a --exclude='.git/' --exclude='.venv/' --exclude='cache/' \
  --exclude='images/' --exclude='reports/' --exclude='live/' \
  --exclude='htmlcov/' --exclude='tmp/' --exclude='__pycache__/' \
  "$F1_REFRESH_ROOT/" "$F1_REFRESH_COPY/"
ln -s "$F1_REFRESH_ROOT/.venv" "$F1_REFRESH_COPY/.venv"
mkdir -p "$F1_REFRESH_COPY/cache"
cd "$F1_REFRESH_COPY"
```

This copies the current code, including uncommitted changes and `config.json`,
but excludes existing caches and generated reports. In this copy's
`config.json`, select the intended `Year`, `Round`, and `Session`, then prefetch:

```bash
.venv/bin/python - <<'PY'
import json
import fastf1

with open("config.json", encoding="utf-8") as config_file:
    selected = json.load(config_file)
fastf1.Cache.configure(cache_dir="./cache", force_renew=True)
session = fastf1.get_session(selected["Year"], selected["Round"], selected["Session"])
session.load()
print("loaded", session.event["EventName"], session.name, "laps", len(session.laps))
print(session.session_status.tail())
PY
```

Inspect the logs and loaded inputs for request failures, missing data, and rate
limits. FastF1 can suppress individual loading exceptions, so exit code 0 alone
does not confirm a complete refresh. After a successful prefetch, run the
appropriate analyzer in the same copy, using the same `./cache`:

```bash
.venv/bin/python analyze_qualifying.py --force
```

Use `analyze_practice.py` for Practice or `analyze_race.py` for Race/Sprint.
The new process reuses the refreshed cache without inheriting the prefetch
process's force-renew flag. Confirm that the report's `.analysis-manifest.json`
was written: a reusable success requires a 確定 session, a complete
input fingerprint, and all recorded outputs. An unchanged fingerprint is
expected when the provider has made no correction. The resulting reports stay
in the temporary copy until you explicitly copy them elsewhere.

The refresh covers the selected session's metadata, driver/results inputs,
session and track status, lap count and timing/tyres, car and position telemetry,
weather, and race-control messages loaded by `Session.load()`. It does not
guarantee refresh of every auxiliary source used by a report, such as the event
schedule, Jolpica results, circuit information, or the Live Timing archive used
for separator estimation. The weekend tyre check reads started FP1–FP3, SQ, S,
Q, and R sessions; prefetch each session whose updated tyre inputs are needed.

Refreshing requires network access. Do not combine force renewal with offline
mode: clearing the HTTP cache removes its fallback responses, and a failed
prefetch can leave partial data. Discard a failed temporary cache and retry
after connectivity recovers. Offline mode and force-renew flags apply only to
their Python process. Request only the sessions needed and respect provider
rate limits; an upstream correction that has not yet been published cannot be
detected by this procedure.

`Cache.delete_response(url)` removes only one HTTP response and leaves parsed
stage 2 data intact; it is not a session refresh. Avoid `Cache.clear_cache()`
for this workflow: deep clearing can delete stage 2 files even offline, and its
directory argument and active HTTP backend can refer to different locations.
Saved separators remain unchanged by `--force`; replace them only with
`--refresh-separators` when explicitly intended.

### Exporting OpenTelemetry data

The Practice, Qualifying, and Race entrypoints create OpenTelemetry spans. To
export them, install
`opentelemetry-distro` and `opentelemetry-exporter-otlp` in the same virtual
environment as the project, then run the analyzer through
`opentelemetry-instrument`. The OpenTelemetry API and SDK in
`requirements.txt` alone do not provide that command or an OTLP exporter.
Install the additional packages if they are not already in `.venv`:

```bash
.venv/bin/python -m pip install opentelemetry-distro opentelemetry-exporter-otlp
```

The following example sends traces, metrics, and standard Python logging to a
local OTLP/HTTP receiver on port 4318:

```bash
OTEL_SERVICE_NAME=f1-explorer \
OTEL_TRACES_EXPORTER=otlp \
OTEL_METRICS_EXPORTER=otlp \
OTEL_LOGS_EXPORTER=otlp \
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf \
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 \
OTEL_PYTHON_LOG_AUTO_INSTRUMENTATION=true \
PYTHONUNBUFFERED=1 \
.venv/bin/opentelemetry-instrument .venv/bin/python \
analyze_batch.py batch.json --refresh-separators --force
```

Run this from the repository root with the OTLP receiver already listening.
Replace `batch.json` with your plan file, or replace the final command with an
individual analyzer such as `analyze_practice.py --force`. The base endpoint
above sends each signal to `/v1/traces`, `/v1/metrics`, or `/v1/logs`.
If using signal-specific `OTEL_EXPORTER_OTLP_*_ENDPOINT` variables instead,
include the corresponding `/v1/...` path in each HTTP URL. For a receiver that
accepts gRPC traces on port 4317, set
`OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=grpc` and
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://localhost:4317`; the other signals
can remain on HTTP/4318.

Analysis phase timings appear in trace spans. The exporter sends metrics for
registered instruments. Standard Python logs can be exported through OTLP, and
`structlog` JSON messages go to stdout. Use `F1_LOG_LEVEL=INFO` for more
library logging. Matplotlib and Kaleido can produce large volumes of debug logs.

See the [OpenTelemetry Python zero-code setup](https://opentelemetry.io/docs/zero-code/python/),
[agent configuration](https://opentelemetry.io/docs/zero-code/python/configuration/),
and [OTLP endpoint rules](https://opentelemetry.io/docs/specs/otel/protocol/exporter/).

### Circuit separators

To explicitly re-estimate a saved circuit separator, use
`python analyze_practice.py --refresh-separators` (or the qualifying
entrypoint).  Automatic boundaries are stored in the `separators` object by
year and `session.event.Location` and are shared by Practice and Qualifying:

```json
"separators": {
  "2025": {
    "Yas Marina Circuit": {
      "schema_version": 1,
      "boundaries": [
        {"distance": 412.3, "sector": 0, "segment": 7},
        {"distance": 887.1, "sector": 1, "segment": 3}
      ]
    }
  }
}
```

Each structured boundary records its Live Timing sector and mini-segment
identity. Year/location entries also accept flat arrays of distances.
The mini-segment map and all three segment tables derive their distance list
from the same structured boundary set. Sector markers use the final stored
boundary in sector 0 or 1. Flat arrays lack sector IDs, so their markers come
from FastF1 telemetry.

FP and qualifying first use saved boundaries for the target year and location.
A singular `separator` or `Separator` object is also read as a year/location
map. If estimation fails (including during `--refresh-separators`), the report
uses saved boundaries for that circuit, then a singular distance array, then
configured corners. If both singular keys contain arrays, lowercase
`separator` takes priority. Saving an estimate updates its year/location
entry in `separators`. The singular keys remain available as fallback
settings for other circuits.
Only `--refresh-separators` can replace saved boundaries. Before saving, the
analyzer reads the configuration again to preserve boundaries added for the
same year and location during analysis. If no estimated boundary has both
a sector and a segment ID, the analyzer keeps the configuration unchanged
and uses the fallback order above. The report summary identifies the fallback
used. Configured corner offsets apply only when no usable distances are available.

Session lookup in the season index must be unambiguous: the FastF1 event name
selects one meeting, falling back to the event location only when names are
absent or ambiguous. The session name must then select one session with its
own path. A flat index is matched on the session name alone, and without event
metadata the session name must be unique across meetings. If the index is
ambiguous, omits the session, or the matched session has no path, the archive
client uses the session path FastF1 recorded instead.

Live Timing and FastF1 clocks are not joined by their absolute timestamps.
Each sector of a valid driver/lap is normalized independently to 0–100% of
sector elapsed time; a Live Timing mini-sector completion percentage is
interpolated within the matching FastF1 sector telemetry to obtain distance.
When TimingData exposes an explicit sector completion update, it defines that
sector's end time; the last mini-segment completion is used only when the
explicit update is absent. FastF1 interpolation is clamped to the matching
sector's start/end distance, so a preceding sector's pace cannot move a later
sector boundary.
The stored separator values are distances in metres. Live Timing laps are accepted only
when consecutive lap boundaries agree with the reported lap time (within 5%
or 2 seconds) and mini-sector progress is monotonic. Separator entries must be
positive, finite distances: zero or negative entries are ignored, both when
stored as plain numbers and as structured boundary records.

## Implementation Details

* **FastF1 Integration**: The project is primarily built on the **FastF1** library, which provides access to F1
  telemetry, lap timing, and session results.
* **Analysis & Visualization**:
    * `f1_explorer/sessions.py` defines session codes, FastF1 names, legacy aliases,
      start-date slots, categories, entrypoints, and separator usage in one table.
    * `f1_explorer/session_pipeline.py` owns the shared load, reuse check, report
      context, and manifest lifecycle. The Practice, Qualifying, and Race entrypoints
      supply their CLI options, start-time selection, and figure recipes; batch
      analysis invokes those same entrypoints.
    * Post-session scripts (`analyze_*.py`) utilize modular methods defined within
      the [f1_explorer/visualizations/](f1_explorer/visualizations/) directory to
      ensure consistent plotting logic across different session types.
    * These tools transform raw API data into intuitive visual formats for performance comparison and trend analysis.
* **Live Data Processing**:
    * **Data Subscription**: [live.py](live.py) manages the connection to the live session feed, handling the ingestion
      of
      JSON-like text information.
    * **Real-time Parsing**: The [tracker/](tracker/) module is designed for low-latency parsing of the incoming stream,
      enabling
      the visualization of telemetry and timing data while the session is in progress.

サーキット情報の取得に失敗してもセッションレポートの生成は継続します。コーナー情報が必須の図は省略し、その他の図はコーナー注記なしで生成します。取得例外は警告ログに記録します。

週末の新品タイヤ投入履歴は、各セッションで FreshTyre が明示的に True の記録をスティントごとに1件集計します。欠測は新品投入の記録なしとして除外します。

ラップ番号別・時刻別ラップタイム図は、最小タイムが欠測・非有限なら理由をログに残して省略します。時刻別PNGのY軸は小数秒を切り捨てずに計算します。

テレメトリー比較はタブごとにY軸の範囲と目盛りを更新し、データのない項目は「欠測」と表示します。

ロングラン候補はタイヤStintと走行区間を区別し、実ラップ番号を保持します。凡例に実ラップ範囲と採用・表示周回数、ホバーに実ラップ番号とタイヤ年齢を表示します。タイヤ年齢の重複は保持し、欠測点は描画せず前後の線を切ります。

ロングラン図の折りたたみ「採否一覧」で、元ラップ番号・Stint・開始時刻・採否理由と標本数を確認できます。燃料・路面進化の補正はなく、トラフィック判定はタイム差からの推定です。

P-32・R-20の傾き [s/lap] は、採用周回のラップタイムをタイヤ使用周回数で最小二乗回帰した係数とその両側95% t信頼区間です。燃料・路面進化・トラフィックを補正しないため純粋なタイヤ劣化量ではなく、除外周と理由は各カードの折りたたみ注記に残します。

Race/Sprintの順位図（R-01）は、周回や順位の記録が抜けた箇所で線を切り、孤立した順位も点で示します。

Race/SprintのR-03〜06は同ラップ通過時刻差です。図のホバーに比較車番、表の折りたたみに比較車番・欠測理由を示します。重複順位や負の差は欠測とし、路上車間やトウ判定には用いません。

区間表の時間は、観測範囲内のテレメトリーを線形補間した推定値です。範囲外や距離の重複・逆行、時刻の逆行、欠測・非有限値を含む系列は欠測とします。順位・差は丸め前の値で計算し、時間・差だけ小数3桁で表示します。表示桁数はミリ秒精度の保証ではなく、境界位置の推定誤差とサンプル補間の誤差も別です。
