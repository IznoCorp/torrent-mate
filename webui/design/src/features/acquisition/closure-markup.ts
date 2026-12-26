// What a CLOSED tunnel's card says and offers (Q8, Q9; maquette-blocked §
// 1.5, § 1.6) — the acquisition card's own reason line, chip and foot, fed by
// the closure the queue serves until the account has seen it. Nothing here is
// drawn: `card-markup.ts` draws it, as it draws every card.
//
// ITS OWN FILE on a SUBJECT — what a closure says — and because the card's
// module stands at the 400-line ceiling the acquisition feature respects.
import i18next from "i18next";
import { providerAddress } from "../../lib/held-identity";
import { escapeMarkup } from "../../ui/markup";
import type { MediumCard, MediumCardFoot } from "./card-markup";

// The tone of a closed tunnel's chip: it has ended, and nothing in it is his to judge.
export const CLOSED_TONE = "neutral";
// What follows each closure: a superseded release's torrent keeps seeding; a torrent the triage
// keeps for seeding only stays shared (row 866); any other closure reopens if its torrent comes back.
const THEN: Readonly<Record<string, string>> = {
  superseded: "surfaces.card.closure.seeding",
  kept_for_seeding: "surfaces.card.closure.shared",
};
const REOPENS = "surfaces.card.closure.reopens";
// The closure a folder no torrent carries has when it leaves the staging: its words are the folder's.
const FILES_ABSENT = "files_absent";

// Where a release line may break: after each of its dots. Its words are
// joined by dots, never spaces, and a line of fifty figures that breaks only at
// its last hyphen grows the card a line, and crops its poster past R47's bound.
const RELEASE_BREAK = /\./g;
// What stands for the winner while the sentence around it is escaped.
const WINNER_MARK = "\u2063";

/**
 * What a closed tunnel says (Q8, Q9; maquette-blocked § 1.5, § 1.6): why it
 * closed, then what follows — a return opens a new tunnel; a superseded
 * release's torrent keeps seeding. The winner's release line, named whole,
 * may break after each of its dots.
 *
 * `files_absent` HAS TWO CAUSES, and the server says which (`folderGone`): the medium's staging folder left
 * the disk, which names the folder and says nothing of a torrent client (the torrent may be intact, or never
 * have existed); or the torrent's content left the client's disk, which names qBittorrent (row 529). A folder
 * of the library (`libraryFolder`) was never in transit, and nothing brings it back: its sentence stands alone.
 *
 * @param closure The closure, as served.
 * @returns The two sentences, as markup.
 */
export function closureMarkup(closure: NonNullable<MediumCard["closure"]>): string {
  const winner = escapeMarkup(closure.winner ?? "").replace(RELEASE_BREAK, ".<wbr>");
  return escapeMarkup(closureWords(closure, WINNER_MARK)).replace(WINNER_MARK, winner);
}

/**
 * The same two sentences as plain text — the journey sheet's first line on a closed journey (row 866 (c)).
 *
 * @param closure The closure, as served.
 * @param winner What stands for the winner's release line; the line itself by default.
 * @returns The two sentences.
 */
export function closureWords(closure: NonNullable<MediumCard["closure"]>, winner = closure.winner ?? ""): string {
  if (closure.reason === FILES_ABSENT && closure.libraryFolder === true) {
    return i18next.t("surfaces.card.closure.library_folder_gone");
  }
  const reason = closure.reason === FILES_ABSENT && closure.folderGone === true ? "folder_gone" : closure.reason;
  const why = i18next.t(`surfaces.card.closure.${reason}`, { winner });
  return `${why} ${i18next.t(THEN[closure.reason] ?? REOPENS)}`;
}

/**
 * The foot of a closed tunnel's card: « Voir la fiche », where a sheet stands
 * behind it — addressed by the medium's identity, never its title alone
 * (B-616). Drawn where the card serves no journey to mark seen: elsewhere its
 * one foot is « Marquer comme vu » (row 836, L8), and the sheet is in its panel.
 *
 * @param medium The card's row.
 * @returns The foot, or undefined for a closure with no sheet behind it.
 */
export function closureFoot(medium: Pick<MediumCard, "title" | "ids"> & { kind?: string | null }): MediumCardFoot | undefined {
  const address = providerAddress(medium.ids ?? null, medium.kind);
  if (address === null) return undefined;
  return {
    label: i18next.t("panels.journey.seeSheet"),
    attributes: {
      "data-mediasheet": medium.title,
      "data-provider": address.provider,
      "data-provider-id": address.id,
      // THE KIND THE CARD IS DRAWN WITH: a film and a show can share one number (row 533).
      ...(address.kind === undefined ? {} : { "data-kind": address.kind }),
    },
  };
}
