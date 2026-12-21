"""The CLI subcommands test_cli.py does not reach: try-image, failures, gemini, venues, the spotify records, and the
teaser variant with --description. Fakes everywhere; the model is a stub."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from concert_mcp.adapters import chat_model_http, openclaw
from concert_mcp.flows import auth, playlists
from concert_mcp.flows.services import Services
from concert_mcp.result import ProviderError
from conftest import run
from fakes import FakeSpotify, FakeVenueLookup
from test_chat_model import StubChatServer
from test_failures import OCR, T0, assistant, shot
from test_flow_venues import HIT

pytest.importorskip("mcp")


class StubModel:
    """ChatModelClient as try-image constructs it: (base_url, model, api_key); one canned tool call.

    `keys` records the api_key of every client built, newest last.
    """

    answer: tuple[str | None, dict[str, Any], str] = ("healthcheck", {}, "")
    keys: list[str | None] = []

    def __init__(self, base_url: str, model: str, *, api_key: str | None = None) -> None:
        self.at = (base_url, model)
        StubModel.keys.append(api_key)

    def first_tool_call(self, **kw: Any) -> tuple[str | None, dict[str, Any], str]:
        return self.answer

    def complete(self, system: str, user: str, **kw: Any) -> str:
        return "it was a movie"


@pytest.fixture
def openclaw_json(cli_env: Services, tmp_path: Path) -> Path:
    """OpenClaw's config with a model, an OCR command (a script that echoes) and a tool filter."""
    ocr = tmp_path / "ocr"
    ocr.write_text('#!/bin/sh\necho "OCR of $1"\n', encoding="utf-8")
    ocr.chmod(0o700)
    cfg = cli_env.settings.openclaw_config
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"model": {"primary": "llama/qwen"}}},
                "models": {"providers": {"llama": {"baseUrl": "http://model/v1", "apiKey": "config-key-1"}}},
                "tools": {"media": {"models": [{"command": str(ocr)}]}},
                "mcp": {"servers": {"concert": {"toolFilter": {"include": ["healthcheck", "lineup"]}}}},
            }
        )
    )
    return cfg


# ---------- try-image ----------


def test_try_image_from_a_text_file(
    cli_env: Services, openclaw_json: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(chat_model_http, "ChatModelClient", StubModel)
    text = tmp_path / "ocr.txt"
    text.write_text("Godzilla 7pm", encoding="utf-8")
    code, out, _ = run(monkeypatch, capsys, ["try-image", "--text", str(text), "--caption", "a movie"])
    assert code == 0 and "== Model called healthcheck" in out and "Approve or deny" in out
    code, out, _ = run(monkeypatch, capsys, ["try-image", "--text", str(text), "--json", "--tools", "healthcheck"])
    assert code == 0 and json.loads(out)["tool"] == "healthcheck"


def test_try_image_runs_the_ocr_command_and_the_tee_rule(
    cli_env: Services, openclaw_json: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(chat_model_http, "ChatModelClient", StubModel)
    shot_path = tmp_path / "shot.jpg"
    shot_path.write_bytes(b"\xff\xd8")
    code, out, _ = run(monkeypatch, capsys, ["try-image", str(shot_path)])
    assert code == 0 and f"OCR of {shot_path}" in out
    # an explicit --ocr-cmd ending in -tee runs the command beside it when that exists
    tee = tmp_path / "ocr-tee"
    tee.write_text("#!/bin/sh\necho NEVER\n", encoding="utf-8")
    tee.chmod(0o700)
    (tmp_path / "ocr").write_text('#!/bin/sh\necho "plain $1"\n', encoding="utf-8")
    code, out, _ = run(monkeypatch, capsys, ["try-image", str(shot_path), "--ocr-cmd", str(tee)])
    assert code == 0 and "plain" in out and "NEVER" not in out


def test_try_image_fix_lines(cli_env: Services, openclaw_json: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(chat_model_http, "ChatModelClient", StubModel)
    code, out, _ = run(monkeypatch, capsys, ["try-image"])
    assert code == 1 and out.startswith("FIX: pass a screenshot path")
    cfg = cli_env.settings.openclaw_config
    cfg.write_text("{}")
    code, out, _ = run(monkeypatch, capsys, ["try-image", "--text", str(cfg)])
    assert code == 1 and out.startswith("FIX: pass --model-url and --model")
    code, out, _ = run(monkeypatch, capsys, ["try-image", str(cfg), "--model-url", "http://m", "--model", "q"])
    assert code == 1 and out.startswith("FIX: pass --ocr-cmd")


def test_try_image_sends_which_key(cli_env: Services, openclaw_json: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(chat_model_http, "ChatModelClient", StubModel)
    monkeypatch.setattr(StubModel, "keys", [])
    text = tmp_path / "ocr.txt"
    text.write_text("Godzilla 7pm", encoding="utf-8")
    typed = ["--model-url", "http://m/v1", "--model", "q"]
    monkeypatch.setenv("TEST_MODEL_KEY", "env-key-1")
    for extra in ([], typed, ["--model-key-env", "TEST_MODEL_KEY"], [*typed, "--model-key-env", "TEST_MODEL_KEY"]):
        code, out, _ = run(monkeypatch, capsys, ["try-image", "--text", str(text), "--json", *extra])
        assert code == 0 and "key-1" not in out
    # OpenClaw's model gets OpenClaw's key; a typed URL gets none; --model-key-env names the key for either
    assert StubModel.keys == ["config-key-1", None, "env-key-1", "env-key-1"]
    # an empty or unset variable is a FIX line, not a keyless request
    for unset in (lambda: monkeypatch.setenv("TEST_MODEL_KEY", ""), lambda: monkeypatch.delenv("TEST_MODEL_KEY")):
        unset()
        code, out, _ = run(monkeypatch, capsys, ["try-image", "--text", str(text), "--model-key-env", "TEST_MODEL_KEY"])
        assert code == 1 and out == "FIX: export TEST_MODEL_KEY, or drop --model-key-env\n"
    assert len(StubModel.keys) == 4


def test_try_image_against_a_stub_server_sends_a_key_to_a_typed_url_only_when_named(
    cli_env: Services, openclaw_json: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("NO_PROXY", "*")
    text = tmp_path / "ocr.txt"
    text.write_text("Godzilla 7pm", encoding="utf-8")
    with StubChatServer("stub-key-1") as stub:
        typed = ["try-image", "--text", str(text), "--model-url", stub.url, "--model", "m"]
        code, _, err = run(monkeypatch, capsys, typed)
        assert code == 1 and "HTTP Error 401" in err
        monkeypatch.setenv("STUB_KEY", "stub-key-1")
        code, out, _ = run(monkeypatch, capsys, [*typed, "--model-key-env", "STUB_KEY"])
        assert code == 0 and "== Model called no tool. It said:\na movie" in out
        # OpenClaw's own provider entry carries its key to its own URL
        cfg = json.loads(openclaw_json.read_text())
        cfg["models"]["providers"]["llama"] = {"baseUrl": stub.url, "apiKey": "stub-key-1"}
        openclaw_json.write_text(json.dumps(cfg))
        code, out, _ = run(monkeypatch, capsys, ["try-image", "--text", str(text)])
        assert code == 0 and "a movie" in out
    bare, named, config = stub.headers
    assert "Authorization" not in bare
    assert named["Authorization"] == config["Authorization"] == "Bearer stub-key-1"
    assert all(h["User-Agent"].startswith("concert-mcp/") for h in stub.headers)


# ---------- failures ----------


def test_failures_collect_list_replay(
    cli_env: Services, openclaw_json: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(chat_model_http, "ChatModelClient", StubModel)
    monkeypatch.setattr(StubModel, "keys", [])
    rows = [
        ("s1", T0, shot("e1", str(tmp_path / "gone.jpg"))),
        ("s1", T0 + 63_000, assistant("error", "Connection error.")),
    ]
    monkeypatch.setattr(openclaw.OpenClawContext, "transcript_since", lambda self, since: rows)
    code, out, _ = run(monkeypatch, capsys, ["failures", "collect", "--explain"])
    assert StubModel.keys == ["config-key-1"]
    folder = Path(out.strip())
    assert code == 0 and folder.name == str(T0 // 1000)
    assert (folder / "orin-explanation.txt").read_text() == "it was a movie\n"
    code, out, _ = run(monkeypatch, capsys, ["failures", "list"])
    assert code == 0 and out.startswith(f"{folder.name}  Connection error.  ")
    code, out, _ = run(monkeypatch, capsys, ["failures", "replay", folder.name])
    assert code == 0 and OCR.splitlines()[0] in out and "== Model called healthcheck" in out
    assert StubModel.keys == ["config-key-1", "config-key-1"]
    code, out, _ = run(monkeypatch, capsys, ["failures", "replay", "nope"])
    assert code == 1 and out.startswith("FIX: pass a name from")


def claude_primary(cfg: Path) -> None:
    """OpenClaw's config with a primary model that is no OpenAI-compatible server: Claude behind a local proxy."""
    cfg.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"model": {"primary": "proxy/claude-test-1"}}},
                "models": {"providers": {"proxy": {"baseUrl": "http://127.0.0.1:1", "api": "anthropic-messages"}}},
            }
        ),
        encoding="utf-8",
    )


def test_a_claude_primary_is_never_asked_as_a_chat_completions_server(
    cli_env: Services, openclaw_json: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    class NeverBuilt:
        def __init__(self, *a: Any) -> None:
            raise AssertionError("no client is built for a model that does not speak chat-completions")

    monkeypatch.setattr(chat_model_http, "ChatModelClient", NeverBuilt)
    claude_primary(openclaw_json)
    rows = [
        ("s1", T0, shot("e1", str(tmp_path / "gone.jpg"))),
        ("s1", T0 + 63_000, assistant("error", "Connection error.")),
    ]
    monkeypatch.setattr(openclaw.OpenClawContext, "transcript_since", lambda self, since: rows)
    # failures collect --explain: the failure is saved, and one plain line says why nothing was asked
    code, out, err = run(monkeypatch, capsys, ["failures", "collect", "--explain"])
    folder = Path(out.strip())
    assert code == 0 and folder.name == str(T0 // 1000)
    assert (folder / "orin-explanation.txt").read_text().startswith("Not explained yet: ")
    assert err.count("no explanation asked") == 1 and "Traceback" not in err
    # without --explain the scheduled job says nothing about it
    code, _, err = run(monkeypatch, capsys, ["failures", "collect"])
    assert code == 0 and "no explanation asked" not in err
    # try-image and failures replay: one FIX line naming --model-url
    text = tmp_path / "ocr.txt"
    text.write_text("Godzilla 7pm", encoding="utf-8")
    for argv in (["try-image", "--text", str(text)], ["failures", "replay", folder.name]):
        code, out, err = run(monkeypatch, capsys, argv)
        assert code == 1 and out.startswith("FIX: pass --model-url and --model") and "Traceback" not in err


# ---------- gemini, venues ----------


def test_gemini_auth_command(cli_env: Services, monkeypatch, capsys) -> None:
    monkeypatch.setattr(auth, "gemini_auth", lambda settings, state, *, manual, force: {"ok": True, "manual": manual})
    code, out, _ = run(monkeypatch, capsys, ["gemini", "auth", "--manual"])
    assert code == 0 and json.loads(out) == {"ok": True, "manual": True}

    def refuse(*a: Any, **kw: Any) -> dict[str, Any]:
        raise ProviderError("gemini", "already stored", "")

    monkeypatch.setattr(auth, "gemini_auth", refuse)
    code, _, err = run(monkeypatch, capsys, ["gemini", "auth"])
    assert code == 1 and "already stored" in err


def test_venues_auth_and_lookup(cli_env: Services, monkeypatch, capsys) -> None:
    monkeypatch.setattr(auth, "places_auth", lambda settings, state, *, manual, force: {"ok": True, "force": force})
    code, out, _ = run(monkeypatch, capsys, ["venues", "auth", "--force"])
    assert code == 0 and json.loads(out)["force"] is True

    def refuse(*a: Any, **kw: Any) -> dict[str, Any]:
        raise ProviderError("places", "no key", "")

    monkeypatch.setattr(auth, "places_auth", refuse)
    assert run(monkeypatch, capsys, ["venues", "auth"])[0] == 1
    cli_env.places = FakeVenueLookup({"cafe du nord": HIT})
    code, out, _ = run(monkeypatch, capsys, ["venues", "lookup", "--name", "Cafe du Nord"])
    assert code == 0 and out.splitlines()[0] == HIT.name and HIT.website in out
    code, out, _ = run(monkeypatch, capsys, ["venues", "lookup", "--name", "Cafe du Nord", "--json"])
    assert code == 0 and json.loads(out)["name"] == HIT.name
    code, out, _ = run(monkeypatch, capsys, ["venues", "lookup", "--name", "Nowhere"])
    assert code == 1 and out == "no venue found for 'Nowhere'\n"


# ---------- the spotify records ----------


def test_every_spotify_record_command(cli_env: Services, monkeypatch, capsys) -> None:
    calls: list[str] = []

    def record(name: str) -> Any:
        def fn(*a: Any, **kw: Any) -> dict[str, Any]:
            calls.append(name)
            return {"cmd": name}

        return fn

    for name in (
        "me",
        "liked",
        "list_playlists",
        "playlist_tracks",
        "create_playlist",
        "add_tracks",
        "rename_playlist",
        "unfollow_playlist",
        "search_artist",
    ):
        monkeypatch.setattr(playlists, name, record(name))
    monkeypatch.setattr(auth, "spotify_auth", record("spotify_auth"))
    monkeypatch.setattr(auth, "setlistfm_auth", record("setlistfm_auth"))
    for argv in (
        ["auth", "--manual"],
        ["me"],
        ["liked", "--artist", "Zed Fox", "--refresh"],
        ["playlists"],
        ["playlist-tracks", "--playlist", "p1"],
        ["playlist-create", "--name", "N", "--public"],
        ["playlist-add", "--playlist", "p1", "--uri", "spotify:track:a", "--uri", "spotify:track:b"],
        ["rename", "--playlist", "p1", "--name", "M"],
        ["playlist-unfollow", "--playlist", "p1"],
        ["search-artist", "--name", "Zed"],
        ["setlist-auth", "--force"],
    ):
        code, out, _ = run(monkeypatch, capsys, ["spotify", *argv])
        assert code == 0 and json.loads(out)["cmd"] == calls[-1], argv
    assert calls == [
        "spotify_auth",
        "me",
        "liked",
        "list_playlists",
        "playlist_tracks",
        "create_playlist",
        "add_tracks",
        "rename_playlist",
        "unfollow_playlist",
        "search_artist",
        "setlistfm_auth",
    ]


# ---------- teaser --description ----------


def test_teaser_with_description_needs_both_names_and_reports_spotify(cli_env: Services, monkeypatch, capsys) -> None:
    code, out, _ = run(monkeypatch, capsys, ["teaser", "--artist", " ", "--date", "2026-11-14", "--description", "d"])
    assert code == 1 and "artist" in out
    code, out, _ = run(monkeypatch, capsys, ["teaser", "--artist", "Zed Fox", "--date", " ", "--description", "d"])
    assert code == 1 and "date" in out
    code, out, _ = run(
        monkeypatch, capsys, ["teaser", "--artist", "Zed Fox", "--date", "not-a-date", "--description", "d"]
    )
    assert code == 1 and out.startswith("FIX:")
    cli_env.spotify = None
    code, out, _ = run(
        monkeypatch, capsys, ["teaser", "--artist", "Zed Fox", "--date", "2026-11-14", "--description", "d"]
    )
    assert code == 1 and "Spotify is not set up" in out
    cli_env.spotify = FakeSpotify(artists=[], liked=[])
    code, out, _ = run(
        monkeypatch,
        capsys,
        ["teaser", "--artist", "Zed Fox", "--date", "2026-11-14", "--description", "d", "--dry-run"],
    )
    assert code == 0 and "**Teaser" in out
