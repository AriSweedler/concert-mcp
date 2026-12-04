// concert-commands: four chat commands. No model sees them.
//
//   /tickets <link>   the show's ticket page: recorded on the calendar event, and the Partiful invite is made
//   /setlist <link>   the show's setlist.fm page, after the show: the setlist playlist is made, and both links
//                     go on the calendar event and on the Partiful invite
//   /setlist          the page already given is read again and the playlist topped up
//   /upcoming         any chat: every upcoming concert is emailed to the owner
//   /delete [yes]     the show's topic: lists its event, playlists, Partiful and to-do; "yes" deletes them
//
// The plugin registers the commands and does nothing else: it runs only when one is typed, and it reads no other
// message. /tickets and /setlist run the concert-mcp CLI for the topic they were typed in; /upcoming needs none.
// Each hands the CLI's reply back.
import { execFile } from "node:child_process";

import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";

import { deleteArgv, replyOf, setlistArgv, ticketsArgv, topicOf, upcomingArgv, USAGE } from "./rules.js";

const DEFAULT_COMMAND = ["concert-mcp"];
const DEFAULT_TIMEOUT_MS = 240_000;

/** Run the CLI; resolves with its stdout whatever the exit code (exit 1 is "the reply asks the user something"). */
function run(argv, timeoutMs) {
  return new Promise((resolve, reject) => {
    execFile(argv[0], argv.slice(1), { timeout: timeoutMs, maxBuffer: 1 << 20 }, (error, stdout) => {
      if (error && (error.killed || typeof error.code !== "number")) reject(error);
      else resolve(String(stdout));
    });
  });
}

/**
 * One command: `/name <link>` in a show's topic runs the CLI built by `argv` and replies with what it says.
 * `/name` alone runs it with no link: concert-mcp then uses the link the show already has (the setlist playlist is
 * topped up, the invite is tried again) or answers that none has been given yet.
 */
function linkCommand(api, name, description, argv) {
  return {
    name,
    description,
    acceptsArgs: true,
    handler: async (ctx) => {
      const link = (ctx.args ?? "").trim();
      const topic = topicOf(ctx);
      // A show lives in its topic: anywhere else there is no telling which show is meant.
      if (!topic) return { text: USAGE[name] };
      const config = api.pluginConfig ?? {};
      const command = Array.isArray(config.command) && config.command.length ? config.command : DEFAULT_COMMAND;
      try {
        const stdout = await run(argv(command, link, topic), config.timeoutMs ?? DEFAULT_TIMEOUT_MS);
        return { text: replyOf(stdout) ?? `That is not a link I can use. ${USAGE[name]}` };
      } catch (error) {
        api.logger.warn(`concert-commands: concert-mcp did not answer /${name} (${error})`);
        return { text: "The concert tool did not answer. Try again in a minute." };
      }
    },
  };
}

/** `/delete` and `/delete yes` in a show's topic: list what the show has, then delete it. */
function deleteCommand(api) {
  return {
    name: "delete",
    description: "List this show's event, playlists and Partiful page; /delete yes deletes them.",
    acceptsArgs: true,
    handler: async (ctx) => {
      const topic = topicOf(ctx);
      const config = api.pluginConfig ?? {};
      const command = Array.isArray(config.command) && config.command.length ? config.command : DEFAULT_COMMAND;
      const argv = topic ? deleteArgv(command, ctx.args, topic) : null;
      if (!argv) return { text: USAGE.delete };
      try {
        const stdout = await run(argv, config.timeoutMs ?? DEFAULT_TIMEOUT_MS);
        return { text: replyOf(stdout) ?? USAGE.delete };
      } catch (error) {
        api.logger.warn(`concert-commands: concert-mcp did not answer /delete (${error})`);
        return { text: "The concert tool did not answer. Try again in a minute." };
      }
    },
  };
}

/** `/upcoming`, typed anywhere: runs the what's-next email and replies with where it went. */
function upcomingCommand(api) {
  return {
    name: "upcoming",
    description: "Email me every upcoming concert.",
    acceptsArgs: false,
    handler: async () => {
      const config = api.pluginConfig ?? {};
      const command = Array.isArray(config.command) && config.command.length ? config.command : DEFAULT_COMMAND;
      try {
        const stdout = await run(upcomingArgv(command), config.timeoutMs ?? DEFAULT_TIMEOUT_MS);
        return { text: replyOf(stdout) ?? "The concert tool did not answer. Try again in a minute." };
      } catch (error) {
        api.logger.warn(`concert-commands: concert-mcp did not answer /upcoming (${error})`);
        return { text: "The concert tool did not answer. Try again in a minute." };
      }
    },
  };
}

export default definePluginEntry({
  id: "concert-commands",
  name: "Concert Commands",
  description: "The /tickets, /setlist, /upcoming and /delete chat commands: straight to concert-mcp, no model turn.",
  register(api) {
    api.registerCommand(
      linkCommand(api, "tickets", "Record this show's ticket link and make its Partiful invite.", ticketsArgv),
    );
    api.registerCommand(
      linkCommand(api, "setlist", "Make this show's setlist playlist from its setlist.fm page.", setlistArgv),
    );
    api.registerCommand(upcomingCommand(api));
    api.registerCommand(deleteCommand(api));
  },
});
