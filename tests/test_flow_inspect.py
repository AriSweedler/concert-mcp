"""flows/inspect.py on the fakes: one show's report, read only, fictional shows only."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from concert_mcp.config import Settings
from concert_mcp.flows.inspect import inspect_outcome
from concert_mcp.flows.records import CachedCalendar, remember_concert, remember_invite, remember_todo
from concert_mcp.flows.services import Services
from concert_mcp.flows.topics import make_topic_entry, topic_remember
from concert_mcp.result import Kind
from conftest import LA, make_services, ms, run
from fakes import FakeCalendar, FakePartiful, FakeSpotify, FakeTasks

TOPIC = "-1001234567890:7"
SHOW = datetime(2026, 11, 14, 20, 30, tzinfo=LA)
LINES = (
    "Teaser playlist: https://open.spotify.com/playlist/teaser1\n"
    "Setlist playlist: https://open.spotify.com/playlist/gone1\n"
    "Tickets: https://www.ticketweb.com/event/zed-fox/123"
)


def show(svc: Services, *, topic: str | None = TOPIC) -> dict[str, Any]:
    svc.spotify = FakeSpotify(playlists=[{"id": "teaser1", "name": "2026-11-14 | Zed Fox", "items": {"total": 3}}])
    svc.partiful = FakePartiful()
    svc.partiful.events.append({"title": "Concert: Zed Fox at The Quarry 11/14", "customFields": []})
    svc.tasks = FakeTasks()
    event = svc.calendar.seed_event(
        "cal-concerts", summary="Zed Fox", start=SHOW, location="The Quarry", description=LINES
    )
    remember_concert(event, "cal-concerts", svc, topic=topic)
    remember_invite(
        event["id"], {"url": "https://partiful.com/e/pf1", "title": "t", "description": "d", "links": []}, svc
    )
    task = svc.tasks.insert_task("@default", title="invite people to Zed Fox", notes="", due="2026-10-15T00:00:00.000Z")
    remember_todo(event["id"], {"id": task["id"], "task_list": "@default"}, svc)
    return event


def test_one_selector_and_a_recorded_show(svc: Services) -> None:
    fix = "pass exactly one of --topic, --id, or --artist with --date"
    assert inspect_outcome(svc).fix == fix
    assert inspect_outcome(svc, topic=TOPIC, event_id="e").fix == fix
    assert inspect_outcome(svc, artist="Zed Fox").fix == fix
    assert inspect_outcome(svc, topic=TOPIC).fix == f"no recorded show for --topic {TOPIC}; run concert-mcp concerts"
    assert inspect_outcome(svc, event_id="nope").kind is Kind.FIX
    assert inspect_outcome(svc, artist="Zed Fox", date="2026-11-14").kind is Kind.FIX


def test_the_live_report_of_a_show_whose_parts_agree(svc: Services) -> None:
    event = show(svc)
    out = inspect_outcome(svc, topic=TOPIC)
    assert out.kind is Kind.OK, out.reply
    data = out.data
    assert data["calendar"]["event"]["summary"] == "Zed Fox" and data["calendar"]["same_minute"] == []
    assert data["expressions"]["teaser"] == {"id": "teaser1", "name": "2026-11-14 | Zed Fox", "tracks": 3}
    assert data["expressions"]["setlist"].startswith("unreachable: ")  # no such playlist on the fake
    assert data["expressions"]["partiful"] == {
        "id": "pf1",
        "title": "Concert: Zed Fox at The Quarry 11/14",
        "links": [],
    }
    assert data["expressions"]["todo"] == {"title": "invite people to Zed Fox", "status": "needsAction"}
    assert data["mismatches"] == []
    assert "Mismatches\n  none" in out.reply
    # The same show by event id and by artist and day.
    assert inspect_outcome(svc, event_id=event["id"]).kind is Kind.OK
    assert inspect_outcome(svc, artist="Zed Fox", date="2026-11-14").kind is Kind.OK


def test_a_second_event_in_the_room_and_a_calendar_that_refuses(svc: Services) -> None:
    show(svc)
    svc.calendar.seed_event("cal-concerts", summary="Glass Harbor", start=SHOW, location="The Quarry")
    out = inspect_outcome(svc, topic=TOPIC)
    assert "another event at the same venue and minute: 'Glass Harbor'" in " ".join(out.data["mismatches"])
    svc.calendar.fail = "get_event"
    refused = inspect_outcome(svc, topic=TOPIC)
    assert refused.data["calendar"]["event"].startswith("unreachable: ")


def test_providers_not_set_up_are_named(svc: Services) -> None:
    show(svc)
    svc.spotify, svc.partiful, svc.tasks = None, None, None
    expressions = inspect_outcome(svc, topic=TOPIC).data["expressions"]
    assert expressions == {
        "teaser": "unreachable: Spotify not set up",
        "setlist": "unreachable: Spotify not set up",
        "partiful": "unreachable: Partiful not set up",
        "todo": "unreachable: Google Tasks not set up",
    }


def test_local_reads_nothing_over_the_network(svc: Services) -> None:
    show(svc)
    for fake in (svc.spotify, svc.partiful, svc.tasks, svc.calendar):
        fake.calls.clear()
    out = inspect_outcome(svc, topic=TOPIC, local=True)
    assert out.data["calendar"] == {"event": "skipped: --local", "same_minute": "skipped: --local"}
    assert set(out.data["expressions"].values()) == {"skipped: --local"}
    assert svc.spotify.calls == [] and svc.partiful.calls == [] and svc.tasks.calls == [] and svc.calendar.calls == []


def test_a_read_never_refreshes_the_record(settings: Settings, now: datetime) -> None:
    svc = make_services(settings, now, route=None, text="")
    show(svc)
    svc.calendar = CachedCalendar(svc.calendar, svc.state, settings.concerts_dir, svc.clock)
    for e in svc.calendar.inner.events["cal-concerts"]:
        e["summary"] = "Zed Fox (renamed by hand)"

    def snapshot() -> str:
        return json.dumps({str(k): v for k, v in svc.state.files.items()}, default=str, sort_keys=True)

    before = snapshot()
    out = inspect_outcome(svc, topic=TOPIC)
    assert snapshot() == before
    assert "calendar title 'Zed Fox (renamed by hand)' is not the record's artist 'Zed Fox'" in out.data["mismatches"]


def test_the_topic_entry_its_twins_the_calls_and_the_transcript(
    svc: Services, settings: Settings, now: datetime
) -> None:
    event = svc.calendar.seed_event("cal-concerts", summary="Zed Fox", start=SHOW, location="The Quarry")
    entry = make_topic_entry(event_id=event["id"], calendar_id="cal-concerts", summary="Zed Fox", start=SHOW, now=now)
    topic_remember(TOPIC, entry, svc)
    topic_remember("-1001234567890:9", entry, svc)
    remember_concert(event, "cal-concerts", svc)  # a record with no topic: found through the topic's entry
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    (settings.state_dir / "calls.jsonl").write_text(
        '{"at":"2000-01-01T00:00:00Z","tool":"old","args":[]}\n'
        "junk\n"
        f'{{"at":"{now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}","tool":"concert_add","args":["artist"]}}\n',
        encoding="utf-8",
    )
    out = inspect_outcome(svc, topic=TOPIC, local=True)
    assert out.data["topic"]["others"] == ["-1001234567890:9"]
    assert "other topics point at this event too: -1001234567890:9" in out.data["mismatches"]
    assert out.data["calls"] == [f"{now.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')} concert_add args=artist"]
    assert out.data["transcript"] == "not available: no OpenClaw store"

    events = [(ms(now), {"message": {"role": "user", "content": "ZED FOX ticket"}})]
    seen: list[tuple[str, str, int]] = []

    def topic_events(chat: str, thread: str, since_ms: int) -> list[tuple[int, dict[str, Any]]]:
        seen.append((chat, thread, since_ms))
        return events

    svc.context.topic_events = topic_events  # type: ignore[attr-defined]
    turns = inspect_outcome(svc, topic=TOPIC, local=True, since_h=1).data["transcript"]
    assert turns[0].endswith(" user: ZED FOX ticket")
    assert seen[0][:2] == ("-1001234567890", "7") and seen[0][2] == int((now.timestamp() - 3600) * 1000)
    assert inspect_outcome(svc, event_id=event["id"], local=True).data["transcript"] == "no topic known"


def test_no_calls_file_and_a_crash(svc: Services, monkeypatch) -> None:
    show(svc)
    assert inspect_outcome(svc, topic=TOPIC, local=True).data["calls"] == []
    from concert_mcp.flows import inspect

    def broken(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(inspect, "_record", broken)
    out = inspect_outcome(svc, topic=TOPIC)
    assert out.kind is Kind.ERROR and "RuntimeError" in (out.error or "")


def test_the_inspect_command(cli_env: Services, monkeypatch, capsys) -> None:
    show(cli_env)
    code, out, _err = run(monkeypatch, capsys, ["inspect", f"--topic={TOPIC}", "--local", "--no-send"])
    assert code == 0 and out.startswith(f"Record (--topic {TOPIC})")
    code, out, _err = run(monkeypatch, capsys, ["inspect", "--no-send"])
    assert code == 1 and out.startswith("FIX: pass exactly one of")
    assert isinstance(cli_env.calendar, FakeCalendar)
