"""server.py: the ten tools, their string-only schemas, the instructions, and the output contract on fake services."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

pytest.importorskip("mcp")

from concert_mcp.config import Settings  # noqa: E402
from concert_mcp.flows.services import Services  # noqa: E402
from concert_mcp.result import NEED_USER  # noqa: E402
from concert_mcp.server import (  # noqa: E402
    DESCRIPTIONS,
    INSTRUCTIONS,
    TOOLS,
    build_server,
    concert_add,
    healthcheck,
)
from concert_mcp.text.reply import NO_CANDIDATES_REPLY, WHICH_EVENT_REPLY  # noqa: E402
from conftest import make_services  # noqa: E402
from fakes import FakeCalendar  # noqa: E402

TEN = {
    "movie_add",
    "concert_add",
    "calendar_add",
    "event_delete",
    "teaser_playlist",
    "setlist_playlist",
    "lineup",
    "tickets_add",
    "partiful_login",
    "healthcheck",
}
FIX_TAIL = "Call concert_add once more with only that change."


async def _tools(svc: Services) -> dict[str, Any]:
    mcp = build_server(svc)
    return {t.name: t for t in await mcp.list_tools()}


# ---------- registration and schema ----------


async def test_registers_exactly_the_ten_tools(svc: Services) -> None:
    assert set(await _tools(svc)) == TEN
    assert {fn.__name__ for fn in TOOLS} == TEN


async def test_every_parameter_is_a_described_string_with_a_default(svc: Services) -> None:
    for name, tool in (await _tools(svc)).items():
        props = tool.input_schema.get("properties", {})
        assert "required" not in tool.input_schema or not tool.input_schema["required"], name
        for pname, prop in props.items():
            assert prop.get("type") == "string", (name, pname)
            assert prop.get("description", "").strip(), (name, pname)
            assert prop.get("default") == "", (name, pname)


async def test_healthcheck_takes_no_parameters(svc: Services) -> None:
    tools = await _tools(svc)
    assert tools["healthcheck"].input_schema.get("properties", {}) == {}


async def test_descriptions_are_short_and_literal(svc: Services) -> None:
    for name, tool in (await _tools(svc)).items():
        assert tool.description == DESCRIPTIONS[name]
        assert 0 < len(tool.description) < 300, name
    for name in (
        "concert_add",
        "calendar_add",
        "event_delete",
        "teaser_playlist",
        "setlist_playlist",
        "lineup",
    ):
        assert "NO_REPLY" in DESCRIPTIONS[name], name


async def test_annotations_as_designed(svc: Services) -> None:
    tools = await _tools(svc)
    read_only = {n for n, t in tools.items() if t.annotations is not None and t.annotations.read_only_hint}
    destructive = {n for n, t in tools.items() if t.annotations is not None and t.annotations.destructive_hint}
    assert read_only == {"healthcheck"}
    assert destructive == {"event_delete"}


def test_instructions_fit_the_system_prompt_and_name_the_contract() -> None:
    assert len(INSTRUCTIONS) < 2000
    assert "NO_REPLY" in INSTRUCTIONS
    assert "FIX:" in INSTRUCTIONS
    assert "->" in INSTRUCTIONS and "→" not in INSTRUCTIONS
    rules = INSTRUCTIONS.splitlines()[1:]
    assert [line.split(" ", 1)[0] for line in rules] == [f"{i}." for i in range(1, len(rules) + 1)]


# ---------- the output contract through the tool functions ----------


async def test_null_artist_is_cleaned_and_asks_the_user(svc_cli: Services) -> None:
    mcp = build_server(svc_cli)
    res = await mcp.call_tool("concert_add", {"artist": "null"})
    assert not res.is_error
    assert res.content[0].text == NEED_USER.format(what="artist") + "\nNOT SENT: no live chat (CLI run)"


@pytest.mark.parametrize(
    ("tool", "arguments", "expect"),
    [
        ("event_delete", {"pick": 2}, NO_CANDIDATES_REPLY),  # a number where a string is due
        ("event_delete", {"title": None}, WHICH_EVENT_REPLY),  # an explicit null
        (
            "event_delete",
            {"title": '"Zed Fox"', "date": "2026-11-14"},
            "I found no event like **Zed Fox** around 2026-11-14",
        ),
        ("concert_add", {"artist": None, "start": 2026}, NEED_USER.format(what="artist")),
    ],
)
async def test_non_string_arguments_are_cleaned_not_schema_errors(
    svc_cli: Services, tool: str, arguments: dict[str, Any], expect: str
) -> None:
    """The small model sends numbers and nulls; the contract answers, never pydantic ("Input should be a valid string")."""
    mcp = build_server(svc_cli)
    res = await mcp.call_tool(tool, arguments)
    assert not res.is_error
    assert res.content[0].text.startswith(expect)
    assert "pydantic" not in res.content[0].text


async def test_call_tool_path_matches_the_function_path(svc: Services, ticket_text: str) -> None:
    mcp = build_server(svc)
    res = await mcp.call_tool("concert_add", {"artist": "Zed Fox", "start": "tomorrow"})
    assert not res.is_error
    assert res.content[0].text.startswith("FIX: start")
    assert res.content[0].text.endswith(FIX_TAIL)


async def test_call_tool_with_no_arguments_is_handled_in_code(svc_cli: Services) -> None:
    mcp = build_server(svc_cli)
    res = await mcp.call_tool("concert_add", {})
    assert not res.is_error
    assert res.content[0].text.startswith(NEED_USER.format(what="artist"))


class _ExplodingCalendar(FakeCalendar):
    def list_events(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        raise RuntimeError("boom")


def test_a_crash_inside_the_flow_is_a_reply_not_an_exception_and_is_saved(
    settings: Settings, now: datetime, ticket_text: str
) -> None:
    svc = make_services(settings, now, route=None, text=ticket_text)
    svc.calendar = _ExplodingCalendar(calendars=[{"id": "cal-concerts", "summary": "Concerts"}])
    build_server(svc)
    text = concert_add(artist="Zed Fox", start="2026-11-14 20:30", venue="The Quarry", source_text=ticket_text)
    assert text.startswith("Something broke inside the concert tool (RuntimeError). Admin: check the gateway log.")
    (meta,) = _kept(settings)
    assert meta["tool"] == "concert_add" and "RuntimeError" in meta["error"]


def test_a_failure_to_build_services_is_a_reply_not_an_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    import concert_mcp.server as server

    def explode() -> Services:
        raise OSError("no home")

    build_server(None)
    monkeypatch.setattr(server, "build_services", explode)
    text = healthcheck()
    assert text.startswith("Something broke inside the concert tool (OSError).")
    assert "NOT SENT" in text


# ---------- every tool body, the listing, and the crash paths outside run_tool ----------


def test_every_tool_body_runs_on_the_bound_services(svc_cli: Services, ticket_text: str) -> None:
    from concert_mcp import server

    build_server(svc_cli)
    assert server.calendar_add(title="Dinner", start="2026-11-20 19:00", location="ZZZ Bistro").startswith(
        "**Added to Personal**"
    )
    assert "Godzilla" in server.movie_add(
        film="Godzilla Minus Zero", start="2026-11-11 14:30", theater="AMC", source_text=""
    )
    assert server.teaser_playlist(artist="Zed Fox", date="2026-11-14").startswith("**Teaser")
    assert server.setlist_playlist(url="https://open.spotify.com/x").startswith("FIX:")
    assert server.lineup(artist="Zed Fox", date="2026-11-14", venue="The Quarry").startswith("FIX:")
    listing = server.tool_listing(svc_cli, ["lineup", "nope", "healthcheck"])
    assert [t["name"] for t in listing] == ["lineup", "healthcheck"] and "inputSchema" in listing[0]
    assert server.call_tool("nope", {}) == "(the model called 'nope', which is not a tool)"
    assert server.call_tool("healthcheck", {"extra": "dropped"}).startswith(("PASS ", "FAIL ", "SKIP "))


def test_crash_text_without_settings_and_a_delivery_layer_crash(
    svc_cli: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concert_mcp import server

    monkeypatch.setattr(server, "load_settings", lambda: (_ for _ in ()).throw(OSError("no home")))
    assert "Admin: check the gateway log" in server._crash_text(RuntimeError("x"))
    build_server(svc_cli)
    monkeypatch.setattr(server, "run_tool", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("delivery broke")))
    text = healthcheck()
    assert text.startswith("Something broke inside the concert tool (RuntimeError).") and "NOT SENT" in text


# ---------- a failed tool call is kept under failures/ ----------


def _kept(settings: Settings) -> list[dict[str, Any]]:
    import json

    from concert_mcp.flows.failures import saved_failures

    return [json.loads((p / "meta.json").read_text(encoding="utf-8")) | {"folder": p} for p in saved_failures(settings)]


def test_a_calendar_refusal_is_saved_with_the_call_and_the_reply(
    settings: Settings, now: datetime, ticket_text: str
) -> None:
    # 2026-11-10: gws's token had expired, the model answered normally, and nothing was kept for replay.
    svc = make_services(settings, now, route=None, text=ticket_text)
    svc.calendar = FakeCalendar(calendars=[{"id": "cal-concerts", "summary": "Concerts"}], fail="insert_event")
    build_server(svc)
    text = concert_add(artist="Zed Fox", start="2026-11-14 20:30", venue="The Quarry", source_text=ticket_text)
    assert "Google Calendar refused" in text
    (meta,) = _kept(settings)
    assert (meta["kind"], meta["tool"], meta["outcome"], meta["image_saved"]) == ("tool", "concert_add", "error", False)
    folder = meta["folder"]
    assert (folder / "text.txt").read_text(encoding="utf-8") == ticket_text
    assert ticket_text in (folder / "request.txt").read_text(encoding="utf-8")
    assert "Google Calendar refused" in (folder / "reply.txt").read_text(encoding="utf-8")
    import json

    assert json.loads((folder / "args.json").read_text(encoding="utf-8"))["artist"] == "Zed Fox"


def test_a_successful_call_saves_nothing(svc_cli: Services, ticket_text: str) -> None:
    build_server(svc_cli)
    concert_add(artist="Zed Fox", start="2026-11-14 20:30", venue="The Quarry", source_text=ticket_text)
    assert _kept(svc_cli.settings) == []


def test_a_capture_that_fails_never_costs_the_reply(
    settings: Settings, now: datetime, ticket_text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concert_mcp import server

    svc = make_services(settings, now, route=None, text=ticket_text)
    svc.calendar = FakeCalendar(calendars=[{"id": "cal-concerts", "summary": "Concerts"}], fail="insert_event")
    build_server(svc)
    monkeypatch.setattr(server, "save_tool_failure", lambda *a, **kw: (_ for _ in ()).throw(OSError("disk full")))
    text = concert_add(artist="Zed Fox", start="2026-11-14 20:30", venue="The Quarry", source_text=ticket_text)
    assert "Google Calendar refused" in text
    assert _kept(settings) == []


# ---------- each call runs in its own topic ----------

KIP_TEXT = "KIP MOON\nThe Quarry, San Francisco\nFri Dec 4 2026\nShow 8:00 PM\n"


def _topic(route: dict[str, Any], thread: int) -> dict[str, Any]:
    return {**route, "target": {"to": f"telegram:-1001234567890:topic:{thread}"}, "thread": {"id": thread}}


def test_two_topics_at_once_each_add_stays_in_its_own_topic(
    settings: Settings, now: datetime, forum_route: dict[str, Any], ticket_text: str
) -> None:
    # Topic 7 spoke last (the live route); the Zed Fox call came from topic 11, the Kip Moon call from topic 7.
    svc = make_services(settings, now, route=forum_route, text="")
    svc.context.routes_by_call = {
        ticket_text: ("s_a", _topic(forum_route, 11)),
        KIP_TEXT: ("s1", _topic(forum_route, 7)),
    }
    build_server(svc)
    concert_add(artist="Kip Moon", start="2026-12-04 20:00", venue="The Quarry", source_text=KIP_TEXT)
    text = concert_add(artist="Zed Fox", start="2026-11-14 20:30", venue="The Quarry", source_text=ticket_text)

    topics = svc.state.read_json(settings.topics_file, {})
    assert sorted(topics) == ["-1001234567890:11", "-1001234567890:7"]
    assert topics["-1001234567890:11"]["summary"] != topics["-1001234567890:7"]["summary"]
    assert topics["-1001234567890:11"]["event_id"] != topics["-1001234567890:7"]["event_id"]
    assert [ins["summary"] for ins in svc.calendar.inserted][-2:] == ["Kip Moon", "Zed Fox"]
    assert [r[1] for r in svc.chat.renamed] == ["7", "11"]
    assert [t.thread for t, _ in svc.chat.sent] == ["7", "11"]
    assert text.startswith("NO_REPLY")  # the reply went to topic 11 itself
    assert "Zed Fox" in svc.chat.sent[-1][1]


def test_a_call_no_session_holds_runs_with_no_topic(
    settings: Settings, now: datetime, forum_route: dict[str, Any], ticket_text: str
) -> None:
    svc = make_services(settings, now, route=forum_route, text=KIP_TEXT)
    svc.context.routes_by_call = {}
    build_server(svc)
    text = concert_add(artist="Zed Fox", start="2026-11-14 20:30", venue="The Quarry", source_text=ticket_text)
    assert len(svc.calendar.inserted) == 1
    assert svc.state.read_json(settings.topics_file, {}) == {}
    assert svc.chat.renamed == [] and svc.chat.sent == []
    assert text.endswith("NOT SENT: no live chat (CLI run)")
    # The live topic's text (another topic's ticket) never reached the flow.
    assert ("recent_text", {"now_s": now.timestamp(), "session_id": "s1"}) not in svc.context.calls


def test_a_lookup_that_breaks_runs_the_call_with_no_topic(
    settings: Settings, now: datetime, forum_route: dict[str, Any], ticket_text: str
) -> None:
    svc = make_services(settings, now, route=forum_route, text="")

    def broken(now_s: float, tool: str, args: Any) -> Any:
        raise RuntimeError("store locked")

    svc.context.call_route = broken  # type: ignore[method-assign]
    build_server(svc)
    text = concert_add(artist="Zed Fox", start="2026-11-14 20:30", venue="The Quarry", source_text=ticket_text)
    assert text.endswith("NOT SENT: no live chat (CLI run)")
    assert svc.state.read_json(settings.topics_file, {}) == {} and svc.chat.renamed == []
