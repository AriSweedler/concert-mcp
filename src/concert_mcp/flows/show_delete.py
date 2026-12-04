"""`/delete`: everything concert-mcp made for one show, removed after a confirmation (bead beads-1jwv).

`concert-mcp delete-show --topic <chat>:<thread>` (the `/delete` chat command) lists what the show has and keeps the
listing; `--yes` within the context window removes it all: the Partiful page, the teaser and setlist playlists, the
open invite to-do, and last the calendar event, which takes the record and the topic entry with it. Each step stands
alone: one that fails is reported and the rest still run, and a second `/delete` lists what is left. Never raises.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from typing import Any

from concert_mcp.flows.invite_todo import drop_todo
from concert_mcp.flows.playlists import unfollow_playlist
from concert_mcp.flows.records import find_record, forget_event, record_for_event
from concert_mcp.flows.services import Services
from concert_mcp.flows.topics import live_event, topic_event, topic_forget_event
from concert_mcp.result import FixInput, Kind, NeedUser, Outcome, ProviderError, crash_outcome, outcome_from
from concert_mcp.text.dates import concert_date
from concert_mcp.text.records import ConcertRecord, record_of_event
from concert_mcp.text.show_delete import (
    NO_SHOW_HERE,
    NOTHING_WAITING,
    STEPS,
    DeletePlan,
    plan_of,
    render_delete_plan,
    render_deleted,
)

REMOVED = "removed"
WOULD_REMOVE = "would be removed (dry run)"


def _show(svc: Services, *, topic: str, event_id: str, artist: str, date: str) -> ConcertRecord | None:
    """The record of the show a caller names: by topic, by event id, else by artist and day; a topic's event with no
    record yet is read from the calendar."""
    if topic:
        found = find_record(svc, topic=topic)
        if found is not None and found.topic == topic:
            return found
        entry = topic_event(topic, svc)
        event = live_event(entry, svc) if entry else None
        if entry and event:
            return record_of_event(event, entry.calendar_id, now=svc.clock.now().isoformat())
        return None
    if event_id:
        hit = record_for_event(event_id, svc.state, svc.settings.concerts_dir)
        return hit[1] if hit else None
    if artist and date:
        return find_record(svc, artist=artist, date=concert_date(date))
    return None


def _pending(svc: Services) -> dict[str, Any]:
    raw = svc.state.read_json(svc.settings.delete_pending_file, {})
    return dict(raw) if isinstance(raw, Mapping) else {}


def _step(name: str, plan: DeletePlan, svc: Services, *, dry_run: bool) -> str:
    """Remove one thing; 'removed', or why not. Never raises: the next step runs whatever this one did."""
    if dry_run:
        return WOULD_REMOVE
    try:
        if name == "partiful":
            if svc.partiful is None:
                return "not removed: Partiful is not set up"
            svc.partiful.delete_event(str(plan.partiful_id))
        elif name in ("teaser", "setlist"):
            unfollow_playlist(str(plan.teaser_id if name == "teaser" else plan.setlist_id), svc)
        elif name == "todo":
            drop_todo(plan.todo, svc)  # a completed to-do is the owner's record and stays
        else:
            svc.calendar.delete_event(plan.calendar_id, plan.event_id)
            # The event is gone: its record and topic entry go too (the cached calendar already drops the record;
            # forgetting it again is a no-op, and a state-file hiccup never turns a delete into a failure).
            with contextlib.suppress(Exception):
                forget_event(plan.event_id, svc.state, svc.settings.concerts_dir)
                topic_forget_event(plan.event_id, svc)
    except (FixInput, NeedUser, ProviderError) as e:
        return f"not removed: {str(e.error)[:160]}"
    except Exception as e:  # noqa: BLE001 - one broken step never stops the others
        return f"not removed: {type(e).__name__}"
    return REMOVED


def delete_show(
    svc: Services,
    *,
    topic: str = "",
    event_id: str = "",
    artist: str = "",
    date: str = "",
    confirm: bool = False,
    dry_run: bool = False,
) -> Outcome:
    """List a show's expressions, or with `confirm` remove them; `dry_run` changes nothing."""
    try:
        topic, event_id, artist, date = topic.strip(), event_id.strip(), artist.strip(), date.strip()
        key = topic or event_id or f"{artist}|{date}"
        record = _show(svc, topic=topic, event_id=event_id, artist=artist, date=date)
        if record is None:
            return Outcome(Kind.NEED_USER, reply=NO_SHOW_HERE, error="no show")
        plan = plan_of(record)
        now_s = svc.clock.time()
        rows = _pending(svc)
        if not confirm:
            if not dry_run:
                rows[key] = {"event_id": plan.event_id, "at": now_s}
                svc.state.write_json(svc.settings.delete_pending_file, rows)
            return Outcome(Kind.NEED_USER, reply=render_delete_plan(plan), data={"event_id": plan.event_id})
        waiting = rows.get(key)
        fresh = (
            isinstance(waiting, Mapping)
            and waiting.get("event_id") == plan.event_id
            and now_s - float(waiting.get("at") or 0) <= svc.settings.context_window_s
        )
        if not fresh and not dry_run:
            return Outcome(Kind.NEED_USER, reply=NOTHING_WAITING, error="nothing waiting")
        results = {name: _step(name, plan, svc, dry_run=dry_run) for name in plan_steps(plan)}
        if not dry_run:
            rows.pop(key, None)
            svc.state.write_json(svc.settings.delete_pending_file, rows)
        kind = Kind.DRY_RUN if dry_run else (Kind.OK if results.get("event") == REMOVED else Kind.ERROR)
        error = None if kind is not Kind.ERROR else "the calendar event was not removed"
        return Outcome(kind, reply=render_deleted(plan, results), error=error, data={"results": results})
    except (FixInput, NeedUser, ProviderError) as e:
        return outcome_from(e)
    except Exception as e:  # noqa: BLE001 - a command never raises
        return crash_outcome(e, svc.operator)


def plan_steps(plan: DeletePlan) -> list[str]:
    """The steps this show has, in removal order."""
    return [name for name in STEPS if plan.has(name)]
