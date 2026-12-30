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
export function joinNote(follow: { status?: string }, names: string): string {
  return `${i18next.t("panels.follow.followedBy", { names })} ${i18next.t(follow.status === PAUSED ? "panels.follow.joinWakes" : "panels.follow.joinNote")}`;
}

/**
 * The act that follows it too, by the medium's identity.
 *
 * @param follow The follow others hold.
 * @returns The act, or null where no identity names the medium.
 */
export function joinAct(follow: Pick<Follow, "title" | "kind" | "ids">): Action | null {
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
