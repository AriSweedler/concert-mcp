"""text/routes.py: the live chat route, its target, the forum-topic guard and user transcript text.

Every id here is fictional: chat -1001234567890, account acct-1, session ids s1..s4.
"""

from __future__ import annotations

import json

from concert_mcp.text.routes import (
    ChatTarget,
    call_sessions,
    chat_target,
    forum_target,
    forum_topic,
    pick_live_route,
    user_texts,
)

CHAT = "-1001234567890"
CUTOFF_MS = 1_000_000.0


def route(
    *, channel: str | None = "telegram", to: str | None = f"telegram:{CHAT}:topic:7", thread=7, account="acct-1"
) -> dict:
    r: dict = {"target": {"to": to} if to is not None else {}}
    if channel is not None:
        r["channel"] = channel
    if thread is not None:
        r["thread"] = {"id": thread}
    if account is not None:
        r["accountId"] = account
    return r


def entry(t: float | None, route_obj: dict | None) -> str:
    e: dict = {}
    if t is not None:
        e["lastInteractionAt"] = t
    if route_obj is not None:
        e["delivery"] = {"route": route_obj}
    return json.dumps(e)


# ---------- pick_live_route ----------


def test_routes() -> None:
    # pick_live_route_newest_with_route_inside_window:
    rows = [
        ("s1", entry(CUTOFF_MS + 100, route(to=f"telegram:{CHAT}:topic:3", thread=3))),
        ("s2", entry(CUTOFF_MS + 500, route())),
        ("s3", entry(CUTOFF_MS + 300, route(to=f"telegram:{CHAT}:topic:9", thread=9))),
    ]
    sid, r = pick_live_route(rows, CUTOFF_MS)
    assert sid == "s2"
    assert r == route()

    # pick_live_route_ignores_old_no_route_and_garbage:
    rows = [
        ("old", entry(CUTOFF_MS - 1, route())),
        ("at_cutoff", entry(CUTOFF_MS, route())),
        ("no_route", entry(CUTOFF_MS + 900, None)),
        ("no_channel", entry(CUTOFF_MS + 900, {"target": {"to": CHAT}})),
        ("no_time", entry(None, route())),
        ("garbage", "{not json"),
        ("list", "[1, 2]"),
        ("live", entry(CUTOFF_MS + 10, route())),
    ]
    assert pick_live_route(rows, CUTOFF_MS) == ("live", route())

    # pick_live_route_empty_and_all_stale:
    assert pick_live_route([], CUTOFF_MS) == (None, None)
    assert pick_live_route([("s1", entry(CUTOFF_MS - 5, route()))], CUTOFF_MS) == (None, None)
    assert pick_live_route([("s1", "garbage")], CUTOFF_MS) == (None, None)

    # chat_target_strips_prefix_and_topic:
    assert chat_target(route()) == ChatTarget(channel="telegram", chat=CHAT, thread="7", account="acct-1")

    # chat_target_plain_chat_without_thread_or_account:
    assert chat_target(route(to=CHAT, thread=None, account=None)) == ChatTarget("telegram", CHAT, None, None)

    # chat_target_thread_and_account_are_strings:
    t = chat_target(route(thread=42, account=12345))
    assert t is not None
    assert t.thread == "42" and isinstance(t.thread, str)
    assert t.account == "12345" and isinstance(t.account, str)

    # chat_target_missing_chat_is_none:
    assert chat_target(route(to=None)) is None
    assert chat_target(route(to="")) is None
    assert chat_target(route(to="telegram:")) is None
    assert chat_target({}) is None

    # forum_topic_happy_path:
    assert forum_topic(route(to=CHAT)) == (CHAT, "7")
    assert forum_topic(route(to=CHAT, thread="7")) == (CHAT, "7")

    # forum_topic_refusals:
    assert forum_topic(route(to=CHAT, thread=1)) is None
    assert forum_topic(route(to=CHAT, thread="1")) is None
    assert forum_topic(route(to="123456789")) is None
    assert forum_topic(route(to=f"telegram:{CHAT}")) is None
    assert forum_topic(route(to=CHAT, channel="discord")) is None
    assert forum_topic(route(to=CHAT, channel=None)) is None
    assert forum_topic(route(to=CHAT, thread=None)) is None
    assert forum_topic({**route(to=CHAT), "thread": "7"}) is None
    assert forum_topic(None) is None
    assert forum_topic({}) is None

    # forum_target_judges_the_stripped_chat_id:
    assert forum_target(chat_target(route())) == (CHAT, "7")
    assert forum_target(chat_target(route(to=CHAT))) == (CHAT, "7")
    assert forum_target(chat_target(route(to=f"telegram:{CHAT}", thread=1))) is None
    assert forum_target(chat_target(route(to="telegram:12345", thread=None))) is None
    assert forum_target(chat_target(route(channel="discord"))) is None
    assert forum_target(None) is None

    # user_texts_str_and_list_content:
    rows = [
        event("user", "first message"),
        event("assistant", "ignored reply"),
        event(
            "user",
            [
                {"type": "text", "text": "second"},
                {"type": "image", "url": "x"},
                "junk",
                {"type": "text", "text": "third"},
            ],
        ),
        event("tool", [{"type": "text", "text": "ignored"}]),
        event("user", 42),
    ]
    assert user_texts(rows) == ["first message", "second", "third"]

    # user_texts_skips_bad_rows:
    rows = [("{not json",), ("[]",), (json.dumps({"message": None}),), (json.dumps({}),), event("user", "kept")]
    assert user_texts(rows) == ["kept"]
    assert user_texts([]) == []


# ---------- chat_target ----------


# ---------- forum_topic ----------


# ---------- user_texts ----------


def event(role: str, content) -> tuple[str]:
    return (json.dumps({"message": {"role": role, "content": content}}),)


# ---------- call_sessions ----------

TICKET = "ZED FOX at The Quarry, Sat Nov 14, 8:30 PM"
CALL = {"artist": "Zed Fox", "start": "2026-11-14 20:30", "venue": "", "source_text": TICKET}


def wrapped_call(args: dict) -> str:
    """An assistant message calling the tool through OpenClaw's `tool_call` wrapper (the local model's shape)."""
    item = {
        "type": "toolCall",
        "id": "c1",
        "name": "tool_call",
        "arguments": {"id": "concert__concert_add", "args": args},
    }
    return json.dumps({"type": "message", "message": {"role": "assistant", "content": [item]}})


def direct_call(args: dict) -> str:
    """An assistant message calling the tool by name."""
    item = {"type": "toolCall", "id": "c1", "name": "concert__concert_add", "arguments": args}
    return json.dumps({"type": "message", "message": {"role": "assistant", "content": [item]}})


def test_call_sessions() -> None:
    # The model's arguments, as the store keeps them, against the server's cleaned ones ("" for a missing parameter).
    model_args = {"artist": "Zed Fox", "start": "2026-11-14 20:30", "source_text": f"  {TICKET}\n"}
    other = {"artist": "Kip Moon", "start": "2026-12-01 20:00", "source_text": "KIP MOON"}

    # call_sessions_wrapper_shape_names_its_session:
    rows = [("s_a", wrapped_call(model_args)), ("s_b", wrapped_call(other))]
    assert call_sessions(rows, "concert_add", CALL) == ["s_a"]

    # call_sessions_direct_shape_names_its_session:
    rows = [("s_b", direct_call(other)), ("s_a", direct_call(model_args))]
    assert call_sessions(rows, "concert_add", CALL) == ["s_a"]

    # call_sessions_same_call_in_two_sessions_is_unplaced:
    rows = [("s_a", wrapped_call(model_args)), ("s_b", direct_call(model_args))]
    assert call_sessions(rows, "concert_add", CALL) == ["s_a", "s_b"]

    # call_sessions_no_match_other_tool_user_text_and_garbage:
    rows = [
        ("s_b", wrapped_call(other)),
        ("s_c", wrapped_call(model_args).replace("concert__concert_add", "concert__lineup")),
        ("s_d", json.dumps({"message": {"role": "user", "content": TICKET}})),
        ("s_e", "{not json"),
        ("s_f", "[]"),
    ]
    assert call_sessions(rows, "concert_add", CALL) == []
    assert call_sessions([], "concert_add", CALL) == []

    # call_sessions_one_session_counted_once:
    rows = [("s_a", wrapped_call(model_args)), ("s_a", direct_call(model_args))]
    assert call_sessions(rows, "concert_add", CALL) == ["s_a"]

    # call_sessions_arguments_as_a_json_string_and_items_before_the_call:
    text_then_call = [
        {"type": "text", "text": "Adding it."},
        {"type": "toolCall", "id": "c1", "name": "concert__concert_add", "arguments": json.dumps(model_args)},
    ]
    as_string = json.dumps({"message": {"role": "assistant", "content": text_then_call}})
    assert call_sessions([("s_a", as_string)], "concert_add", CALL) == ["s_a"]

    # call_sessions_unreadable_arguments_match_only_an_empty_call:
    bad = [
        ("s_b", direct_call("{not json")),  # type: ignore[arg-type]
        ("s_c", direct_call(["a", "list"])),  # type: ignore[arg-type]
    ]
    assert call_sessions(bad, "concert_add", CALL) == []
    assert call_sessions(bad, "concert_add", {}) == ["s_b", "s_c"]
