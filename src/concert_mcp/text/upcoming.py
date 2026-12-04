"""The what's-next email (unit text-render, bead beads-g1sx): every upcoming show, from the records alone. Pure.

`/upcoming`, typed in any chat, mails the owner one list: the shows with a Partiful page as links to it, then the
shows without one, each with its calendar link written out as plain text.
"""

from __future__ import annotations

import html
from collections.abc import Sequence
from datetime import UTC, datetime

from concert_mcp.text.credit import CREATED_BY_SHORT, PROJECT_URL
from concert_mcp.text.records import ConcertRecord
from concert_mcp.text.venues import venue_name_of

NO_SHOWS = "No upcoming concerts."


def _start(record: ConcertRecord) -> datetime | None:
    try:
        when = datetime.fromisoformat(record.start)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def upcoming(records: Sequence[ConcertRecord], *, now: datetime) -> list[ConcertRecord]:
    """The records whose show starts after `now`, soonest first."""
    timed = [(start, r) for r in records if (start := _start(r)) is not None and start > now]
    return [r for _start_at, r in sorted(timed, key=lambda pair: pair[0])]


def _label(record: ConcertRecord) -> str:
    venue = venue_name_of(record.location)
    return f"{record.date} | {record.artist}" + (f" @ {venue}" if venue else "")


def _partiful(record: ConcertRecord) -> str | None:
    url = (record.invite or {}).get("url")
    return str(url) if url else None


def render_upcoming_subject(records: Sequence[ConcertRecord]) -> str:
    """'What's next: 3 concerts', 'What's next: 1 concert', 'What's next: no concerts'."""
    n = len(records)
    return "What's next: no concerts" if n == 0 else f"What's next: {n} concert{'' if n == 1 else 's'}"


def render_upcoming_html(records: Sequence[ConcertRecord]) -> str:
    """The body: the shows with a Partiful as links to it, then the rest with the calendar link as plain text,
    the credit last. `records` are the upcoming ones, in order."""
    esc = html.escape
    parts = ["<h2>What's next</h2>"]
    if not records:
        parts.append(f"<p>{esc(NO_SHOWS)}</p>")
    with_page = [r for r in records if _partiful(r)]
    without = [r for r in records if not _partiful(r)]
    if with_page:
        rows = "".join(f'<li><a href="{esc(_partiful(r) or "")}">{esc(_label(r))}</a></li>' for r in with_page)
        parts.append(f"<ul>{rows}</ul>")
    if without:
        rows = "".join(
            f"<li>{esc(_label(r))}" + (f" — {esc(r.html_link)}" if r.html_link else "") + "</li>" for r in without
        )
        parts.append(f"<p>No Partiful yet:</p><ul>{rows}</ul>")
    parts.append(f'<p><a href="{esc(PROJECT_URL)}">{esc(CREATED_BY_SHORT)}</a></p>')
    return "\n".join(parts)
