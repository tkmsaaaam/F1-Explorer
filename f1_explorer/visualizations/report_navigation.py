"""Links between session reports of the same Grand Prix weekend."""

from __future__ import annotations

from html import escape
from pathlib import Path
from urllib.parse import quote

from f1_explorer.sessions import SESSION_TABLE, session_code


_SESSION_CODES = tuple(SESSION_TABLE)
_LABELS = {"FP1": "FP1", "FP2": "FP2", "FP3": "FP3", "SQ": "SQ",
           "S": "Sprint", "Q": "Q", "R": "Race"}


def _sort_key(name: str) -> tuple[int, str]:
    code = session_code(name)
    return (_SESSION_CODES.index(code) if code in _SESSION_CODES else len(_SESSION_CODES), name)


def render_session_links(report_dir: str | Path, current_session: str) -> str:
    """Build relative links to sibling reports and the report index."""

    report_dir = Path(report_dir)
    event_dir = report_dir.parent
    siblings = [
        child for child in sorted(event_dir.iterdir(), key=lambda path: _sort_key(path.name))
        if child.is_dir() and (child / "report.html").is_file()
    ] if event_dir.is_dir() else []
    index_path = event_dir.parent.parent / "index.html"
    has_index = index_path.is_file()
    current_code = session_code(current_session)

    def label_for(name: str) -> str:
        code = session_code(name)
        return _LABELS.get(code, code) if code else name

    def is_current(child: Path) -> bool:
        return current_code is not None and session_code(child.name) == current_code

    # (label, sort key, is current, relative href or None for the current session)
    entries: list[tuple[str, tuple[int, str], bool, str | None]] = [
        (label_for(child.name), _sort_key(child.name), is_current(child),
         "../" + "/".join(quote(part) for part in (child.name, "report.html")))
        for child in siblings
    ]
    if current_code is not None and not any(current for _, _, current, _ in entries):
        # The current report.html may not exist yet while it is being written.
        entries.append((label_for(current_code), _sort_key(current_code), True, None))
    entries.sort(key=lambda item: item[1])

    if not has_index and all(current for _, _, current, _ in entries):
        return ""

    links: list[str] = []
    for label, _, current, href in entries:
        if current:
            links.append(f'<span class="current" aria-current="page">{escape(label)}</span>')
        else:
            links.append(f'<a href="{escape(href, quote=True)}">{escape(label)}</a>')
    if has_index:
        links.append('<a href="../../index.html" class="index-link">レポート一覧</a>')
    if not links:
        return ""
    return (
        '<nav class="session-links" aria-label="同一開催のセッション">'
        '<span>同じ開催:</span>' + "".join(links) + '</nav>'
    )
