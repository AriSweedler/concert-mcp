"""What `/delete` removes for one show, and how it says so (unit text-render, bead beads-1jwv). Pure.

A show's expressions are its calendar event (with its record and topic entry, which go with it), its invite to-do,
its teaser and setlist playlists and its Partiful page. The plan names the ones the show has; the run removes them in
an order that leaves the record until last, so a step that fails can be retried by a second `/delete`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from concert_mcp.text.naming import SETLIST_LINK
from concert_mcp.text.partiful import TEASER_PREFIX, line_value
from concert_mcp.text.records import ConcertRecord

CONFIRM_MINUTES = 15
NO_SHOW_HERE = "I found no show to delete here."
NOTHING_WAITING = "Nothing is waiting to be deleted here. Send /delete first to see what would go."

# The things a plan can hold, in the order they are removed (the event last: it takes the record with it).
STEPS = ("partiful", "teaser", "setlist", "todo", "event")
_LABELS = {
    "partiful": "Partiful page",
    "teaser": "Teaser playlist",
    "setlist": "Setlist playlist",
    "todo": "Invite to-do",
    "event": "Calendar event",
}
_PLAYLIST_RE = re.compile(r"open\.spotify\.com/playlist/([A-Za-z0-9]+)")
_PARTIFUL_RE = re.compile(r"partiful\.com/e/([A-Za-z0-9]+)")


def playlist_id_of(url: str | None) -> str | None:
    """'4xDZH9u480EQCCCa2t3C4m' from 'https://open.spotify.com/playlist/4xDZH9u480EQCCCa2t3C4m?si=…'."""
    found = _PLAYLIST_RE.search(url or "")
    return found.group(1) if found else None


def partiful_id_of(url: str | None) -> str | None:
    """'KtqjQyOeuo4myGmQGEaa' from 'https://partiful.com/e/KtqjQyOeuo4myGmQGEaa'."""
    found = _PARTIFUL_RE.search(url or "")
    return found.group(1) if found else None


@dataclass(frozen=True)
class DeletePlan:
    artist: str
    date: str
    calendar_id: str
    event_id: str
    topic: str | None
    todo: Mapping[str, Any] | None
    teaser_id: str | None
    setlist_id: str | None
    partiful_id: str | None

    def has(self, step: str) -> bool:
        """Whether the show has this thing to remove."""
        values = {
            "partiful": self.partiful_id,
            "teaser": self.teaser_id,
            "setlist": self.setlist_id,
            "todo": self.todo,
            "event": self.event_id,
        }
        return bool(values[step])


def plan_of(record: ConcertRecord) -> DeletePlan:
    """Everything concert-mcp made for the show the record describes."""
    return DeletePlan(
        artist=record.artist,
        date=record.date,
        calendar_id=record.calendar_id,
        event_id=record.event_id,
        topic=record.topic,
        todo=dict(record.todo) if record.todo else None,
        teaser_id=playlist_id_of(line_value(record.lines, TEASER_PREFIX)),
        setlist_id=playlist_id_of(line_value(record.lines, SETLIST_LINK)),
        partiful_id=partiful_id_of(str((record.invite or {}).get("url") or "")),
    )


def _item(plan: DeletePlan, step: str) -> str:
    detail = {
        "partiful": plan.partiful_id,
        "teaser": plan.teaser_id,
        "setlist": plan.setlist_id,
        "todo": str((plan.todo or {}).get("id") or ""),
        "event": f"{plan.artist} on {plan.date}, with its record and topic",
    }[step]
    return f"• {_LABELS[step]}: {detail}"


def render_delete_plan(plan: DeletePlan) -> str:
    """What `/delete` would remove, and how to go ahead."""
    rows = [_item(plan, step) for step in STEPS if plan.has(step)]
    head = f"**Would delete {plan.artist} on {plan.date}**"
    tail = f"Send /delete yes here within {CONFIRM_MINUTES} minutes to go ahead."
    return "\n".join([head, *rows, tail])


def render_deleted(plan: DeletePlan, results: Mapping[str, str]) -> str:
    """What was removed: one line per thing, 'removed' or why not."""
    rows = [f"• {_LABELS[step]}: {results[step]}" for step in STEPS if step in results]
    return "\n".join([f"**Deleted {plan.artist} on {plan.date}**", *rows])
