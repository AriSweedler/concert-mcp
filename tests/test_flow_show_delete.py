"""flows/show_delete.py on the fakes: /delete lists a show, /delete yes removes it, fictional shows only."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from concert_mcp.config import Settings
from concert_mcp.flows.records import all_records, remember_concert, remember_invite, remember_todo
from concert_mcp.flows.services import Services
from concert_mcp.flows.show_delete import delete_show
from concert_mcp.flows.topics import make_topic_entry, topic_remember
from concert_mcp.result import Kind
from concert_mcp.text.show_delete import NO_SHOW_HERE, NOTHING_WAITING
from conftest import LA, make_services, run
from fakes import FakeCalendar, FakePartiful, FakeSpotify, FakeTasks

TOPIC = "-1001234567890:7"
SHOW = datetime(2026, 11, 14, 20, 30, tzinfo=LA)
LINES = (
    "Teaser playlist: https://open.spotify.com/playlist/teaser1\n"
    "Setlist playlist: https://open.spotify.com/playlist/setlist1"
)


def make_show(svc: Services, *, topic: str | None = TOPIC) -> dict[str, Any]:
    svc.partiful = FakePartiful()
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


def records(svc: Services) -> list[Any]:
    return all_records(svc.state, svc.settings.concerts_dir)


def test_delete_lists_then_yes_removes_everything(svc: Services) -> None:
    event = make_show(svc)
    listed = delete_show(svc, topic=TOPIC)
    assert listed.kind is Kind.NEED_USER and listed.reply.startswith("**Would delete Zed Fox on 2026-11-14**\n")
    assert "• Partiful page: pf1\n" in listed.reply and "Send /delete yes here within 15 minutes" in listed.reply
    assert svc.calendar.deleted == [] and svc.partiful.deleted == [] and records(svc)

    done = delete_show(svc, topic=TOPIC, confirm=True)
    assert done.kind is Kind.OK, done.reply
    assert done.reply == (
        "**Deleted Zed Fox on 2026-11-14**\n"
        "• Partiful page: removed\n"
        "• Teaser playlist: removed\n"
        "• Setlist playlist: removed\n"
        "• Invite to-do: removed\n"
        "• Calendar event: removed"
    )
    assert svc.partiful.deleted == ["pf1"]
    assert svc.spotify.unfollowed == ["teaser1", "setlist1"]
    assert svc.tasks.deleted == [("@default", "task1")]
    assert [d[1] for d in svc.calendar.deleted] == [event["id"]]
    assert records(svc) == [] and svc.state.read_json(svc.settings.delete_pending_file, {}) == {}
    # A second yes has nothing waiting.
    assert delete_show(svc, topic=TOPIC, confirm=True).reply == NO_SHOW_HERE


def test_yes_needs_a_fresh_listing_of_the_same_show(svc: Services) -> None:
    make_show(svc)
    assert delete_show(svc, topic=TOPIC, confirm=True).reply == NOTHING_WAITING
    delete_show(svc, topic=TOPIC)
    svc.clock.advance(svc.settings.context_window_s + 1)
    assert delete_show(svc, topic=TOPIC, confirm=True).reply == NOTHING_WAITING
    assert svc.calendar.deleted == []


def test_each_step_stands_alone(svc: Services) -> None:
    make_show(svc)
    svc.partiful = FakePartiful(fail="delete_event")
    svc.spotify = None
    delete_show(svc, topic=TOPIC)
    done = delete_show(svc, topic=TOPIC, confirm=True)
    assert done.kind is Kind.OK
    assert "• Partiful page: not removed: " in done.reply
    assert "• Teaser playlist: not removed: not authorized yet" in done.reply
    assert done.reply.endswith("• Calendar event: removed")


def test_a_calendar_that_refuses_keeps_the_show_for_another_try(settings: Settings, now: datetime) -> None:
    svc = make_services(settings, now, route=None, text="")
    make_show(svc)
    svc.partiful = None
    svc.calendar.fail = "delete_event"
    delete_show(svc, topic=TOPIC)
    done = delete_show(svc, topic=TOPIC, confirm=True)
    assert done.kind is Kind.ERROR and done.error == "the calendar event was not removed"
    assert "• Partiful page: not removed: Partiful is not set up" in done.reply
    assert "• Calendar event: not removed: " in done.reply
    assert records(svc)


def test_a_step_that_breaks_is_named_and_the_rest_run(svc: Services) -> None:
    class Broken(FakeSpotify):
        def unfollow_playlist(self, playlist_id: str) -> None:
            raise RuntimeError("boom")

    make_show(svc)
    svc.spotify = Broken()
    delete_show(svc, topic=TOPIC)
    done = delete_show(svc, topic=TOPIC, confirm=True)
    assert "• Teaser playlist: not removed: RuntimeError" in done.reply and done.kind is Kind.OK


def test_the_show_is_found_by_topic_event_or_artist_and_day(svc: Services) -> None:
    assert delete_show(svc, topic=TOPIC).reply == NO_SHOW_HERE
    assert delete_show(svc).reply == NO_SHOW_HERE
    event = make_show(svc, topic=None)
    assert delete_show(svc, topic=TOPIC).reply == NO_SHOW_HERE  # the record names no topic
    assert delete_show(svc, event_id=event["id"]).reply.startswith("**Would delete Zed Fox")
    assert delete_show(svc, event_id="nope").reply == NO_SHOW_HERE
    assert delete_show(svc, artist="Zed Fox", date="2026-11-14").reply.startswith("**Would delete Zed Fox")
    assert delete_show(svc, artist="Zed Fox", date="Saturday").kind is Kind.FIX


def test_a_topic_event_with_no_record_is_read_from_the_calendar(svc: Services) -> None:
    event = svc.calendar.seed_event(
        "cal-concerts", summary="Glass Harbor", start=SHOW, location="The Quarry", description=LINES
    )
    entry = make_topic_entry(
        event_id=event["id"], calendar_id="cal-concerts", summary="Glass Harbor", start=SHOW, now=svc.clock.now()
    )
    topic_remember(TOPIC, entry, svc)
    listed = delete_show(svc, topic=TOPIC)
    assert listed.reply.splitlines()[0] == "**Would delete Glass Harbor on 2026-11-14**"
    assert "• Teaser playlist: teaser1" in listed.reply and "Partiful" not in listed.reply


def test_a_dry_run_changes_nothing(svc: Services) -> None:
    make_show(svc)
    delete_show(svc, topic=TOPIC, dry_run=True)
    assert svc.state.read_json(svc.settings.delete_pending_file, {}) == {}
    out = delete_show(svc, topic=TOPIC, confirm=True, dry_run=True)
    assert out.kind is Kind.DRY_RUN and "• Calendar event: would be removed (dry run)" in out.reply
    assert svc.calendar.deleted == [] and svc.partiful.deleted == [] and records(svc)


def test_a_crash_is_the_crash_reply(svc: Services, monkeypatch) -> None:
    from concert_mcp.flows import show_delete

    def broken(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(show_delete, "_show", broken)
    out = delete_show(svc, topic=TOPIC)
    assert out.kind is Kind.ERROR and "RuntimeError" in (out.error or "")


def test_the_delete_show_command(cli_env: Services, monkeypatch, capsys) -> None:
    make_show(cli_env)
    code, out, _err = run(monkeypatch, capsys, ["delete-show", f"--topic={TOPIC}", "--no-send"])
    assert code == 1 and out.startswith("**Would delete Zed Fox on 2026-11-14**")
    code, out, _err = run(monkeypatch, capsys, ["delete-show", f"--topic={TOPIC}", "--yes", "--no-send"])
    assert code == 0 and out.startswith("**Deleted Zed Fox on 2026-11-14**")
    assert isinstance(cli_env.calendar, FakeCalendar) and cli_env.calendar.deleted
