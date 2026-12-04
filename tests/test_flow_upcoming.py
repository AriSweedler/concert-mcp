"""flows/upcoming.py and the gmail-auth row on the fakes: the what's-next email, fictional shows only."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from concert_mcp.config import Settings
from concert_mcp.flows.healthcheck import run_healthcheck
from concert_mcp.flows.records import remember_concert, remember_invite
from concert_mcp.flows.services import Services
from concert_mcp.flows.upcoming import upcoming_outcome
from concert_mcp.result import Kind
from concert_mcp.text.health import Check
from conftest import LA, make_services, run
from fakes import FakeCalendar, FakeGmail


class Exploding(FakeGmail):
    def profile_address(self) -> str:
        raise RuntimeError("boom")


def test_a_crash_is_the_crash_reply_never_an_exception(settings: Settings, now: datetime) -> None:
    svc = make_services(settings, now, route=None, text="")
    svc.gmail = Exploding()
    out = upcoming_outcome(svc)
    assert out.kind is Kind.ERROR and "RuntimeError" in (out.error or "")


def test_the_upcoming_command(cli_env: Services, monkeypatch, capsys) -> None:
    cli_env.gmail = FakeGmail()
    code, out, _err = run(monkeypatch, capsys, ["upcoming", "--dry-run", "--no-send"])
    assert code == 0 and out.startswith("**Would mail fan@example.com**: What's next: no concerts\n")
    code, out, _err = run(monkeypatch, capsys, ["upcoming", "--no-send"])
    assert code == 0 and out.startswith("Sent: 0 upcoming shows to fan@example.com")
    assert len(cli_env.gmail.sent) == 1


PAGE = "https://partiful.com/e/fake123"


def seeded(settings: Settings, now: datetime) -> Any:
    svc = make_services(settings, now, route=None, text="")
    svc.gmail = FakeGmail()
    for artist, start in (
        ("Zed Fox", datetime(2026, 11, 14, 20, 30, tzinfo=LA)),
        ("Glass Harbor", datetime(2026, 12, 10, 20, tzinfo=LA)),
        ("Old Act", datetime(2026, 1, 3, 20, tzinfo=LA)),
    ):
        event = svc.calendar.seed_event("cal-concerts", summary=artist, start=start, location="The Quarry")
        remember_concert(event, "cal-concerts", svc)
    zed = next(e for e in svc.calendar.events["cal-concerts"] if e["summary"] == "Zed Fox")
    remember_invite(zed["id"], {"url": PAGE, "title": "t", "description": "d", "links": []}, svc)
    return svc


def test_a_dry_run_shows_the_mail_and_sends_nothing(settings: Settings, now: datetime) -> None:
    svc = seeded(settings, now)
    out = upcoming_outcome(svc, dry_run=True)
    assert out.kind is Kind.DRY_RUN and svc.gmail.sent == []
    assert out.reply.startswith("**Would mail fan@example.com**: What's next: 2 concerts\n<h2>What's next</h2>")
    assert f'<a href="{PAGE}">2026-11-14 | Zed Fox @ The Quarry</a>' in out.reply
    assert "2026-12-10 | Glass Harbor @ The Quarry — https://www.google.com/calendar/event?eid=" in out.reply
    assert "Old Act" not in out.reply


def test_a_send_mails_the_accounts_own_address_and_counts(settings: Settings, now: datetime) -> None:
    svc = seeded(settings, now)
    out = upcoming_outcome(svc)
    assert out.kind is Kind.OK and out.reply == "Sent: 2 upcoming shows to fan@example.com"
    [mail] = svc.gmail.sent
    assert mail["to"] == "fan@example.com" and mail["subject"] == "What's next: 2 concerts"
    assert out.data == {
        "to": "fan@example.com",
        "subject": "What's next: 2 concerts",
        "count": 2,
        "message_id": "msg1",
    }


def test_a_refusal_no_gmail_and_no_shows(settings: Settings, now: datetime) -> None:
    svc = seeded(settings, now)
    svc.gmail = FakeGmail(fail="send")
    refused = upcoming_outcome(svc)
    assert refused.kind is Kind.ERROR and refused.reply == (
        "Gmail refused the what's-next email. Admin: check `gws auth login -s calendar,tasks,gmail` on the host."
    )
    assert refused.data == {"provider": "gws"} and svc.gmail.sent == []
    svc.gmail = None
    assert upcoming_outcome(svc).reply == "Admin: Gmail is not set up on the host."
    empty = make_services(settings, now, route=None, text="")
    empty.gmail = FakeGmail()
    assert upcoming_outcome(empty).reply == "Sent: 0 upcoming shows to fan@example.com"


def test_the_gmail_health_row(settings: Settings, now: datetime) -> None:
    svc = make_services(settings, now, route=None, text="")

    def row(**kw: Any) -> Check:
        only = kw.pop("only", ["gmail-auth"])
        return {c.name: c for c in run_healthcheck(settings, svc=svc, only=only, **kw).checks}["gmail-auth"]

    assert row() == Check("gmail-auth", "SKIP", "pass --probe")
    assert row(probe=True) == Check("gmail-auth", "SKIP", "no Gmail adapter")
    svc.gmail = FakeGmail()
    assert row(probe=True) == Check("gmail-auth", "PASS", "fan@example.com")
    assert svc.gmail.sent == []  # a profile read; no mail
    svc.gmail = FakeGmail(fail="profile_address")
    failed = row(probe=True)
    assert (failed.status, failed.anchor, failed.fix) == (
        "FAIL",
        "google-calendar",
        "gws auth login -s calendar,tasks,gmail",
    )
    svc.calendar = FakeCalendar(calendars=[], fail="list_calendars")
    assert row(probe=True, only=["gws-auth", "gmail-auth"]) == Check("gmail-auth", "SKIP", "gws-auth failed")
