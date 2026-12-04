# concert-commands

An OpenClaw plugin with four chat commands: three for a show's Telegram topic, one for any chat. No model turn is involved, and the plugin reads no other message: it runs only when a command is typed.

| Command | What it does |
|---|---|
| `/tickets <link>` | records the show's ticket page through `concert-mcp tickets`: the link goes on the calendar event and the Partiful invite is made |
| `/setlist <link>` | after the show, takes its setlist.fm page through `concert-mcp setlist-playlist`: the setlist playlist is made, and `setlist.fm` and `Setlist playlist` links go on the calendar event and on the Partiful invite |
| `/upcoming` | in any chat: `concert-mcp upcoming` emails every upcoming concert to the Google account the bot uses, the shows with a Partiful as links to it and the rest with their calendar link written out, and replies `Sent: <n> upcoming shows to <address>` |
| `/delete` | in a show's topic: `concert-mcp delete-show` lists everything made for the show (calendar event, invite to-do, teaser and setlist playlists, Partiful page); `/delete yes` within 15 minutes deletes them all. Any other word after `/delete` only shows how to use it, so a typo deletes nothing |

A command with no link uses the one the show already has: `/setlist` reads the page again and tops the playlist up, `/tickets` tries the invite again (after a Partiful login, say). A show with no link yet answers that none has been given. A `/tickets <link>` sent before the topic's show is on the calendar (while the screenshot is still being added) is kept, pending, and the add in that topic attaches it when it finishes.

Typed anywhere but a show's topic, a command answers with how to use it.

Without the plugin the same things happen through the model: a `tickets: <link>` message makes it call `tickets_add`, and a pasted setlist.fm link makes it call `setlist_playlist`.

## Install

On the OpenClaw host, from this directory:

```sh
openclaw plugins install -l "$PWD" --force     # --force: a local path is outside OpenClaw's reviewed store
openclaw config set plugins.entries.concert-commands.config.command '["uv","run","--project","/path/to/concert-mcp","concert-mcp"]'
openclaw plugins reload concert-commands
```

`command` is how the plugin runs the concert-mcp CLI; without it, `concert-mcp` must be on the gateway's PATH. `timeoutMs` (default 240000) caps one call.

## Test

```sh
node --test
```

The rules (`rules.js`) are pure and tested here; `index.js` is the thin shell that registers the commands.
