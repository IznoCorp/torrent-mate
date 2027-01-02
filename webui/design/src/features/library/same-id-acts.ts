// An identifier several library folders hold, settled by the operator (§ 8): the read and its two acts.
//
// NOTHING IS CHOSEN FOR HIM. « Même média : garder celui-ci » names the folder that stays and asks before the
// others go, with what they hold and what the kept one lacks; « C'est un autre média » deletes nothing: it opens
// the screen where the folder's identity is chosen.
//
// WHAT WAS SHOWN IS WHAT IS DECIDED ON: each act gives back the state it read (`seen`), and a folder that changed
// since is refused by the server; the list is then read again.
import i18next from "i18next";
import { useQuery, type QueryClient } from "@tanstack/react-query";
import { sizeOf } from "../../lib/byte-size";
import type { Schemas } from "../../lib/contract-schemas";
import { takeAct } from "../../lib/act-taken";
import { fly } from "../../lib/acts-in-flight";
import { keptReason } from "../../lib/kept-reason";
import { sayQueued } from "../../lib/queued-acts";
import { HELD, read, send } from "../../lib/query-client";
import type { Rights } from "../../lib/rights";
import { dialog, screens, toast } from "../../lib/shell-doors";
import { deletionFailureWords, neverHeldWords } from "../../lib/unsent-words";
import { registerVerb } from "../../lib/verbs";
import type { DialogBlock } from "../../ui/dialog/contract";
import { anotherStays, sayAnotherStays } from "./delete-dialog";
import { DECISIONS_KEY, SAME_ID_KEY } from "../../lib/query-keys";

export type SameIdMedium = Schemas["SameIdMedium"];
export type SameIdFolder = Schemas["SameIdFolder"];

/** The identifiers several folders hold. */
export const sameIdQuery = {
  queryKey: SAME_ID_KEY,
  queryFn: async () => read<SameIdMedium[]>("/api/v1/library/duplicates"),
  right: "library.delete" as const,
};

/** The identifiers several folders hold, for the page. */
export function useSameId() {
  return useQuery(sameIdQuery);
}

/** Both acts under one name: while one is out, no other leaves, and the section draws every answer held. */
export const SETTLING = "library-same-id";

/** How many episodes a sentence names before it counts the rest. */
const NAMED_EPISODES = 8;

/** One sentence of this subject. */
function say(key: string, options?: Record<string, string | number>): string {
  return i18next.t(`screens.library.sameId.${key}`, options);
}

/**
 * A medium's key on its controls.
 *
 * @param medium The medium.
 * @returns `kind:provider:id`.
 */
export function sameIdKey(medium: SameIdMedium): string {
  return `${medium.kind}:${medium.ref.provider}:${medium.ref.providerId}`;
}

/**
 * Episodes in a sentence: the first ones named, the rest counted.
 *
 * @param episodes The episodes, in order.
 * @returns « S01E02, S01E03 et 4 autres ».
 */
export function episodesNamed(episodes: readonly string[]): string {
  const shown = episodes.slice(0, NAMED_EPISODES).join(", ");
  const rest = episodes.length - NAMED_EPISODES;
  return rest > 0 ? say("andOthers", { shown, count: rest }) : shown;
}

/**
 * The episodes some folders hold and others do not.
 *
 * @param held The folders asked about.
 * @param without The folders compared with.
 * @returns The episodes, in order, each once.
 */
export function episodesMissingFrom(held: readonly SameIdFolder[], without: readonly SameIdFolder[]): string[] {
  const there = new Set(without.flatMap((one) => one.episodes));
  return [...new Set(held.flatMap((one) => one.episodes))].filter((one) => !there.has(one)).sort();
}

/**
 * Whether « keep this one » can be offered on a folder: every folder is readable, the others would go, and the one
 * that stays is this medium (one whose NFO names another is no copy of the others).
 *
 * @param medium The medium.
 * @param folder The folder.
 * @returns True when the server would take it as it is read now.
 */
export function keepable(medium: SameIdMedium, folder: SameIdFolder): boolean {
  if (folder.kept === "another_medium" || medium.folders.some((one) => one.block !== null)) return false;
  // A FOLDER THAT IS ANOTHER MEDIUM stays whatever is kept: it holds nothing back, and is nothing to delete.
  const copies = medium.folders.filter((one) => one !== folder && one.kept !== "another_medium");
  return copies.every((one) => one.kept === null) && (copies.length > 0 || medium.folders.length === 1);
}

/**
 * Whether « this is another medium » can be offered: the account can finish what it starts.
 *
 * The act leaves a decision waiting. Without `pipeline.control` the account cannot settle it, and without
 * `acquisition.see.others` its list does not hold the decision of a library folder.
 *
 * @param rights What the account may do.
 * @returns True when it holds both.
 */
export function mayReidentify(rights: Rights): boolean {
  return rights.holds("pipeline.control") && rights.holds("acquisition.see.others");
}

/**
 * Asks before the other folders go: which stays, which go with what they hold, and what the kept one lacks.
 *
 * @param client The cache.
 * @param medium The medium.
 * @param kept The folder that stays.
 */
function askToKeep(client: QueryClient, medium: SameIdMedium, kept: SameIdFolder): void {
  const going = medium.folders.filter((one) => one !== kept && one.kept !== "another_medium");
  const staying = medium.folders.filter((one) => one !== kept && one.kept === "another_medium");
  const lost = episodesMissingFrom(going, [kept]);
  const others = going.reduce((sum, one) => sum + one.otherFiles, 0);
  const text = (sentence: string): DialogBlock => ({ type: "paragraph", runs: [{ text: sentence }] });
  const body: DialogBlock[] = [
    { type: "paragraph", runs: [{ text: say("confirm.kept"), strong: true }, { text: `${kept.disk} · ${kept.folder}` }] },
  ];
  if (going.length > 0) {
    body.push(text(say("confirm.going")), {
      type: "manifest",
      entries: going.map((one) => ({
        text: `${one.disk} · ${one.folder}`,
        value: say("confirm.value", { count: one.videos, size: sizeOf(one.sizeBytes) }),
      })),
    });
  } else body.push(text(say("confirm.entriesOnly")));
  if (lost.length > 0)
    body.push({ type: "warning", strong: say("confirm.lostStrong"), text: say("confirm.lost", { episodes: episodesNamed(lost) }) });
  // The kept one is named too: the language only the others are known to have may be the one that goes.
  const unnamed = [kept, ...going].filter((one) => one.audioUnnamed);
  if (going.length > 0 && unnamed.length > 0)
    body.push({ type: "warning", strong: say("confirm.audioUnnamedStrong"), text: say("confirm.audioUnnamed", { folders: unnamed.map((one) => one.folder).join(", ") }) });
  if (others > 0) body.push(text(say("confirm.others", { count: others })));
  if (medium.emptyEntries > 0) body.push(text(say("emptyEntries", { count: medium.emptyEntries })));
  if (staying.length > 0) body.push(text(anotherStays(medium.title, staying.map((one) => one.folder))));
  if (going.length > 0) body.push(text(say("confirm.allOrNone")));
  dialog?.open({
    heading: say("confirm.heading", { title: medium.title }),
    body,
    actions: [
      { text: say(going.length > 0 ? "confirm.act" : "confirm.actEntries"), tone: "danger", run: () => void fly(SETTLING, kept.id, () => keepOne(client, medium, kept)) },
      { text: say("confirm.cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/** What an act on a medium sends: its identity and the state it was shown in. */
function asked(medium: SameIdMedium): Record<string, unknown> {
  return { ref: medium.ref, kind: medium.kind, seen: medium.seen };
}

/**
 * Keeps one folder: the others are deleted, or every one is kept and why is said.
 *
 * @param client The cache.
 * @param medium The medium.
 * @param kept The folder that stays.
 */
async function keepOne(client: QueryClient, medium: SameIdMedium, kept: SameIdFolder): Promise<void> {
  const end = takeAct(SETTLING, say("deleting", { title: medium.title }));
  if (end === null) return;
  try {
    const answer = await send<Schemas["LibraryDeletion"]>(
      "POST", "/api/v1/library/duplicates/keep", { ...asked(medium), keep: kept.id });
    if (answer === HELD || answer === undefined) return;
    if (answer.outcome === "queued") sayQueued("keep_folder", medium.title, answer.act);
    else if (answer.outcome === "deleted" && answer.foldersOfAnotherMedium.length > 0) sayAnotherStays(medium.title, answer.foldersOfAnotherMedium);
    else if (answer.outcome === "deleted") toast?.show({
      message: `${say("deleted", { title: medium.title })}${answer.plexFollows ? i18next.t("acts.end.plexFollows") : ""}`,
    });
    else
      dialog?.open({
        heading: say("keptHeading", { title: medium.title }),
        body: [
          { type: "paragraph", runs: [{ text: keptReason(answer) }] },
          { type: "paragraph", runs: [{ text: say(answer.foldersDeleted + answer.foldersPartlyDeleted > 0 ? "keptPartly" : "keptAll") }] },
        ],
        actions: [{ text: say("close"), tone: "ghost", dismiss: true }],
      });
  } catch (failure) {
    toast?.show({ message: deletionFailureWords(failure, "screens.library.sameId.refused") });
  } finally {
    // READ AGAIN WHATEVER CAME: a refusal says the folders changed, a lost answer may have deleted them.
    const reads = ["duplicates", "items", "categories", "incomplete", "membership"].map((one) => `/api/v1/library/${one}`);
    await client.invalidateQueries({ predicate: ({ queryKey }) => reads.includes(String(queryKey[0])) });
    end();
  }
}

/**
 * Sends a folder to identification, then opens the screen where its identity is chosen.
 *
 * @param client The cache.
 * @param medium The medium.
 * @param folder The folder that is another one.
 * @param control The control tapped.
 */
async function another(client: QueryClient, medium: SameIdMedium, folder: SameIdFolder, control: Element): Promise<void> {
  const end = takeAct(SETTLING, say("identifying", { folder: folder.folder }), control);
  if (end === null) return;
  try {
    const answer = await send<{ folder: string }>(
      "POST", "/api/v1/library/duplicates/reidentify", { ...asked(medium), folder: folder.id });
    if (answer === HELD || answer === undefined) return;
    // THE DECISION IS IN THE CACHE BEFORE ITS SCREEN READS IT (as « Corriger » does).
    await client.refetchQueries({ queryKey: DECISIONS_KEY });
    screens.resolution(answer.folder);
  } catch (failure) {
    void client.invalidateQueries({ queryKey: sameIdQuery.queryKey });
    toast?.show({ message: neverHeldWords(failure, "screens.library.sameId.identifyRefused") });
  } finally {
    end();
  }
}

/**
 * Declares the two acts to the tap registry.
 *
 * @param client The cache the list is read from.
 */
export function installSameIdVerbs(client: QueryClient): void {
  /** The medium and the folder a control names, as the page read them. */
  const named = (folderId: string, control: HTMLElement) => {
    const medium = client.getQueryData<SameIdMedium[]>(sameIdQuery.queryKey)
      ?.find((one) => sameIdKey(one) === control.dataset.sameIdMedium);
    const folder = medium?.folders.find((one) => one.id === folderId);
    return medium === undefined || folder === undefined ? null : { medium, folder };
  };
  registerVerb("same-id-keep", (folderId, control) => {
    const found = named(folderId, control);
    if (found !== null) askToKeep(client, found.medium, found.folder);
  });
  registerVerb("same-id-another", (folderId, control) => {
    const found = named(folderId, control);
    return found === null ? undefined
      : fly(SETTLING, folderId, () => another(client, found.medium, found.folder, control));
  });
}
