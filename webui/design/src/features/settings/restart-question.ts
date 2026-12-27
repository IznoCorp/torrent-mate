// The question asked before a restart: what is under way, and what becomes of each.
//
// THE SERVER ANSWERS, never this page's guess. The question spoke of « une acquisition en cours » that « reprendra où
// elle s'est arrêtée », whatever ran: on dev it killed an indexing of the library nobody had named, which did not
// resume (played on 2026-12-26). The runs under way are the queue's own, and what a restart does to them is what the
// process manager is set to do on that machine (`readRestartEffects`). NOTHING FORBIDS THE RESTART: the person is
// told, and decides.
import i18next from "i18next";
import { commandName } from "../../lib/command-name";
import type { Schemas } from "../../lib/contract-schemas";
import { read } from "../../lib/query-client";
import { dialog } from "../../lib/shell-doors";
import type { DialogBlock } from "../../ui/dialog/contract";
import { SETTINGS_STATE } from "./state";

type WorkUnderWay = Schemas["WorkUnderWay"];

const WORDS = "screens.settings.restartRuns";

/** Whether the question is being prepared: the banner and the bar each hold a button that asks it. */
let asking = false;

/**
 * Names one run under way.
 *
 * @param run The run.
 * @returns The command's name, or what the kind of run is; « à blanc » for a trial.
 */
function nameOf(run: WorkUnderWay): string {
  const name = run.command === null ? i18next.t(`${WORDS}.kinds.${run.kind}`)
    : i18next.t(`${WORDS}.command`, { name: commandName(run.command) });
  return run.dryRun ? i18next.t(`${WORDS}.dryRun`, { name }) : name;
}

/**
 * What the question says of the runs under way: each named, with what becomes of it.
 *
 * WHAT IS LOST COMES FIRST, as a warning. Runs alike are said once, with their number.
 *
 * @param running The runs, or null when the server did not say.
 * @returns The blocks.
 */
export function runsUnderWay(running: WorkUnderWay[] | null): DialogBlock[] {
  if (running === null) return [{ type: "warning", strong: i18next.t(`${WORDS}.unreadLead`), text: i18next.t(`${WORDS}.unread`) }];
  if (running.length === 0) return [{ type: "paragraph", runs: [{ text: i18next.t(`${WORDS}.none`) }] }];
  return (["stopped", "unknown", "resumes", "continues"] as const).flatMap((fate): DialogBlock[] => {
    const counted = new Map<string, number>();
    for (const run of running.filter((one) => one.fate === fate)) counted.set(nameOf(run), (counted.get(nameOf(run)) ?? 0) + 1);
    return [...counted].map(([name, count]) => {
      const strong = count === 1 ? name : i18next.t(`${WORDS}.several`, { name, count });
      const text = i18next.t(`${WORDS}.fates.${fate}`);
      return fate === "stopped" || fate === "unknown"
        ? { type: "warning", strong, text }
        : { type: "paragraph", runs: [{ text: strong, strong: true }, { text: ` ${text}` }] };
    });
  });
}

/* RESTARTING IS ASKED BEFORE IT IS DONE (B-300, §17). A restart cuts the service for EVERY account of the household:
   cancelling leaves it OWED and says nothing about one having happened. */

/**
 * Asks before cutting the service, over what the server says is under way.
 *
 * @returns When the question is up: the button that asked it is held until then.
 */
export async function askToRestart(): Promise<void> {
  if (SETTINGS_STATE.restarting || asking) return;
  asking = true;
  let running: WorkUnderWay[] | null = null;
  try {
    ({ running } = await read<Schemas["RestartEffects"]>("/api/v1/config/restart-web"));
  } catch {
    // UNREAD IS SAID IN THE QUESTION: the restart stays the person's to ask.
  } finally {
    asking = false;
  }
  if (SETTINGS_STATE.restarting) return;
  dialog?.open({
    heading: i18next.t("screens.settings.restartConfirmHeading"),
    body: [
      { type: "paragraph", runs: [{ text: i18next.t("screens.settings.restartConfirmBody") }] },
      ...runsUnderWay(running),
    ],
    actions: [
      { text: i18next.t("screens.settings.restartConfirmGo"), tone: "danger", target: { "data-confirmrestart": "1" } },
      { text: i18next.t("screens.settings.restartConfirmCancel"), tone: "ghost", dismiss: true },
    ],
  });
}
