// « Supprimer » what the quarantine holds: asked, confirmed by name, then said entry by entry.
//
// A REAL DELETION, the only copy often: nothing is sent before the confirmation, and what is sent carries the state
// each entry was shown in, so one that changed since is kept.
import i18next from "i18next";
import { actIsTaken, takeAct, whileTaken } from "../../lib/act-taken";
import { alreadyDoneWords } from "../../lib/already-done";
import { sizeOf } from "../../lib/byte-size";
import type { Schemas } from "../../lib/contract-schemas";
import { HELD, send, sharedQueryClient } from "../../lib/query-client";
import { quarantineKeptWords, sayQueued, sayQueuedMany } from "../../lib/queued-acts";
import { refusalWords } from "../../lib/refusal";
import { dialog, toast } from "../../lib/shell-doors";
import { deletionFailureWords, isDeletionRefused } from "../../lib/unsent-words";
import type { DialogBlock } from "../../ui/dialog/contract";
import { quarantineQuery } from "./queries";

/** One thing the quarantine holds. */
export type QuarantinedEntry = Schemas["QuarantinedEntry"];

/** The act of emptying, one at a time. */
const EMPTYING = "quarantine-delete";

/** The act of giving a folder its files back, one at a time for each. */
const RETURNING = "quarantine-return";

/** The entries a confirmation names before it folds the others. */
const NAMED = 5;

/** One sentence of the act. */
function say(key: string, options?: Record<string, string | number>): string {
  return i18next.t(`screens.maintenance.quarantine.${key}`, options);
}

/** What entries weigh together. */
const weightOf = (entries: readonly QuarantinedEntry[]): string =>
  sizeOf(entries.reduce((bytes, entry) => bytes + entry.sizeBytes, 0));

/**
 * Asks before the chosen entries go: each named with its size, and that nothing brings them back.
 *
 * @param entries The entries chosen.
 * @param control The control tapped.
 */
export function askToEmpty(entries: readonly QuarantinedEntry[], control?: Element | null): void {
  if (entries.length === 0 || actIsTaken(EMPTYING)) return;
  const lines = entries.map((entry) => ({ text: entry.title, value: sizeOf(entry.sizeBytes) }));
  const shown = lines.length > NAMED + 1 ? NAMED : lines.length;
  const hidden = lines.slice(shown);
  dialog?.open({
    heading: say("confirm.heading", { count: entries.length, title: entries[0].title }),
    body: [
      {
        type: "manifest",
        entries: lines.slice(0, shown),
        ...(hidden.length === 0 ? {}
          : { folded: { open: say("confirm.others", { count: hidden.length }), close: say("confirm.fold"), entries: hidden } }),
      },
      { type: "warning", strong: say("confirm.warningLead"), text: say("confirm.warning", { size: weightOf(entries) }) },
    ],
    actions: [
      { text: say("confirm.act"), tone: "danger", run: () => empty(entries, control) },
      { text: say("confirm.cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Deletes the entries, and says what became of each.
 *
 * @param entries The entries confirmed.
 * @param control The control the act was asked from, held busy until the answer.
 */
async function empty(entries: readonly QuarantinedEntry[], control?: Element | null): Promise<void> {
  const end = takeAct(EMPTYING, say("deleting", { count: entries.length, title: entries[0].title }), control);
  if (end === null) return;
  try {
    const answer = await send<{ entries: Schemas["QuarantinedDeletion"][] }>("DELETE", "/api/v1/staging/quarantine", {
      entries: entries.map(({ id, state }) => ({ id, state })),
    });
    if (answer !== HELD && answer !== undefined) sayWhatWent(entries, answer.entries);
  } catch (failure) {
    toast?.show({ message: deletionFailureWords(failure, "screens.maintenance.quarantine.refused") });
  } finally {
    // READ AGAIN WHATEVER CAME: a refusal may say the entries changed, a lost answer may have deleted them.
    await sharedQueryClient?.invalidateQueries({ queryKey: quarantineQuery.queryKey });
    end();
  }
}

/**
 * Says what went, what waits its turn, and what stayed and why.
 *
 * @param entries The entries asked.
 * @param ends What the server answered of each.
 */
function sayWhatWent(entries: readonly QuarantinedEntry[], ends: readonly Schemas["QuarantinedDeletion"][]): void {
  const of = (outcome: Schemas["QuarantinedDeletion"]["outcome"]) =>
    ends.filter((one) => one.outcome === outcome).flatMap((one) => {
      const entry = entries.find(({ id }) => id === one.id);
      return entry === undefined ? [] : [{ entry, one }];
    });
  const [gone, already, waiting, kept, untried] = [of("deleted"), of("gone"), of("queued"), of("kept"), of("not_tried")];
  const freed = gone.length === 0 ? null
    : say("done", { count: gone.length, title: gone[0].entry.title, size: weightOf(gone.map(({ entry }) => entry)) });
  if (waiting.length === 1) sayQueued("delete_quarantined", waiting[0].entry.title, waiting[0].one.act);
  else if (waiting.length > 1) sayQueuedMany(waiting.map(({ one }) => one.act));
  // STOPPED ON THE WAY: what went is said gone, and the others by name, with what stopped it. « Rien n'a été
  // supprimé » stood over two folders gone for good.
  const stopped = untried.length === 0 ? [] : [
    say("notTried", { count: untried.length, title: untried[0].entry.title, titles: untried.map(({ entry }) => entry.title).join(", ") }),
    refusalWords({ code: untried[0].one.refusal }, "screens.maintenance.quarantine.stoppedHeading"),
  ];
  const absent = already.length === 0 ? [] : [say("alreadyGone", { count: already.length, title: already[0].entry.title })];
  if (kept.length > 0 || stopped.length > 0) {
    dialog?.open({
      heading: stopped.length > 0 ? say("stoppedHeading") : say("keptHeading", { count: kept.length, title: kept[0].entry.title }),
      body: [
        ...(freed === null ? [] : [{ type: "paragraph" as const, runs: [{ text: freed }] }]),
        ...kept.map(({ entry, one }): DialogBlock => ({
          type: "paragraph",
          runs: [{ text: entry.title, strong: true }, { text: say("keptSeparator") }, { text: quarantineKeptWords(one.reason) }],
        })),
        ...[...absent, ...stopped].map((text): DialogBlock => ({ type: "paragraph", runs: [{ text }] })),
      ],
      actions: [{ text: say("close"), tone: "ghost", dismiss: true }],
    });
  } else if (waiting.length === 0) {
    toast?.show({ message: freed ?? say("alreadyGone", { count: already.length, title: already[0]?.entry.title ?? entries[0].title }) });
  }
}

/**
 * Asks before the files of a corrected folder go back to it: what bears their names by now gives its place,
 * save for a vertical trailer.
 *
 * @param entry What is kept of the folder.
 * @param control The control tapped.
 */
export function askToReturn(entry: QuarantinedEntry, control?: Element | null): void {
  if (actIsTaken(`${RETURNING}:${entry.id}`)) return;
  dialog?.open({
    heading: say("returnConfirm.heading"),
    body: [
      { type: "manifest", entries: [{ text: entry.title, value: sizeOf(entry.sizeBytes) }] },
      // A VERTICAL TRAILER TAKES NO PLACE: what is in the folder stays as it is.
      { type: "paragraph", runs: [{ text: say(entry.verticalTrailer ? "returnConfirm.verticalText" : "returnConfirm.text") }] },
    ],
    actions: [
      { text: say("returnConfirm.act"), tone: "primary", run: () => giveBack(entry, control) },
      { text: say("returnConfirm.cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Gives the files back, and says how many are in their folder and why the others are not.
 *
 * @param entry What is kept of the folder.
 * @param control The control the act was asked from, held busy until the answer.
 */
async function giveBack(entry: QuarantinedEntry, control?: Element | null): Promise<void> {
  const { id, state, title } = entry;
  await whileTaken(`${RETURNING}:${id}`, say("givingBack", { title }), control, async () => {
    try {
      const answer = await send<{ back: string[]; kept: { name: string; reason: string }[]; act: string | null }>(
        "POST", "/api/v1/staging/quarantine/return", { id, state });
      if (answer === HELD || answer === undefined) return;
      if (answer.act !== null) return sayQueued("return_quarantined", title, answer.act);
      const { back } = answer;
      // A REASON, A SENTENCE: a file its disk refused is not one the correction holds back.
      const stuck = answer.kept.filter(({ reason }) => reason === "not_moved").length;
      const gone = answer.kept.filter(({ reason }) => reason === "episode_gone").length;
      const unsure = answer.kept.filter(({ reason }) => reason === "episode_unsure").length;
      const naming = answer.kept.length - stuck - gone - unsure;
      toast?.show({ message: [
        back.length === 0 ? say("returnedNone", { title }) : say("returned", { count: back.length, title }),
        ...(stuck === 0 ? [] : [say("notMoved", { count: stuck })]),
        ...(gone === 0 ? [] : [say("episodeGone", { count: gone })]),
        ...(unsure === 0 ? [] : [say("episodeUnsure", { count: unsure })]),
        ...(naming === 0 ? [] : [say("stillKept", { count: naming })]),
      ].join(" ") });
    } catch (failure) {
      // A REQUEST WITH NO ANSWER MAY HAVE BEEN DONE: only a refusal says that nothing moved.
      toast?.show({ message: alreadyDoneWords(failure, "quarantine") ?? (isDeletionRefused(failure)
        ? refusalWords(failure, "screens.maintenance.quarantine.returnRefused") : say("returnUnknown")) });
    } finally {
      await sharedQueryClient?.invalidateQueries({ queryKey: quarantineQuery.queryKey });
    }
  });
}
