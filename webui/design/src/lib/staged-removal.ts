// WHAT A REMOVAL OF A STAGED FOLDER TAKES — read, shown, then asked for word for word.
//
// SEVERAL JOURNEYS CAN SHARE ONE FOLDER: the episodes of a show do. A confirmation that named the card's
// release alone promised one episode and removed them all. So the folder is read when the confirmation opens
// (`readStagedMediaCopies`), every video that would go is listed with its size, and the ask carries that very
// list: the server compares it to the disk and refuses one video more or less.
import i18next from "i18next";
import type { Schemas } from "./contract-schemas";
import { sizeOf } from "./byte-size";
import { isRequestFailure, read, type RequestFailure } from "./query-client";
import { stagedMediaAddress } from "./queue";
import { refusalCode } from "./refusal";
import type { DialogBlock, DialogEntry } from "../ui/dialog/contract";

/** What a staged folder holds, as the server reads it. */
export type StagedFolder = {
  label: string; case: string; videos: Schemas["StagedVideo"][] | null; holdsOthers: boolean;
};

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

/** What reading a staged folder answered: it, the server's refusal, or nothing at all. */
export type FolderRead = { folder: StagedFolder } | { refusal: RequestFailure } | { failed: true };

/**
 * Reads what a staged folder holds, at the gesture.
 *
 * A REFUSAL IS NOT A NETWORK THAT IS DOWN: a folder gone, or an account without the right, is said in the server's
 * own words, never as something to try again.
 *
 * @param mediaId The staged medium.
 * @returns It, or why it was not read.
 */
export async function readStagedFolder(mediaId: string): Promise<FolderRead> {
  try {
    return { folder: await read<StagedFolder>(stagedMediaAddress(mediaId, "copies")) };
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
 * What a confirmation shows of a folder whose files another account asked for too: that it holds them, and no name.
 *
 * WHAT CANNOT BE SHOWN CANNOT BE CONFIRMED: the server refuses its removal likewise.
 *
 * @returns The sentence.
 */
export function heldForOthers(): DialogBlock {
  return { type: "paragraph", runs: [{ text: i18next.t("verbs.acquisition.stagedRemoval.holdsOthers") }] };
}
