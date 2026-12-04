"""text/inspect.py and the transcript lines in text/routes.py: what inspect finds and prints, on fictional shows."""

from __future__ import annotations

import json
from typing import Any

from concert_mcp.text.inspect import mismatches, render_inspect
from concert_mcp.text.records import ConcertRecord
from concert_mcp.text.routes import transcript_turns

TOPIC = "-1001234567890:7"
TICKETS = "https://www.ticketweb.com/event/zed-fox-the-quarry/123"


def record(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        artist="Zed Fox",
        start="2026-11-14T20:30:00-08:00",
        location="The Quarry\n1 Main St",
        lines=(
            f"Tickets: {TICKETS}",
            "Expected: doors 7:30 PM, Glass Harbor 8:00 PM, Zed Fox 9:00 PM",
            "Opener: Glass Harbor",
        ),
        calendar_id="cal-concerts",
        event_id="evt1",
        topic=TOPIC,
        invite={"url": "https://partiful.com/e/pf1"},
        todo={"id": "task1", "task_list": "@default"},
    )
    base.update(over)
    return ConcertRecord(**base).to_json()


def report(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "selector": f"--topic {TOPIC}",
        "record": record(),
        "topic": {"key": TOPIC, "entry": {"event_id": "evt1", "summary": "Zed Fox"}, "others": []},
        "calendar": {
            "event": {
                "id": "evt1",
                "summary": "ZED FOX",
                "start": "2026-11-14T20:30:00-08:00",
                "location": "The Quarry, San Francisco",
                "status": "confirmed",
                "lines": [],
            },
            "same_minute": [],
        },
        "expressions": {
            "teaser": {"id": "t1", "name": "2026-11-14 | Zed Fox", "tracks": 3},
            "setlist": "unreachable: Spotify refused",
            "partiful": {
                "id": "pf1",
                "title": "Concert: Zed Fox at The Quarry 11/14",
                "links": [{"value": "Tickets", "url": TICKETS}],
            },
            "todo": {"title": "invite people to Zed Fox", "status": "needsAction"},
        },
        "calls": ["2026-11-01T19:00:00Z concert_add args=artist,start"],
        "transcript": ["2026-11-01T18:59:00Z user: ZED FOX ticket"],
    }
    base.update(over)
    return base


def test_a_show_whose_expressions_agree_has_no_mismatches() -> None:
    assert mismatches(report()) == []


def test_each_disagreement_is_named() -> None:
    bad = report(
        record=record(
            lines=(
                "Tickets: https://www.ticketmaster.com/kip-moon-tour/event/1",
                "Expected: doors 7:00 PM, Kip Moon 8:00 PM",
            )
        ),
        topic={"key": TOPIC, "entry": {"event_id": "evt9"}, "others": ["-1001234567890:9"]},
        calendar={
            "event": {
                "id": "evt1",
                "summary": "Glass Harbor",
                "start": "2026-11-15T20:00:00-08:00",
                "location": "Cafe Lune, Oakland",
                "status": "cancelled",
            },
            "same_minute": [{"id": "evt2", "summary": "Kip Moon"}],
        },
        expressions={
            "teaser": {"id": "t1", "name": "2026-11-15 | Zed Fox", "tracks": 1},
            "setlist": {"id": "s1", "name": "Kip Moon", "tracks": 1},
            "partiful": {"id": "pf1", "title": "Concert: Kip Moon 11/14", "links": []},
            "todo": {"title": "invite people to Kip Moon", "status": "completed"},
        },
    )
    assert mismatches(bad) == [
        "the calendar event is cancelled (deleted by hand?)",
        "calendar title 'Glass Harbor' is not the record's artist 'Zed Fox'",
        "calendar start 2026-11-15T20:00:00-08:00 is not the record's 2026-11-14T20:30:00-08:00",
        "calendar place 'Cafe Lune' is not the record's 'The Quarry'",
        "topic -1001234567890:7 owns event evt9, not this show's evt1",
        "other topics point at this event too: -1001234567890:9",
        "ticket link does not name Zed Fox: www.ticketmaster.com/kip-moon-tour/event/1",
        "teaser playlist is named '2026-11-15 | Zed Fox', not '2026-11-14 | Zed Fox'",
        "setlist playlist is named 'Kip Moon', not '2026-11-14 | Zed Fox'",
        "Partiful page title 'Concert: Kip Moon 11/14' is not 'Concert: Zed Fox at The Quarry 11/14'",
        "to-do title 'invite people to Kip Moon' is not 'invite people to Zed Fox'",
        "to-do is completed",
        "another event at the same venue and minute: 'Kip Moon' (evt2)",
        "Expected line names 'Kip Moon', who is neither the artist nor an opener",
    ]


def test_slots_that_are_not_there_find_nothing() -> None:
    quiet = report(
        record=record(lines=(), start="not a time"),
        topic={"key": None, "entry": None, "others": []},
        calendar={"event": "unreachable: gws refused", "same_minute": "skipped: --local"},
        expressions={"partiful": {"id": "pf1", "title": "x", "links": []}},
    )
    assert mismatches(quiet) == []


def test_the_report_prints_every_section() -> None:
    text = render_inspect(report(), ["teaser playlist is named 'x', not 'y'"])
    assert text.splitlines()[0] == f"Record (--topic {TOPIC})"
    for section in (
        "Topic",
        "Calendar (live)",
        "Expressions (live)",
        "Mismatches",
        "Calls (calls.jsonl)",
        "Transcript",
    ):
        assert section in text.splitlines()
    assert "  ZED FOX | 2026-11-14T20:30:00-08:00 | The Quarry | confirmed" in text
    assert "  teaser: 2026-11-14 | Zed Fox (3 tracks) t1" in text
    assert "  setlist: unreachable: Spotify refused" in text
    assert f"  partiful: Concert: Zed Fox at The Quarry 11/14 pf1 | Tickets {TICKETS}" in text
    assert "  todo: invite people to Zed Fox | needsAction" in text
    assert "  - teaser playlist is named 'x', not 'y'" in text

    bare = render_inspect(
        report(
            record=record(lines=(), invite=None, todo=None, topic=None),
            topic={"key": None, "entry": None, "others": []},
            calendar={"event": "skipped: --local", "same_minute": "skipped: --local"},
            expressions={"partiful": {"id": "pf1", "title": "t", "links": []}},
            calls=[],
            transcript="no topic known",
        ),
        [],
    )
    assert "  none: no entry" in bare and "  skipped: --local" in bare
    assert "  same venue and minute: skipped: --local" in bare
    assert "  partiful: t pf1 | no links" in bare
    assert "Mismatches\n  none" in bare and "  none in the window" in bare and "  no topic known" in bare
    with_same = render_inspect(
        report(calendar={**report()["calendar"], "same_minute": [{"id": "e2", "summary": "Kip"}]}), []
    )
    assert "  same venue and minute: Kip (e2)" in with_same
    assert "  nothing in the window" in render_inspect(report(transcript=[]), [])


def message(role: str, content: Any, **extra: Any) -> dict[str, Any]:
    return {"type": "message", "message": {"role": role, "content": content, **extra}}


def test_transcript_turns_keep_the_users_words_and_the_concert_calls() -> None:
    long_text = "Z" * 400
    events = [
        (
            1793600000000,
            message(
                "user",
                [
                    {"type": "text", "text": "ZED FOX\nticket"},
                    {"type": "file", "name": "x"},
                    {"type": "image", "url": "x"},
                ],
            ),
        ),
        (1793600001000, message("user", "plain words")),
        (
            1793600002000,
            message(
                "assistant",
                [
                    {"type": "text", "text": "Adding it."},
                    {
                        "type": "toolCall",
                        "name": "tool_call",
                        "arguments": {
                            "id": "concert__concert_add",
                            "args": {"artist": "Zed Fox", "source_text": long_text},
                        },
                    },
                    {"type": "toolCall", "name": "web_search", "arguments": {"q": "zed fox"}},
                    "junk",
                ],
            ),
        ),
        (
            1793600003000,
            message(
                "custom",
                "",
                customType="openclaw.nested-tool.v1",
                details={
                    "toolName": "concert__concert_add",
                    "result": {"content": [{"type": "text", "text": "**Added**\n\n• Zed Fox"}]},
                },
            ),
        ),
        (
            1793600004000,
            message("custom", "", customType="openclaw.nested-tool.v1", details={"toolName": "web_search"}),
        ),
        (1793600005000, message("user", {"odd": "shape"})),
        (1793600006000, {"message": "not a mapping"}),
        (1793600007000, message("assistant", "text only")),
    ]
    lines = transcript_turns(events)
    assert lines[0] == "2026-11-02T06:13:20Z user: ZED FOX ticket [image]"
    assert lines[1] == "2026-11-02T06:13:21Z user: plain words"
    call = json.loads(lines[2].split(": ", 1)[1])
    assert lines[2].startswith("2026-11-02T06:13:22Z call concert__concert_add: ")
    assert call == {"artist": "Zed Fox", "source_text": "Z" * 200}
    assert lines[3] == "2026-11-02T06:13:23Z reply concert__concert_add: **Added** / • Zed Fox"
    assert lines[4] == "2026-11-02T06:13:25Z user: "
    assert len(lines) == 5
