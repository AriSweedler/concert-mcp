"""The command line: the same flows as the server, for developers and the dotfiles wrappers (unit cli).

    concert-mcp [--json] [--dry-run] [--no-send] [--config-dir PATH] [--log-level LEVEL] <subcommand> ...

`add` and `del` keep the legacy input of cal-add.py and cal-del.py: `--key value` flags, one JSON object as the
positional, or one JSON object on stdin. Every other subcommand is plain argparse. Exactly one text block or one JSON
line goes to stdout; logging goes to stderr; a traceback never reaches either. Exit codes are the legacy 0/1, and
`healthcheck` exits with its FAIL count. No subcommand means `serve`.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NoReturn, TextIO

from concert_mcp.config import Settings, env_name, load_settings, migrate, redacted
from concert_mcp.flows import auth, playlists, services
from concert_mcp.flows.concert_add import ALIASES, KNOWN, AddRequest, add_event
from concert_mcp.flows.deliver import deliver, render_tool_result, run_tool
from concert_mcp.flows.event_delete import DELETE_ALIASES, DELETE_KNOWN, DeleteRequest, delete_event
from concert_mcp.flows.healthcheck import run_healthcheck
from concert_mcp.flows.inspect import inspect_outcome
from concert_mcp.flows.lineup import lineup_outcome
from concert_mcp.flows.partiful import login_outcome, tickets_outcome
from concert_mcp.flows.records import concerts_outcome
from concert_mcp.flows.services import Services
from concert_mcp.flows.setlist_playlist import setlist_playlist_outcome
from concert_mcp.flows.show_delete import delete_show
from concert_mcp.flows.teaser import make_teaser, teaser_outcome
from concert_mcp.flows.upcoming import upcoming_outcome
from concert_mcp.flows.venues import refresh_venue, venues_outcome
from concert_mcp.log import log_err, log_info, set_level
from concert_mcp.result import Delivery, FixInput, Kind, Outcome, ProviderError, need, outcome_from
from concert_mcp.text.health import render_health
from concert_mcp.text.reply import provider_reply, render_teaser_standalone

ADD_JSON_HINT = "send exactly one JSON object, keys and strings in double quotes"
DEL_JSON_HINT = 'send exactly one JSON object, e.g. {"title": "Zed Fox", "date": "2026-10-24"}'

# `add` and `del` take their request from the arguments argparse did not recognise.
REQUEST_COMMANDS = frozenset({"add", "del"})
# The tools a chat message reaches, offered to the model by try-image when OpenClaw's config has no toolFilter.
CHAT_TOOLS = (
    "concert_add",
    "movie_add",
    "calendar_add",
    "event_delete",
    "setlist_playlist",
    "lineup",
    "tickets_add",
    "partiful_login",
)

SPOTIFY_COMMANDS = (
    "auth",
    "me",
    "liked",
    "playlists",
    "playlist-tracks",
    "playlist-create",
    "playlist-add",
    "rename",
    "playlist-unfollow",
    "search-artist",
    "setlist-auth",
)


class _Parser(argparse.ArgumentParser):
    """argparse that reports its own errors as FixInput instead of a usage dump and exit 2."""

    def error(self, message: str) -> NoReturn:
        raise FixInput(message, f"{message}; run `{self.prog} --help` for the accepted flags")


def _add_globals(p: argparse.ArgumentParser, *, suppress: bool) -> None:
    """The five global flags. On a subparser the defaults are SUPPRESS so they never shadow the main parser's."""
    flag = argparse.SUPPRESS if suppress else False
    value = argparse.SUPPRESS if suppress else None
    p.add_argument("--json", dest="json_mode", action="store_true", default=flag, help="print the JSON record")
    p.add_argument("--dry-run", dest="dry_run", action="store_true", default=flag, help="change and send nothing")
    p.add_argument("--no-send", dest="no_send", action="store_true", default=flag, help="never deliver the reply")
    p.add_argument("--config-dir", dest="config_dir", metavar="PATH", default=value, help="CONCERT_MCP_CONFIG_DIR")
    p.add_argument("--log-level", dest="log_level", metavar="LEVEL", default=value, help="debug|info|warn|error|off")


def build_parser() -> argparse.ArgumentParser:
    """concert-mcp [--json] [--dry-run] [--no-send] [--config-dir PATH] [--log-level LEVEL] <subcommand> ..."""
    parser = _Parser(
        prog="concert-mcp",
        description="Concert tools: Google Calendar, Spotify teaser, setlist.fm. No subcommand runs `serve`.",
        allow_abbrev=False,
    )
    _add_globals(parser, suppress=False)
    sub = parser.add_subparsers(dest="command", metavar="<subcommand>")

    def add(name: str, help_text: str, **kw: Any) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text, description=help_text, allow_abbrev=False, **kw)
        _add_globals(p, suppress=True)
        return p

    add("serve", "the MCP stdio server (what OpenClaw launches)")

    p = add(
        "add",
        "add one event: --title --start --location [--end --tz --calendar --description* --attendees* --source "
        "--allowPast] (aliases --artist --summary --datetime --timezone --venue --notes --text), "
        "or one JSON object as the argument or on stdin",
    )
    p.add_argument("--concert", action="store_true", help="the Concerts calendar, teaser playlist, setlist lookup")
    p.add_argument("--no-teaser", dest="no_teaser", action="store_true", help="skip the teaser playlist")
    p.add_argument(
        "--another", action="store_true", help="a second event in the live topic instead of updating the topic's event"
    )

    add(
        "del",
        "delete one event: --title [--date --calendar --id --pick] (aliases --artist --summary --event --name "
        "--venue --when --day --cal --eventId --number --choice), or one JSON object as the argument or on stdin",
        aliases=["delete"],
    )

    p = add("teaser", "make or top up the Spotify teaser playlist for one concert")
    p.add_argument("--artist", required=True)
    p.add_argument("--date", required=True, help="concert date, YYYY-MM-DD")
    p.add_argument("--description", default="", help="override the playlist description")

    p = add("setlist-playlist", "build or top up the Spotify playlist of one show's setlist, in setlist.fm order")
    p.add_argument("--url", default="", help="the setlist.fm page (this show, or an equivalent one of the tour)")
    p.add_argument("--artist", default="", help="artist, when there is no --url")
    p.add_argument("--date", default="", help="concert date, YYYY-MM-DD (names the playlist; the event's date)")
    p.add_argument("--venue", default="", help="venue name, used to break ties in the lookup")
    p.add_argument(
        "--topic", default="", help="the Telegram topic that owns the show, <chat>:<thread>; empty is the live one"
    )

    p = add(
        "try-image",
        "a screenshot through the real OCR, the bot's model and the tool it picks, in dry-run: prints the event the "
        "bot would add, for you to approve or deny",
    )
    p.add_argument("image", nargs="?", default="", help="the screenshot (PNG or JPEG)")
    p.add_argument("--text", default="", help="a file of OCR text to use instead of running OCR on an image")
    p.add_argument("--caption", default="", help="the words sent with the photo, as the user would type them")
    p.add_argument("--model-url", dest="model_url", default="", help="OpenAI-compatible base URL; default OpenClaw's")
    p.add_argument("--model", default="", help="model id; default OpenClaw's primary model")
    p.add_argument(
        "--model-key-env",
        dest="model_key_env",
        default="",
        metavar="NAME",
        help="the environment variable that holds the model's API key; default the key OpenClaw's config gives its "
        "primary model (none with --model-url)",
    )
    p.add_argument("--ocr-cmd", dest="ocr_cmd", default="", help="image-to-text command; default OpenClaw's")
    p.add_argument("--tools", default="", help="comma-separated tools to offer; default OpenClaw's toolFilter")

    p = add("failures", "the screenshots the bot failed, saved on this machine: collect, list, replay")
    fsub = p.add_subparsers(dest="failures_command", metavar="<command>", required=True)
    q = fsub.add_parser("collect", help="save failed screenshot turns from OpenClaw's transcript (launchd runs this)")
    q.add_argument(
        "--explain",
        action="store_true",
        help="also ask the bot's model to explain one unexplained failure, when an OpenAI-compatible server holds "
        "it (not when the primary is Claude; off in the scheduled job)",
    )
    fsub.add_parser("list", help="the saved failures, oldest first")
    q = fsub.add_parser("replay", help="run one saved failure through try-image (dry run)")
    q.add_argument("id", help="the folder name (epoch seconds), as `failures list` prints it")
    for q in fsub.choices.values():
        _add_globals(q, suppress=True)

    p = add("lineup", "who opens and when the acts go on, found on the web (Gemini); patches the live topic's event")
    p.add_argument("--artist", default="", help="headliner; empty takes the live topic's show")
    p.add_argument("--date", default="", help="concert date, YYYY-MM-DD; empty takes the live topic's show")
    p.add_argument("--venue", default="", help="venue name, a hint for the search")

    p = add("tickets", "record a show's ticket link: the show becomes a Partiful invite, the calendar event links both")
    p.add_argument("--link", default="", help="the ticket page's address; empty uses the link the event already has")
    p.add_argument("--artist", default="", help="headliner; empty takes the live topic's show")
    p.add_argument("--date", default="", help="concert date, YYYY-MM-DD; empty takes the live topic's show")
    p.add_argument(
        "--topic", default="", help="the Telegram topic that owns the show, <chat>:<thread>; empty is the live one"
    )

    p = add("inspect", "one show's record, topic, live event and expressions, their mismatches and its transcript")
    p.add_argument("--topic", default="", help="the Telegram topic that owns the show, <chat>:<thread>")
    p.add_argument("--id", default="", help="the show's calendar event id")
    p.add_argument("--artist", default="", help="headliner, with --date")
    p.add_argument("--date", default="", help="concert date, YYYY-MM-DD, with --artist")
    p.add_argument("--local", dest="no_network", action="store_true", help="read nothing over the network")
    p.add_argument("--since", type=float, default=48, help="hours of calls and transcript to show (default 48)")

    p = add("delete-show", "list one show's event, playlists, Partiful and to-do; with --yes, delete them (/delete)")
    p.add_argument("--topic", default="", help="the Telegram topic that owns the show, <chat>:<thread>")
    p.add_argument("--id", default="", help="the show's calendar event id")
    p.add_argument("--artist", default="", help="headliner, with --date")
    p.add_argument("--date", default="", help="concert date, YYYY-MM-DD, with --artist")
    p.add_argument("--yes", action="store_true", help="delete what the last listing for this show named")

    add("concerts", "every recorded concert and where each of its expressions stands (calendar, playlists, Partiful)")
    add("upcoming", "mail the owner every upcoming concert: Partiful links, else the calendar link (/upcoming)")

    p = add("partiful-login", "log in to Partiful: no --code texts one to CONCERT_MCP_PARTIFUL_PHONE")
    p.add_argument("--code", default="", help="the code Partiful texted")

    gp = add("gemini", "Gemini maintenance commands")
    gsub = gp.add_subparsers(dest="gemini_command", metavar="<command>", required=True)
    q = gsub.add_parser("auth", help="store a Gemini API key, once (optional)", allow_abbrev=False)
    _add_globals(q, suppress=True)
    q.add_argument("--force", action="store_true", help="replace a stored key")
    q.add_argument("--manual", action="store_true", help="type the key instead of reading 1Password")

    p = add("venues", "the venue registry: every venue seen, its visits, address and website")
    vsub = p.add_subparsers(dest="venues_command", metavar="<command>")
    q = vsub.add_parser("lookup", help="look one venue up again and store it", allow_abbrev=False)
    _add_globals(q, suppress=True)
    q.add_argument("--name", required=True, help="the venue's name as the registry (or a ticket) spells it")
    q = vsub.add_parser("auth", help="store a Google Places API key, once (optional)", allow_abbrev=False)
    _add_globals(q, suppress=True)
    q.add_argument("--force", action="store_true", help="replace a stored key")
    q.add_argument("--manual", action="store_true", help="type the key instead of reading 1Password")

    p = add("healthcheck", "which credentials and tools are present; exit code = number of FAIL rows")
    p.add_argument("--probe", action="store_true", help="make one real call per provider")
    p.add_argument("--only", action="append", default=[], metavar="NAME", help="run only this check (repeatable)")

    add("config", "the effective settings, redacted, with EXISTS/MISSING/LEGACY per path")
    add("migrate", "copy the legacy ari-spotify files into the concert-mcp dirs (never deletes)")

    sp = add("spotify", "Spotify and setlist.fm maintenance commands (JSON out)")
    ssub = sp.add_subparsers(dest="spotify_command", metavar="<command>", required=True)

    def sadd(name: str, help_text: str) -> argparse.ArgumentParser:
        q = ssub.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
        _add_globals(q, suppress=True)
        return q

    q = sadd("auth", "one-time browser login; writes the credentials file")
    q.add_argument("--force", action="store_true", help="log in again even if credentials exist")
    q.add_argument("--manual", action="store_true", help="type the client id and secret instead of reading 1Password")
    sadd("me", "the signed-in user")
    q = sadd("liked", "Liked Songs, oldest first")
    q.add_argument("--artist", help="keep only tracks by this artist")
    q.add_argument("--refresh", action="store_true", help="ignore the cache")
    sadd("playlists", "the user's playlists")
    q = sadd("playlist-tracks", "the tracks of one playlist")
    q.add_argument("--playlist", required=True, help="playlist id")
    q = sadd("playlist-create", "create a private playlist; refuses a name that exists")
    q.add_argument("--name", required=True)
    q.add_argument("--description", default="")
    q.add_argument("--public", action="store_true")
    q = sadd("playlist-add", "add tracks to a playlist, skipping ones already in it")
    q.add_argument("--playlist", required=True, help="playlist id")
    q.add_argument("--uri", action="append", required=True, help="spotify:track:<id>, repeatable")
    q = sadd("rename", "rename a playlist you own")
    q.add_argument("--playlist", required=True, help="playlist id")
    q.add_argument("--name", required=True)
    q = sadd("playlist-unfollow", "remove a playlist from the library")
    q.add_argument("--playlist", required=True, help="playlist id")
    q = sadd("search-artist", "the best artist matches")
    q.add_argument("--name", required=True)
    q = sadd("setlist-auth", "store the setlist.fm API key, once")
    q.add_argument("--force", action="store_true")
    q.add_argument("--manual", action="store_true", help="type the key instead of reading 1Password")
    return parser


def read_request(
    args: Sequence[str],
    stdin: TextIO,
    *,
    known: frozenset[str],
    aliases: Mapping[str, str],
    list_keys: frozenset[str] = frozenset({"description", "attendees"}),
    json_hint: str,
    hint_hidden: frozenset[str] = frozenset({"date", "time"}),
) -> dict[str, Any]:
    """The legacy parse: `--key value` flags, or one JSON object from the positional or stdin.

    Flags are checked against `known` and `aliases` and aliases are folded as they are read; `list_keys` repeat.
    `hint_hidden` names the known keys the allowed-flags hint leaves out (cal-add.py hid the date/time pair).
    JSON keys are returned as given: the request's from_mapping folds aliases and refuses unknown keys.
    """
    ev: dict[str, Any] = {}
    positional: list[str] = []
    rest = list(args)
    i = 0
    while i < len(rest):
        a = rest[i]
        if a.startswith("--"):
            key = a[2:]
            if key not in known and key not in aliases:
                allowed = ", ".join("--" + k for k in sorted(known - hint_hidden))
                raise FixInput(f"unknown flag --{key}", f"allowed flags: {allowed}")
            if i + 1 >= len(rest):
                raise FixInput(f"--{key} needs a value", f"pass a value after --{key}")
            val = rest[i + 1]
            key = aliases.get(key, key)
            if key in list_keys:
                ev.setdefault(key, []).append(val)
            else:
                ev[key] = val
            i += 2
        else:
            positional.append(a)
            i += 1
    if not ev:
        raw = positional[0] if positional else stdin.read()
        try:
            ev = json.loads(raw)
        except (ValueError, TypeError) as e:
            raise FixInput(f"input is not valid JSON: {e}", json_hint) from e
    if not isinstance(ev, dict):
        raise FixInput("input must be a JSON object", "send one {...} object")
    return ev


def emit(outcome: Outcome, delivery: Delivery, text: str, *, json_mode: bool) -> int:
    """Print the record (with the delivery status under "sent") or the contract text; return the exit code."""
    if json_mode:
        print(json.dumps({**outcome.to_json(), "sent": delivery.status}, ensure_ascii=False))
    else:
        print(text)
    return outcome.exit_code


def _fix_result(e: FixInput, svc: Services) -> tuple[Outcome, Delivery, str]:
    """A FixInput raised before the flow ran still goes through deliver and render, like every other outcome."""
    outcome = outcome_from(e)
    delivery = deliver(outcome, svc, send=False)
    return outcome, delivery, render_tool_result(outcome, delivery)


def _teaser_outcome(artist: str, date: str, description: str, svc: Services, *, dry_run: bool) -> Outcome:
    """teaser_outcome, or the same shape with the caller's playlist description when one is given."""
    if not description:
        return teaser_outcome(artist, date, svc, dry_run=dry_run)
    if not artist.strip():
        return outcome_from(need("artist"))
    if not date.strip():
        return outcome_from(need("date"))
    try:
        res = make_teaser(artist, date, svc, dry_run=dry_run, description=description)
    except FixInput as e:
        return outcome_from(e)
    if res.status == "unavailable":
        reply = provider_reply("spotify-unconfigured", svc.operator)
        return Outcome(Kind.ERROR, reply=reply, error=res.reason or "Spotify is not configured")
    kind = Kind.DRY_RUN if res.status == "dry_run" else Kind.OK
    text = render_teaser_standalone(res, timeout_s=svc.settings.teaser_timeout_s, dry=dry_run)
    return Outcome(kind, reply=text, data=res.to_json())


def _cmd_add(args: argparse.Namespace, extras: list[str], settings: Settings, stdin: TextIO) -> int:
    svc = services.build_services(settings)
    try:
        raw = read_request(extras, stdin, known=KNOWN, aliases=ALIASES, json_hint=ADD_JSON_HINT)
        req = AddRequest.from_mapping(
            raw, concert=args.concert, teaser=not args.no_teaser, another=args.another, dry_run=args.dry_run
        )
    except FixInput as e:
        outcome, delivery, text = _fix_result(e, svc)
    else:
        outcome, delivery, text = run_tool(lambda: add_event(req, svc), svc, send=not args.no_send)
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_del(args: argparse.Namespace, extras: list[str], settings: Settings, stdin: TextIO) -> int:
    svc = services.build_services(settings)
    try:
        raw = read_request(
            extras,
            stdin,
            known=DELETE_KNOWN,
            aliases=DELETE_ALIASES,
            list_keys=frozenset(),
            json_hint=DEL_JSON_HINT,
            hint_hidden=frozenset(),
        )
        req = DeleteRequest.from_mapping(raw, dry_run=args.dry_run)
    except FixInput as e:
        outcome, delivery, text = _fix_result(e, svc)
    else:
        outcome, delivery, text = run_tool(lambda: delete_event(req, svc), svc, send=not args.no_send)
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_teaser(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    outcome, delivery, text = run_tool(
        lambda: _teaser_outcome(args.artist, args.date, args.description, svc, dry_run=args.dry_run),
        svc,
        send=not args.no_send,
    )
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_setlist_playlist(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    outcome, delivery, text = run_tool(
        lambda: setlist_playlist_outcome(
            args.url, args.artist, args.date, args.venue, svc, dry_run=args.dry_run, topic=args.topic
        ),
        svc,
        send=not args.no_send,
    )
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_lineup(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    outcome, delivery, text = run_tool(
        lambda: lineup_outcome(args.artist, args.date, args.venue, svc), svc, send=not args.no_send
    )
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_tickets(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    outcome, delivery, text = run_tool(
        lambda: tickets_outcome(args.link, args.artist, args.date, svc, dry_run=args.dry_run, topic=args.topic),
        svc,
        send=not args.no_send,
    )
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_concerts(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    outcome, delivery, text = run_tool(lambda: concerts_outcome(svc), svc, send=False)
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_inspect(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    outcome, delivery, text = run_tool(
        lambda: inspect_outcome(
            svc,
            topic=args.topic,
            event_id=args.id,
            artist=args.artist,
            date=args.date,
            local=args.no_network,
            since_h=args.since,
        ),
        svc,
        send=False,
    )
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_delete_show(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    outcome, delivery, text = run_tool(
        lambda: delete_show(
            svc,
            topic=args.topic,
            event_id=args.id,
            artist=args.artist,
            date=args.date,
            confirm=args.yes,
            dry_run=args.dry_run,
        ),
        svc,
        send=False,
    )
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_upcoming(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    outcome, delivery, text = run_tool(lambda: upcoming_outcome(svc, dry_run=args.dry_run), svc, send=False)
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_partiful_login(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    outcome, delivery, text = run_tool(
        lambda: login_outcome(args.code, svc, dry_run=args.dry_run), svc, send=not args.no_send
    )
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_try_image(args: argparse.Namespace, settings: Settings) -> int:
    """Run one screenshot through OCR, the bot's model and the chosen tool with dry_run on and sending off."""
    from concert_mcp import server  # lazy: the CLI works without the mcp SDK installed
    from concert_mcp.adapters.chat_model_http import ChatModelClient
    from concert_mcp.flows.try_image import ocr_image, run_trial
    from concert_mcp.text.trial import media_command, primary_api_key, primary_model, render_trial

    settings = dataclasses.replace(settings, dry_run=True, send=False)
    try:
        openclaw = json.loads(settings.openclaw_config.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        openclaw = {}
    typed = bool(args.model_url and args.model)
    model_at = (args.model_url, args.model) if typed else primary_model(openclaw)
    if model_at is None:
        raise FixInput(
            "no model to ask",
            "pass --model-url and --model (OpenClaw's primary model is not on an OpenAI-compatible server)",
        )
    # OpenClaw's key goes only to OpenClaw's model, never to a URL typed on the command line.
    api_key = None if typed else primary_api_key(openclaw)
    if args.model_key_env:
        api_key = os.environ.get(args.model_key_env)
        if not api_key:
            raise FixInput(f"no key in ${args.model_key_env}", f"export {args.model_key_env}, or drop --model-key-env")
    if args.text:
        ocr = Path(args.text).read_text(encoding="utf-8")
    elif args.image:
        cmd = args.ocr_cmd or media_command(openclaw)
        if not cmd:
            raise FixInput("no OCR command", "pass --ocr-cmd, or --text with the OCR output")
        # OpenClaw's command may be a tee that records the live OCR file the bot reads; a trial must not touch it.
        if cmd.endswith("-tee") and Path(cmd[: -len("-tee")]).exists():
            cmd = cmd[: -len("-tee")]
        ocr = ocr_image(cmd, Path(args.image))
    else:
        raise FixInput("nothing to read", "pass a screenshot path, or --text with OCR output")
    concert = openclaw.get("mcp", {}).get("servers", {}).get("concert", {})
    names = [n for n in args.tools.split(",") if n] or concert.get("toolFilter", {}).get("include") or list(CHAT_TOOLS)

    svc = services.build_services(settings)
    server.build_server(svc)
    trial = run_trial(
        ocr=ocr,
        caption=args.caption,
        system=server.INSTRUCTIONS,
        tools=server.tool_listing(svc, names),
        model=ChatModelClient(*model_at, api_key=api_key),
        call_tool=server.call_tool,
    )
    if args.json_mode:
        print(json.dumps(dataclasses.asdict(trial), ensure_ascii=False, indent=2))
    else:
        print(render_trial(trial))
    return 0


def _cmd_failures(args: argparse.Namespace, settings: Settings) -> int:
    """collect: save new failures; list: print them; replay: try-image on one."""
    from concert_mcp.adapters.chat_model_http import ChatModelClient
    from concert_mcp.adapters.openclaw import OpenClawContext
    from concert_mcp.flows.failures import collect, saved_failures
    from concert_mcp.text.trial import primary_api_key, primary_model

    if args.failures_command == "collect":
        try:
            openclaw = json.loads(settings.openclaw_config.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            openclaw = {}
        model_at = primary_model(openclaw)
        api_key = primary_api_key(openclaw)
        ask = ChatModelClient(*model_at, api_key=api_key).complete if model_at and args.explain else None
        if args.explain and model_at is None:
            log_info('no explanation asked | reason="OpenClaw\'s primary model is not on an OpenAI-compatible server"')
        saved = collect(settings, OpenClawContext(settings).transcript_since, int(time.time() * 1000), ask=ask)
        for p in saved:
            print(p)
        return 0
    folders = saved_failures(settings)
    if args.failures_command == "list":
        for p in folders:
            meta = json.loads((p / "meta.json").read_text(encoding="utf-8"))
            print(f"{p.name}  {meta['error']}  {(p / 'prompt.txt').read_text(encoding='utf-8')[:60]!r}")
        return 0
    hits = [p for p in folders if p.name == args.id]
    if len(hits) != 1:
        raise FixInput(
            f"{args.id!r} matched {len(hits)} saved failures", "pass a name from `concert-mcp failures list`"
        )
    folder = hits[0]
    image = folder / "image.jpg"
    args.image = str(image) if image.exists() else ""
    args.text = "" if image.exists() else str(folder / "text.txt")
    args.caption = (folder / "prompt.txt").read_text(encoding="utf-8")
    args.model_url = args.model = args.model_key_env = args.ocr_cmd = args.tools = ""
    return _cmd_try_image(args, settings)


def _cmd_gemini(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    try:
        record = auth.gemini_auth(settings, svc.state, manual=args.manual, force=args.force)
    except ProviderError as e:
        log_err(e.error)
        return 1
    print(json.dumps(record, ensure_ascii=False))
    return 0


def _cmd_venues(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    sub = getattr(args, "venues_command", None)
    if sub == "auth":
        try:
            record = auth.places_auth(settings, svc.state, manual=args.manual, force=args.force)
        except ProviderError as e:
            log_err(e.error)
            return 1
        print(json.dumps(record, ensure_ascii=False))
        return 0
    if sub == "lookup":
        venue = refresh_venue(args.name, svc)
        if venue is None:
            print(f"no venue found for {args.name!r}")
            return 1
        print(
            json.dumps(venue.to_json(), ensure_ascii=False)
            if args.json_mode
            else "\n".join([venue.name, *venue.address_lines, venue.website or "no website"])
        )
        return 0
    outcome, delivery, text = run_tool(lambda: venues_outcome(svc), svc, send=False)
    return emit(outcome, delivery, text, json_mode=args.json_mode)


def _cmd_healthcheck(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings) if args.probe else None
    report = run_healthcheck(settings, probe=args.probe, svc=svc, only=tuple(args.only))
    if args.json_mode:
        print(json.dumps(report.to_json(), ensure_ascii=False))
    else:
        print(render_health(report))
    return report.failures


def _cmd_config(args: argparse.Namespace, settings: Settings) -> int:
    rows = redacted(settings)
    if args.json_mode:
        print(json.dumps([{"field": f, "value": v, "status": s} for f, v, s in rows], ensure_ascii=False))
    else:
        print("\n".join(f"{field:<24} {status:<8} {value}" for field, value, status in rows))
    return 0


def _cmd_migrate(args: argparse.Namespace, settings: Settings, env: Mapping[str, str]) -> int:
    rows = migrate(settings, Path.home(), dry=args.dry_run, env=env)
    if args.json_mode:
        print(json.dumps([{"src": str(s), "dst": str(d), "status": st} for s, d, st in rows], ensure_ascii=False))
    else:
        print("\n".join(f"{status:<20} {src} -> {dst}" for src, dst, status in rows))
    return 0


def _spotify_record(args: argparse.Namespace, svc: Services, settings: Settings) -> dict[str, Any]:
    cmd = args.spotify_command
    if cmd == "auth":
        return auth.spotify_auth(settings, svc.state, manual=args.manual, force=args.force)
    if cmd == "me":
        return playlists.me(svc)
    if cmd == "liked":
        return playlists.liked(svc, artist=args.artist, refresh=args.refresh)
    if cmd == "playlists":
        return playlists.list_playlists(svc)
    if cmd == "playlist-tracks":
        return playlists.playlist_tracks(args.playlist, svc)
    if cmd == "playlist-create":
        return playlists.create_playlist(
            args.name, svc, description=args.description, public=args.public, dry_run=args.dry_run
        )
    if cmd == "playlist-add":
        return playlists.add_tracks(args.playlist, args.uri, svc, dry_run=args.dry_run)
    if cmd == "rename":
        return playlists.rename_playlist(args.playlist, args.name, svc, dry_run=args.dry_run)
    if cmd == "playlist-unfollow":
        return playlists.unfollow_playlist(args.playlist, svc, dry_run=args.dry_run)
    if cmd == "search-artist":
        return playlists.search_artist(args.name, svc)
    if cmd == "setlist-auth":
        return auth.setlistfm_auth(settings, svc.state, manual=args.manual, force=args.force)
    raise FixInput(  # pragma: no cover - argparse admits only the names above; kept for a caller that bypasses it
        f"unknown spotify command {cmd!r}", f"use one of: {', '.join(SPOTIFY_COMMANDS)}"
    )


def _cmd_spotify(args: argparse.Namespace, settings: Settings) -> int:
    svc = services.build_services(settings)
    try:
        record = _spotify_record(args, svc, settings)
    except ProviderError as e:
        log_err(e.error)
        return 1
    print(json.dumps(record, ensure_ascii=False))
    return 0


def _print_fix(e: FixInput, *, json_mode: bool) -> int:
    """A FixInput with no services to deliver through (argparse errors, spotify commands)."""
    if json_mode:
        print(json.dumps(outcome_from(e).to_json(), ensure_ascii=False))
    else:
        print("FIX: " + e.fix)
    return 1


def _dispatch(argv: list[str], stdin: TextIO) -> int:
    args, extras = build_parser().parse_known_args(argv)
    command = {None: "serve", "delete": "del"}.get(args.command, args.command)
    if command not in REQUEST_COMMANDS and extras:
        joined = " ".join(extras)
        raise FixInput(
            f"unrecognized arguments: {joined}",
            f"remove {joined}; run `concert-mcp {command} --help` for the accepted flags",
        )

    env = dict(os.environ)
    if args.config_dir:
        env[env_name("config_dir")] = args.config_dir
    if args.log_level:
        env[env_name("log_level")] = args.log_level

    if command == "serve":
        os.environ.update({k: env[k] for k in (env_name("config_dir"), env_name("log_level")) if k in env})
        from concert_mcp import server  # lazy: the CLI works without the mcp SDK installed

        server.main()
        return 0

    settings = load_settings(env)
    set_level(settings.log_level)
    if command == "add":
        return _cmd_add(args, extras, settings, stdin)
    if command == "del":
        return _cmd_del(args, extras, settings, stdin)
    if command == "teaser":
        return _cmd_teaser(args, settings)
    if command == "setlist-playlist":
        return _cmd_setlist_playlist(args, settings)
    if command == "lineup":
        return _cmd_lineup(args, settings)
    if command == "tickets":
        return _cmd_tickets(args, settings)
    if command == "concerts":
        return _cmd_concerts(args, settings)
    if command == "upcoming":
        return _cmd_upcoming(args, settings)
    if command == "delete-show":
        return _cmd_delete_show(args, settings)
    if command == "inspect":
        return _cmd_inspect(args, settings)
    if command == "partiful-login":
        return _cmd_partiful_login(args, settings)
    if command == "try-image":
        return _cmd_try_image(args, settings)
    if command == "failures":
        return _cmd_failures(args, settings)
    if command == "gemini":
        return _cmd_gemini(args, settings)
    if command == "venues":
        return _cmd_venues(args, settings)
    if command == "healthcheck":
        return _cmd_healthcheck(args, settings)
    if command == "config":
        return _cmd_config(args, settings)
    if command == "migrate":
        return _cmd_migrate(args, settings, env)
    if command == "spotify":
        return _cmd_spotify(args, settings)
    raise FixInput(  # pragma: no cover - argparse admits only the subcommands above
        f"unknown subcommand {command!r}", "run `concert-mcp --help` for the subcommands"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Dispatch a subcommand; prints one block on stdout, logs on stderr, never a traceback."""
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        return _dispatch(args, sys.stdin)
    except FixInput as e:
        return _print_fix(e, json_mode="--json" in args)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # the contract: a message on stderr, exit 1, no traceback
        log_err(f"{type(e).__name__}: {e}")
        return 1
