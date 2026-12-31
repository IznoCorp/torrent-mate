// What answers a tap on one of the pipeline's levers.
//
// THE VERBS ARE REGISTERED, NOT DELEGATED TO THE ENGINE. `lib/verbs.ts` is the
// registry a feature declares its own `data-*` into; the engine knows none of
// these names and answers none of them, and no line is added to it for them.
//
// A VERB CALLS THE OPERATION AND NOTHING ELSE. It does not write the store, it
// does not decide what the screen then says: the read that draws the section is
// invalidated and says what the server now answers. A verb that wrote the
// interface's own copy of the state would be the defect invariant 4 names — and
// the one B-371 is, one page away.
import { registerVerb } from "../../lib/verbs";
import { HELD, send, sharedQueryClient } from "../../lib/query-client";
import i18next from "i18next";
import { dialog, panel } from "../../lib/shell-doors";
import { sayWriteFailure, sayWriteHeld } from "../../lib/say-write-failure";
import { fly } from "../../lib/acts-in-flight";
import { holdGesture } from "../../lib/one-gesture";
import { LOCKS_KEY, PIPELINE_KEY } from "../../lib/query-keys";

/** The levers' one act: while one is asked, none of them is pressed again (`lib/acts-in-flight.ts`). */
export const LEVER = "pipeline-lever";

/** What the automatic trigger's control carries when it would turn it on. */
const ON = "on";

/** The automatic trigger's switch. */
const WATCHER = "/api/v1/pipeline/watcher";

/**
 * Asks the server, then re-reads what the section draws.
 *
 * A REFUSAL IS SAID (row 666): a lever the server refused — a right missing, a writer running, a read-only
 * instance — left the section as it was, with no word. The reads are asked again in every case: after a
 * refusal too, the section must say what the server holds.
 *
 * IN FLIGHT FROM THE TAP until the reads have answered: the section draws the lever asked busy, with words,
 * and a press of any lever meanwhile asks nothing. The flight ends once the section says the server's state.
 *
 * @param lever Which lever is asked: the variant the section draws busy.
 * @param address The operation's address.
 * @param body What to send, when the operation takes one.
 */
async function ask(lever: string, address: string, body?: unknown): Promise<void> {
  await fly(LEVER, lever, () => asked(address, body));
}

/** The automatic trigger's subject: its two ways stand at one place, and one gesture turns it once. */
const TRIGGER = "automatic-trigger";

/**
 * The ask itself, and the reads after it.
 *
 * @param address The operation's address.
 * @param body What to send, when the operation takes one.
 */
async function asked(address: string, body?: unknown): Promise<void> {
  const answer = await send("POST", address, body).catch(sayWriteFailure);
  // KEPT BY THE OUTBOX (row 850): the lever has not moved, and the section must not read as though it had.
  if (answer === HELD) return sayWriteHeld();
  // BOTH READS, because both project the fact that moved (§13): the pipeline's
  // own state and the lock its run holds are one question with two readers, and
  // refreshing one of them is how a screen comes to disagree with itself.
  for (const key of [PIPELINE_KEY, LOCKS_KEY]) {
    await sharedQueryClient?.invalidateQueries({ queryKey: key });
  }
}

// ONE TAKES THE OTHER'S PLACE once the server has answered: a tap still on its way would undo the one before.
registerVerb("pipeline-pause", () => {
  return ask("pause", "/api/v1/pipeline/pause");
}, () => LEVER);

registerVerb("pipeline-resume", () => {
  return ask("resume", "/api/v1/pipeline/resume");
}, () => LEVER);

// THE VALUE SAYS WHICH WAY, and the control carries it: a verb that read the
// current state and flipped it would be deciding from a copy of the truth it is
// about to change. The markup says what the press MEANS; the server says what
// is true afterwards.
//
// TURNING IT OFF IS A STOPPING ACT, and is confirmed like the others: once off, finished downloads wait and
// nothing says so on the screen the person goes back to. Turning it on stops nothing and is sent at once.
//
// THE CONFIRMATION CLOSES ON THE LEVER, drawn by then the other way: the second tap of a slow double tap fell on
// « Activer » and undid the first. The confirmation holds the lever as a tap on it would.
registerVerb("watcher", (value) => {
  if (value === ON) return ask("watcher-on", WATCHER, { enabled: true });
  const say = (word: string) => i18next.t(`screens.system.turnTriggerOffConfirm.${word}`);
  dialog?.open({
    heading: say("heading"),
    body: [{ type: "paragraph", runs: [{ text: say("body") }] }],
    actions: [
      { text: say("confirm"), tone: "danger", run: () => holdGesture(TRIGGER, ask("watcher-off", WATCHER, { enabled: false })) },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}, (value) => (value === ON ? TRIGGER : null));

// THE BOUND IS A PATH, NOT A CONTROL (the operator's ruling): a setting is
// edited where settings are edited. The value it carries is the setting's own
// identity — its file and its key — which is what the addressed panel resolves.
registerVerb("bound", (identity) => {
  panel.produce("setting", identity);
});

export { HELD };
