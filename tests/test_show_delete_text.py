"""text/show_delete.py: the plan of what /delete removes and its replies, on a fictional show."""

from __future__ import annotations

from typing import Any

from concert_mcp.text.records import ConcertRecord
from concert_mcp.text.show_delete import (
    DeletePlan,
    partiful_id_of,
    plan_of,
    playlist_id_of,
    render_delete_plan,
    render_deleted,
)


def show(**over: Any) -> ConcertRecord:
    base: dict[str, Any] = dict(
        artist="Zed Fox",
        start="2026-11-14T20:30:00-08:00",
        location="The Quarry",
        lines=(
            "Teaser playlist: https://open.spotify.com/playlist/teaser1?si=x",
            "Setlist playlist: https://open.spotify.com/playlist/setlist1",
        ),
        calendar_id="cal-concerts",
        event_id="evt1",
        topic="-1001234567890:7",
        invite={"url": "https://partiful.com/e/pf1"},
        todo={"id": "task1", "task_list": "@default"},
    )
    base.update(over)
    return ConcertRecord(**base)


def test_ids_are_read_from_their_links() -> None:
    assert playlist_id_of("https://open.spotify.com/playlist/AbC123?si=x") == "AbC123"
    assert playlist_id_of("https://example.com/x") is None and playlist_id_of(None) is None
    assert partiful_id_of("https://partiful.com/e/KtqjQyOeuo4myGmQGEaa") == "KtqjQyOeuo4myGmQGEaa"
    assert partiful_id_of("") is None


def test_the_plan_names_what_the_show_has() -> None:
    plan = plan_of(show())
    assert plan == DeletePlan(
        artist="Zed Fox",
        date="2026-11-14",
        calendar_id="cal-concerts",
        event_id="evt1",
        topic="-1001234567890:7",
        todo={"id": "task1", "task_list": "@default"},
        teaser_id="teaser1",
        setlist_id="setlist1",
        partiful_id="pf1",
    )
    assert render_delete_plan(plan) == (
        "**Would delete Zed Fox on 2026-11-14**\n"
        "• Partiful page: pf1\n"
        "• Teaser playlist: teaser1\n"
        "• Setlist playlist: setlist1\n"
        "• Invite to-do: task1\n"
        "• Calendar event: Zed Fox on 2026-11-14, with its record and topic\n"
        "Send /delete yes here within 15 minutes to go ahead."
    )
    bare = plan_of(show(lines=(), invite=None, todo=None))
    assert render_delete_plan(bare).splitlines()[1:] == [
        "• Calendar event: Zed Fox on 2026-11-14, with its record and topic",
        "Send /delete yes here within 15 minutes to go ahead.",
    ]


def test_the_result_says_what_happened_to_each() -> None:
    plan = plan_of(show())
    results = {"partiful": "not removed: Partiful refused", "teaser": "removed", "event": "removed"}
    assert render_deleted(plan, results) == (
        "**Deleted Zed Fox on 2026-11-14**\n"
        "• Partiful page: not removed: Partiful refused\n"
        "• Teaser playlist: removed\n"
        "• Calendar event: removed"
    )
