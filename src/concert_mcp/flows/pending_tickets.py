"""A `/tickets` link waiting for its topic's show (unit flows-calendar, bead beads-877v).

`/tickets` typed while the topic's `concert_add` is still running finds no show yet. Its link is kept here,
`<state_dir>/pending-tickets.json` mapping `<chat>:<thread>` to `{"link", "received_at"}`, and the add in that topic
attaches it when it finishes: the `Tickets:` line, the Partiful invite and the to-do, as if the ticket text had
carried it. A second link before the add replaces the first; an add that lands clears the entry.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from concert_mcp.flows.services import Services


@dataclass(frozen=True)
class PendingLink:
    link: str
    received_at: str


def _rows(svc: Services) -> dict[str, Any]:
    raw = svc.state.read_json(svc.settings.pending_tickets_file, {})
    return dict(raw) if isinstance(raw, Mapping) else {}


def pending_link(key: str, svc: Services) -> PendingLink | None:
    """The link waiting in a topic, if any."""
    row = _rows(svc).get(key)
    if not isinstance(row, Mapping) or not row.get("link"):
        return None
    return PendingLink(link=str(row["link"]), received_at=str(row.get("received_at") or ""))


def pending_remember(key: str, link: str, svc: Services) -> None:
    """Keep a topic's link until its show is added; a later link replaces an earlier one."""
    rows = _rows(svc)
    rows[key] = {"link": link, "received_at": svc.clock.now().isoformat()}
    svc.state.write_json(svc.settings.pending_tickets_file, rows)


def pending_forget(key: str, svc: Services) -> bool:
    """Drop a topic's waiting link; returns whether there was one."""
    rows = _rows(svc)
    if key not in rows:
        return False
    del rows[key]
    svc.state.write_json(svc.settings.pending_tickets_file, rows)
    return True
