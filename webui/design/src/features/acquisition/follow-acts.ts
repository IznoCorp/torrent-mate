// What a follow's row offers the account beside its panel's own acts. The row draws none of it: its panel leads with
// these acts (`card-acts.ts`).
import i18next from "i18next";
import { FOLLOW_KEY, carriedId, idOffered } from "../../lib/act-ids";
import { followedByOthers, ownPauseWords } from "../../lib/co-followers";
import { followKeyOf } from "../../lib/follow-key";
import { costDoor, nothingBetter, refusedByProfile, waitsForAPick } from "../../lib/follow-outcome";
import type { Rights } from "../../lib/rights";
import type { Action } from "../../ui/panel/contract";
import { actOffered, offeredActs } from "./act-rights";
import type { CardAct } from "./card-markup";
import { ownPauses } from "./follow-pause";
import { joinAct } from "./join-follow";
import { searchAgainCardAct } from "./search-again-act";
import type { Follow } from "./types";

/** An act's target, as the attributes its button carries. */
const attributesOf = (act: Action): Record<string, string> =>
  Object.fromEntries(Object.entries(act.target ?? {}).map(([key, value]) => [`data-${key}`, String(value)]));

/**
 * The way out of a follow's last search (row 857): the setting where a cost limit of the configuration refused every
 * release, the quality profile where one of its demands did — the profile lifts no ceiling.
 *
 * @param follow The follow.
 * @param rights What the account may do.
 * @returns The act, or undefined where nothing stands in its way.
 */
function wayOutOf(follow: Follow, rights: Rights): CardAct | undefined {
  // ANOTHER FILM CAME FOR IT: searched again on a tap, never by itself.
  if (follow.answeredBy !== undefined) return searchAgainCardAct(follow.title, follow.ids);
  // THE RELEASES KEPT FOR A PICK stay there while the searches that follow conclude nothing (« non vérifié »).
  if ((follow.status === "pending" || follow.status === "unverified") && waitsForAPick(follow.searchRefusals))
    return { label: i18next.t("screens.acquisition.pickDoor"), attributes: { "data-releases": follow.title, [`data-${FOLLOW_KEY}`]: carriedId(followKeyOf(follow)) } };
  if (follow.status !== "pending") return undefined;
  const cost = costDoor(follow.searchRefusals, i18next.t);
  if (cost !== null) return { label: cost.label, attributes: { "data-open-setting": cost.setting } };
  const profileDoor = (label: string) =>
    ({ label, attributes: { "data-profile": follow.title, [`data-${FOLLOW_KEY}`]: carriedId(followKeyOf(follow)) } });
  // A REPLACEMENT THAT FOUND NOTHING BETTER: another quality is asked for on the profile, by a higher floor.
  if (follow.replacing === true && nothingBetter(follow) && actOffered("profile", follow, rights))
    return profileDoor(i18next.t("screens.acquisition.anotherQuality"));
  return refusedByProfile(follow) ? profileDoor(i18next.t("screens.releases.openProfile")) : undefined;
}

/**
 * The acts of a follow's row: its own pause lifted, « Suivre aussi » on somebody else's, and its way out. // french-ok: the act's words
 *
 * @param follow The follow.
 * @param rights What the account may do.
 * @returns The acts offered, in order.
 */
export function followActs(follow: Follow, rights: Rights): CardAct[] {
  const act = followedByOthers(follow, rights) === null || !idOffered(followKeyOf(follow)) ? null : joinAct(follow);
  const wayOut = wayOutOf(follow, rights);
  // PAUSED FOR ONESELF ALONE: resumed from the row, as it is said there.
  const resume = ownPauseWords(follow, rights) === null || !idOffered(followKeyOf(follow)) ? [] : ownPauses(follow, rights);
  const acts = [
    ...resume.map((one) => ({ label: one.text, attributes: attributesOf(one) })),
    ...(act === null ? [] : [{ label: act.text, attributes: attributesOf(act) }]),
    ...(wayOut === undefined ? [] : [wayOut]),
  ];
  return offeredActs(acts, follow, rights);
}
