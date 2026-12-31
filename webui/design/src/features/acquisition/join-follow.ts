// « Suivre aussi »: what the account is told of a title others follow, before it follows it too. // french-ok: the act's words
//
// ONE FOLLOW, ONE MORE FOLLOWER (operator, 2026-12-30): what is on its way, held or set aside is asked again by nobody,
// and the profile they share stays theirs to change.
import i18next from "i18next";
import { namesOf, othersOf } from "../../lib/co-followers";
import { heldRights } from "../../lib/account";
import type { Action } from "../../ui/panel/contract";
import { icons } from "../../lib/shell-doors";
import { PAUSED } from "./follow-pause";
import type { Follow } from "./types";

/**
 * Who follows it, and what following it too does.
 *
 * @param follow The follow others hold.
 * @param names Their names.
 * @returns The two sentences.
 */
export function joinNote(follow: Filing, names: string): string {
  if (filmHeld(follow)) return `${i18next.t("panels.follow.followedBy", { names })} ${i18next.t("panels.add.ownedFilm")}`;
  return `${i18next.t("panels.follow.followedBy", { names })} ${i18next.t(follow.status === PAUSED ? "panels.follow.joinWakes" : "panels.follow.joinNote")}`;
}

/** What a follow says of whether the library holds its film. */
type Filing = { kind?: string; status?: string; replacing?: boolean; filedSinceAsked?: boolean };

/** What a film's follow reads once the library holds it: filed, it only awaits Plex. */
const FILED = "up_to_date";

/**
 * Whether the library holds the film a follow asked for: following it too would download it again, and is refused.
 *
 * @param follow The follow.
 * @returns True for a film filed, or whose copy is being replaced; never for a show, followed for what it lacks.
 */
export function filmHeld(follow: Filing): boolean {
  return follow.kind === "movie" && (follow.status === FILED || follow.replacing === true || follow.filedSinceAsked === true);
}

/**
 * The act that follows it too, by the medium's identity.
 *
 * @param follow The follow others hold.
 * @returns The act, or null where no identity names the medium, and for a film the library holds.
 */
export function joinAct(
  follow: Pick<Follow, "title" | "kind" | "ids" | "status" | "replacing" | "filedSinceAsked">,
): Action | null {
  if (filmHeld(follow)) return null;
  if (follow.ids == null || Object.keys(follow.ids).length === 0) return null;
  return {
    text: i18next.t("panels.follow.followToo"), icone: icons.plus,
    target: { follow: follow.title, fkind: follow.kind, "follow-ids": JSON.stringify(follow.ids) },
  };
}

/**
 * What is said once a follow others hold is followed too.
 *
 * @param title The medium.
 * @param follow The follow, as it stands now.
 * @returns The sentence.
 */
export function joinedWords(title: string, follow: Pick<Follow, "requesters">): string {
  return i18next.t("verbs.follows.joined", { title, names: namesOf(othersOf(follow, heldRights())) });
}
