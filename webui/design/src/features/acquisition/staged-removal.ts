// WHAT A REMOVAL OF A STAGED FOLDER TAKES — read, shown, then asked for word for word.
//
// SEVERAL JOURNEYS CAN SHARE ONE FOLDER: the episodes of a show do. A confirmation that named the card's
// release alone promised one episode and removed them all. So the folder is read when the confirmation opens
// (`readStagedMediaCopies`), every video that would go is listed with its size, and the ask carries that very
// list: the server compares it to the disk and refuses one video more or less.
//
// THE NARROWER REMOVAL COMES FIRST: where a journey has videos of its own there, its part alone is what the
// confirmation opens on, the whole folder a choice beside it.
import i18next from "i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { sizeOf } from "../../lib/byte-size";
import { read } from "../../lib/query-client";
import { stagedMediaAddress } from "../../lib/queue";
import type { DialogBlock, DialogEntry } from "../../ui/dialog/contract";

type Contents = Schemas["StagedPart"] | { label: string; case: string; videos: Schemas["StagedVideo"][] | null };
type Folder = { label: string; case: string; videos: Schemas["StagedVideo"][] | null; parts: Schemas["StagedPart"][] };

/** One removal the confirmation offers: what it is named, and the ask that makes it. */
export type Removal = { label: string; ask: Schemas["RemovalAsk"] };

/** The words an act says its removals in: a whole folder's, one journey's part's, and what follows both. */
export type RemovalWords = {
  whole: (label: string) => DialogBlock;
  part: (label: string) => DialogBlock;
  after: (copies: string) => DialogBlock | null;
};

/** The videos listed before the rest folds: one hidden alone would cost the line that hides it. */
const LISTED = 5;

/** More choices than this do not fit a phone's small confirmation: it opens whole, and scrolls. */
const FITS = 3;

/**
 * Reads what a staged folder holds, at the gesture.
 *
 * @param mediaId The staged medium.
 * @returns It; null when the read fails.
 */
export async function readStagedFolder(mediaId: string): Promise<Folder | null> {
  try {
    return await read<Folder>(stagedMediaAddress(mediaId, "copies"));
  } catch {
    return null;
  }
}

/**
 * The videos of a removal, each with its size, a long list folded.
 *
 * @param videos The videos.
 * @returns The list; nothing for a folder that holds none.
 */
function listed(videos: Schemas["StagedVideo"][]): DialogBlock[] {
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
 * What a confirmation shows of a folder, and which removal it stands on.
 *
 * @param folder What the folder holds.
 * @param journeyId The journey of the card tapped, whose part comes first; null where the card serves none.
 * @param words The act's words.
 * @returns The blocks, the removal chosen when it is confirmed, whether there is a choice, and whether it needs
 *   the whole screen.
 */
export function removalOf(folder: Folder, journeyId: string | null, words: RemovalWords): {
  body: DialogBlock[]; chosen: () => Removal; choice: boolean; large: boolean;
} {
  const wholeAsk: Removal = { label: folder.label, ask: { videos: folder.videos, journeyId: null } };
  const said = (what: Contents, sentence: DialogBlock): DialogBlock[] => {
    const after = words.after(what.case);
    return [sentence, ...listed(what.videos ?? []), ...(after === null ? [] : [after])];
  };
  const whole = said(folder, words.whole(folder.label));
  if (folder.parts.length === 0) return { body: whole, chosen: () => wholeAsk, choice: false, large: false };
  const own = folder.parts.filter((part) => part.journeyId === journeyId);
  const parts = [...own, ...folder.parts.filter((part) => part.journeyId !== journeyId)];
  const offered = [
    ...parts.map((part) => ({
      removal: { label: part.label, ask: { videos: part.videos, journeyId: part.journeyId } } as Removal,
      label: i18next.t("verbs.acquisition.stagedRemoval.partOnly", { label: part.label }),
      body: said(part, words.part(part.label)),
    })),
    { removal: wholeAsk, label: i18next.t("verbs.acquisition.stagedRemoval.whole", { label: folder.label }), body: whole },
  ];
  let at = 0;
  return {
    body: [{
      type: "choice",
      label: i18next.t("verbs.acquisition.stagedRemoval.choose"),
      options: offered.map(({ label, body }) => ({ label, body })),
      choose: (index) => { at = index; },
    }],
    chosen: () => offered[at].removal,
    choice: true,
    large: offered.length > FITS,
  };
}
