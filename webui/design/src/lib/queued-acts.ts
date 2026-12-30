// AN ACT THAT WAITS ITS TURN — said at the tap, shown while it waits, taken back while it can be, its end said.
//
// A legitimate act is never answered « busy » (product-intent § 6): what a run, a dispatch or a tunnel holds is
// deleted, abandoned or sent back once it is free. The server keeps the queue; this module reads it, words it and
// takes an act back. `ui/queued-acts` draws it where it was asked and in Système; `app/queued-acts-watch` keeps it
// read on every page and says each end.
import i18next from "i18next";
import { useQuery, type QueryClient } from "@tanstack/react-query";
import { takeAct } from "./act-taken";
import { askedHere, askedOutcomes, claimAsked, keepAsked, sayInTurn, takeAsked } from "./asked-outcomes";
import type { Schemas } from "./contract-schemas";
import { keptReason } from "./kept-reason";
import { HELD, read, send, sharedQueryClient } from "./query-client";
import { refusalKey, refusalWords, type RefusalCode } from "./refusal";
import { toast } from "./shell-doors";
import { neverHeldWords } from "./unsent-words";
import { registerVerb } from "./verbs";

/** One act that waited its turn. */
export type QueuedAct = Schemas["QueuedAct"];
/** What was asked. */
export type ActVerb = QueuedAct["verb"];

/** Where the acts are read. */
const ADDRESS = "/api/v1/acts";

/** The acts the reader may see: those that wait or run, then those ended in the last day. */
export const queuedActsQuery = {
  queryKey: [ADDRESS],
  queryFn: async () => read<{ acts: QueuedAct[] }>(ADDRESS),
};

/** The acts, for a surface. */
export function useQueuedActs() {
  return useQuery(queuedActsQuery);
}

/** The acts whose end this page has taken to say: the list still holds each one for a day. */
const said = new Set<string>();

/** One sentence of this subject. */
function say(key: string, options?: Record<string, string | number>): string {
  return i18next.t(`acts.${key}`, options);
}

/**
 * Remembers the acts just queued, and reads the queue again: an end met without having been seen waiting is said too,
 * the page loaded again meanwhile or not.
 *
 * AN ACT MAY END BEFORE THE ANSWER THAT NAMES IT LANDS, its end told by an event and said here or by another tab: kept
 * as owed again, its « supprimé » was said a second time, and « attend son tour » in between.
 *
 * @param acts The acts the layer answered.
 * @returns How many of them still have an end to say.
 */
function remember(acts: readonly (string | null)[]): number {
  // THE ACT NAMES ITS MEDIUM ITSELF when it ends: no title is kept beside it.
  for (const act of acts) if (act !== null && !askedHere(act)) keepAsked(act, { kind: "act", title: "" });
  const owed = askedOutcomes();
  const over = acts.filter((act) => act !== null && (said.has(act) || owed[act] === undefined));
  void sharedQueryClient?.invalidateQueries({ queryKey: queuedActsQuery.queryKey });
  return acts.length - over.length;
}

/**
 * Says that an act waits its turn.
 *
 * @param verb What was asked.
 * @param title The medium.
 * @param act The act the layer queued.
 */
export function sayQueued(verb: ActVerb, title: string, act: string | null): void {
  if (remember([act]) === 0) return;
  toast?.show({ message: say("taken", { what: say(`what.${verb}`), title }) });
}

/**
 * Says that a correction waits its turn, and reads the queue that shows it.
 *
 * ITS END IS ITS JOURNEY'S TO SAY: nothing is kept as owed, or the watch would wait for an act that never ends there.
 *
 * @param verb What was asked.
 * @param title The medium.
 */
export function sayWaiting(verb: ActVerb, title: string): void {
  void sharedQueryClient?.invalidateQueries({ queryKey: queuedActsQuery.queryKey });
  toast?.show({ message: say("taken", { what: say(`what.${verb}`), title }) });
}

/**
 * Says that several deletions wait their turn.
 *
 * @param acts The acts the layer queued.
 */
export function sayQueuedMany(acts: readonly (string | null)[]): void {
  const waiting = remember(acts);
  if (waiting > 0) toast?.show({ message: say("takenMany", { count: waiting }) });
}

/** The state an act is drawn in: where it stands, or what became of it. */
export type ActState = "queued" | "running" | NonNullable<QueuedAct["outcome"]>;

/**
 * Where an act stands.
 *
 * @param act The act.
 * @returns Its state while it is open, else its outcome.
 */
export function actState(act: QueuedAct): ActState {
  return act.state === "settled" ? act.outcome ?? "interrupted" : act.state;
}

/**
 * Whether an act has not ended.
 *
 * @param act The act.
 * @returns True while it waits or runs.
 */
export function isOpenAct(act: QueuedAct): boolean {
  return act.state !== "settled";
}

/**
 * Whether a deletion stopped half way with something still there: it waits for the person to finish it.
 *
 * @param act The act.
 * @returns True while the server says what remains.
 */
export function isCutShort(act: QueuedAct): boolean {
  return act.reason === "library.deletion_cut_short" && act.videosLeft !== null;
}

/** The refusals that mean the medium, or the correction, is no longer what was confirmed. */
const CHANGED: readonly string[] = [
  "library.folders_changed", "media.ambiguous", "library.folder_unreadable", "library.correction_gone",
  "library.file_not_waiting",
];

/**
 * Why an act was refused at its turn.
 *
 * @param act The act.
 * @returns The interface's words for it: a file that cannot be renamed says why, as it does when refused at once.
 */
function refusedBecause({ reason: code, correctionBlock }: QueuedAct): string {
  if (correctionBlock !== null) return refusalWords({ code, params: { reason: correctionBlock } }, "acts.end.refusedPlain");
  if (code === "library.folders_changed") return say("end.changed");
  const key = code === null ? null : refusalKey(code as RefusalCode);
  return key !== null && i18next.exists(key) ? i18next.t(key) : say("end.refusedPlain");
}

/**
 * Why an entry of the staging's quarantine stays there, in the interface's words.
 *
 * @param reason The server's reason.
 * @returns The sentence.
 */
export function quarantineKeptWords(reason: string | null): string {
  const key = `screens.maintenance.quarantine.kept.${reason ?? "failed"}`;
  return i18next.t(i18next.exists(key) ? key : "screens.maintenance.quarantine.kept.failed");
}

/**
 * What remains of a deletion cut short, and how to finish it.
 *
 * « SUPPRIMEZ CE MÉDIA » IS NEVER SAID OF ONE THE READER KEEPS, nor once other files came in its folder.
 *
 * @param act The act.
 * @returns The sentences.
 */
function cutShortWords({ title, verb, videosLeft, videosBefore, foldersLeft, folderKept, filedAgain }: QueuedAct): string {
  const count = videosLeft ?? 0;
  // A folder is named as the duplicates' page names it.
  const named = (folder: string): string => folder.replace(":", " · ");
  const facts = { title, count, before: videosBefore ?? 0 };
  const videos = count === 0 ? say("end.cutShort.noVideo", { title })
    : filedAgain ? say("end.cutShort.filedAgain", facts)
      : verb === "keep_folder"
        ? say("end.cutShort.keep_folder", { ...facts, folder: named(folderKept ?? ""), button: i18next.t("screens.library.sameId.keep") })
        : say("end.cutShort.delete_library", facts);
  if (foldersLeft.length === 0) return videos;
  return `${videos} ${say("end.cutShort.folders", { count: foldersLeft.length, folders: foldersLeft.map(named).join(", ") })}`;
}

/** The reasons a return leaves files kept, each with a sentence of its own; any other is a disk's refusal. */
const RETURN_KEPT = ["names_another", "episode_gone", "episode_unsure"] as const;

/**
 * What became of an act, in one sentence.
 *
 * @param act An act that ended.
 * @returns The sentence.
 */
export function endWords(act: QueuedAct): string {
  const { title, verb, reason } = act;
  const state = actState(act);
  if (state === "done") {
    // GONE FROM THE STAGING IS NOT ALWAYS GONE: a run or a tunnel may have filed it meanwhile.
    const left = verb === "discard_staged" || verb === "delete_staged" ? "end.nothingLeftStaged" : "end.nothingLeft";
    // PLEX IS SAID APART: the folders are gone, and its own scan may outlast a large copy.
    return `${say(reason === null ? `end.${verb}` : left, { title })}${act.plexFollows ? say("end.plexFollows") : ""}`;
  }
  if (state === "kept" && verb === "delete_quarantined") return say("end.kept", { title, reason: quarantineKeptWords(reason) });
  // BACK IN PART: what went back is no failure, and what stays says why.
  if (state === "kept" && verb === "return_quarantined") {
    return say(`end.returnKept.${RETURN_KEPT.find((one) => one === reason) ?? "not_moved"}`, { title });
  }
  if (state === "kept" && verb === "restore_reclassified") return say("end.restoredInPart", { title });
  if (state === "kept") {
    const kept = keptReason({
      reason: reason as Schemas["LibraryDeletion"]["reason"], owedUntil: act.owedUntil, tracker: act.tracker,
    });
    const gone = act.foldersDeleted;
    const some = gone > 0
      ? i18next.t(`verbs.library.delete.${gone > 1 ? "keptAfterSomeMany" : "keptAfterSomeOne"}`, { count: gone }) : "";
    // A FOLDER HALF GONE IS SAID TOO, as the deletion done at once says it: the medium is no longer whole.
    const part = act.foldersPartlyDeleted > 0 ? ` ${i18next.t("screens.library.sameId.keptPartly")}` : "";
    return say("end.kept", { title, reason: `${kept}${some}${part}` });
  }
  if (state === "refused") {
    // THESE SAY THEMSELVES THAT NOTHING WAS DONE; the changed one has its own words, which do not.
    const saysIt = CHANGED.includes(String(reason)) && reason !== "library.folders_changed";
    return say(saysIt ? "end.refusedSaid" : "end.refused", { title, reason: refusedBecause(act) });
  }
  if (isCutShort(act)) return cutShortWords(act);
  if (reason === "library.deletion_unproven") return say("end.unproven", { title });
  return say("end.interrupted", { title });
}

/**
 * What a line says under an act's title.
 *
 * @param act The act.
 * @returns What was asked and why it waits, or what became of it.
 */
export function lineWords(act: QueuedAct): string {
  if (!isOpenAct(act)) return endWords(act);
  const said = act.state === "running" ? say("working") : say(`wait.${act.waitReason ?? "none"}`);
  const what = say(`what.${act.verb}`);
  return `${what.charAt(0).toUpperCase()}${what.slice(1)} · ${said}`;
}

/**
 * The acts whose end is to be said: seen open before, or just asked here, by this reader, and ended now.
 *
 * @param before The acts as last read; undefined before the first read.
 * @param now The acts as read now.
 * @returns The acts that ended since.
 */
export function endedSince(before: readonly QueuedAct[] | undefined, now: readonly QueuedAct[]): QueuedAct[] {
  const open = new Set((before ?? []).filter(isOpenAct).map((act) => act.uid));
  const asked = askedOutcomes();
  const ended = now.filter((act) =>
    !isOpenAct(act) && !said.has(act.uid) && (open.has(act.uid) || asked[act.uid] !== undefined));
  for (const act of ended) said.add(act.uid);
  return ended;
}

/** The reads an act's end moves: what left the library or the staging, and what was filed. */
const MOVED: readonly string[] = [
  "/api/v1/library/items", "/api/v1/library/index", "/api/v1/library/categories", "/api/v1/library/incomplete", "/api/v1/library/membership",
  "/api/v1/library/duplicates", "/api/v1/library/off-catalogue", "/api/v1/media", "/api/v1/acquisition/to-handle", "/api/v1/acquisition/releases",
  "/api/v1/staging/media", "/api/v1/staging/quarantine", "/api/v1/decisions/",
];

/**
 * Says the end of the reader's own acts, and reads again what they moved.
 *
 * @param client The cache.
 * @param ended The acts that ended.
 */
export function sayEnds(client: QueryClient, ended: readonly QueuedAct[]): void {
  if (ended.length === 0) return;
  void client.invalidateQueries({ predicate: ({ queryKey }) => MOVED.includes(String(queryKey[0])) });
  const mine = ended.filter((act) => act.mine);
  // ONE MESSAGE HOLDS ALL OF THEM: a second one would cover the first before it was read.
  if (mine.length === 0) return;
  // SAID ONCE ON THIS DEVICE, by the first tab that takes it out of what is owed, whichever learns of it first. One not
  // kept as owed yet, its own answer still on the way or asked on another device, is kept so here: said, it stays said.
  for (const { uid } of mine) if (!askedHere(uid)) keepAsked(uid, { kind: "act", title: "" });
  sayInTurn(() => claimAsked(mine.map(({ uid }) => uid), (taken) =>
    mine.filter(({ uid }) => taken.includes(uid)).map(endWords).join(" ") || null));
}

/**
 * Takes back an act that still waits.
 *
 * @param client The cache.
 * @param uid The act.
 * @param control The control tapped.
 */
async function cancel(client: QueryClient, uid: string, control: Element): Promise<void> {
  const act = client.getQueryData<{ acts: QueuedAct[] }>(queuedActsQuery.queryKey)?.acts.find((one) => one.uid === uid);
  const end = takeAct(`queued-act-cancel:${uid}`, null, control);
  if (act === undefined || end === null) return end?.();
  try {
    const answer = await send("DELETE", `${ADDRESS}/${encodeURIComponent(uid)}`);
    if (answer !== HELD) {
      takeAsked(uid);
      // IT LEAVES THE LIST AT ONCE: taken back, it is listed no more.
      client.setQueryData<{ acts: QueuedAct[] }>(queuedActsQuery.queryKey, (held) =>
        held === undefined ? held : { acts: held.acts.filter((one) => one.uid !== uid) });
      toast?.show({ message: say("cancelled", { title: act.title }) });
    }
  } catch (failure) {
    toast?.show({ message: neverHeldWords(failure, "acts.cancelRefused") });
  } finally {
    // ITS SUBJECT CAN BE CHOSEN AGAIN: the quarantine marks an entry whose deletion waits.
    if (act.verb === "delete_quarantined" || act.verb === "return_quarantined") void client.invalidateQueries({ queryKey: ["/api/v1/staging/quarantine"] });
    await client.invalidateQueries({ queryKey: queuedActsQuery.queryKey });
    end();
  }
}

/**
 * Declares « Annuler » on an act that waits to the tap registry.
 *
 * @param client The cache the acts are read from.
 */
export function installQueuedActVerbs(client: QueryClient): void {
  registerVerb("queued-act-cancel", (uid, control) => cancel(client, uid, control));
}
