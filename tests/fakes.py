"""Protocol-level fakes for every side effect, plus a fake subprocess runner and a fake urlopen.

Nothing here touches the network, the keychain, the home directory, gws or openclaw.
"""

from __future__ import annotations

import base64
import copy
import email.message
import io
import json
import re
import time as _time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from concert_mcp.proc import RunResult
from concert_mcp.result import ProviderError
from concert_mcp.text.lineup import GroundedAnswer
from concert_mcp.text.routes import ChatTarget

GWS_REFUSED = "Google Calendar refused the request. Admin: check `gws auth` on the host."
SPOTIFY_REFUSED = "Spotify refused the request. Admin: check the host log."
SETLISTFM_REFUSED = "setlist.fm refused the request. Admin: check the host log."
GEMINI_REFUSED = "The lineup lookup failed; the event keeps what the ticket said. Admin: check the host log."


def _normalize(name: object) -> str:
    return " ".join(str(name or "").lower().replace("&", "and").split())


def _loose_words(s: object) -> list[str]:
    """Lower-case words with punctuation stripped (an apostrophe joins), for the fake's plain track search."""
    return [w for w in re.split(r"[^0-9a-z]+", re.sub(r"['’]", "", str(s or "").lower())) if w]


def _parse_when(value: Mapping[str, Any], tz: timezone | Any) -> datetime:
    if value.get("dateTime"):
        return datetime.fromisoformat(str(value["dateTime"]).replace("Z", "+00:00"))
    return datetime.fromisoformat(str(value.get("date"))).replace(tzinfo=tz)


def fake_html_link(event_id: str, calendar_id: str) -> str:
    """The API's htmlLink form: eid is base64 of '<eventId> <calendarId>' (padding stripped)."""
    b64 = base64.urlsafe_b64encode(f"{event_id} {calendar_id}".encode()).decode().rstrip("=")
    return f"https://www.google.com/calendar/event?eid={b64}"


class FakeCalendar:
    """Calendar with in-memory events per calendar id. `fail` names a method that raises ProviderError('gws')."""

    def __init__(
        self,
        calendars: Sequence[Mapping[str, Any]] | None = None,
        events: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
        fail: str | None = None,
    ) -> None:
        self.calendars: list[dict[str, Any]] = [dict(c) for c in (calendars or [])]
        self.events: dict[str, list[dict[str, Any]]] = {k: [dict(e) for e in v] for k, v in (events or {}).items()}
        self.fail = fail
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.inserted: list[dict[str, Any]] = []
        self.patched: list[tuple[str, str, dict[str, Any]]] = []
        self.deleted: list[tuple[str, str]] = []
        self._n = 0

    def _record(self, method: str, **args: Any) -> None:
        self.calls.append((method, args))
        if self.fail == method:
            raise ProviderError("gws", "fake failure", GWS_REFUSED)

    def _next_id(self) -> str:
        self._n += 1
        return f"evt{self._n}"

    def seed_event(
        self,
        calendar_id: str,
        *,
        summary: str,
        start: datetime,
        end: datetime | None = None,
        location: str = "",
        description: str = "",
        status: str = "confirmed",
        all_day: bool = False,
    ) -> dict[str, Any]:
        """Put an event in a calendar as the API would return it; returns the event dict."""
        event_id = self._next_id()
        end = end or start + timedelta(hours=2)
        if all_day:
            when = {"start": {"date": start.date().isoformat()}, "end": {"date": end.date().isoformat()}}
        else:
            when = {"start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}}
        event = {
            "id": event_id,
            "status": status,
            "summary": summary,
            "location": location,
            "description": description,
            "htmlLink": fake_html_link(event_id, calendar_id),
            **when,
        }
        self.events.setdefault(calendar_id, []).append(event)
        return event

    def list_calendars(self) -> list[dict[str, Any]]:
        self._record("list_calendars")
        return [dict(c) for c in self.calendars]

    def list_events(
        self,
        calendar_id: str,
        *,
        time_min: datetime,
        time_max: datetime,
        q: str = "",
        max_results: int = 50,
    ) -> list[dict[str, Any]]:
        self._record(
            "list_events", calendar_id=calendar_id, time_min=time_min, time_max=time_max, q=q, max_results=max_results
        )
        out: list[dict[str, Any]] = []
        needle = q.strip().lower()
        for e in self.events.get(calendar_id, []):
            start = _parse_when(e.get("start") or {}, time_min.tzinfo or UTC)
            if not (time_min <= start < time_max):
                continue
            haystack = " ".join(str(e.get(k) or "") for k in ("summary", "description", "location")).lower()
            if needle and needle not in haystack:
                continue
            out.append(copy.deepcopy(e))
        return out[:max_results]

    def get_event(self, calendar_id: str, event_id: str) -> dict[str, Any]:
        self._record("get_event", calendar_id=calendar_id, event_id=event_id)
        for e in self.events.get(calendar_id, []):
            if e["id"] == event_id:
                return copy.deepcopy(e)
        raise ProviderError("gws", f"gws calendar events exited 1: no such event {event_id}", GWS_REFUSED)

    def insert_event(
        self,
        calendar_id: str,
        *,
        summary: str,
        start: datetime,
        end: datetime,
        location: str,
        description: str | None,
        attendees: Sequence[str],
    ) -> dict[str, Any]:
        self._record(
            "insert_event",
            calendar_id=calendar_id,
            summary=summary,
            start=start,
            end=end,
            location=location,
            description=description,
            attendees=list(attendees),
        )
        event_id = self._next_id()
        event = {
            "id": event_id,
            "status": "confirmed",
            "summary": summary,
            "location": location,
            "description": description or "",
            "attendees": [{"email": a} for a in attendees],
            "htmlLink": fake_html_link(event_id, calendar_id),
            "start": {"dateTime": start.isoformat()},
            "end": {"dateTime": end.isoformat()},
        }
        self.events.setdefault(calendar_id, []).append(event)
        self.inserted.append({"calendar_id": calendar_id, **copy.deepcopy(event)})
        return copy.deepcopy(event)

    def patch_event(
        self,
        calendar_id: str,
        event_id: str,
        *,
        summary: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        location: str | None = None,
        description: str | None = None,
    ) -> None:
        fields: dict[str, Any] = {}
        if summary is not None:
            fields["summary"] = summary
        if start is not None:
            fields["start"] = {"dateTime": start.isoformat()}
        if end is not None:
            fields["end"] = {"dateTime": end.isoformat()}
        if location is not None:
            fields["location"] = location
        if description is not None:
            fields["description"] = description
        self._record("patch_event", calendar_id=calendar_id, event_id=event_id, **fields)
        for e in self.events.get(calendar_id, []):
            if e["id"] == event_id:
                e.update(copy.deepcopy(fields))
                self.patched.append((calendar_id, event_id, fields))
                return
        raise ProviderError("gws", f"gws calendar events exited 1: no such event {event_id}", GWS_REFUSED)

    def delete_event(self, calendar_id: str, event_id: str) -> None:
        self._record("delete_event", calendar_id=calendar_id, event_id=event_id)
        rows = self.events.get(calendar_id, [])
        kept = [e for e in rows if e["id"] != event_id]
        if len(kept) == len(rows):
            raise ProviderError("gws", f"gws calendar events exited 1: no such event {event_id}", GWS_REFUSED)
        self.events[calendar_id] = kept
        self.deleted.append((calendar_id, event_id))


class FakeSpotify:
    """SpotifyApi over configured artists, liked rows, playlists and items. `fail='liked'` raises spotify-timeout."""

    def __init__(
        self,
        artists: Sequence[Mapping[str, Any]] | None = None,
        liked: Sequence[Mapping[str, Any]] | None = None,
        playlists: Sequence[Mapping[str, Any]] | None = None,
        items: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
        fail: str | None = None,
        tracks: Sequence[Mapping[str, Any]] | None = None,
        albums: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    ) -> None:
        self.artists: list[dict[str, Any]] = [dict(a) for a in (artists or [])]
        # The albums `artist_albums` answers with, per artist id.
        self.albums: dict[str, list[dict[str, Any]]] = {k: [dict(a) for a in v] for k, v in (albums or {}).items()}
        self.liked: list[dict[str, Any]] = [dict(r) for r in (liked or [])]
        # The catalogue `search_tracks` answers from: rows with name, artists (names) and uri.
        self.tracks: list[dict[str, Any]] = [dict(t) for t in (tracks or [])]
        self.playlists: list[dict[str, Any]] = [dict(p) for p in (playlists or [])]
        self.items: dict[str, list[dict[str, Any]]] = {k: [dict(r) for r in v] for k, v in (items or {}).items()}
        self.fail = fail
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.created: list[dict[str, Any]] = []
        self.added: list[tuple[str, list[str]]] = []
        self.replaced: list[tuple[str, int, str, str]] = []  # (playlist, position, old uri, new uri)
        self.deadlines: list[tuple[str, float | None]] = []  # (method, deadline) per paged read
        self.renamed: list[tuple[str, str]] = []
        self.described: list[tuple[str, str]] = []
        self.unfollowed: list[str] = []
        self._n = 0

    def _record(self, method: str, **args: Any) -> None:
        self.calls.append((method, args))
        if self.fail == method:
            if method == "liked":
                raise ProviderError("spotify-timeout", "Spotify took longer than 150 s", SPOTIFY_REFUSED)
            raise ProviderError("spotify", f"Spotify API refused | method='{method}' status='500'", SPOTIFY_REFUSED)

    def me(self) -> dict[str, Any]:
        self._record("me")
        return {
            "id": "user1",
            "display_name": "Fake User",
            "external_urls": {"spotify": "https://open.spotify.com/user/user1"},
        }

    def search_artists(self, q: str, limit: int = 10) -> list[dict[str, Any]]:
        self._record("search_artists", q=q, limit=limit)
        want = _normalize(q)
        hits = [a for a in self.artists if want in _normalize(a.get("name")) or _normalize(a.get("name")) in want]
        return [copy.deepcopy(a) for a in hits[:limit]]

    def search_tracks(self, q: str, limit: int = 1) -> list[dict[str, Any]]:
        """Two shapes of query over the catalogue rows (name, artists, optional artist_ids and album, uri).

        `track:<name> artist:<artist>`: rows whose name equals the track and whose artists include the artist, both
        compared case- and whitespace-insensitively but punctuation kept, as Spotify's field filters behave. A plain
        query: every row sharing a word with it, most shared words first, as Spotify's fuzzy search behaves (the
        artist's other songs come back too).
        """
        self._record("search_tracks", q=q, limit=limit)
        if q.startswith("track:"):
            track, _, artist = q.partition(" artist:")
            track = _normalize(track.removeprefix("track:"))
            artist = _normalize(artist)
            hits = [
                t
                for t in self.tracks
                if _normalize(t.get("name")) == track
                and (not artist or any(_normalize(a) == artist for a in t.get("artists") or []))
            ]
        else:
            words = set(_loose_words(q))

            def shared(t: Mapping[str, Any]) -> int:
                return len(words & set(_loose_words(" ".join([str(t.get("name")), *(t.get("artists") or [])]))))

            hits = sorted((t for t in self.tracks if shared(t)), key=lambda t: -shared(t))
        return [
            {
                "name": t.get("name"),
                "uri": t.get("uri"),
                "artists": [
                    {"name": a, "id": (t.get("artist_ids") or [None] * (i + 1))[i]}
                    for i, a in enumerate(t.get("artists") or [])
                ],
                "external_urls": {"spotify": f"https://open.spotify.com/track/{str(t.get('uri')).split(':')[-1]}"},
                "album": copy.deepcopy(t.get("album") or {}),
            }
            for t in hits[:limit]
        ]

    def liked_rows(self, refresh: bool = False, deadline: float | None = None) -> list[dict[str, Any]]:
        self.calls.append(("liked_rows", {"refresh": refresh, "deadline": deadline}))
        if self.fail == "liked":
            raise ProviderError("spotify-timeout", "Spotify took longer than 150 s", SPOTIFY_REFUSED)
        return [copy.deepcopy(r) for r in self.liked]

    def my_playlists(self, deadline: float | None = None) -> list[dict[str, Any]]:
        self._record("my_playlists")
        self.deadlines.append(("my_playlists", deadline))
        return [copy.deepcopy(p) for p in self.playlists]

    def playlist(self, playlist_id: str, fields: str) -> dict[str, Any]:
        self._record("playlist", playlist_id=playlist_id, fields=fields)
        for p in self.playlists:
            if p.get("id") == playlist_id:
                return copy.deepcopy(p)
        raise ProviderError(
            "spotify",
            f"Spotify API refused | method='GET' path='/playlists/{playlist_id}' status='404'",
            SPOTIFY_REFUSED,
        )

    def playlist_items(self, playlist_id: str, deadline: float | None = None) -> list[dict[str, Any]]:
        self._record("playlist_items", playlist_id=playlist_id)
        self.deadlines.append(("playlist_items", deadline))
        return [copy.deepcopy(r) for r in self.items.get(playlist_id, [])]

    def create_playlist(self, *, name: str, description: str, public: bool) -> dict[str, Any]:
        self._record("create_playlist", name=name, description=description, public=public)
        self._n += 1
        playlist_id = f"pl{self._n}"
        pl = {
            "id": playlist_id,
            "name": name,
            "description": description,
            "public": public,
            "owner": {"id": "user1", "display_name": "Fake User"},
            "external_urls": {"spotify": f"https://open.spotify.com/playlist/{playlist_id}"},
            "items": {"total": 0},
        }
        self.playlists.append(pl)
        self.items[playlist_id] = []
        self.created.append(copy.deepcopy(pl))
        return copy.deepcopy(pl)

    def add_items(self, playlist_id: str, uris: Sequence[str]) -> None:
        self._record("add_items", playlist_id=playlist_id, uris=list(uris))
        rows = self.items.setdefault(playlist_id, [])
        for u in uris:
            rows.append({"name": u, "artists": [], "artist_ids": [], "uri": u, "url": None, "added_at": None})
        for p in self.playlists:
            if p.get("id") == playlist_id:
                p["items"] = {"total": len(rows)}
        self.added.append((playlist_id, list(uris)))

    def remove_items(self, playlist_id: str, uris: Sequence[str]) -> None:
        self._record("remove_items", playlist_id=playlist_id, uris=list(uris))
        self.items[playlist_id] = [r for r in self.items.get(playlist_id, []) if r.get("uri") not in set(uris)]

    def replace_item(self, playlist_id: str, *, position: int, old_uri: str, new_uri: str) -> None:
        self._record("replace_item", playlist_id=playlist_id, position=position, old_uri=old_uri, new_uri=new_uri)
        rows = self.items.setdefault(playlist_id, [])
        if position >= len(rows) or rows[position].get("uri") != old_uri:
            raise AssertionError(f"FakeSpotify: {old_uri} is not at position {position} of {playlist_id}")
        rows[position] = {
            "name": new_uri,
            "artists": [],
            "artist_ids": [],
            "uri": new_uri,
            "url": None,
            "added_at": None,
        }
        self.replaced.append((playlist_id, position, old_uri, new_uri))

    def rename_playlist(self, playlist_id: str, name: str) -> None:
        self._record("rename_playlist", playlist_id=playlist_id, name=name)
        for p in self.playlists:
            if p.get("id") == playlist_id:
                p["name"] = name
        self.renamed.append((playlist_id, name))

    def update_playlist_details(self, playlist_id: str, *, description: str) -> None:
        self._record("update_playlist_details", playlist_id=playlist_id, description=description)
        for p in self.playlists:
            if p.get("id") == playlist_id:
                p["description"] = description
        self.described.append((playlist_id, description))

    def unfollow_playlist(self, playlist_id: str) -> None:
        self._record("unfollow_playlist", playlist_id=playlist_id)
        self.playlists = [p for p in self.playlists if p.get("id") != playlist_id]
        self.unfollowed.append(playlist_id)

    def artist_albums(self, artist_id: str) -> list[dict[str, Any]]:
        self._record("artist_albums", artist_id=artist_id)
        return [dict(a) for a in self.albums.get(artist_id, [])]

    @property
    def user_id(self) -> str | None:
        return "user1"


PARTIFUL_REFUSED = "Partiful refused the request. Admin: check the host log."
PARTIFUL_SIGNED_OUT = "Partiful is signed out. Ask me to log in to Partiful."
PARTIFUL_BAD_CODE = "Partiful did not accept that code. Ask me to log in to Partiful for a new one."


class FakePartiful:
    """PartifulApi in memory: the pages created, the codes sent, the uploads made.

    `fail` names a method that raises ProviderError('partiful'), `signed_out` one that raises
    ProviderError('partiful-signed-out'), `crash` one that raises RuntimeError. `code` is the login code it accepts.
    """

    def __init__(
        self,
        *,
        signed_in: bool = True,
        place: Mapping[str, Any] | None = None,
        fail: str | None = None,
        signed_out: str | None = None,
        crash: str | None = None,
        name: str | None = "Pat Example",
        code: str = "123456",
    ) -> None:
        self.session = signed_in
        self.place = dict(place) if place else None
        self.fail = fail
        self.signed_out = signed_out
        self.crash = crash
        self.name = name
        self.code = code
        self.calls: list[str] = []
        self.sent: list[str] = []
        self.events: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.queries: list[str] = []
        self.locations: list[tuple[str, dict[str, Any]]] = []
        self.uploads: list[tuple[bytes, str]] = []
        self.downloads: list[str] = []
        self.going: list[tuple[str, str, str]] = []

    def _record(self, method: str) -> None:
        self.calls.append(method)
        if self.fail == method:
            raise ProviderError("partiful", f"Partiful refused | call='{method}' status='500'", PARTIFUL_REFUSED)
        if self.signed_out == method:
            raise ProviderError("partiful-signed-out", "Partiful is signed out | fake", PARTIFUL_SIGNED_OUT)
        if self.crash == method:
            raise RuntimeError(f"{method} blew up")

    def signed_in(self) -> bool:
        return self.session

    def send_code(self, phone: str) -> None:
        self._record("send_code")
        self.sent.append(phone)

    def login(self, phone: str, code: str) -> None:
        self._record("login")
        if code != self.code:
            raise ProviderError("partiful-code", "Partiful refused | call='getLoginToken'", PARTIFUL_BAD_CODE)
        self.session = True

    def me(self) -> dict[str, Any]:
        self._record("me")
        return {"name": self.name} if self.name else {}

    def create_event(self, event: Mapping[str, Any]) -> str:
        self._record("create_event")
        self.events.append(dict(event))
        return f"pf{len(self.events)}"

    def delete_event(self, event_id: str) -> None:
        self._record("delete_event")
        self.deleted.append(event_id)

    def find_place(self, query: str) -> dict[str, Any] | None:
        self._record("find_place")
        self.queries.append(query)
        return dict(self.place) if self.place else None

    def set_location(self, event_id: str, location_info: Mapping[str, Any]) -> None:
        self._record("set_location")
        self.locations.append((event_id, dict(location_info)))

    def event_links(self, event_id: str) -> list[dict[str, Any]]:
        self._record("event_links")
        index = int(event_id.removeprefix("pf")) - 1
        return [dict(f) for f in self.events[index].get("customFields") or []]

    def event_info(self, event_id: str) -> dict[str, Any]:
        self._record("event_info")
        index = int(event_id.removeprefix("pf")) - 1
        event = self.events[index]
        return {"title": str(event.get("title") or ""), "links": [dict(f) for f in event.get("customFields") or []]}

    def set_links(self, event_id: str, fields: Sequence[Mapping[str, Any]]) -> None:
        self._record("set_links")
        index = int(event_id.removeprefix("pf")) - 1
        self.events[index]["customFields"] = [dict(f) for f in fields]

    def rsvp_going(self, event_id: str, name: str, timezone: str) -> None:
        self._record("rsvp_going")
        self.going.append((event_id, name, timezone))

    def upload_image(self, data: bytes, content_type: str) -> str:
        self._record("upload_image")
        self.uploads.append((data, content_type))
        return f"external/user/u1/obj{len(self.uploads)}"

    def download(self, url: str) -> bytes:
        self._record("download")
        self.downloads.append(url)
        return b"JPEG-BYTES"


class FakeTasks:
    """TasksApi in memory: tasks per list, as Google Tasks returns them.

    `fail` names a method that raises ProviderError(`provider`, default 'gws'), `crash` one that raises RuntimeError.
    `link` False makes an insert answer without a webViewLink.
    """

    def __init__(
        self, *, fail: str | None = None, provider: str = "gws", crash: str | None = None, link: bool = True
    ) -> None:
        self.fail = fail
        self.provider = provider
        self.crash = crash
        self.link = link
        self.tasks: dict[str, list[dict[str, Any]]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.deleted: list[tuple[str, str]] = []

    def _record(self, method: str, **args: Any) -> None:
        self.calls.append((method, args))
        if self.fail == method:
            raise ProviderError(self.provider, f"gws tasks exited 1: fake {method} failure", GWS_REFUSED)
        if self.crash == method:
            raise RuntimeError(f"{method} blew up")

    def insert_task(self, task_list: str, *, title: str, notes: str, due: str) -> dict[str, Any]:
        self._record("insert_task", task_list=task_list, title=title, notes=notes, due=due)
        rows = self.tasks.setdefault(task_list, [])
        task_id = f"task{sum(len(v) for v in self.tasks.values()) + 1}"
        task = {"id": task_id, "title": title, "notes": notes, "due": due, "status": "needsAction"}
        if self.link:
            task["webViewLink"] = f"https://tasks.google.com/task/{task_id}"
        rows.append(task)
        return copy.deepcopy(task)

    def get_task(self, task_list: str, task_id: str) -> dict[str, Any]:
        self._record("get_task", task_list=task_list, task_id=task_id)
        for t in self.tasks.get(task_list, []):
            if t["id"] == task_id:
                return copy.deepcopy(t)
        raise ProviderError("gws", f"gws tasks tasks exited 1: no such task {task_id}", GWS_REFUSED)

    def delete_task(self, task_list: str, task_id: str) -> None:
        self._record("delete_task", task_list=task_list, task_id=task_id)
        self.tasks[task_list] = [t for t in self.tasks.get(task_list, []) if t["id"] != task_id]
        self.deleted.append((task_list, task_id))

    def get_task_list(self, task_list: str) -> dict[str, Any]:
        self._record("get_task_list", task_list=task_list)
        return {"id": task_list, "title": "My Tasks"}


class FakeGmail:
    """GmailApi in memory: the account's address and the messages sent. `fail` names a method that raises
    ProviderError(`provider`, default 'gws'), `crash` one that raises RuntimeError."""

    def __init__(self, *, address: str = "fan@example.com", fail: str | None = None, provider: str = "gws") -> None:
        self.address = address
        self.fail = fail
        self.provider = provider
        self.sent: list[dict[str, str]] = []
        self.calls: list[str] = []

    def _record(self, method: str) -> None:
        self.calls.append(method)
        if self.fail == method:
            raise ProviderError(self.provider, f"gws gmail exited 1: fake {method} failure", GWS_REFUSED)

    def profile_address(self) -> str:
        self._record("profile_address")
        return self.address

    def send(self, *, to: str, subject: str, html: str) -> str:
        self._record("send")
        self.sent.append({"to": to, "subject": subject, "html": html})
        return f"msg{len(self.sent)}"


class FakeSetlistFm:
    """SetlistFmApi with responses keyed (artist, date, year); a missing key is a 404 (None)."""

    def __init__(
        self,
        responses: Mapping[tuple[Any, ...], Mapping[str, Any] | None] | None = None,
        fail: bool = False,
        setlists: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> None:
        self.responses: dict[tuple[Any, ...], Mapping[str, Any] | None] = dict(responses or {})
        self.fail = fail
        # `get_setlist` answers from this table, keyed by setlist id; a missing id is a 404 (None).
        self.setlists: dict[str, Mapping[str, Any]] = dict(setlists or {})
        self.calls: list[dict[str, Any]] = []
        self.fetched: list[str] = []

    def search_setlists(
        self,
        artist: str,
        *,
        date: str | None = None,
        year: str | None = None,
        page: int = 1,
    ) -> dict[str, Any] | None:
        self.calls.append({"artist": artist, "date": date, "year": year, "page": page})
        if self.fail:
            raise ProviderError(
                "setlistfm", "setlist.fm refused | path='/search/setlists' status='500'", SETLISTFM_REFUSED
            )
        res = self.responses.get((artist, date, year))
        return copy.deepcopy(dict(res)) if res is not None else None

    def latest_setlist(self, artist: str) -> dict[str, Any] | None:
        """The (artist, None, None) response: the artist's setlists, newest first."""
        return self.search_setlists(artist)

    def get_setlist(self, setlist_id: str) -> dict[str, Any] | None:
        self.fetched.append(setlist_id)
        if self.fail:
            raise ProviderError("setlistfm", "setlist.fm refused | path='/setlist' status='500'", SETLISTFM_REFUSED)
        res = self.setlists.get(setlist_id)
        return copy.deepcopy(dict(res)) if res is not None else None


class FakeChat:
    """Chat that records sends and renames. The first `fail_sends` sends report the 3-tries failure."""

    def __init__(self, fail_sends: int = 0, rename_status: str = "topic renamed to {name}") -> None:
        self.fail_sends = fail_sends
        self.rename_status = rename_status
        self.sent: list[tuple[ChatTarget, str]] = []
        self.attempts: list[tuple[ChatTarget, str]] = []
        self.renamed: list[tuple[str, str, str]] = []

    def send(self, target: ChatTarget, text: str) -> str:
        self.attempts.append((target, text))
        if self.fail_sends > 0:
            self.fail_sends -= 1
            return "NOT SENT: openclaw message send failed 3 times: boom"
        self.sent.append((target, text))
        topic = f" topic {target.thread}" if target.thread is not None else ""
        return f"SENT to {target.channel} {target.chat}{topic}"

    def rename_topic(self, chat_id: str, thread_id: str, name: str) -> str:
        self.renamed.append((chat_id, thread_id, name))
        return self.rename_status.format(name=name)


class FakeContext:
    """LiveContext with one fixed route and one fixed text."""

    def __init__(self, route: Mapping[str, Any] | None = None, session_id: str | None = None, text: str = "") -> None:
        self.route = dict(route) if route is not None else None
        self.session_id = session_id
        self.text = text
        self.calls: list[tuple[str, dict[str, Any]]] = []
        # Two topics at once: source_text -> (session_id, route), and each session's own recent text.
        self.routes_by_call: dict[str, tuple[str, dict[str, Any]]] | None = None
        self.texts_by_session: dict[str | None, str] = {}

    def live_route(self, now_s: float) -> tuple[str | None, dict[str, Any] | None]:
        self.calls.append(("live_route", {"now_s": now_s}))
        if self.route is None:
            return None, None
        return self.session_id, copy.deepcopy(self.route)

    def recent_text(self, now_s: float, session_id: str | None) -> str:
        self.calls.append(("recent_text", {"now_s": now_s, "session_id": session_id}))
        return self.texts_by_session.get(session_id, self.text) if session_id is not None else self.text

    def call_route(
        self, now_s: float, tool: str, args: Mapping[str, object]
    ) -> tuple[str | None, dict[str, Any] | None]:
        """The session a call came from: `routes_by_call` keyed by the call's source_text when a test holds several
        sessions, else the one fixed route (as live_route answers)."""
        self.calls.append(("call_route", {"now_s": now_s, "tool": tool}))
        if self.routes_by_call is not None:
            hit = self.routes_by_call.get(str(args.get("source_text") or ""))
            return (hit[0], copy.deepcopy(hit[1])) if hit else (None, None)
        return self.live_route(now_s)


class MemoryState:
    """StateStore in dicts: files, mtimes (from `clock.time()` when a clock is set, else time.time()), modes."""

    def __init__(self, clock: Any | None = None) -> None:
        self.clock = clock
        self.files: dict[Path, Any] = {}
        self.mtimes: dict[Path, float] = {}
        self.modes: dict[Path, int] = {}

    def _now(self) -> float:
        return float(self.clock.time()) if self.clock is not None else _time.time()

    def read_json(self, path: Path, default: Any) -> Any:
        path = Path(path)
        if path not in self.files:
            return default
        return copy.deepcopy(self.files[path])

    def write_json(self, path: Path, obj: Any, *, mode: int | None = None) -> None:
        path = Path(path)
        self.files[path] = json.loads(json.dumps(obj, ensure_ascii=False))
        self.mtimes[path] = self._now()
        if mode is not None:
            self.modes[path] = mode

    def remove(self, path: Path) -> None:
        path = Path(path)
        self.files.pop(path, None)
        self.mtimes.pop(path, None)
        self.modes.pop(path, None)

    def mtime(self, path: Path) -> float | None:
        return self.mtimes.get(Path(path))

    def names(self, directory: Path) -> list[str]:
        return sorted(p.name for p in self.files if p.parent == Path(directory) and p.suffix == ".json")


class FakeClock:
    """Clock frozen at `now`; sleep() records the seconds and advances the clock."""

    def __init__(self, now: datetime) -> None:
        if now.tzinfo is None:
            raise ValueError("FakeClock needs an aware datetime")
        self._now = now
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self._now.astimezone(UTC)

    def time(self) -> float:
        return self._now.timestamp()

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        self._now = self._now + timedelta(seconds=seconds)


RunnerEntry = tuple[int, str, str] | Callable[..., RunResult]


class FakeRunner:
    """A Runner backed by a table keyed by argv prefix. Unknown argv is an AssertionError naming it."""

    def __init__(self, table: Mapping[Sequence[str], RunnerEntry] | None = None) -> None:
        self.table: dict[tuple[str, ...], RunnerEntry] = {tuple(k): v for k, v in (table or {}).items()}
        self.calls: list[tuple[tuple[str, ...], Mapping[str, str] | None, str | Path | None]] = []

    def add(self, prefix: Sequence[str], entry: RunnerEntry) -> None:
        self.table[tuple(prefix)] = entry

    def __call__(
        self,
        cmd: Sequence[str],
        timeout_s: float = 60,
        *,
        env: Mapping[str, str] | None = None,
        cwd: str | Path | None = None,
        redact_from: int | None = None,
    ) -> RunResult:
        argv = tuple(str(c) for c in cmd)
        self.calls.append((argv, dict(env) if env is not None else None, cwd))
        best: tuple[str, ...] | None = None
        for prefix in self.table:
            if argv[: len(prefix)] == prefix and (best is None or len(prefix) > len(best)):
                best = prefix
        if best is None:
            raise AssertionError(f"FakeRunner: no entry for argv {list(argv)!r}")
        entry = self.table[best]
        if callable(entry):
            return entry(list(argv), {"timeout_s": timeout_s, "env": env, "cwd": cwd})
        rc, out, err = entry
        return RunResult(rc, out, err, None)


def http_error(
    code: int, body: bytes | str = b"", headers: Mapping[str, str] | None = None, url: str = ""
) -> urllib.error.HTTPError:
    """An HTTPError whose read() returns `body`, for FakeUrlopen routes."""
    data = body.encode("utf-8") if isinstance(body, str) else body
    msg = email.message.Message()
    for k, v in (headers or {}).items():
        msg[k] = v
    return urllib.error.HTTPError(url, code, f"HTTP {code}", msg, io.BytesIO(data))


def body_of(request: tuple[str, str, dict[str, str], bytes | None]) -> Any:
    """The JSON body of a request FakeUrlopen recorded ({} when it had none)."""
    return json.loads((request[3] or b"{}").decode("utf-8"))


class FakeResponse:
    """What FakeUrlopen returns: a context manager with read(), headers and status."""

    def __init__(self, body: bytes, status: int = 200, headers: Mapping[str, str] | None = None) -> None:
        self._body = body
        self.status = status
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v

    def read(self, limit: int | None = None) -> bytes:
        return self._body if limit is None else self._body[:limit]

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


UrlopenEntry = (
    bytes
    | str
    | Mapping[str, Any]
    | Sequence[Any]
    | urllib.error.HTTPError
    | Exception
    | Callable[..., Any]
    | FakeResponse
)


class FakeUrlopen:
    """A urlopen replacement with routes keyed (method, url_prefix). Records (method, url, headers, body)."""

    def __init__(self, routes: Mapping[tuple[str, str], UrlopenEntry] | None = None) -> None:
        self.routes: dict[tuple[str, str], UrlopenEntry] = dict(routes or {})
        self.requests: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def add(self, method: str, url_prefix: str, entry: UrlopenEntry) -> None:
        self.routes[(method.upper(), url_prefix)] = entry

    def __call__(
        self, req: urllib.request.Request | str, data: bytes | None = None, timeout: float | None = None
    ) -> Any:
        if isinstance(req, str):
            url, headers, body = req, {}, data
            method = "POST" if data is not None else "GET"
        else:
            url = req.full_url
            method = req.get_method().upper()
            headers = {k: v for k, v in req.header_items()}
            body = req.data if isinstance(req.data, bytes) else data
        logged = {k: ("<redacted>" if k.lower() == "authorization" else v) for k, v in headers.items()}
        self.requests.append((method, url, logged, body))
        best: tuple[str, str] | None = None
        for key in self.routes:
            if key[0] == method and url.startswith(key[1]) and (best is None or len(key[1]) > len(best[1])):
                best = key
        if best is None:
            raise AssertionError(f"FakeUrlopen: no route for {method} {url}")
        entry = self.routes[best]
        if callable(entry) and not isinstance(entry, Exception):
            entry = entry(req)
        if isinstance(entry, Exception):
            raise entry
        if isinstance(entry, FakeResponse):
            return entry
        if isinstance(entry, bytes):
            return FakeResponse(entry)
        if isinstance(entry, str):
            return FakeResponse(entry.encode("utf-8"))
        return FakeResponse(json.dumps(entry).encode("utf-8"), headers={"Content-Type": "application/json"})


def ms(dt: datetime) -> int:
    """Epoch milliseconds, the unit OpenClaw's session store uses."""
    return int(dt.timestamp() * 1000)


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def plain(s: str) -> str:
    """Strip ANSI escapes from captured stderr."""
    return _ANSI_RE.sub("", s)


class FakeVenueLookup:
    """VenueLookup with canned hits keyed by a lowercase substring of the query; records every query."""

    def __init__(self, hits: Mapping[str, Any] | None = None, *, error: Exception | None = None) -> None:
        self.hits = dict(hits or {})
        self.error = error
        self.queries: list[str] = []

    def find_venue(self, query: str) -> Any:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        q = query.lower()
        for needle, hit in self.hits.items():
            if needle.lower() in q:
                return hit
        return None


class FakeGemini:
    """GroundedModel that answers every prompt with one canned text and sources; `fail` raises ProviderError."""

    def __init__(self, text: str = "", sources: Sequence[str] = (), *, fail: bool = False) -> None:
        self.text = text
        self.sources = tuple(sources)
        self.fail = fail
        self.prompts: list[tuple[str, bool]] = []

    def ask(self, prompt: str, *, grounded: bool = True) -> GroundedAnswer:
        self.prompts.append((prompt, grounded))
        if self.fail:
            raise ProviderError("gemini", "gemini refused | status='500' body=''", GEMINI_REFUSED)
        return GroundedAnswer(text=self.text, sources=self.sources)


class FakeFilmLookup:
    """FilmLookup with canned pages: {(film, year): url}. Records every call; a missing key is a miss."""

    def __init__(self, pages: Mapping[tuple[str, int | None], str] | None = None) -> None:
        self.pages = dict(pages or {})
        self.calls: list[tuple[str, int | None]] = []

    def film_url(self, film: str, year: int | None) -> str | None:
        self.calls.append((film, year))
        return self.pages.get((film, year))
