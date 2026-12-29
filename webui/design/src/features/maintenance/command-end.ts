// What a maintenance command asked for by hand came to, said wherever its reader is once its run has ended.
//
// ONLY ITS OWN PANEL SAID IT, and only until the page was loaded again: a command that ran for ten minutes ended in
// silence for whoever had gone elsewhere (dev, 2026-12-29).
import i18next from "i18next";
import { askedOutcomes, keepAsked, sayAsked, takeAsked, type AskedCommand } from "../../lib/asked-outcomes";
import type { Schemas } from "../../lib/contract-schemas";
import { endedRun } from "../../lib/ended-run";
import { runErrorInWords } from "../../lib/reasons";
import { actionWords } from "./compose";

/**
 * What an ended command is said to have come to, a failure with its cause.
 *
 * @param run The run, ended.
 * @param asked The command.
 * @returns The sentence.
 */
function endWords(run: Schemas["RunDetail"], { title: identifier, dry }: AskedCommand): string {
  const { title } = actionWords(identifier);
  const say = (key: string, facts?: Record<string, string>) => i18next.t(`verbs.maintenance.${key}`, { title, ...facts });
  if (run.outcome === "success") return say(dry ? "endedDry" : "ended");
  if (run.outcome === "killed") return say("stopped");
  const reason = runErrorInWords(run);
  return reason === null ? say("failed") : say("failedFor", { reason });
}

/**
 * Follows a command just asked for, and says what it came to: now, or on the next arrival of the page.
 *
 * @param runUid The run the ask was answered with.
 * @param identifier The command.
 * @param dry Whether it is the blank run.
 */
export function watchCommand(runUid: string, identifier: string, dry: boolean): void {
  const asked: AskedCommand = { kind: "maintenance", title: identifier, dry };
  keepAsked(runUid, asked);
  void follow(runUid, asked);
}

/** Takes up again, on arrival, every command asked for on this device whose end was not said. */
export function resumeAskedCommands(): void {
  for (const [runUid, asked] of Object.entries(askedOutcomes()))
    if (asked.kind === "maintenance") void follow(runUid, asked);
}

/**
 * Says what a command came to, once its run has ended.
 *
 * @param runUid The run.
 * @param asked The command.
 */
async function follow(runUid: string, asked: AskedCommand): Promise<void> {
  const run = await endedRun(runUid);
  if (run === "refused") takeAsked(runUid);
  else if (run !== "unknown") sayAsked(runUid, () => endWords(run, asked));
}
