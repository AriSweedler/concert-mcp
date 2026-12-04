"""`concert-mcp inspect`: one show's data and expressions side by side, and where they disagree (bead beads-u6qu). Pure.

The report is a plain dict the flow fills: the record, the topic entry, the live calendar event and the events at
its minute, each expression's live state, calls.jsonl lines and the topic's transcript. A live slot holds a dict, or
a string saying why it is not there (`unreachable: …`, `skipped: --local`). `mismatches` reads it the way a person
cross-checking by hand would; `render_inspect` prints it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from concert_mcp.text.partiful import EXPECTED_PREFIX, TICKETS_PREFIX, invite_title, line_value
from concert_mcp.text.records import ConcertRecord, artist_slug, todo_title
from concert_mcp.text.titles import normalize_name, strip_concert_prefix
from concert_mcp.text.venues import venue_key, venue_name_of

OPENER_PREFIX = "Opener: "
_CLOCK_TAIL = re.compile(r"\s*\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?$", re.I)


def _key(title: str) -> str:
    return normalize_name(strip_concert_prefix(title))


def _place(location: str) -> str:
    return venue_key(venue_name_of(location))


def _minute(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value).replace(second=0, microsecond=0)
    except ValueError:
        return None


def _calendar_mismatches(record: ConcertRecord, event: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    if event.get("status") == "cancelled":
        out.append("the calendar event is cancelled (deleted by hand?)")
    summary = str(event.get("summary") or "")
    if _key(summary) != _key(record.artist):
        out.append(f"calendar title '{summary}' is not the record's artist '{record.artist}'")
    if _minute(str(event.get("start") or "")) != _minute(record.start):
        out.append(f"calendar start {event.get('start')} is not the record's {record.start}")
    if _place(str(event.get("location") or "")) != _place(record.location):
        out.append(
            f"calendar place '{venue_name_of(str(event.get('location') or ''))}' is not the record's "
            f"'{venue_name_of(record.location)}'"
        )
    return out


def _ticket_mismatch(record: ConcertRecord) -> list[str]:
    link = line_value(record.lines, TICKETS_PREFIX)
    words = [w for w in artist_slug(record.artist).split("-") if len(w) >= 3]
    if not link or not words:
        return []
    parts = urlsplit(link)
    if any(w in parts.path.lower() for w in words):
        return []
    return [f"ticket link does not name {record.artist}: {parts.netloc}{parts.path}"]


def _expected_mismatch(record: ConcertRecord) -> list[str]:
    value = line_value(record.lines, EXPECTED_PREFIX)
    if not value:
        return []
    known = {_key(record.artist)} | {
        _key(ln[len(OPENER_PREFIX) :]) for ln in record.lines if ln.startswith(OPENER_PREFIX)
    }
    out = []
    for part in value.split(","):
        name = _CLOCK_TAIL.sub("", part.strip()).strip()
        if name and name.lower() != "doors" and _key(name) not in known:
            out.append(f"Expected line names '{name}', who is neither the artist nor an opener")
    return out


def mismatches(report: Mapping[str, Any]) -> list[str]:
    """Each disagreement between the show's record and what it made, one sentence each; [] when they agree."""
    record = ConcertRecord.from_json(report["record"])
    out: list[str] = []
    event = (report.get("calendar") or {}).get("event")
    if isinstance(event, Mapping):
        out += _calendar_mismatches(record, event)
    topic = report.get("topic") or {}
    entry = topic.get("entry")
    if isinstance(entry, Mapping) and entry.get("event_id") != record.event_id:
        out.append(f"topic {topic.get('key')} owns event {entry.get('event_id')}, not this show's {record.event_id}")
    if topic.get("others"):
        out.append(f"other topics point at this event too: {', '.join(topic['others'])}")
    out += _ticket_mismatch(record)
    want_name = f"{record.date} | {record.artist}"
    expressions = report.get("expressions") or {}
    for slot, label in (("teaser", "teaser"), ("setlist", "setlist")):
        found = expressions.get(slot)
        if isinstance(found, Mapping) and found.get("name") != want_name:
            out.append(f"{label} playlist is named '{found.get('name')}', not '{want_name}'")
    page = expressions.get("partiful")
    start = _minute(record.start)
    if isinstance(page, Mapping) and start is not None:
        want_title = invite_title(record.artist, venue_name_of(record.location), start)
        if page.get("title") != want_title:
            out.append(f"Partiful page title '{page.get('title')}' is not '{want_title}'")
    todo = expressions.get("todo")
    if isinstance(todo, Mapping):
        if todo.get("title") != todo_title(record.artist):
            out.append(f"to-do title '{todo.get('title')}' is not '{todo_title(record.artist)}'")
        if todo.get("status") != "needsAction":
            out.append(f"to-do is {todo.get('status')}")
    others = (report.get("calendar") or {}).get("same_minute")
    if isinstance(others, list):
        out += [f"another event at the same venue and minute: '{e.get('summary')}' ({e.get('id')})" for e in others]
    out += _expected_mismatch(record)
    return out


def _slot(value: object, show: str) -> str:
    return show if isinstance(value, Mapping) else str(value)


def _lines(rows: Sequence[str] | str, empty: str) -> list[str]:
    if isinstance(rows, str):
        return [f"  {rows}"]
    return [f"  {r}" for r in rows] or [f"  {empty}"]


def render_inspect(report: Mapping[str, Any], found: Sequence[str]) -> str:
    """The report as sections: Record, Topic, Calendar (live), Expressions (live), Mismatches, Calls, Transcript."""
    record = ConcertRecord.from_json(report["record"])
    topic = report.get("topic") or {}
    entry = topic.get("entry")
    calendar = report.get("calendar") or {}
    event = calendar.get("event")
    expressions = report.get("expressions") or {}
    out = [
        f"Record ({report.get('selector')})",
        f"  {record.date} | {record.artist} @ {venue_name_of(record.location)}",
        f"  start {record.start}; event {record.event_id} on {record.calendar_id}; topic {record.topic or 'none'}",
        *[f"  | {ln}" for ln in record.lines],
        f"  invite {(record.invite or {}).get('url') or 'none'}; to-do {(record.todo or {}).get('id') or 'none'}",
        "Topic",
        f"  {topic.get('key') or 'none'}: "
        + (f"event {entry.get('event_id')} ({entry.get('summary')})" if isinstance(entry, Mapping) else "no entry"),
        "Calendar (live)",
        "  "
        + _slot(
            event,
            f"{(event or {}).get('summary')} | {(event or {}).get('start')} | "
            f"{venue_name_of(str((event or {}).get('location') or ''))} | {(event or {}).get('status')}"
            if isinstance(event, Mapping)
            else "",
        ),
    ]
    same = calendar.get("same_minute")
    out += (
        [f"  same venue and minute: {e.get('summary')} ({e.get('id')})" for e in same]
        if isinstance(same, list)
        else [f"  same venue and minute: {same}"]
    )
    out.append("Expressions (live)")
    for slot in ("teaser", "setlist", "partiful", "todo"):
        value = expressions.get(slot)
        if value is None:
            continue
        if isinstance(value, Mapping) and slot in ("teaser", "setlist"):
            shown = f"{value.get('name')} ({value.get('tracks')} tracks) {value.get('id')}"
        elif isinstance(value, Mapping) and slot == "partiful":
            links = ", ".join(f"{f.get('value')} {f.get('url')}" for f in value.get("links") or [])
            shown = f"{value.get('title')} {value.get('id')} | {links or 'no links'}"
        elif isinstance(value, Mapping):
            shown = f"{value.get('title')} | {value.get('status')}"
        else:
            shown = str(value)
        out.append(f"  {slot}: {shown}")
    out.append("Mismatches")
    out += [f"  - {m}" for m in found] or ["  none"]
    out.append("Calls (calls.jsonl)")
    out += _lines(report.get("calls") or [], "none in the window")
    out.append("Transcript")
    out += _lines(report.get("transcript") or [], "nothing in the window")
    return "\n".join(out)
