"""Tests for links between session reports of the same event."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from f1_explorer.visualizations.report_navigation import render_session_links


class SessionLinksTest(unittest.TestCase):
    def test_siblings_are_ordered_marked_and_index_is_linked(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            event = root / "2026" / "1_Test GP"
            for name in ("Race", "Practice3", "Practice1", "Qualifying", "Empty"):
                session = event / name
                session.mkdir(parents=True)
                if name != "Empty":
                    (session / "report.html").write_text("html", encoding="utf-8")
            (root / "index.html").write_text("index", encoding="utf-8")

            html = render_session_links(event / "Qualifying", "Qualifying")

            self.assertIn('<nav class="session-links" aria-label="同一開催のセッション">', html)
            self.assertLess(html.index("FP1"), html.index("FP3"))
            self.assertLess(html.index("FP3"), html.index("Q"))
            self.assertLess(html.index("Q"), html.index("Race"))
            self.assertNotIn("Empty", html)
            self.assertIn('<a href="../Practice1/report.html">FP1</a>', html)
            self.assertIn('<span class="current" aria-current="page">Q</span>', html)
            self.assertNotIn('href="../Qualifying/report.html"', html)
            self.assertIn('<a href="../../index.html" class="index-link">レポート一覧</a>', html)

    def test_quoting_of_special_characters_and_no_links_for_single_report(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            event = root / "2026" / "1_GP"
            session = event / "Race"
            session.mkdir(parents=True)
            (session / "report.html").write_text("html", encoding="utf-8")
            self.assertEqual(render_session_links(session, "Race"), "")

            other = event / "Practice 1"
            other.mkdir()
            (other / "report.html").write_text("html", encoding="utf-8")
            html = render_session_links(session, "Race")
            self.assertIn('href="../Practice%201/report.html"', html)
            self.assertIn('aria-current="page"', html)
            self.assertNotIn("index-link", html)

            # A session code resolves the space-less current directory without duplication.
            code_html = render_session_links(session, "R")
            self.assertEqual(code_html.count('aria-current="page"'), 1)
            self.assertNotIn('href="../Race/report.html"', code_html)


if __name__ == "__main__":
    unittest.main()
