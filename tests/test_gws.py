"""GwsCalendar, GwsTasks and GwsGmail on a FakeRunner: the legacy argv, the keychain guard, and every failure mapped
to a ProviderError."""

from __future__ import annotations

import base64
import email
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from concert_mcp.adapters.gws import GwsCalendar, GwsGmail, GwsTasks
from concert_mcp.config import Settings
from concert_mcp.result import ProviderError
from fakes import FakeRunner

PDT = timezone(timedelta(hours=-7))
START = datetime(2026, 11, 14, 20, 30, tzinfo=PDT)
END = START + timedelta(hours=2)
CREDIT_HTML = '<a href="https://github.com/AriSweedler/concert-mcp">Created by AriSweedler/concert-mcp</a>'

REFUSED = "Google Calendar refused the request. Admin: check `gws auth` on the host."
KEYCHAIN = (
    "The login keychain is locked in this session, so I did not touch Google Calendar. "
    "Admin: create the gws file keyring key (README.md#google-calendar) or run this from a session with keychain access."
)
NOJSON = "Google Calendar gave an unreadable answer. Admin: check the host."


def gws_calls(runner: FakeRunner, settings: Settings) -> list[tuple[tuple[str, ...], dict | None, object]]:
    return [c for c in runner.calls if c[0][0] == settings.gws_bin]


def security_calls(runner: FakeRunner) -> list[tuple[tuple[str, ...], dict | None, object]]:
    return [c for c in runner.calls if c[0][0] == "security"]


def make(settings: Settings, runner: FakeRunner, *, platform: str = "linux", key_file: bool = True) -> GwsCalendar:
    if key_file:
        settings.gws_key_file.write_text("k", encoding="utf-8")
    return GwsCalendar(settings, runner, platform=platform, environ={"PATH": "/usr/bin", "HOME": "/nonexistent"})


# --- env() and the keychain guard --------------------------------------------------------------------------------


def test_darwin_without_key_file_and_locked_keychain_refuses_before_gws_runs(settings: Settings) -> None:
    runner = FakeRunner({("security",): (1, "", "SecKeychainCopySettings: User interaction is not allowed.")})
    cal = make(settings, runner, platform="darwin", key_file=False)
    with pytest.raises(ProviderError) as ei:
        cal.list_calendars()
    assert ei.value.provider == "gws-keychain"
    assert ei.value.error == "login keychain not reachable from this session; gws would delete its credentials"
    assert ei.value.reply == KEYCHAIN
    assert gws_calls(runner, settings) == []
    argv = security_calls(runner)[0][0]
    assert argv[:2] == ("security", "show-keychain-info")
    assert argv[2].endswith("Library/Keychains/login.keychain-db")


def test_linux_never_calls_security(settings: Settings) -> None:
    runner = FakeRunner({(settings.gws_bin,): (0, json.dumps({"items": []}), "")})
    cal = make(settings, runner, platform="linux", key_file=False)
    assert cal.keychain_reachable() is True
    assert cal.list_calendars() == []
    assert security_calls(runner) == []


# --- the argv of each call -------------------------------------------------------------------------------------------


def test_list_calendars_non_dict_answer_is_empty(settings: Settings) -> None:
    runner = FakeRunner({(settings.gws_bin,): (0, json.dumps([1, 2]), "")})
    assert make(settings, runner).list_calendars() == []
    runner = FakeRunner({(settings.gws_bin,): (0, json.dumps({"items": "nope"}), "")})
    assert make(settings, runner).list_calendars() == []


def test_insert_event_exact_argv_and_parsed_json(settings: Settings) -> None:
    created = {"id": "evt1", "htmlLink": "https://www.google.com/calendar/event?eid=abc"}
    runner = FakeRunner({(settings.gws_bin,): (0, json.dumps(created), "")})
    cal = make(settings, runner)
    out = cal.insert_event(
        "cal-concerts",
        summary="Zed Fox",
        start=START,
        end=END,
        location="The Quarry, San Francisco",
        description="Doors: 7:30 PM\nOpener: Zork.",
        attendees=["a@example.com", "b@example.com"],
    )
    assert out == created
    argv = list(gws_calls(runner, settings)[0][0])
    assert argv == [
        settings.gws_bin,
        "calendar",
        "+insert",
        "--calendar",
        "cal-concerts",
        "--summary",
        "Zed Fox",
        "--start",
        START.isoformat(),
        "--end",
        END.isoformat(),
        "--location",
        "The Quarry, San Francisco",
        "--description",
        f"Doors: 7:30 PM<br>Opener: Zork.<br><br>{CREDIT_HTML}",  # the plain lines go to Google as HTML
        "--attendee",
        "a@example.com",
        "--attendee",
        "b@example.com",
    ]


def test_patch_event_passes_only_the_given_fields_as_json(settings: Settings) -> None:
    runner = FakeRunner({(settings.gws_bin,): (0, "", "")})
    cal = make(settings, runner)
    assert cal.patch_event("cal-concerts", "e1", description="Doors: 7:30 PM\nTeaser playlist: https://x") is None
    argv = list(gws_calls(runner, settings)[0][0])
    assert argv[:5] == [settings.gws_bin, "calendar", "events", "patch", "--params"]
    assert json.loads(argv[5]) == {"calendarId": "cal-concerts", "eventId": "e1"}
    assert argv[6] == "--json"
    assert json.loads(argv[7]) == {
        "description": f'Doors: 7:30 PM<br><a href="https://x">Teaser playlist</a><br><br>{CREDIT_HTML}'
    }
    assert len(argv) == 8


def test_patch_event_sends_summary_times_and_location(settings: Settings) -> None:
    runner = FakeRunner({(settings.gws_bin,): (0, "", "")})
    cal = make(settings, runner)
    cal.patch_event("cal-concerts", "e1", summary="Zed Fox", start=START, end=END, location="The Quarry")
    argv = list(gws_calls(runner, settings)[0][0])
    assert json.loads(argv[7]) == {
        "summary": "Zed Fox",
        "start": {"dateTime": START.isoformat()},
        "end": {"dateTime": END.isoformat()},
        "location": "The Quarry",
    }


def test_patch_event_with_nothing_to_change_runs_no_command(settings: Settings) -> None:
    runner = FakeRunner({(settings.gws_bin,): (0, "", "")})
    cal = make(settings, runner)
    cal.patch_event("cal-concerts", "e1")
    assert gws_calls(runner, settings) == []


def test_delete_event_runs_in_a_temp_cwd_that_is_removed(settings: Settings) -> None:
    seen: dict[str, object] = {}

    def fake_delete(argv: list[str], kw: dict) -> object:
        from concert_mcp.proc import RunResult

        cwd = Path(str(kw["cwd"]))
        seen["cwd"] = cwd
        seen["existed"] = cwd.is_dir()
        (cwd / "gws-del.out").write_text("", encoding="utf-8")  # what gws does with -o
        return RunResult(0, "", "")

    runner = FakeRunner({(settings.gws_bin,): fake_delete})
    cal = make(settings, runner)
    assert cal.delete_event("cal-concerts", "e1") is None
    argv = list(gws_calls(runner, settings)[0][0])
    assert argv[:7] == [settings.gws_bin, "calendar", "events", "delete", "-o", "gws-del.out", "--params"]
    assert json.loads(argv[7]) == {"calendarId": "cal-concerts", "eventId": "e1"}
    assert len(argv) == 8
    cwd = seen["cwd"]
    assert isinstance(cwd, Path)
    assert seen["existed"] is True
    assert cwd.name.startswith("concert-mcp-gws-")
    assert not cwd.exists()


# --- failures ----------------------------------------------------------------------------------------------------


def test_nonzero_exit_is_provider_error_with_legacy_wording(settings: Settings) -> None:
    runner = FakeRunner({(settings.gws_bin,): (1, "", "Error: invalid_grant\nToken has been expired or revoked.")})
    cal = make(settings, runner)
    with pytest.raises(ProviderError) as ei:
        cal.list_events("primary", time_min=START, time_max=END)
    assert ei.value.provider == "gws"
    assert ei.value.error == "gws calendar events exited 1: Error: invalid_grant\nToken has been expired or revoked."
    assert ei.value.reply == REFUSED


def test_timeout_is_gws_missing(settings: Settings) -> None:
    from concert_mcp.proc import RunResult

    runner = FakeRunner({(settings.gws_bin,): lambda argv, kw: RunResult(-1, "", "", "timed out after 60 s")})
    cal = make(settings, runner)
    with pytest.raises(ProviderError) as ei:
        cal.get_event("primary", "e1")
    assert ei.value.provider == "gws-missing"
    assert ei.value.error == "gws did not run: timed out after 60 s"


def test_not_json_is_gws_nojson(settings: Settings) -> None:
    runner = FakeRunner({(settings.gws_bin,): (0, "not json", "")})
    cal = make(settings, runner)
    with pytest.raises(ProviderError) as ei:
        cal.insert_event("primary", summary="x", start=START, end=END, location="y", description=None, attendees=[])
    assert ei.value.provider == "gws-nojson"
    assert ei.value.error == "gws returned no JSON"
    assert ei.value.reply == NOJSON


def test_a_description_comes_back_plain_whichever_way_google_holds_it(settings: Settings) -> None:
    # Google's HTML (an anchor for a link line, <br> between lines) and an event written before the bot sent HTML
    # both reach the flows as the same plain lines.
    stored = 'Doors: 7:30 PM<br><a href="https://x">Teaser playlist</a>'
    old = "Doors: 7:30 PM\nTeaser playlist: https://x"
    listing = {"items": [{"id": "new", "description": stored}, {"id": "old", "description": old}, {"id": "bare"}]}
    cal = make(settings, FakeRunner({(settings.gws_bin,): (0, json.dumps(listing), "")}))
    events = cal.list_events("cal-concerts", time_min=START, time_max=END)
    assert [e.get("description") for e in events] == [old, old, None]

    one = make(settings, FakeRunner({(settings.gws_bin,): (0, json.dumps({"id": "new", "description": stored}), "")}))
    assert one.get_event("cal-concerts", "new")["description"] == old


def test_an_answer_that_is_not_an_event_is_an_empty_event(settings: Settings) -> None:
    cal = make(settings, FakeRunner({(settings.gws_bin,): (0, json.dumps(["not", "an", "event"]), "")}))
    assert cal.get_event("cal-concerts", "e1") == {}


# --- Google Tasks (the invite to-do) -----------------------------------------------------------------------------

TASK = {
    "id": "task1",
    "title": "invite people to Zed Fox",
    "status": "needsAction",
    "due": "2026-12-16T00:00:00.000Z",
    "webViewLink": "https://tasks.google.com/task/task1",
    "notes": "Partiful: https://partiful.com/e/pf1",
}


def tasks(settings: Settings, runner: FakeRunner) -> GwsTasks:
    settings.gws_key_file.write_text("k", encoding="utf-8")
    return GwsTasks(settings, runner, platform="linux", environ={"PATH": "/usr/bin", "HOME": "/nonexistent"})


def test_tasks_insert_get_and_list_read_have_the_exact_argv(settings: Settings) -> None:
    runner = FakeRunner({(settings.gws_bin,): (0, json.dumps(TASK), "")})
    api = tasks(settings, runner)
    made = api.insert_task("@default", title=TASK["title"], notes="N", due=TASK["due"])
    assert made == TASK
    assert api.get_task("@default", "task1") == TASK
    runner.add((settings.gws_bin,), (0, json.dumps({"id": "@default", "title": "My Tasks"}), ""))
    assert api.get_task_list("@default") == {"id": "@default", "title": "My Tasks"}
    argvs = [list(c[0]) for c in gws_calls(runner, settings)]
    assert argvs[0][:6] == [settings.gws_bin, "tasks", "tasks", "insert", "--params", '{"tasklist": "@default"}']
    assert argvs[0][6] == "--json"
    assert json.loads(argvs[0][7]) == {"title": TASK["title"], "notes": "N", "due": TASK["due"]}
    assert argvs[1] == [
        settings.gws_bin,
        "tasks",
        "tasks",
        "get",
        "--params",
        '{"tasklist": "@default", "task": "task1"}',
    ]
    assert argvs[2] == [settings.gws_bin, "tasks", "tasklists", "get", "--params", '{"tasklist": "@default"}']
    # The keyring and the keychain guard are the calendar's: the file backend, no `security` call on Linux.
    assert gws_calls(runner, settings)[0][1]["GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND"] == "file"


def test_a_tasks_answer_that_is_not_a_task(settings: Settings) -> None:
    api = tasks(settings, FakeRunner({(settings.gws_bin,): (0, json.dumps(["not", "a", "task"]), "")}))
    assert api.get_task("@default", "task1") == {} and api.get_task_list("@default") == {}
    for answer in (["not", "a", "task"], {"title": "no id"}):
        api = tasks(settings, FakeRunner({(settings.gws_bin,): (0, json.dumps(answer), "")}))
        with pytest.raises(ProviderError) as ei:
            api.insert_task("@default", title="t", notes="n", due="d")
        assert (ei.value.provider, ei.value.error) == ("gws-nojson", "gws tasks insert named no task")
    refused = tasks(settings, FakeRunner({(settings.gws_bin,): (1, "", "Error: insufficient scopes")}))
    with pytest.raises(ProviderError) as ei:
        refused.insert_task("@default", title="t", notes="n", due="d")
    assert ei.value.provider == "gws" and ei.value.error == "gws tasks tasks exited 1: Error: insufficient scopes"


def test_tasks_delete_runs_in_a_temp_cwd_that_is_removed(settings: Settings) -> None:
    seen: dict[str, Path] = {}

    def fake_delete(argv: list[str], kw: dict) -> object:
        from concert_mcp.proc import RunResult

        seen["cwd"] = Path(str(kw["cwd"]))
        (seen["cwd"] / "gws-del.out").write_text("", encoding="utf-8")
        return RunResult(0, "", "")

    runner = FakeRunner({(settings.gws_bin,): fake_delete})
    assert tasks(settings, runner).delete_task("@default", "task1") is None
    argv = list(gws_calls(runner, settings)[0][0])
    assert argv == [
        settings.gws_bin,
        "tasks",
        "tasks",
        "delete",
        "-o",
        "gws-del.out",
        "--params",
        '{"tasklist": "@default", "task": "task1"}',
    ]
    assert seen["cwd"].name.startswith("concert-mcp-gws-") and not seen["cwd"].exists()


# --- GwsGmail ------------------------------------------------------------------------------------------------------


def gmail(settings: Settings, runner: FakeRunner) -> GwsGmail:
    settings.gws_key_file.write_text("k", encoding="utf-8")
    return GwsGmail(settings, runner, platform="linux", environ={"PATH": "/usr/bin", "HOME": "/nonexistent"})


def test_gmail_profile_and_send_have_the_exact_argv_and_message(settings: Settings) -> None:
    runner = FakeRunner({(settings.gws_bin,): (0, json.dumps({"emailAddress": "fan@example.com"}), "")})
    api = gmail(settings, runner)
    assert api.profile_address() == "fan@example.com"
    runner.add((settings.gws_bin,), (0, json.dumps({"id": "m1", "threadId": "t1"}), ""))
    assert api.send(to="fan@example.com", subject="What's next: 1 concert", html="<p>Zed Fox ✓</p>") == "m1"
    first, second = [list(c[0]) for c in gws_calls(runner, settings)]
    assert first[1:] == ["gmail", "users", "getProfile", "--params", '{"userId": "me"}']
    assert second[1:6] == ["gmail", "users", "messages", "send", "--params"]
    assert second[6] == '{"userId": "me"}' and second[7] == "--json"
    raw = json.loads(second[8])["raw"]
    assert "=" not in raw  # base64url without padding, as Gmail's API takes it
    msg = email.message_from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    assert (msg["To"], msg["Subject"], msg.get_content_type()) == (
        "fan@example.com",
        "What's next: 1 concert",
        "text/html",
    )
    assert msg.get_payload(decode=True).decode("utf-8") == "<p>Zed Fox ✓</p>\n"


def test_gmail_answers_without_an_address_or_an_id_are_unreadable(settings: Settings) -> None:
    runner = FakeRunner({(settings.gws_bin,): (0, json.dumps({}), "")})
    api = gmail(settings, runner)
    with pytest.raises(ProviderError) as e:
        api.profile_address()
    assert e.value.provider == "gws-nojson"
    with pytest.raises(ProviderError) as e:
        api.send(to="fan@example.com", subject="s", html="h")
    assert e.value.provider == "gws-nojson"
