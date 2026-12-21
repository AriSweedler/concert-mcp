# CLI

The same flows without an MCP client, for developers and for the dotfiles wrappers:

```
concert-mcp [--json] [--dry-run] [--no-send] [--config-dir PATH] [--log-level LEVEL] <subcommand>
```

| Subcommand | Example |
|---|---|
| `serve` | `concert-mcp serve` (the MCP server over stdio; also the default with no subcommand) |
| `add` | `concert-mcp add --concert --title 'Zed Fox with special guest Zork.' --start '2026-11-14 20:30' --location 'The Quarry, San Francisco' --source "$(cat ticket.txt)"` |
| `add` (plain) | `concert-mcp add --title '[Dinner] Team dinner' --start '2026-11-03 19:30' --location 'ZZZ Bistro, San Francisco'` |
| `del` (alias `delete`) | `concert-mcp del --title 'Zed Fox' --date 2026-11-14`, then `concert-mcp del --pick 2` after a numbered list (the list is good for 15 minutes, `CONCERT_MCP_CONTEXT_WINDOW_S`) |
| `teaser` | `concert-mcp teaser --artist 'Zed Fox' --date 2026-11-14 [--description TEXT]` |
| `setlist-playlist` | `concert-mcp setlist-playlist --url https://www.setlist.fm/setlist/zed-fox/2026/the-quarry-san-francisco-ca-3bd6f4a.html` (the show's setlist as a Spotify playlist; the calendar event gains `setlist.fm` and `Setlist playlist` links, and so does the show's Partiful invite when it has one; `--artist` and `--date` find the page when there is no `--url`; `--topic <chat>:<thread>` names the Telegram topic that owns the show, as the `/setlist` chat command does) |
| `try-image` | `concert-mcp try-image ticket.jpg --caption 'This is a movie'` (the screenshot through OpenClaw's OCR command, its model and the tool the model picks, in dry-run; prints the OCR, the call and the event it would add, for a person to approve or deny; `--text FILE` skips OCR, `--model-url`/`--model`/`--ocr-cmd`/`--tools` override OpenClaw's config; the request carries OpenClaw's `apiKey` for its primary model as a Bearer token, no key to a `--model-url`, and `--model-key-env NAME` sends the key in `$NAME` to either) |
| `failures collect` | `concert-mcp failures collect [--explain]` (save each screenshot turn the bot failed into `<state_dir>/failures/<epoch>/`, keep the newest 100; `--explain` asks the bot's model why, one per run) |
| `failures list` | `concert-mcp failures list` |
| `failures replay` | `concert-mcp failures replay 1794080325` (try-image on a saved failure) |
| `tickets` | `concert-mcp tickets --link https://www.ticketweb.com/event/zed-fox/123 --artist 'Zed Fox' --date 2026-11-14` (record the show's ticket link: the calendar event gains `Tickets`, the show becomes a Partiful invite and the event gains `Partiful`; without `--link` the event's own `Tickets` line is the link; `--topic <chat>:<thread>` names the Telegram topic that owns the show, for a caller that knows it, such as the `/tickets` chat command) |
| `concerts` | `concert-mcp concerts` (every recorded concert, soonest first, and where each of its expressions stands: `calendar made; teaser playlist made; setlist playlist not made; partiful needs the ticket link`); `--json` prints the records |
| `upcoming` | `concert-mcp upcoming [--dry-run]` (emails every upcoming concert to the gws account's own address: the shows with a Partiful as links to it, then the rest with their calendar link in plain text; `--dry-run` prints the subject, the recipient and the HTML and sends nothing; the `/upcoming` chat command runs it) |
| `delete-show` | `concert-mcp delete-show --topic <chat>:<thread>` (or `--id <event id>`, or `--artist --date`) lists everything concert-mcp made for the show (calendar event with its record and topic entry, invite to-do, teaser and setlist playlists, Partiful page) and keeps the listing; `--yes` within the context window deletes them, the event last; `--dry-run --yes` says what would go; the `/delete` and `/delete yes` chat commands run it |
| `inspect` | `concert-mcp inspect --topic <chat>:<thread>` (or `--id <event id>`, or `--artist --date`) `[--local] [--since HOURS]` prints, with no model and writing nothing, one show's record, its topic entry (and any other topic pointing at its event), the live calendar event and any other event at the same venue and minute, each expression's live state (teaser and setlist playlists, the Partiful page, the invite to-do), every mismatch between them, the calls.jsonl lines and the topic's transcript (user messages, concert tool calls with their arguments, their replies) of the last 48 hours; `--local` reads nothing over the network; `--json` prints the report |
| `partiful-login` | `concert-mcp partiful-login`, then `concert-mcp partiful-login --code 123456` (the first texts a code to `CONCERT_MCP_PARTIFUL_PHONE`, the second stores the session) |
| `venues` | `concert-mcp venues` (every venue seen: visits, address, website) |
| `venues lookup` | `concert-mcp venues lookup --name 'Cafe Du Nord'` (look it up again and store it) |
| `venues auth` | `concert-mcp venues auth [--force] [--manual]` (optional Google Places key) |
| `healthcheck` | `concert-mcp healthcheck --probe`, `concert-mcp healthcheck --only gws-keyfile --only spotify-credentials` |
| `config` | `concert-mcp config` |
| `migrate` | `concert-mcp migrate --dry-run`, then `concert-mcp migrate` |
| `spotify auth` | `concert-mcp spotify auth [--force] [--manual]` |
| `spotify me` | `concert-mcp spotify me` |
| `spotify liked` | `concert-mcp spotify liked --artist 'Zed Fox' [--refresh]` |
| `spotify playlists` | `concert-mcp spotify playlists` |
| `spotify playlist-tracks` | `concert-mcp spotify playlist-tracks --playlist <id>` |
| `spotify playlist-create` | `concert-mcp spotify playlist-create --name '2026-11-14 \| Zed Fox' [--description TEXT] [--public]` |
| `spotify playlist-add` | `concert-mcp spotify playlist-add --playlist <id> --uri spotify:track:<id> --uri spotify:track:<id>` |
| `spotify rename` | `concert-mcp spotify rename --playlist <id> --name '2026-11-14 \| Zed Fox'` |
| `spotify playlist-unfollow` | `concert-mcp spotify playlist-unfollow --playlist <id>` |
| `spotify search-artist` | `concert-mcp spotify search-artist --name 'Zed Fox'` |
| `spotify setlist-auth` | `concert-mcp spotify setlist-auth [--force] [--manual]` |

`add` and `del` also take one JSON object as the positional argument or on stdin, with the legacy aliases folded (`artist` and `summary` for `title`, `venue` for `location`, `notes` for `description`, `datetime` for `start`, `text` for `source`; `del` also takes `event`, `name`, `when`, `day`, `cal`, `eventId`, `number`, `choice`); an unknown key or flag is a `FIX:` line, never a traceback. `add` takes `--concert` (the Concerts calendar, teaser, lineup, topic rename), `--no-teaser` and `--another` (a second event in the live topic instead of an update of the topic's event; the JSON key is `another`). The `spotify` subcommands print one JSON record in the legacy shape.

Flags:

- `--json`: print the legacy record (`ok`, `duplicate`, `dryRun`, `retry` + `fix`, `error`, `reply`, the event fields and `sent`) instead of the reply text.
- `--dry-run`: parse, derive, resolve and render, but insert nothing, create no playlist and send nothing. The reply starts `**Would add to ...**`, and the status is `NOT SENT: dry run`.
- `--no-send`: do everything except deliver the reply and rename the topic; prints the reply plus `NOT SENT: delivery disabled`.
- `--config-dir PATH`, `--log-level LEVEL`: the two settings most often changed per run (`debug` logs every subprocess argv with any secret argument shown as `<redacted>`, never a token).

Exit codes: `0` for ok, including a duplicate and a dry run; `1` for a `FIX:` line, a reply that asks the user for something, or a provider failure (`130` on Ctrl-C); `healthcheck` exits with the number of FAIL rows. Logging goes to stderr only; stdout is exactly one block.

The dotfiles skills that used to carry `cal-add.py`, `cal-del.py` and `spotify.zsh` become one-line wrappers:

```sh
exec concert-mcp add --concert "$@"    # cal-add.py
exec concert-mcp del "$@"              # cal-del.py
exec concert-mcp spotify "$@"          # spotify.zsh (teaser is top-level: concert-mcp teaser)
```
