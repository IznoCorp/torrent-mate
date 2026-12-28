// « Supprimer » what the quarantine holds: asked, confirmed by name, then said entry by entry.
//
// A REAL DELETION, the only copy often: nothing is sent before the confirmation, and what is sent carries the state
// each entry was shown in, so one that changed since is kept.
import i18next from "i18next";
import { actIsTaken, takeAct } from "../../lib/act-taken";
import { sizeOf } from "../../lib/byte-size";
import type { Schemas } from "../../lib/contract-schemas";
import { HELD, send, sharedQueryClient } from "../../lib/query-client";
import { quarantineKeptWords, sayQueued, sayQueuedMany } from "../../lib/queued-acts";
import { dialog, toast } from "../../lib/shell-doors";
import { deletionFailureWords } from "../../lib/unsent-words";
import type { DialogBlock } from "../../ui/dialog/contract";
import { quarantineQuery } from "./queries";

/** One thing the quarantine holds. */
export type QuarantinedEntry = Schemas["QuarantinedEntry"];

/** The act of emptying, one at a time. */
const EMPTYING = "quarantine-delete";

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
  const [gone, already, waiting, kept] = [of("deleted"), of("gone"), of("queued"), of("kept")];
  const freed = gone.length === 0 ? null
    : say("done", { count: gone.length, title: gone[0].entry.title, size: weightOf(gone.map(({ entry }) => entry)) });
  if (waiting.length === 1) sayQueued("delete_quarantined", waiting[0].entry.title, waiting[0].one.act);
  else if (waiting.length > 1) sayQueuedMany(waiting.map(({ one }) => one.act));
  if (kept.length > 0) {
    dialog?.open({
      heading: say("keptHeading", { count: kept.length, title: kept[0].entry.title }),
      body: [
        ...(freed === null ? [] : [{ type: "paragraph" as const, runs: [{ text: freed }] }]),
        ...kept.map(({ entry, one }): DialogBlock => ({
          type: "paragraph",
          runs: [{ text: entry.title, strong: true }, { text: say("keptSeparator") }, { text: quarantineKeptWords(one.reason) }],
        })),
      ],
      actions: [{ text: say("close"), tone: "ghost", dismiss: true }],
    });
  } else if (waiting.length === 0) {
    toast?.show({ message: freed ?? say("alreadyGone", { count: already.length, title: already[0]?.entry.title ?? entries[0].title }) });
  }
}
