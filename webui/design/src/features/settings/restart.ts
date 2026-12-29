// The restart of the service, from the tap to the service answering again on its new process.
//
// THE ASK IS ANSWERED BEFORE THE RESTART HAPPENS: the server acknowledges, then PM2 takes the supervisor and the
// web down and up again, which lasts. The verb used to say « Service redémarré » on the acknowledgement and leave
// « Redémarrer maintenant » standing while the service was still going down — « on voit encore le bouton redémarrer
// comme si c'était rien passé » (the operator, preprod, 2026-12-26). So the restart is UNDER WAY from the tap
// (`SETTINGS_STATE.restarting`, which the banner draws), and DONE when the status says no restart is owed: each
// process records what it loaded when it starts, so that answer comes from the new one, never from the old.
import i18next from "i18next";
import { askedOutcomes, keepAsked, sayAsked, takeAsked } from "../../lib/asked-outcomes";
import { editsWritten } from "../../lib/pending-edits-door";
import { HELD, send, sharedQueryClient } from "../../lib/query-client";
import { refusalWords } from "../../lib/refusal";
import { reconnectNow } from "../../lib/relay";
import { readCondition, subscribeToCondition } from "../../lib/relay-condition";
import { sayRestartUnderWay } from "../../lib/restart-under-way";
import { dialog, redraw, toast } from "../../lib/shell-doors";
import { configurationStatusQuery } from "./queries";
import { SETTINGS_STATE } from "./state";

/** How long between two questions to the service while it restarts, in milliseconds. */
export const RESTART_ASK_EVERY = 2000;

/** How many questions are asked before the wait is given up: a minute and a half. */
export const RESTART_ASKS = 45;

/** How long the pages and the live connection are given to follow a service that is back, in milliseconds. */
export const FOLLOW_WITHIN = 10_000;

/** What the restart asked for is kept under: there is one service. */
const ASKED = "service-restart";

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

/**
 * Has the live connection opened again when the restart cut it: its own next try may be half a minute away.
 *
 * @returns When it is connected; at once when it never left.
 */
function connectedAgain(): Promise<void> {
  const cut = () => ["reconnecting", "lost"].includes(readCondition().condition);
  if (!cut()) return Promise.resolve();
  return new Promise((resolve) => {
    const stop = subscribeToCondition(() => {
      if (readCondition().condition !== "connected") return;
      stop();
      resolve();
    });
    reconnectNow();
  });
}

/**
 * Brings what is on screen onto the service that is back: the live connection, and every page a setting governs.
 *
 * BEFORE « SERVICE REDÉMARRÉ » IS SAID: a tracker's row, read from the old process, still said its deactivation waits
 * for the restart, and the notice of a lost connection still stood, for the 2.5 s the toast was up over them (played
 * on dev, 2026-12-26). Bounded: a page that does not answer does not keep the restart « under way ».
 */
async function followed(): Promise<void> {
  let limit: ReturnType<typeof setTimeout> | undefined;
  await Promise.race([
    Promise.all([connectedAgain(), editsWritten()]),
    new Promise((resolve) => { limit = setTimeout(resolve, FOLLOW_WITHIN); }),
  ]);
  clearTimeout(limit);
}

/**
 * Puts the restart under way or ends it, and has the banner drawn again.
 *
 * @param under Whether a restart is under way.
 */
function mark(under: boolean): void {
  SETTINGS_STATE.restarting = under;
  sayRestartUnderWay(under);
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
  keepAsked(ASKED, { kind: "restart", title: "", at: Date.now() });
  await followToItsEnd();
}

/**
 * Takes up again, on arrival, a restart asked for on this device whose end was not said: the page was loaded again while
 * the service was down, and nothing told its reader that it was back.
 *
 * ONE THAT HAS HAD ITS TIME is under way no more: a restart the service owes now is another one's, asked by a setting
 * saved since, and is no news of this one.
 */
export async function resumeAskedRestart(): Promise<void> {
  const asked = askedOutcomes()[ASKED];
  if (asked?.kind !== "restart" || SETTINGS_STATE.restarting) return;
  if (Date.now() - asked.at < RESTART_ASKS * RESTART_ASK_EVERY) {
    mark(true);
    return followToItsEnd();
  }
  const status = await configurationStatusQuery.queryFn().catch(() => null);
  if (status?.restartRequired === false) sayAsked(ASKED, () => i18next.t("screens.settings.restartDone"));
  else if (status !== null) takeAsked(ASKED);
}

/** Follows a restart the service was asked for until it is back, or the wait given up, and says which. */
async function followToItsEnd(): Promise<void> {
  const waited = await serviceBack();
  if (waited === "restarted") await followed();
  // THE BANNER READS THE STATUS: asked again, it leaves with the restart, or stays with one still owed. LAST, so
  // nothing says the restart is over before the page is.
  await sharedQueryClient?.invalidateQueries({ queryKey: configurationStatusQuery.queryKey });
  mark(false);
  const seconds = Math.round((RESTART_ASKS * RESTART_ASK_EVERY) / 1000);
  sayAsked(ASKED, () => waited === "restarted"
    ? i18next.t("screens.settings.restartDone")
    : i18next.t(waited === "owed" ? "screens.settings.restartStillOwed" : "screens.settings.restartSilent", { seconds }));
}
