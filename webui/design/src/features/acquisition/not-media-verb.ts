// « Ce n'est pas un média » — a folder the operator says is not a medium
// (ruling 5).
//
// THE DESTINATIONS ARE THE CONFIGURATION'S, never this module's: the choice
// offers what the layer answers for the sort's non-media staging directories,
// and the folder is filed where the sort files that category. Its card leaves
// the acquisitions, and he does not see it again.
//
// THE FOLDER IS NAMED, THE STAGED MEDIUM IS ADDRESSED. The words show the folder; the filing is
// addressed by the `mediaId` the tapped act carried (the waiting decision's, or the opening card's),
// never the folder's name. A tap that names no staged medium is refused before any choice.
//
// THE UNDO IS THE INVERSE OPERATION. The reclassification is sent at once and
// its « Annuler » asks the layer to put the folder back — every resolve has its
// inverse (`backend-demands-architecture.md` § 9, demand C) — rather than
// holding the send, which is the shape an act with no inverse needs.
import i18next from "i18next";
import { CancelledError } from "@tanstack/react-query";
import { read, sharedQueryClient } from "../../lib/query-client";
import { heldRights } from "../../lib/account";
import { registerVerb } from "../../lib/verbs";
import { alreadyDoneWords } from "../../lib/already-done";
import { refusalWords } from "../../lib/refusal";
import { folderTitle } from "../../lib/titles";
import { undoable } from "../../lib/undo";
import { queuedAct, sendVerb, type VerbOutcome } from "./verb-outcome";
import { sayQueued } from "../../lib/queued-acts";
import { bridge, icons, panel, toast } from "../../lib/shell-doors";
import { STAGED_MEDIUM, carriedMedium, heldMediaIdOf, stagedMediaAddress, stagedMediumOf } from "../../lib/queue";
import { store } from "../../lib/store-access";
import { heldCards, searchesOn } from "./abandon-verb";
import { JOURNEY_ID, carriedId, idOn } from "../../lib/act-ids";
import { sharedFolderQuery, type FolderPart, type SharedFolder } from "../../lib/staged-removal";
import { CHOICES_STAND, registerProducer, type PanelBlock, type PanelDescriptor } from "../../ui/panel/contract";
import type { Schemas } from "../../lib/contract-schemas";
import { DECISIONS_KEY, QUEUE_KEY, RELEASES_KEY, STAGING_KEY } from "../../lib/query-keys";

type Destination = Schemas["StagingDestination"];

/** Where the destinations are read, and cached. */
const DESTINATION_READ = ["/api/v1/staging/destinations"];

/** The reads a reclassified folder moves: the queue, the staging area, its question, and its follow's releases. */
const LEFT = [
  QUEUE_KEY, STAGING_KEY, DECISIONS_KEY, RELEASES_KEY,
];

// Between the folder and the destination in a choice's target: a folder name
// is the operator's disk, a destination a configured directory name. And between the staged medium
// and the folder in the choice panel's subject: a staged medium's id holds none.
const SEPARATOR = "|";

/**
 * Asks the reads a reclassification moves again.
 */
async function readAgain(): Promise<void> {
  for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey });
}

/**
 * A staged folder several journeys share, as the choice read it.
 *
 * @param mediaId The staged medium.
 * @returns It; undefined for a folder of one journey.
 */
function sharedOf(mediaId: string): SharedFolder | undefined {
  const read = sharedQueryClient?.getQueryData<SharedFolder>(sharedFolderQuery(mediaId).queryKey);
  return read?.others || read?.journeys?.length ? read : undefined;
}

/**
 * What the choice offers: the destinations; where several journeys share the folder, those of each, then of them all.
 *
 * @param shared The folder they share; undefined for a folder of one.
 * @param destinations Builds the actions, for one journey or for the folder.
 * @returns The blocks.
 */
function choices(shared: SharedFolder | undefined, destinations: (part: FolderPart | null) => PanelBlock): PanelBlock[] {
  if (shared === undefined) return [destinations(null)];
  const each = shared.parts.flatMap((part): PanelBlock[] => [
    { type: "note", text: part.label },
    ...(part.staying.length === 0 ? [] : [{
      type: "note" as const,
      text: `${i18next.t("verbs.acquisition.stagedRemoval.staying")} ${part.staying.map((one) => one.split("/").pop()).join(", ")}`,
    }]),
    destinations(part),
  ]);
  // HOLDING FILES OF ACCOUNTS NOT SEEN HERE, it cannot go whole: the server refuses it.
  if (shared.others) return each;
  return [...each, { type: "note", text: i18next.t("panels.notMedia.whole", { label: shared.label }) }, destinations(null)];
}

/**
 * Which sentence opens the choice.
 *
 * @param shared The folder several journeys share; undefined for a folder of one.
 * @returns Its key.
 */
function metaOf(shared: SharedFolder | undefined): "meta" | "metaShared" | "metaOthers" | "metaOthersOnly" {
  if (shared === undefined) return "meta";
  if (!shared.others) return "metaShared";
  return shared.parts.length === 0 ? "metaOthersOnly" : "metaOthers";
}

/**
 * Builds the choice: one action per destination the configuration declares.
 *
 * @param subject The staged medium and the folder, as `openNotMediaChoice` joins them.
 * @returns The descriptor, or null while the destinations are not read yet.
 */
function choicePanel(subject?: string): PanelDescriptor | null {
  const offered = sharedQueryClient?.getQueryData<Destination[]>(DESTINATION_READ);
  // DECIDING FOR THE PIPELINE IS A RIGHT: withdrawn while the choice stands, it leaves nothing to choose.
  if (!subject || offered === undefined || !heldRights().holds("pipeline.control")) return null;
  const at = subject.indexOf(SEPARATOR);
  const mediaId = subject.slice(0, at);
  const folder = subject.slice(at + SEPARATOR.length);
  const goesOn = heldCards().some((card) => card.mediaId === mediaId && searchesOn(card));
  const shared = sharedOf(mediaId);
  return {
    title: i18next.t("panels.notMedia.title"),
    meta: i18next.t(`panels.notMedia.${metaOf(shared)}`, { folder: folderTitle(folder) })
      + (goesOn ? i18next.t("verbs.acquisition.abandon.bodyFollow") : ""),
    blocs: choices(shared, (part) => ({
      type: "actions",
      actions: offered.map((destination) => ({
        text: destination.name,
        icone: icons.folder,
        target: {
          reclassify: `${folder}${SEPARATOR}${destination.name}`,
          [STAGED_MEDIUM]: carriedMedium(mediaId),
          ...(part === null ? {} : { [JOURNEY_ID]: carriedId(part.journeyId) }),
        },
      })),
    })),
  };
}

/**
 * The staged medium a tapped act names: the one it carried, else the one the folder's held cards serve.
 *
 * @param folder The folder.
 * @param element The element tapped.
 * @returns The `mediaId`, or null when none is named.
 */
function tappedMedium(folder: string, element: HTMLElement | undefined): string | null {
  const carried = stagedMediumOf(element);
  if (carried !== undefined) return carried;
  if (sharedQueryClient === undefined) return null;
  const scenario = String(store.read().state.scen) === "loaded" ? "loaded" : "";
  return heldMediaIdOf(sharedQueryClient, scenario, folder);
}

/** Says a tap that names no staged medium did nothing. */
function refuseUnnamed(): void {
  toast?.show({ message: i18next.t("verbs.acquisition.failed") });
}

/**
 * Files one folder under a destination, then offers to put it back — or says it is held, waits its turn, is refused, or
 * failed.
 *
 * @param folder The folder.
 * @param destination The destination's name.
 * @param mediaId The staged medium the choice carried.
 * @param journeyId The journey said to be no medium, where several share the folder.
 */
async function reclassify(folder: string, destination: string, mediaId: string, journeyId: string | null): Promise<void> {
  // ONE SEASON OF THE FOLDER IS NAMED BY WHAT IT IS, never by the folder the others stay in.
  const shared = sharedOf(mediaId);
  const title = shared?.parts.find((one) => one.journeyId === journeyId)?.label ?? folderTitle(folder);
  // THE WHOLE OF A SHARED FOLDER is asked with every journey it was shown to hold.
  const named = journeyId === null ? (shared === undefined ? {} : { journeys: shared.journeys }) : { journeyId };
  const path = stagedMediaAddress(mediaId, "reclassify");
  const sent = await sendVerb<{ destination?: string; mediaId?: string }>("POST", path, { destination, ...named });
  // HELD: the outbox keeps the filing, the folder has not moved, and there is nothing to undo yet.
  if (sent.kind === "held") return void toast?.show({ message: i18next.t("verbs.acquisition.held") });
  if (sent.kind === "refused") {
    const done = alreadyDoneWords(sent.failure, "sorted");
    if (done !== undefined) await readAgain();
    return void toast?.show({ message: done ?? refusalWords(sent.failure, "verbs.acquisition.refused") });
  }
  if (sent.kind === "failed") return void toast?.show({ message: i18next.t("verbs.acquisition.failed") });
  // A RUN IS AT WORK (§ 6): the folder is filed once it is over, and its end is said then.
  const queued = queuedAct(sent.answer);
  if (queued !== null) return sayQueued("reclassify_staged", title, queued);
  await readAgain();
  toast?.show(undoable({
    said: i18next.t("verbs.acquisition.reclassified", { title, destination: sent.answer?.destination ?? destination }),
    // THE UNDO IS ADDRESSED BY THE ID THE FILING ANSWERED (row 106): the medium is no longer at
    // the folder's old address, and its id where it was filed hashes a path the client cannot compose.
    // An answer that names none leaves nothing to address, and the undo says it failed.
    undo: async () => {
      const undone = await undoAt(sent.answer?.mediaId);
      if (undone.kind === "held") return "held";
      if (undone.kind === "refused") {
        const done = alreadyDoneWords(undone.failure, "restored");
        if (done === undefined) return { refused: refusalWords(undone.failure, "verbs.acquisition.refused") };
        await readAgain();
        return { over: done };
      }
      if (undone.kind === "failed") return { refused: i18next.t("verbs.acquisition.failed") };
      const waits = queuedAct(undone.answer);
      if (waits !== null) {
        sayQueued("restore_reclassified", title, waits);
        return "queued";
      }
      await readAgain();
      // BACK IN PART: another file has the place of the rest, which the same undo brings once it is free.
      const left = undone.answer?.left?.length ?? 0;
      return left === 0 ? "done" : { refused: i18next.t("verbs.acquisition.reclassifyPartUndone", { title, count: left }) };
    },
    undone: i18next.t("verbs.acquisition.reclassifyUndone", { title }),
  }));
}

/**
 * Puts a reclassified medium back, addressed by its id where it was filed.
 *
 * @param mediaId The id the filing answered, if any.
 * @returns How the restore ended; failed, and nothing sent, without an id.
 */
function undoAt(mediaId: string | undefined): Promise<VerbOutcome<{ left?: string[] }>> {
  if (mediaId === undefined) return Promise.resolve({ kind: "failed" });
  return sendVerb("DELETE", stagedMediaAddress(mediaId, "reclassify"));
}

registerProducer("not-media", { produce: choicePanel, followsEvents: false, because: CHOICES_STAND });

/**
 * Reads the destinations and who shares the folder, then offers them for one folder.
 *
 * A read CANCELLED — the cache cleared under it — opens nothing and says
 * nothing; any other failure is left to surface.
 *
 * @param folder The folder.
 * @param mediaId The staged medium the tapped act named; null where it named none, refused at once.
 */
function openNotMediaChoice(folder: string, mediaId: string | null): void {
  if (mediaId === null) return refuseUnnamed();
  if (sharedQueryClient === undefined) return;
  void Promise.all([
    sharedQueryClient.fetchQuery({ queryKey: DESTINATION_READ, queryFn: () => read<Destination[]>(DESTINATION_READ[0]), staleTime: 0 }),
    sharedQueryClient.fetchQuery({ ...sharedFolderQuery(mediaId), staleTime: 0 }),
  ]).then(() => panel.produce("not-media", `${mediaId}${SEPARATOR}${folder}`), (failure: unknown) => {
      if (!(failure instanceof CancelledError)) throw failure;
    });
}

// The exit on the candidates screen.
registerVerb("not-media", (folder, element) => openNotMediaChoice(folder, tappedMedium(folder, element)));

// A destination chosen: ONE SETTLEMENT for the two entries the journey stacked
// — the choice and the candidates screen — so the operator is back on
// « À traiter »; the choice is closed without unwinding (`close(true)`), as the
// identification's own settlement does.
registerVerb("reclassify", (target, element) => {
  // READ BEFORE THE CHOICE CLOSES, off the act tapped.
  const mediaId = stagedMediumOf(element) ?? null;
  const journeyId = idOn(element, "journeyId");
  const at = target.lastIndexOf(SEPARATOR);
  const entries = (panel.isOpen() ? 1 : 0) + 1;
  panel.close(true);
  bridge.rewind(entries);
  if (mediaId === null) return refuseUnnamed();
  return reclassify(target.slice(0, at), target.slice(at + SEPARATOR.length), mediaId, journeyId);
});
