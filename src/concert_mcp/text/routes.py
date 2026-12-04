"""OpenClaw session routes and transcript text, parsed from rows (unit text-music). Pure."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from concert_mcp.text.titles import clean_param


@dataclass(frozen=True)
class ChatTarget:
    channel: str
    chat: str
    thread: str | None
    account: str | None


def pick_live_route(rows: Iterable[tuple[str, str]], cutoff_ms: float) -> tuple[str | None, dict[str, Any] | None]:
    """(session_id, route) of the newest session with a delivery route after the cutoff; (None, None) otherwise."""
    best: tuple[str, dict[str, Any]] | None = None
    best_t = cutoff_ms
    for sid, raw in rows:
        try:
            e = json.loads(raw)
        except Exception:
            continue
        if not isinstance(e, Mapping):
            continue
        route = (e.get("delivery") or {}).get("route") or {}
        t = e.get("lastInteractionAt") or 0
        if route.get("channel") and t > best_t:
            best, best_t = (sid, dict(route)), t
    return best or (None, None)


def chat_target(route: Mapping[str, Any]) -> ChatTarget | None:
    """The chat/thread/account a route delivers to; None when the route has no chat."""
    to = str((route.get("target") or {}).get("to") or "")
    chat = re.sub(r"^telegram:", "", to).split(":topic:")[0]
    if not chat:
        return None
    thread = (route.get("thread") or {}).get("id")
    account = route.get("accountId")
    return ChatTarget(
        channel=str(route.get("channel") or ""),
        chat=chat,
        thread=str(thread) if thread is not None else None,
        account=str(account) if account else None,
    )


def _is_forum_topic(channel: object, chat: str, thread: str) -> bool:
    """Telegram group (-100…) with a thread other than General (1): the only place a topic can be renamed."""
    return channel == "telegram" and bool(thread) and thread != "1" and chat.startswith("-100")


def forum_topic(route: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """(chat, thread) when the raw route is a Telegram forum topic; None otherwise (the legacy rename_topic guard)."""
    route = route or {}
    thread_obj = route.get("thread")
    thread = str(thread_obj.get("id") or "") if isinstance(thread_obj, Mapping) else ""
    chat = str((route.get("target") or {}).get("to") or "")
    return (chat, thread) if _is_forum_topic(route.get("channel"), chat, thread) else None


def forum_target(target: ChatTarget | None) -> tuple[str, str] | None:
    """forum_topic on a normalized ChatTarget: the route's `to` may carry the `telegram:` prefix and `:topic:n` suffix
    that chat_target strips, so the flows judge the bare chat id, the same one the send goes to."""
    if target is None:
        return None
    thread = target.thread or ""
    return (target.chat, thread) if _is_forum_topic(target.channel, target.chat, thread) else None


def user_texts(event_rows: Iterable[tuple[str]]) -> list[str]:
    """The user messages' text from transcript event rows."""
    texts: list[str] = []
    for row in event_rows:
        try:
            (raw,) = row
            m = json.loads(raw).get("message") or {}
            if m.get("role") != "user":
                continue
            c = m.get("content")
            if isinstance(c, str):
                texts.append(c)
            elif isinstance(c, list):
                texts.extend(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
        except Exception:
            continue
    return texts


def _call_args(raw: object) -> dict[str, str]:
    """A tool call's arguments as the server sees them: each value cleaned like a Param, empty ones dropped (the
    server fills a parameter the model left out with '')."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    if not isinstance(raw, Mapping):
        return {}
    cleaned = {str(k): clean_param(v) for k, v in raw.items()}
    return {k: v for k, v in cleaned.items() if v}


def _names_tool(name: object, tool: str) -> bool:
    return isinstance(name, str) and (name == tool or name.endswith(f"__{tool}"))


def _tool_calls(event: Mapping[str, Any], tool: str) -> list[dict[str, str]]:
    """The arguments of each call to `tool` in an assistant message: called directly (`name` is the tool) or through
    OpenClaw's `tool_call` wrapper (`arguments.id` is the tool, `arguments.args` its arguments)."""
    m = event.get("message") or {}
    if not isinstance(m, Mapping) or m.get("role") != "assistant" or not isinstance(m.get("content"), list):
        return []
    found: list[dict[str, str]] = []
    for item in m["content"]:
        if not isinstance(item, Mapping) or item.get("type") != "toolCall":
            continue
        args = item.get("arguments")
        if _names_tool(item.get("name"), tool):
            found.append(_call_args(args))
        elif isinstance(args, Mapping) and _names_tool(args.get("id"), tool):
            found.append(_call_args(args.get("args")))
    return found


def call_sessions(rows: Iterable[tuple[str, str]], tool: str, args: Mapping[str, object]) -> list[str]:
    """The sessions whose transcript holds this very call: an assistant message calling `tool` with these arguments.

    `rows` are (session_id, event_json). One session is the topic the call came from; several (the same screenshot
    sent to two topics) or none means the call cannot be placed, and the caller must not guess.
    """
    want = _call_args(dict(args))
    sessions: list[str] = []
    for sid, raw in rows:
        try:
            event = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(event, Mapping):
            continue
        if any(call == want for call in _tool_calls(event, tool)) and sid not in sessions:
            sessions.append(sid)
    return sessions


CONCERT_TOOL_PREFIX = "concert__"


def _stamp(at_ms: int) -> str:
    return datetime.fromtimestamp(at_ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _user_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for item in content:
        if isinstance(item, Mapping) and item.get("type") == "text":
            parts.append(str(item.get("text") or ""))
        elif isinstance(item, Mapping) and item.get("type") == "image":
            parts.append("[image]")
    return " ".join(p for p in parts if p)


def _shown_args(args: Mapping[str, Any]) -> str:
    """A call's arguments as one line: source_text cut to 200 characters, every value on one line."""
    shown = {k: (str(v)[:200] if k == "source_text" else v) for k, v in args.items()}
    return " ".join(json.dumps(shown, ensure_ascii=False).split())


def transcript_turns(events: Iterable[tuple[int, Mapping[str, Any]]]) -> list[str]:
    """One topic's transcript as lines: what the user sent, each concert tool call with its arguments, and the reply
    each call returned. Other assistant text and other tools are left out: this is the show's evidence trail."""
    lines: list[str] = []
    for at, event in events:
        m = event.get("message") or {}
        if not isinstance(m, Mapping):
            continue
        when = _stamp(at)
        role = m.get("role")
        if role == "user":
            text = " ".join(_user_text(m.get("content")).split())
            lines.append(f"{when} user: {text[:300]}")
        elif role == "assistant" and isinstance(m.get("content"), list):
            for item in m["content"]:
                if not isinstance(item, Mapping) or item.get("type") != "toolCall":
                    continue
                name, args = item.get("name"), item.get("arguments")
                if name == "tool_call" and isinstance(args, Mapping):
                    name, args = args.get("id"), args.get("args")
                if isinstance(name, str) and name.startswith(CONCERT_TOOL_PREFIX) and isinstance(args, Mapping):
                    lines.append(f"{when} call {name}: {_shown_args(args)}")
        elif role == "custom" and m.get("customType") == "openclaw.nested-tool.v1":
            details = m.get("details") or {}
            name = str(details.get("toolName") or "")
            if not name.startswith(CONCERT_TOOL_PREFIX):
                continue
            content = (details.get("result") or {}).get("content") or []
            text = " ".join(str(c.get("text") or "") for c in content if isinstance(c, Mapping))
            lines.append(f"{when} reply {name}: {' / '.join(ln for ln in text.splitlines() if ln.strip())[:300]}")
    return lines
