// What each card of « À traiter » offers the account, and so which of them are ITS to settle.
//
// ONE SOURCE FOR THE ACTS AND FOR THE COUNT (the operator, 2026-12-31: « la pastille devrait montrer les actions qu'elle peut faire »): the
// tab draws these feet, and `todo-list.ts` counts the cards where one of them settles something. A second reading of
// the rights beside the feet would one day count a card that offers nothing.
import i18next from "i18next";
import type { QueueCard } from "../../lib/engine-queue";
import type { Rights } from "../../lib/rights";
import { FOLLOW_KEY, JOURNEY_ID, carriedId, idOffered } from "../../lib/act-ids";
import { followKeyOf } from "../../lib/follow-key";
import { costDoor, waitsForAPick } from "../../lib/follow-outcome";
import { ladderIdOf } from "../../lib/arrival-slots";
import { removalMedium } from "../../lib/staged-removal";
import { STAGED_MEDIUM, carriedMedium } from "../../lib/queue";
import { abandonedInPlace, asksAnother, asksAudio, asksYear, tooShort } from "../../lib/reasons";
import { actOffered, offeredFeet } from "./act-rights";
import {
  blockDoor, plexFoundNothing, plexNoSection, plexTitleSuspect, readUnless, type MediumCardFoot,
} from "./card-markup";
import { closureFoot } from "./closure-markup";
import { episodeSetAsideFoot } from "./episode-set-aside";
import { seasonEpisodesFoot } from "../../lib/season-episodes";
import { askedOnce, requestDropFoot } from "./request-drop";
import { causeOf, opensProfile } from "./todo-order";

// AN ACT ON THE CARD'S FOLDER CARRIES THE CARD'S OWN STAGED MEDIUM beside its verb (row 106): two
// cards share a title, and a verb re-finding its card by title could reach the other's folder.
export const onFolder = (card: QueueCard) => ({ [`data-${STAGED_MEDIUM}`]: carriedMedium(card.mediaId) });
// A REMOVAL NAMES THE FOLDER ITS CARD'S FILES ARE IN, a later journey's included, and the journey beside it.
export const onRemoval = (card: QueueCard) => ({ [`data-${STAGED_MEDIUM}`]: carriedMedium(removalMedium(card)) });
// A TUNNEL'S ACT CARRIES THE CARD'S OWN JOURNEY beside its verb (served-state P1): the tunnel's key the
// card served, never found again by the title two cards share. A CARD NO TUNNEL CARRIES YET (`journeyId`
// null) is not offered the act — no title stands in for the key.
export const onJourney = (card: QueueCard) => ({ [`data-${JOURNEY_ID}`]: carriedId(card.journeyId) });
const ofJourney = <Foot,>(card: QueueCard, foot: Foot): Foot[] => (idOffered(card.journeyId) ? [foot] : []);

/**
 * The feet of a card stopped: what unblocks it, by its cause — never by a section.
 *
 * @param card The card.
 * @param rights What the account may do.
 * @returns The feet offered, or none.
 */
export function todoFeet(card: QueueCard, rights: Rights): MediumCardFoot | MediumCardFoot[] | undefined {
  const cause = causeOf(card);
  // A STEP THAT CANNOT FINISH is unblocked by a relaunch, never by an identity
  // pick: such a card offers « Relancer » and no « Résoudre ».
  if (cause === "step")
    return offeredFeet([
      // A FILM NO SOURCE DATES is unblocked by its year, typed in its journey: relaunched as it is, it is refused again.
      // THE AUDIO ASKED IS NOT THERE: the two answers are in its journey, under the sentence that says what the file holds.
      // A FILE TOO SHORT IS REFUSED AGAIN as it is: its relaunch stands in the panel alone, never as what settles the
      // card. Another version is looked for in its place, where the server says one can be.
      ...(asksAnother(card.failedReason)
        ? ofJourney<MediumCardFoot>(card, { label: i18next.t("screens.acquisition.todoReplaceFoot"), solid: true, attributes: { "data-audio-replace": card.title, ...onJourney(card) } })
        : tooShort(card.failedReason) ? [] : ofJourney<MediumCardFoot>(card, asksAudio(card.failedReason) && actOffered("audio-keep", card, rights)
        ? { label: i18next.t("screens.acquisition.todoAudioFoot"), solid: true, attributes: { "data-journey": ladderIdOf(card) ?? "" } }
        : asksYear(card.failedReason) && actOffered("journey-year", card, rights)
        ? { label: i18next.t("screens.acquisition.todoYearFoot"), solid: true, attributes: { "data-journey": ladderIdOf(card) ?? "" } }
        : { label: i18next.t("screens.acquisition.todoRequeueFoot"), attributes: { "data-journey-requeue": card.title, ...onJourney(card) } })),
      // THE CARD KEEPS TWO FEET (row 949): a third, « Re-scraper ce passage », made the card of a folder to file with no
      // readable id taller than R47 allows its poster, and at 390 px beside the two others it wrapped. The journey's
      // own rescrape stands in its panel, under the whole sentence that names it.
      // NO FOLDER, NOTHING TO SET ASIDE: the act is not offered where it could only refuse. A FOLDER NOT FOUND since a
      // step was cut short, or what is no medium and stays where it is, leaves the journey itself to give up.
      ...(abandonedInPlace(card) ? ofJourney(card, { label: i18next.t("screens.acquisition.abandonFoot"), attributes: { "data-lost-abandon": card.title, ...onJourney(card) } }) : []),
      ...(removalMedium(card) === null || abandonedInPlace(card) ? [] : [{ label: i18next.t("screens.acquisition.abandonFoot"), attributes: { "data-journey-abandon": card.title, ...onRemoval(card), ...onJourney(card) } }]),
    ], card, rights);
  // NOTHING FOUND, NOTHING TO CONFIRM: « Corriger » looks the item up again, « Revérifier »
  // runs the Plex check again, and « Abandonner » is the way out when Plex never shows it.
  if (cause === "plex" && plexFoundNothing(card.plexMatch))
    return offeredFeet([
      // NO SECTION OF PLEX, NO ITEM TO CORRECT: the act could only be refused.
      ...(plexNoSection(card.plexMatch) ? [] : ofJourney(card, { label: i18next.t("screens.acquisition.plexCorrectFoot"), solid: true, attributes: { "data-plex-correct": card.title, ...onJourney(card) } })),
      ...ofJourney(card, { label: i18next.t("screens.acquisition.plexRecheckFoot"), attributes: { "data-journey-requeue": card.title, ...onJourney(card) } }),
      ...ofJourney(card, { label: i18next.t("screens.acquisition.abandonFoot"), attributes: { "data-plex-abandon": card.title, ...onJourney(card) } }),
    ], card, rights);
  // THE RIGHT IDENTIFIER UNDER ANOTHER TITLE is confirmed and nothing else: « Corriger » re-matches Plex
  // on the identifier it already holds, and changed nothing.
  if (cause === "plex" && plexTitleSuspect(card.plexMatch))
    return offeredFeet([
      ...ofJourney(card, { label: i18next.t("screens.acquisition.plexConfirmFoot"), solid: true, attributes: { "data-plex-confirm": card.title, ...onJourney(card) } }),
    ], card, rights);
  // A MATCH TO CONFIRM is answered on the match itself, never by an identity pick.
  if (cause === "plex")
    return offeredFeet([
      ...ofJourney(card, { label: i18next.t("screens.acquisition.plexConfirmFoot"), solid: true, attributes: { "data-plex-confirm": card.title, ...onJourney(card) } }),
      ...ofJourney(card, { label: i18next.t("screens.acquisition.plexCorrectFoot"), attributes: { "data-plex-correct": card.title, ...onJourney(card) } }),
      // PLEX MAY HAVE READ THE FOLDER SINCE it answered: the check is run again from here.
      ...ofJourney(card, { label: i18next.t("screens.acquisition.plexRecheckFoot"), attributes: { "data-journey-requeue": card.title, ...onJourney(card) } }),
    ], card, rights);
  // A CLOSED TUNNEL IS READ ON ITS CARD (row 836, L8): the tab counts the card, so its ONE foot is the act that
  // takes it out of the count — « Marquer comme vu », labelled, never a « × » (DECIDED 2), addressed by the
  // card's own journey. ONE FOOT, as every answer of this tab (DECIDED 6): a second stacked under the reason
  // made the card taller than its poster can follow (R47); « Voir la fiche » stays in its panel. A card no
  // journey serves cannot be marked: it keeps « Voir la fiche ».
  if (cause === "closed") {
    if (idOffered(card.journeyId))
      return offeredFeet({ label: i18next.t("panels.journey.markSeen"), attributes: { "data-closure-seen": card.title, ...onJourney(card) } }, card, rights)
        ?? closureFoot(card);
    // A DOWNLOAD COMPLETE THAT WILL NEVER BE FILED: the act that ends its request, where the account may end
    // it (its own film or one-off) — the card stood here with no way out but qBittorrent.
    // A FOLLOWED SHOW'S EPISODE has its own act: « Ne plus attendre cet épisode », the follow going on.
    const drop = requestDropFoot(card, card.title, rights.id) ?? episodeSetAsideFoot(card, card.title);
    return (drop === undefined ? undefined : offeredFeet(drop, card, rights)) ?? closureFoot(card);
  }
  // NO PACK, EPISODES FOUND ONE BY ONE: taking them, and the way out — the request given up, or the season no longer
  // awaited where a follow holds it.
  const episodes = seasonEpisodesFoot(card);
  if (episodes !== undefined) {
    const out = requestDropFoot(card, card.title, rights.id) ?? episodeSetAsideFoot(card, card.title);
    return offeredFeet(out === undefined ? episodes : [episodes, out], card, rights);
  }
  // NO FOLDER TO RESOLVE, EVERY RELEASE REJECTED: his profile is the way out, the releases screen lists none (row 615).
  // UNLESS A COST LIMIT REFUSED THEM: the profile lifts no ceiling, and the setting is where it is settled.
  // THE RELEASES KEPT FOR A PERSON'S PICK are listed there: the profile refused none of them.
  if (opensProfile(card) && waitsForAPick(card.searchRefusals))
    return offeredFeet({ label: i18next.t("screens.acquisition.pickDoor"), attributes: { "data-releases": card.title, [`data-${FOLLOW_KEY}`]: carriedId(followKeyOf(card)) } },
      card, rights);
  const cost = opensProfile(card) ? costDoor(card.searchRefusals, i18next.t) : null;
  if (cost !== null)
    return offeredFeet({ label: cost.label, attributes: { "data-open-setting": cost.setting }, ...readUnless(rights, ["configuration.write"]) }, card, rights);
  if (opensProfile(card)) {
    const profile = { label: i18next.t("screens.releases.openProfile"), attributes: { "data-profile": card.title, [`data-${FOLLOW_KEY}`]: carriedId(followKeyOf(card)) } };
    // A SEASON ASKED ONCE has the same page, and keeps its own way out beside it.
    const drop = askedOnce(card) ? requestDropFoot(card, card.title, rights.id) : undefined;
    return offeredFeet(drop === undefined ? profile : [profile, drop], card, rights);
  }
  if (cause === "resolve")
    return offeredFeet({ label: i18next.t("screens.acquisition.blockedFoot"), attributes: { "data-resolution": card.title, ...onFolder(card), ...onJourney(card) } },
      card, rights);
  // AN EXTERNAL BLOCK'S FOOT HOLDS ITS DOOR ALONE (DECIDED 6), where its
  // cause is settled; « Abandonner » stays in its panel.
  return blockDoor(card, rights);
}
