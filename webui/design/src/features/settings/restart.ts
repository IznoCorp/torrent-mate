// The restart of the service, from the tap to the service answering again on its new process.
//
// THE ASK IS ANSWERED BEFORE THE RESTART HAPPENS: the server acknowledges, then PM2 takes the supervisor and the
// web down and up again, which lasts. The verb used to say « Service redémarré » on the acknowledgement and leave
// « Redémarrer maintenant » standing while the service was still going down — « on voit encore le bouton redémarrer
// comme si c'était rien passé » (the operator, preprod, 2026-12-26). So the restart is UNDER WAY from the tap
// (`SETTINGS_STATE.restarting`, which the banner draws), and DONE when the status says no restart is owed: each
// process records what it loaded when it starts, so that answer comes from the new one, never from the old.
import i18next from "i18next";
import { editsWritten } from "../../lib/pending-edits-door";
import { HELD, send, sharedQueryClient } from "../../lib/query-client";
import { refusalWords } from "../../lib/refusal";
import { dialog, redraw, toast } from "../../lib/shell-doors";
import { configurationStatusQuery } from "./queries";
import { SETTINGS_STATE } from "./state";

/** How long between two questions to the service while it restarts, in milliseconds. */
export const RESTART_ASK_EVERY = 2000;

/** How many questions are asked before the wait is given up: a minute and a half. */
export const RESTART_ASKS = 45;

/** How the wait for the service ended. */
type Waited = "restarted" | "owed" | "silent";

/**
 * Waits one interval.
 *
 * @returns When it has passed.
 */
function pause(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, RESTART_ASK_EVERY));
}

/**
 * Asks the service, at intervals, whether it still owes a restart; bounded.
 *
 * A QUESTION WITH NO ANSWER IS THE RESTART ITSELF — the service is down between its two processes — so it is
 * asked again. The old process, still up for a moment, answers that it owes one: asked again too.
 *
 * @returns `restarted` once the service says nothing is owed; after the last question, `owed` when it answered
 *     and still owes one, `silent` when it never answered.
 */
async function serviceBack(): Promise<Waited> {
  let answered = false;
  for (let asked = 0; asked < RESTART_ASKS; asked += 1) {
    await pause();
    try {
      const status = await configurationStatusQuery.queryFn();
      answered = true;
      if (status.restartRequired === false) return "restarted";
    } catch {
      // Down, or not yet up: the next question says.
    }
  }
  return answered ? "owed" : "silent";
}

/* RESTARTING IS ASKED BEFORE IT IS DONE (B-300, §17).

   « Redémarrer maintenant » used to restart on the tap: the flag dropped and a
   toast said « Service redémarré ». A restart cuts the service for EVERY
   account of the household — §17 — which is the case NE-DOIT-PAS-6's spirit
   covers even though nothing is destroyed, and it is the one thing the sentence
   below has to say rather than merely asking « êtes-vous sûr ? ».

   THE CONFIRMATION IS `ui/dialog`, whose paragraph colour and danger contrast
   R116 holds — so this adds no drawing primitive, only a use of
   one. Cancelling leaves the restart OWED and says nothing about one having
   happened: a confirmation that restarts anyway is a delay. */
export function askToRestart(): void {
  if (SETTINGS_STATE.restarting) return;
  const translate = i18next.t.bind(i18next);
  dialog?.open({
    heading: translate("screens.settings.restartConfirmHeading"),
    body: [
      {
        type: "paragraph",
        runs: [{ text: translate("screens.settings.restartConfirmBody") }],
      },
    ],
    actions: [
      {
        text: translate("screens.settings.restartConfirmGo"),
        tone: "danger",
        target: { "data-confirmrestart": "1" },
      },
      {
        text: translate("screens.settings.restartConfirmCancel"),
        tone: "ghost",
        dismiss: true,
      },
    ],
  });
}

/**
 * Puts the restart under way or ends it, and has the banner drawn again.
 *
 * @param under Whether a restart is under way.
 */
function mark(under: boolean): void {
  SETTINGS_STATE.restarting = under;
  redraw();
}

/**
 * Restarts the service, once the operator has said so, and follows it until it is back.
 *
 * ONE RESTART AT A TIME: a second confirmation while one is under way asks nothing. A refusal, or an ask the
 * network kept, gives the control back and says why; the restart stays owed.
 *
 * @returns When the service is back, or the wait given up.
 */
export async function restartService(): Promise<void> {
  dialog?.close();
  if (SETTINGS_STATE.restarting) return;
  mark(true);
  // ASKED OF THE LAYER, because that is where the fact lives (B-343).
  let answer: unknown;
  try {
    answer = await send("POST", "/api/v1/config/restart-web");
  } catch (failure) {
    // A RESTART REFUSED IS SAID, and stays owed: nothing was asked of the service.
    mark(false);
    toast?.show({ message: refusalWords(failure, "refusals.internal") });
    return;
  }
  // A RESTART THE NETWORK KEPT HAS NOT HAPPENED: the write waits in the outbox and the service was told nothing.
  if (answer === HELD) {
    mark(false);
    toast?.show({ message: i18next.t("screens.settings.restartHeld") });
    return;
  }
  const waited = await serviceBack();
  // THE BANNER READS THE STATUS: asked again, it leaves with the restart, or stays with one still owed.
  await sharedQueryClient?.invalidateQueries({ queryKey: configurationStatusQuery.queryKey });
  // AND WHAT A SETTING GOVERNS ELSEWHERE runs the new value only now: a tracker's row, read from the old process,
  // went on saying its deactivation waits for the restart that had just been done.
  if (waited === "restarted") editsWritten();
  mark(false);
  const seconds = Math.round((RESTART_ASKS * RESTART_ASK_EVERY) / 1000);
  toast?.show({
    message: waited === "restarted"
      ? i18next.t("screens.settings.restartDone")
      : i18next.t(waited === "owed" ? "screens.settings.restartStillOwed" : "screens.settings.restartSilent", { seconds }),
  });
}
