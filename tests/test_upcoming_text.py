"""text/upcoming.py: the what's-next email from the records alone, on fictional shows."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from concert_mcp.text.records import ConcertRecord
from concert_mcp.text.upcoming import render_upcoming_html, render_upcoming_subject, upcoming

NOW = datetime.fromisoformat("2026-11-01T12:00:00-07:00")
CAL = "https://www.google.com/calendar/event?eid=abc"
PAGE = "https://partiful.com/e/fake123"


def show(artist: str, start: str, **over: Any) -> ConcertRecord:
    base: dict[str, Any] = dict(
        artist=artist,
        start=start,
        location="The Quarry\n1 Main St\nSan Francisco, CA 94100",
        lines=(),
        calendar_id="cal-concerts",
        event_id=f"evt-{artist}",
        html_link=CAL,
    )
    base.update(over)
    return ConcertRecord(**base)


def test_upcoming_keeps_later_shows_soonest_first() -> None:
    past = show("Old Act", "2026-10-30T20:00:00-07:00")
    at_now = show("Now Act", "2026-11-01T12:00:00-07:00")
    later = show("Glass Harbor", "2026-12-10T20:00:00-08:00")
    soon = show("Zed Fox", "2026-11-14T20:30:00-08:00")
    naive = show("Kip Moon", "2026-11-20T04:00:00")  # no zone: read as UTC
    broken = show("Nobody", "not a date")
    assert [r.artist for r in upcoming([past, at_now, later, soon, naive, broken], now=NOW)] == [
        "Zed Fox",
        "Kip Moon",
        "Glass Harbor",
    ]


def test_the_body_links_partiful_pages_and_spells_calendar_links() -> None:
    shows = [
        show("Zed Fox", "2026-11-14T20:30:00-08:00", invite={"url": PAGE}),
        show("Glass <Harbor>", "2026-12-10T20:00:00-08:00"),
        show("Kip Moon", "2026-12-12T20:00:00-08:00", html_link=None, location=""),
    ]
    assert render_upcoming_html(shows) == (
        "<h2>What's next</h2>\n"
        f'<ul><li><a href="{PAGE}">2026-11-14 | Zed Fox @ The Quarry</a></li></ul>\n'
        "<p>No Partiful yet:</p><ul>"
        f"<li>2026-12-10 | Glass &lt;Harbor&gt; @ The Quarry — {CAL}</li>"
        "<li>2026-12-12 | Kip Moon</li></ul>\n"
        '<p><a href="https://github.com/AriSweedler/concert-mcp">Created by AriSweedler/concert-mcp</a></p>'
    )


def test_no_shows_and_the_subject_counts() -> None:
    assert render_upcoming_html([]) == (
        "<h2>What's next</h2>\n<p>No upcoming concerts.</p>\n"
        '<p><a href="https://github.com/AriSweedler/concert-mcp">Created by AriSweedler/concert-mcp</a></p>'
    )
    one = [show("Zed Fox", "2026-11-14T20:30:00-08:00")]
    assert render_upcoming_subject([]) == "What's next: no concerts"
    assert render_upcoming_subject(one) == "What's next: 1 concert"
    assert render_upcoming_subject(one * 3) == "What's next: 3 concerts"
