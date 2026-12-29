// Which pending decision a candidates screen is about.
//
// THE CONTRACT JOINS A DECISION TO ITS CARD BY THE STAGED MEDIUM, not by a name. A card is titled by the
// release the client delivered; the decision is keyed by the folder the sort then renamed, which the server
// serves as its absolute staging path. The two names never agree on real data — only the maquette's mocks
// made them one — while `PendingDecision.mediaId` is, by the contract, the very id `QueueCard.mediaId`
// serves for that folder.
import type { QueueCard } from "../../lib/engine-queue";
import type { IdentityTarget } from "../../lib/library-identity";
import type { PendingDecision, SettledDecision } from "./types";

/** What a card is joined to its decision by. */
export type JoinedCard = Pick<QueueCard, "title" | "mediaId"> & { journeyId?: string | null };

/**
 * The staged medium a screen opened on a folder is about.
 *
 * The card the door was opened from names it (`carried`); a screen reached by its address alone has no
 * door to tell, so the cards the cache holds under that title answer — and only when they all name the
 * same one, never the first of two folders sharing a title.
 *
 * @param folder The folder the screen is opened on (a card's title).
 * @param carried The staged medium the door carried; undefined where the screen was reached cold.
 * @param cards Every card the cache holds.
 * @returns The staged medium's id, or null where nothing names one.
 */
export function openedMedium(
  folder: string,
  carried: string | null | undefined,
  cards: readonly Pick<QueueCard, "title" | "mediaId">[],
): string | null {
  if (typeof carried === "string") return carried;
  const named = new Set(cards.filter((card) => card.title === folder).map((card) => card.mediaId ?? null));
  const [only] = named;
  return named.size === 1 ? only ?? null : null;
}

/**
 * The journey of the FILED medium a screen opened on a card's title is about: a card that names no staged medium.
 *
 * Only when the cards of that title, staged ones left out, all name the same one: never the first of two media.
 *
 * @param folder The folder the screen is opened on (a card's title).
 * @param medium The staged medium the screen is about, or null.
 * @param cards Every card the cache holds.
 * @returns The journey's id, or null.
 */
export function openedJourney(folder: string, medium: string | null, cards: readonly JoinedCard[]): string | null {
  if (medium !== null) return null;
  const named = new Set(cards.filter((card) => card.title === folder && card.mediaId == null)
    .map((card) => card.journeyId ?? null));
  const [only] = named;
  return named.size === 1 ? only ?? null : null;
}

/**
 * The pending decision of the folder a screen is opened on.
 *
 * By the staged medium first, which is what the server's decision and the card share; by the folder's
 * own name where the medium names none, which is how a decision and its folder agree when the folder is
 * the card's title, or the library folder a correction was opened on; by the journey last, which is all the
 * decision of a filed medium shares with its card. A folder either has a pending decision or has none:
 * another folder's is never lent.
 *
 * @param pending The pending decisions.
 * @param folder The folder the screen is opened on.
 * @param medium The staged medium the screen is about, or null.
 * @param journey The journey of the filed medium it is about, or null.
 * @returns The decision, or null where none waits on the folder.
 */
export function pendingDecisionOf(
  pending: readonly PendingDecision[],
  folder: string,
  medium: string | null,
  journey: string | null = null,
): PendingDecision | null {
  return (
    (medium === null ? undefined : pending.find((entry) => entry.mediaId === medium)) ??
    pending.find((entry) => entry.folder.normalize("NFC") === folder.normalize("NFC")) ??
    (journey === null ? undefined : pending.find((entry) => entry.mediaId === null && entry.journeyId === journey)) ??
    null
  );
}

/** What « Corriger » or « Identifier » opened the screen with: a medium of the library, and the folder it was opened on. */
export type Correction = { folder: string; target: IdentityTarget };

/**
 * The medium of the library the screen was opened to correct.
 *
 * Nothing waits on it: only the act that opened the screen says it is being corrected.
 *
 * @param folder The folder the screen is opened on.
 * @param correction What the act opened the screen with, or nothing.
 * @returns What is corrected, or null where the folder is not.
 */
export function correctedOf(folder: string, correction: unknown): IdentityTarget | null {
  const opened = correction as Correction | null | undefined;
  return opened?.folder.normalize("NFC") === folder.normalize("NFC") ? opened.target : null;
}

/**
 * The library folder a screen opened by its address alone names: a reload, or a link sent to somebody.
 *
 * NOTHING BUT THE ADDRESS SAYS IT IS BEING CORRECTED, what the act kept being gone with its page. A path is a folder on
 * a disk; whether it is one of the library is the server's to say.
 *
 * @param folder The folder the screen is opened on.
 * @returns What is corrected, or null where the address names no path.
 */
export function addressedFolder(folder: string): { folder: string } | null {
  return folder.startsWith("/") ? { folder } : null;
}

/**
 * The decision of a folder left as it is (« Laisser tel quel »), which a choice answers still.
 *
 * @param settled The settled decisions.
 * @param medium The staged medium the screen is about, or null.
 * @returns The decision, or null where the folder was not left.
 */
export function leftDecisionOf(settled: readonly SettledDecision[], medium: string | null): SettledDecision | null {
  if (medium === null) return null;
  return settled.find((entry) => entry.state === "dismissed" && entry.mediaId === medium) ?? null;
}
