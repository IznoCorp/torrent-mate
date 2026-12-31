// WHAT A REMOVAL OF A STAGED FOLDER TAKES — read, shown, then asked for word for word.
//
// SEVERAL JOURNEYS CAN SHARE ONE FOLDER: the episodes of a show do. A confirmation that named the card's
// release alone promised one episode and removed them all. So the folder is read when the confirmation opens
// (`readStagedMediaCopies`), every video that would go is listed with its size, and the ask carries that very
// list: the server compares it to the disk and refuses one video more or less.
import i18next from "i18next";
import type { Schemas } from "./contract-schemas";
import { sizeOf } from "./byte-size";
import { isRequestFailure, read, sharedQueryClient, type RequestFailure } from "./query-client";
import { JOURNEY_ID, carriedId } from "./act-ids";
import { STAGED_MEDIUM, carriedMedium, currentQueueQuery, currentStagingQuery, everyCard, stagedMediaAddress, type AcquisitionQueue, type Staging } from "./queue";
import { refusalCode } from "./refusal";
import type { DialogBlock, DialogEntry } from "../ui/dialog/contract";
import { STAGING_KEY } from "./query-keys";

/** What a staged folder holds, as the server reads it. */
export type StagedFolder = {
  label: string; case: string; videos: Schemas["StagedVideo"][] | null; holdsOthers: boolean;
  /** Where one journey's own files go alone, the files left because nobody can say whose they are; else null. */
  staying?: string[] | null;
  /** The journeys that end with it: sent back when the whole folder is confirmed while several use it. */
  journeys?: string[] | null;
};

/**
 * The folder a card's removal names: its own, or the one a later journey uses too, whose own files alone go.
 *
 * @param card The card.
 * @returns Its staged medium; null where no folder backs the card.
 */
export function removalMedium(card: Pick<Schemas["QueueCard"], "mediaId" | "removalMediaId">): string | null {
  return card.mediaId ?? card.removalMediaId ?? null;
}

/**
 * What a removal asked from a card carries: the folder, and the journey whose own files go while others use it.
 *
 * @param card The card.
 * @returns The act's target, its keys without `data-`.
 */
export function removalTarget(card: Pick<Schemas["QueueCard"], "mediaId" | "removalMediaId" | "journeyId">): Record<string, string> {
  return { [STAGED_MEDIUM]: carriedMedium(removalMedium(card)), [JOURNEY_ID]: carriedId(card.journeyId) };
}

/**
 * What a removal sends: the videos shown, and the journey whose card asked it where one did.
 *
 * @param videos The videos listed.
 * @param journeyId The journey the tapped act carried, if any.
 * @returns The body.
 */
export function removalAsk(videos: StagedFolder["videos"], journeyId: string | null): Schemas["RemovalAsk"] {
  return journeyId === null ? { videos } : { videos, journeyId };
}

/** The videos listed before the rest folds: one hidden alone would cost the line that hides it. */
const LISTED = 5;

/** The codes of a staged medium that is not where its card says, and what each is said in. */
const ABSENT: Record<string, string> = {
  // READ AS ABSENT, from a directory that was read: nothing is left of it there.
  "staging.folder_gone": "gone",
  // UNDER ANOTHER NAME MAYBE, its journey having renamed or filed it: never said gone.
  "media.not_found": "notThere",
};

/**
 * Whether a removal was refused because nothing is left of the folder.
 *
 * @param failure The server's refusal.
 * @returns True for a folder gone; false where it may only have changed its name, or could not be read.
 */
export const isGone = (failure: RequestFailure): boolean => refusalCode(failure) === "staging.folder_gone";

/**
 * What a removal says of a folder that is not where its card says: gone, or somewhere else.
 *
 * @param failure The server's refusal, of the read or of the removal.
 * @param title The medium.
 * @returns The sentence; undefined for any other refusal.
 */
export function absentWords(failure: RequestFailure, title: string): string | undefined {
  const said = ABSENT[refusalCode(failure) ?? ""];
  return said === undefined ? undefined : i18next.t(`verbs.acquisition.stagedRemoval.${said}`, { title });
}

/** One journey of a staged folder others use: what its own files are, as a person names them. */
export type FolderPart = { journeyId: string; label: string; staying: string[] };

/**
 * A staged folder several journeys share: what it is said to be, all of them, and those with files of their own.
 *
 * `others`: it holds files of accounts this one does not see. It cannot go whole, and its journeys are not said.
 */
export type SharedFolder = { label: string; journeys: string[]; parts: FolderPart[]; others: boolean };

/**
 * The journeys whose cards this account holds on a staged folder.
 *
 * @param mediaId The staged medium.
 * @returns Their ids, each once.
 */
function journeysHeld(mediaId: string): string[] {
  const cards = everyCard(
    sharedQueryClient?.getQueryData<AcquisitionQueue>(currentQueueQuery().queryKey),
    sharedQueryClient?.getQueryData<Staging>(currentStagingQuery().queryKey),
  );
  return [...new Set(cards.flatMap((card) => (removalMedium(card) === mediaId && card.journeyId ? [card.journeyId] : [])))];
}

/**
 * The read of a staged folder shared by several journeys: each with its own files.
 *
 * WHAT CANNOT BE READ IS NOT SHARED FOR THIS READ: the server refuses an act that names none of several journeys.
 *
 * @param mediaId The staged medium; null where none is named.
 * @returns The query: the folder's label, every journey of it, and those with files of their own; none for a folder of one.
 */
export function sharedFolderQuery(mediaId: string | null) {
  return {
    queryKey: [...STAGING_KEY, mediaId, "shared"],
    enabled: mediaId !== null,
    queryFn: async (): Promise<SharedFolder> => {
      const whole = mediaId === null ? { failed: true as const } : await readStagedFolder(mediaId);
      const journeys = "folder" in whole ? whole.folder.journeys ?? [] : [];
      const others = "folder" in whole && whole.folder.holdsOthers;
      if (mediaId === null || !("folder" in whole) || (journeys.length < 2 && !others)) {
        return { label: "", journeys: [], parts: [], others: false };
      }
      const parts = await Promise.all((others ? journeysHeld(mediaId) : journeys).map(async (journeyId): Promise<FolderPart[]> => {
        const own = await readStagedFolder(mediaId, journeyId);
        // ONE WITH NO FILE SURELY ITS OWN has nothing to file: it is not offered.
        return "folder" in own && own.folder.videos?.length
          ? [{ journeyId, label: own.folder.label, staying: own.folder.staying ?? [] }] : [];
      }));
      return { label: whole.folder.label, journeys: others ? [] : journeys, parts: parts.flat(), others };
    },
  };
}

/** What reading a staged folder answered: it, the server's refusal, or nothing at all. */
export type FolderRead = { folder: StagedFolder } | { refusal: RequestFailure } | { failed: true };

/**
 * Reads what a staged folder holds, at the gesture.
 *
 * A REFUSAL IS NOT A NETWORK THAT IS DOWN: a folder gone, or an account without the right, is said in the server's
 * own words, never as something to try again.
 *
 * @param mediaId The staged medium.
 * @param journeyId The journey whose card asks: while others use the folder, its own files alone are read.
 * @returns It, or why it was not read.
 */
export async function readStagedFolder(mediaId: string, journeyId: string | null = null): Promise<FolderRead> {
  const asking = journeyId === null ? "" : `?journeyId=${encodeURIComponent(journeyId)}`;
  try {
    return { folder: await read<StagedFolder>(`${stagedMediaAddress(mediaId, "copies")}${asking}`) };
  } catch (error) {
    return isRequestFailure(error) ? { refusal: error } : { failed: true };
  }
}

/**
 * Every video that goes, each with its size, a long list folded.
 *
 * @param videos The videos.
 * @returns The list; nothing for a folder that holds none.
 */
export function listed(videos: Schemas["StagedVideo"][]): DialogBlock[] {
  if (videos.length === 0) return [];
  // THE FILE'S OWN NAME: the season folder above it says nothing the name does not.
  const entries: DialogEntry[] = videos
    .map((one) => ({ text: one.name.split("/").pop() ?? one.name, value: sizeOf(one.sizeBytes) }));
  if (entries.length <= LISTED + 1) return [{ type: "manifest", entries }];
  const hidden = entries.slice(LISTED);
  return [{
    type: "manifest",
    entries: entries.slice(0, LISTED),
    folded: {
      open: i18next.t("verbs.acquisition.stagedRemoval.others", { count: hidden.length }),
      close: i18next.t("verbs.acquisition.stagedRemoval.othersFold"),
      entries: hidden,
    },
  }];
}

/**
 * What a confirmation says of the files a removal leaves because nobody can say whose they are.
 *
 * @param staying Their paths below the folder.
 * @returns The list; nothing where none is in doubt.
 */
export function leftThere(staying: StagedFolder["staying"]): DialogBlock[] {
  if (staying == null || staying.length === 0) return [];
  const names = staying.map((one) => one.split("/").pop() ?? one);
  return [{ type: "excerpt", label: i18next.t("verbs.acquisition.stagedRemoval.staying"), text: names.join("\n") }];
}

/**
 * What a confirmation shows of a folder whose files another account asked for too: that it holds them, and no name.
 *
 * WHAT CANNOT BE SHOWN CANNOT BE CONFIRMED: the server refuses its removal likewise.
 *
 * @returns The sentence.
 */
export function heldForOthers(): DialogBlock {
  return { type: "paragraph", runs: [{ text: i18next.t("verbs.acquisition.stagedRemoval.holdsOthers") }] };
}
