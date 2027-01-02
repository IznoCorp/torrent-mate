// « Retirer de qBittorrent » — one entry leaves the download client (ruling 18).
//
// THE OPERATOR'S GESTURE IS ON A TORRENT'S ENTRY, never on an obligation: the
// entry leaves the client, its files kept unless the box is ticked, and a running
// obligation it owed is closed by the server as released. Nothing is destroyed
// without consent (NE-DOIT-PAS-6): the tap opens a confirmation that NAMES the
// torrent and its tracker, when it runs on one, and only the confirmation calls
// the operation.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { askListed } from "../../lib/client-answer";
import { dialog, toast } from "../../lib/shell-doors";
import { HELD, quietWhenCancelled, read, send, sharedQueryClient } from "../../lib/query-client";
import type { DialogBlock } from "../../ui/dialog/contract";
import type { Schemas } from "../../lib/contract-schemas";
import { neverHeldWords } from "../../lib/unsent-words";
import { sizeOf } from "../../lib/byte-size";
import { standsOpen, stateOf } from "./obligation-state";
import { bindsEntry, entryKey } from "./queries";
import { deadlineReached, notAskedOf } from "./torrent-card";
import { trackerName } from "../../lib/tracker-name";
import { actIsTaken, takeAct, whileTaken } from "../../lib/act-taken";
import { DOWNLOADS_KEY, OBLIGATIONS_KEY } from "../../lib/query-keys";

/** The two reads a removal moves: the client's entries, and their obligations. */
const REFRESHED = [DOWNLOADS_KEY, OBLIGATIONS_KEY];

/** Why the files deletion asked for stayed, in the order the answer says them. */
type KeptBecause = "library" | "shared" | "outsideSandbox";

/** What `removeDownload` answers: the entries that left, the trackers released, the files kept and why. */
export type Removed = {
  removed: string[];
  releasedOn: string[];
  filesKept: string[];
  filesKeptBecause: KeptBecause[];
};

/**
 * The words of the confirmation, in the interface's language.
 *
 * @param key The sentence.
 * @param values What it names.
 * @returns The sentence.
 */
function say(key: string, values: Record<string, string> = {}): string {
  return i18next.t(`verbs.trackers.remove.${key}`, values);
}

/**
 * What the removal did, said from the server's answer — never assumed.
 *
 * THE ASKED ENTRY LEAVES LAST: absent from `removed`, the client failed after
 * the entries sharing its files left, and it is still there. Each reason the
 * files stayed is said, the library's in the operator's words (O-14 A).
 *
 * @param entry The entry asked.
 * @param answer The server's answer.
 * @returns The toast's words.
 */
export function removedWords(entry: Schemas["Download"], answer: Removed): string {
  const left = answer.removed.includes(entry.infoHash);
  const head = left ? say("done", { title: entry.title }) : say("partial", { title: entry.title });
  const kept = left ? answer.filesKeptBecause.map((reason) => say(`kept.${reason}`)) : [];
  return [head, ...kept].join(" ");
}

/** Asks both reads again together, so the rows move with the answer. */
async function refresh(): Promise<void> {
  await Promise.all(REFRESHED.map((queryKey) => sharedQueryClient?.invalidateQueries({ queryKey })));
}

/**
 * Removes one entry, its files with it or not, then says what the server did.
 *
 * @param entry The entry.
 * @param deleteFiles Whether its files leave the disk with it.
 */
export async function removeEntry(entry: Schemas["Download"], deleteFiles: boolean): Promise<void> {
  // TAKEN AT THE CONFIRMATION: the dialog has closed; the removal is said in progress until its answer is.
  const end = takeAct(`torrent-remove:${entryKey(entry)}`, say("going", { title: entry.title }));
  if (end === null) return;
  try {
    await removeTaken(entry, deleteFiles);
  } finally {
    end();
  }
}

/**
 * Sends one entry's removal and says what the server did of it.
 *
 * @param entry The entry.
 * @param deleteFiles Whether its files leave the disk with it.
 */
async function removeTaken(entry: Schemas["Download"], deleteFiles: boolean): Promise<void> {
  let answered: Removed | undefined | typeof HELD;
  try {
    answered = await send<Removed>(
      "DELETE", `/api/v1/acquisition/downloads/${encodeURIComponent(entry.infoHash)}`, { deleteFiles },
    );
  } catch (failure) {
    // A REFUSAL IS SAID, in its code's words (NE-DOIT-PAS-5), and both reads
    // are asked again: the client may have moved before it refused.
    toast?.show({ message: neverHeldWords(failure, "verbs.trackers.remove.refused") });
    // NO ANSWER AT ALL: the request may have been delivered, so both reads are marked stale — the next
    // answer shows the truth — but not asked now: with the network down the tab would be replaced by
    // its failure, and the row that stayed is the truth the reader has.
    if (typeof (failure as { status?: unknown } | null)?.status !== "number") {
      await Promise.all(REFRESHED.map((queryKey) =>
        sharedQueryClient?.invalidateQueries({ queryKey, refetchType: "none" })));
      return;
    }
    await refresh();
    return;
  }
  // HELD IS NOT DONE: the outbox keeps the removal and says so; the entry has
  // not left qBittorrent, and asking the reads again offline would replace the
  // tab with a failure. Nothing more is said until it departs.
  if (answered === HELD) return;
  await refresh();
  toast?.show({
    message: answered === undefined ? say("done", { title: entry.title }) : removedWords(entry, answered),
  });
}

/**
 * Opens the confirmation for one entry.
 *
 * THE ENTRY IS READ WHEN THE CONFIRMATION OPENS — from the cache the tab drew,
 * or asked for when it holds nothing — so the confirmation names what the
 * client holds now. A read the cache's reset cancels opens nothing.
 *
 * @param infoHash The entry's hash.
 * @param tracker The tracker the entry runs on, empty when it runs on none.
 */
export function openRemoveConfirm(infoHash: string, tracker: string, control?: Element | null): void {
  const client = sharedQueryClient;
  if (client === undefined) return;
  // ITS REMOVAL ALREADY IN PROGRESS: nothing is asked over it.
  if (actIsTaken(`torrent-remove:${infoHash}:${tracker}`)) return;
  const held = <Result>(address: string) =>
    client.ensureQueryData({ queryKey: [address], queryFn: async () => read<Result>(address) });
  // THE TAP IS SAID TAKEN while the entry is read: the control is busy until the confirmation opens.
  void whileTaken(`torrent-remove-read:${infoHash}:${tracker}`, say("reading"), control, () => Promise.all([
    askListed(client, async () => read<Schemas["Downloads"]>("/api/v1/acquisition/downloads")),
    held<Schemas["Obligations"]>("/api/v1/acquisition/obligations"),
  ]).then(([downloads, obligations]) => {
    const entry = downloads.downloads.find((one) => entryKey(one) === `${infoHash}:${tracker}`);
    if (entry !== undefined) openConfirm(entry, downloads.downloads, obligations.items);
  }, quietWhenCancelled));
}

/**
 * The standing obligation an entry owes, its rules written or not.
 *
 * @param entry The entry.
 * @param obligations Every obligation.
 * @returns One neither met, broken nor released, or undefined — a BROKEN
 *     obligation is not running, and is never announced as one.
 */
function runningObligation(
  entry: Schemas["Download"], obligations: Schemas["Obligation"][],
): Schemas["Obligation"] | undefined {
  return obligations.find(
    (obligation) => bindsEntry(obligation, entry) && standsOpen(obligation),
  );
}

/**
 * Opens the confirmation, the entry, its siblings and its obligations in hand.
 *
 * @param entry The entry.
 * @param downloads Every entry of the client: those holding its files leave with it.
 * @param obligations Every obligation.
 */
function openConfirm(
  entry: Schemas["Download"], downloads: Schemas["Download"][], obligations: Schemas["Obligation"][],
): void {
  const tracker = entry.tracker;
  // THE SAME FILES UNDER ANOTHER ENTRY leave with this one: the removal ends
  // every share of them, and the confirmation says which.
  const sameFiles = downloads.filter((one) => one.name === entry.name && one !== entry);
  const body: DialogBlock[] = [
    {
      type: "paragraph",
      // AN ENTRY ON NO CONFIGURED TRACKER is named alone.
      runs: [
        { text: entry.title, strong: true },
        ...(tracker === null ? [{ text: say("body") }] : [{ text: say("bodyOn") }, { text: trackerName(tracker), strong: true }]),
        { text: say("bodyFiles") },
      ],
    },
  ];
  // WHICH FILM GOES: one taken in place of another is what this removal is most often for.
  const notAsked = notAskedOf(entry);
  if (notAsked !== null) body.push({ type: "paragraph", runs: [{ text: notAsked, strong: true }] });
  if (sameFiles.length > 0) {
    const trackers = [...new Set(sameFiles.flatMap((one) => one.tracker ?? []))].join(", ");
    const shared = trackers === "" ? say("sharedElsewhere") : say("shared", { trackers });
    body.push({ type: "paragraph", runs: [{ text: shared }] });
  }
  // A RUNNING OBLIGATION IS NAMED, on every tracker the removal ends a share on:
  // removing now closes it before it is met. A PARAGRAPH, not the warning box:
  // the box's bold line fails contrast in the light theme, a debt this
  // confirmation must not add to.
  const owing = [entry, ...sameFiles].flatMap((one) => {
    const bound = runningObligation(one, obligations);
    return bound === undefined ? [] : [{ bound, reached: deadlineReached(one) }];
  });
  for (const { bound, reached } of owing) {
    // RULES NOT WRITTEN (row 1019): no « en cours », no « remplie » — there is no duration to fill.
    const unwritten = stateOf(bound) === "unknown";
    body.push({
      type: "paragraph",
      runs: [
        { text: say(unwritten ? "obligationUnwritten" : "obligation", { tracker: trackerName(bound.sourceTracker) }), strong: true },
        { text: say(unwritten ? "obligationUnwrittenBody" : reached ? "obligationReachedBody" : "obligationBody") },
      ],
    });
  }
  // THE FILES STAY UNLESS THE BOX IS TICKED (journeys 2026-12-25): it opened ticked over a body that
  // named no file and no size, so a confirmation deleted a download nobody had been shown. What ticking
  // it removes is named with its size, and what the server keeps whatever the box says is said before
  // the act, not only in the answer. IN A PARAGRAPH, never a manifest row: a release name is one long
  // word, a manifest row holds a short label on one line, and the name ran past the dialog's edge at
  // phone width.
  let deleteFiles = false;
  body.push({ type: "paragraph", runs: [{ text: say("filesLead") }] });
  body.push({
    type: "paragraph",
    runs: [{ text: entry.name, strong: true }, { text: say("filesSize", { size: sizeOf(entry.sizeBytes) }) }],
  });
  body.push({ type: "paragraph", runs: [{ text: say("filesKeptRule") }] });
  body.push({
    type: "check",
    label: say("deleteFiles"),
    checked: deleteFiles,
    toggle: (checked) => {
      deleteFiles = checked;
    },
  });
  dialog?.open({
    heading: say("heading"),
    body,
    actions: [
      { text: say("confirm"), tone: "danger", run: () => void removeEntry(entry, deleteFiles) },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/* THE ROW SAYS WHICH ENTRY: its hash, and the tracker it runs on, empty for none. */
registerVerb("torrent-remove", (value, element) => {
  const [infoHash, tracker] = value.split(":");
  if (infoHash && tracker !== undefined) openRemoveConfirm(infoHash, tracker, element);
});
