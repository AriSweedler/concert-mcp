"""`concert-mcp inspect`: everything known about one show and everything made of it, read only (bead beads-u6qu).

The record, the topic entry and the calls log are local; the calendar event (read past the record cache, so the
record is not refreshed and its drift shows), the playlists, the Partiful page and the to-do are read live unless
`--local`, each one in its own slot, so a provider that does not answer is named and the rest still prints. The topic's
transcript comes from OpenClaw's store, read only. Nothing is written anywhere. Never raises.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from concert_mcp.adapters.protocols import SpotifyApi
from concert_mcp.calllog import FILE as CALLS_FILE
from concert_mcp.flows.records import find_record, record_for_event
from concert_mcp.flows.services import Services
from concert_mcp.flows.topics import topic_event
from concert_mcp.result import FixInput, Kind, Outcome, ProviderError, crash_outcome, outcome_from
from concert_mcp.text.dates import concert_date
from concert_mcp.text.inspect import mismatches, render_inspect
from concert_mcp.text.naming import SETLIST_LINK
from concert_mcp.text.partiful import PARTIFUL_PREFIX, TEASER_PREFIX, event_id_of, line_value
from concert_mcp.text.records import ConcertRecord
from concert_mcp.text.routes import transcript_turns
from concert_mcp.text.show_delete import playlist_id_of
from concert_mcp.text.venues import venue_key, venue_name_of

ONE_SELECTOR = "pass exactly one of --topic, --id, or --artist with --date"
SKIPPED = "skipped: --local"


def _record(svc: Services, *, topic: str, event_id: str, artist: str, date: str) -> ConcertRecord | None:
    if topic:
        found = find_record(svc, topic=topic)
        if found is not None and found.topic == topic:
            return found
        entry = topic_event(topic, svc)
        event_id = entry.event_id if entry else ""
    if event_id:
        hit = record_for_event(event_id, svc.state, svc.settings.concerts_dir)
        return hit[1] if hit else None
    return find_record(svc, artist=artist, date=concert_date(date)) if artist else None


def _live(read: Callable[[], Any]) -> Any:
    """One live read; a provider that does not answer is a sentence in its slot."""
    try:
        return read()
    except (ProviderError, FixInput) as e:
        return f"unreachable: {str(e.error)[:160]}"


def _topic(svc: Services, key: str | None, event_id: str) -> dict[str, Any]:
    raw = svc.state.read_json(svc.settings.topics_file, {})
    rows = raw if isinstance(raw, Mapping) else {}
    entry = rows.get(key) if key else None
    others = sorted(k for k, v in rows.items() if k != key and isinstance(v, Mapping) and v.get("event_id") == event_id)
    return {"key": key, "entry": dict(entry) if isinstance(entry, Mapping) else None, "others": others}


def _calls(svc: Services, since_s: float) -> list[str]:
    """calls.jsonl lines in the window: time, tool and argument names (the log holds no values by design)."""
    try:
        text = (svc.settings.state_dir / CALLS_FILE).read_text(encoding="utf-8")
    except OSError:
        return []
    # The log's times are UTC, `2026-12-03T23:17:19Z`, so the window compares as text.
    cutoff = (svc.clock.now() - timedelta(seconds=since_s)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
            at = str(row["at"])
        except (ValueError, KeyError, TypeError):
            continue
        if at >= cutoff:
            out.append(f"{at} {row.get('tool')} args={','.join(row.get('args') or [])}")
    return out


def _transcript(svc: Services, key: str | None, since_s: float) -> list[str] | str:
    if not key or ":" not in key:
        return "no topic known"
    read = getattr(svc.context, "topic_events", None)
    if read is None:
        return "not available: no OpenClaw store"
    chat, thread = key.rsplit(":", 1)
    since_ms = int((svc.clock.time() - since_s) * 1000)
    return transcript_turns(read(chat, thread, since_ms))


def _calendar(svc: Services, record: ConcertRecord) -> dict[str, Any]:
    calendar = getattr(svc.calendar, "inner", svc.calendar)  # past the record cache: a read must not refresh it

    def event() -> dict[str, Any]:
        e = calendar.get_event(record.calendar_id, record.event_id)
        start = e.get("start") or {}
        return {
            "id": e.get("id"),
            "summary": e.get("summary"),
            "start": start.get("dateTime") or start.get("date"),
            "location": e.get("location"),
            "status": e.get("status"),
            "lines": str(e.get("description") or "").splitlines(),
        }

    live = _live(event)

    def same_minute() -> list[dict[str, Any]]:
        start = datetime.fromisoformat(record.start)
        place = venue_key(venue_name_of(record.location))
        rows = calendar.list_events(record.calendar_id, time_min=start, time_max=start + timedelta(minutes=1))
        return [
            {"id": e.get("id"), "summary": e.get("summary")}
            for e in rows
            if e.get("id") != record.event_id
            and e.get("status") != "cancelled"
            and venue_key(venue_name_of(str(e.get("location") or ""))) == place
        ]

    return {"event": live, "same_minute": _live(same_minute)}


def _playlist(api: SpotifyApi, playlist_id: str) -> dict[str, Any]:
    # Spotify's 2025 API names the count `items`; the older one `tracks` (checked live 2026-12-04).
    p = api.playlist(playlist_id, "name,tracks(total),items(total)")
    counted = p.get("items") or p.get("tracks")
    total = counted.get("total") if isinstance(counted, Mapping) else None
    return {"id": playlist_id, "name": p.get("name"), "tracks": total}


def _expressions(svc: Services, record: ConcertRecord, *, local: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for slot, prefix in (("teaser", TEASER_PREFIX), ("setlist", SETLIST_LINK)):
        playlist_id = playlist_id_of(line_value(record.lines, prefix))
        if playlist_id is None:
            continue
        if local:
            out[slot] = SKIPPED
        elif svc.spotify is None:
            out[slot] = "unreachable: Spotify not set up"
        else:
            out[slot] = _live(partial(_playlist, svc.spotify, playlist_id))
    page_url = str((record.invite or {}).get("url") or line_value(record.lines, PARTIFUL_PREFIX) or "")
    page_id = event_id_of(page_url)
    if page_id is not None:
        if local:
            out["partiful"] = SKIPPED
        elif svc.partiful is None:
            out["partiful"] = "unreachable: Partiful not set up"
        else:
            partiful = svc.partiful
            out["partiful"] = _live(lambda: {"id": page_id, **partiful.event_info(page_id)})
    todo = record.todo
    if todo:
        if local:
            out["todo"] = SKIPPED
        elif svc.tasks is None:
            out["todo"] = "unreachable: Google Tasks not set up"
        else:
            tasks = svc.tasks
            task_list = str(todo.get("task_list") or svc.settings.task_list)

            def task() -> dict[str, Any]:
                t = tasks.get_task(task_list, str(todo.get("id") or ""))
                return {"title": t.get("title"), "status": t.get("status")}

            out["todo"] = _live(task)
    return out


def inspect_outcome(
    svc: Services,
    *,
    topic: str = "",
    event_id: str = "",
    artist: str = "",
    date: str = "",
    local: bool = False,
    since_h: float = 48,
) -> Outcome:
    """The report for one show; FIX when the selector is not exactly one or names no recorded show."""
    try:
        topic, event_id, artist, date = topic.strip(), event_id.strip(), artist.strip(), date.strip()
        chosen = [bool(topic), bool(event_id), bool(artist or date)]
        if sum(chosen) != 1 or bool(artist) != bool(date):
            raise FixInput("inspect needs one selector", ONE_SELECTOR)
        selector = (
            f"--topic {topic}" if topic else f"--id {event_id}" if event_id else f"--artist {artist} --date {date}"
        )
        record = _record(svc, topic=topic, event_id=event_id, artist=artist, date=date)
        if record is None:
            raise FixInput(
                f"no recorded show for {selector}", f"no recorded show for {selector}; run concert-mcp concerts"
            )
        since_s = since_h * 3600
        key = topic or record.topic
        report: dict[str, Any] = {
            "selector": selector,
            "record": record.to_json(),
            "topic": _topic(svc, key, record.event_id),
            "calendar": {"event": SKIPPED, "same_minute": SKIPPED} if local else _calendar(svc, record),
            "expressions": _expressions(svc, record, local=local),
            "calls": _calls(svc, since_s),
            "transcript": _transcript(svc, key, since_s),
        }
        found = mismatches(report)
        return Outcome(Kind.OK, reply=render_inspect(report, found), data={**report, "mismatches": found})
    except FixInput as e:
        return outcome_from(e)
    except Exception as e:  # noqa: BLE001 - a command never raises
        return crash_outcome(e, svc.operator)
