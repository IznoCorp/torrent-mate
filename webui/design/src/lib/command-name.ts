// A maintenance command's name, said one way wherever a run, a lock or a panel names it.
import i18next from "i18next";

/**
 * A command's words: a maintenance action's title, else a scheduled job's name,
 * else the command's own word; the id only when none exists.
 *
 * ITS ARGUMENTS ARE LEFT OUT: a command's step is recorded as its whole line (« library-gc --dry-run »), which
 * names no command of the catalogue and was drawn as it stands.
 *
 * @param line The command, or the line it was run with.
 * @returns The words.
 */
export function commandName(line: string): string {
  const id = line.trim().split(/\s+/)[0] ?? line;
  const own = i18next.t(`screens.system.command.${id}`, { defaultValue: id });
  const job = i18next.t(`screens.system.job.${id}`, { defaultValue: own });
  return i18next.t(`screens.maintenance.actions.${id}.title`, { defaultValue: job });
}
