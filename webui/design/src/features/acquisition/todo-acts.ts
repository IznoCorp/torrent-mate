// What each card of « À traiter » offers the account, and so which of them are ITS to settle.
//
// ONE SOURCE FOR THE ACTS AND FOR THE COUNT (the operator, 2026-12-31: « la pastille devrait montrer les actions qu'elle peut faire »): the
// panel a card opens leads with these acts, and `todo-list.ts` counts the cards where one settles something. A second reading of
// the rights beside the acts would one day count a card that offers nothing.
import i18next from "i18next";
import type { QueueCard } from "../../lib/engine-queue";
import type { Rights } from "../../lib/rights";
import { FOLLOW_KEY, JOURNEY_ID, carriedId, idOffered } from "../../lib/act-ids";
import { followKeyOf } from "../../lib/follow-key";
import { costDoor, waitsForAPick, liftedByProfile } from "../../lib/follow-outcome";
import { ladderIdOf } from "../../lib/arrival-slots";
import { removalMedium } from "../../lib/staged-removal";
import { STAGED_MEDIUM, carriedMedium } from "../../lib/queue";
import { abandonedInPlace, asksAnother, asksAudio, asksYear, tooShort } from "../../lib/reasons";
import { actOffered, offeredActs } from "./act-rights";
import {
  blockDoor, keyRefusedOnly, trackersListDoor, plexFoundNothing, plexNoSection, plexTitleSuspect, readUnless, type CardAct,
} from "./card-markup";
import { repairAskCardAct } from "./search-again-act";
import { closureCardAct } from "./closure-markup";
import { episodeSetAsideCardAct } from "./episode-set-aside";
import { askedOnce, requestDropCardAct } from "./request-drop";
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
const ofJourney = <Act,>(card: QueueCard, act: Act): Act[] => (idOffered(card.journeyId) ? [act] : []);

/**
 * « Résoudre »: the folder's identification.
 *
 * @param card The card.
 * @returns The act.
 */
const resolveAct = (card: QueueCard): CardAct => ({
  label: i18next.t("screens.acquisition.blockedFoot"),
  attributes: { "data-resolution": card.title, ...onFolder(card), ...onJourney(card) },
});

/**
 * A closed card's acts, or the door to its sheet where the account settles nothing of it.
 *
 * @param acts The acts offered.
 * @param card The card.
 * @returns Them; the door alone where there is none, and nothing for a medium with no sheet.
 */
function orSheet(acts: CardAct[], card: QueueCard): CardAct[] {
  const sheet = acts.length > 0 ? undefined : closureCardAct(card);
  return sheet === undefined ? acts : [sheet];
}

/**
 * The acts of a card set aside: taken up again, or removed from the disk.
 *
 * @param card The card.
 * @param rights What the account may do.
 * @returns The acts offered.
 */
export function setAsideActs(card: QueueCard, rights: Rights): CardAct[] {
  return offeredActs([resolveAct(card), {
    label: i18next.t("screens.acquisition.deleteFoot"),
    attributes: { "data-staging-delete": card.title, ...onRemoval(card), ...onJourney(card) },
  }], card, rights);
}

/**
 * The acts of a card stopped: what unblocks it, by its cause — never by a section. Its card draws none of them: they
 * lead its panel (`card-acts.ts`).
 *
 * @param card The card.
 * @param rights What the account may do.
 * @returns The acts offered, or none.
 */
export function todoActs(card: QueueCard, rights: Rights): CardAct[] {
  // CRITERIA NOTHING CAN READ: asking again is the one way out, and an ask's own abandon beside it.
  if (card.criteriaUnreadable === true) {
    const drop = askedOnce(card) ? requestDropCardAct(card, card.title, rights.id) : undefined;
    return offeredActs([repairAskCardAct(card), drop].filter((act) => act !== undefined), card, rights);
  }
  const cause = causeOf(card);
  // A STEP THAT CANNOT FINISH is unblocked by a relaunch, never by an identity
  // pick: such a card offers « Relancer » and no « Résoudre ».
  if (cause === "step")
    return offeredActs<CardAct>([
      // A FILM NO SOURCE DATES is unblocked by its year, typed in its journey: relaunched as it is, it is refused again.
      // THE AUDIO ASKED IS NOT THERE: the two answers are in its journey, under the sentence that says what the file holds.
      // A FILE TOO SHORT IS REFUSED AGAIN as it is: its relaunch stands in the panel alone, never as what settles the
      // card. Another version is looked for in its place, where the server says one can be.
      ...(asksAnother(card.failedReason)
        ? ofJourney<CardAct>(card, { label: i18next.t("screens.acquisition.todoReplaceFoot"), attributes: { "data-audio-replace": card.title, ...onJourney(card) } })
        : tooShort(card.failedReason) ? [] : ofJourney<CardAct>(card, asksAudio(card.failedReason) && actOffered("audio-keep", card, rights)
        ? { label: i18next.t("screens.acquisition.todoAudioFoot"), attributes: { "data-journey": ladderIdOf(card) ?? "" } }
        : asksYear(card.failedReason) && actOffered("journey-year", card, rights)
        ? { label: i18next.t("screens.acquisition.todoYearFoot"), attributes: { "data-journey": ladderIdOf(card) ?? "" } }
        : { label: i18next.t("screens.acquisition.todoRequeueFoot"), attributes: { "data-journey-requeue": card.title, ...onJourney(card) } })),
      // THE JOURNEY'S OWN RESCRAPE stands in its panel, under the whole sentence that names it.
      // NO FOLDER, NOTHING TO SET ASIDE: the act is not offered where it could only refuse. A FOLDER NOT FOUND since a
      // step was cut short, or what is no medium and stays where it is, leaves the journey itself to give up.
      ...(abandonedInPlace(card) ? ofJourney(card, { label: i18next.t("screens.acquisition.abandonFoot"), attributes: { "data-lost-abandon": card.title, ...onJourney(card) } }) : []),
      ...(removalMedium(card) === null || abandonedInPlace(card) ? [] : [{ label: i18next.t("screens.acquisition.abandonFoot"), attributes: { "data-journey-abandon": card.title, ...onRemoval(card), ...onJourney(card) } }]),
    ], card, rights);
  // NOTHING FOUND, NOTHING TO CONFIRM: « Corriger » looks the item up again, « Revérifier »
  // runs the Plex check again, and « Abandonner » is the way out when Plex never shows it.
  if (cause === "plex" && plexFoundNothing(card.plexMatch))
    return offeredActs<CardAct>([
      // NO SECTION OF PLEX, NO ITEM TO CORRECT: the act could only be refused.
      ...(plexNoSection(card.plexMatch) ? [] : ofJourney(card, { label: i18next.t("screens.acquisition.plexCorrectFoot"), attributes: { "data-plex-correct": card.title, ...onJourney(card) } })),
      ...ofJourney(card, { label: i18next.t("screens.acquisition.plexRecheckFoot"), attributes: { "data-journey-requeue": card.title, ...onJourney(card) } }),
      ...ofJourney(card, { label: i18next.t("screens.acquisition.abandonFoot"), attributes: { "data-plex-abandon": card.title, ...onJourney(card) } }),
    ], card, rights);
  // THE RIGHT IDENTIFIER UNDER ANOTHER TITLE is confirmed and nothing else: « Corriger » re-matches Plex
  // on the identifier it already holds, and changed nothing.
  if (cause === "plex" && plexTitleSuspect(card.plexMatch))
    return offeredActs<CardAct>([
      ...ofJourney(card, { label: i18next.t("screens.acquisition.plexConfirmFoot"), attributes: { "data-plex-confirm": card.title, ...onJourney(card) } }),
    ], card, rights);
  // A MATCH TO CONFIRM is answered on the match itself, never by an identity pick.
  if (cause === "plex")
    return offeredActs<CardAct>([
      ...ofJourney(card, { label: i18next.t("screens.acquisition.plexConfirmFoot"), attributes: { "data-plex-confirm": card.title, ...onJourney(card) } }),
      ...ofJourney(card, { label: i18next.t("screens.acquisition.plexCorrectFoot"), attributes: { "data-plex-correct": card.title, ...onJourney(card) } }),
      // PLEX MAY HAVE READ THE FOLDER SINCE it answered: the check is run again from here.
      ...ofJourney(card, { label: i18next.t("screens.acquisition.plexRecheckFoot"), attributes: { "data-journey-requeue": card.title, ...onJourney(card) } }),
    ], card, rights);
  // A CLOSED TUNNEL ASKS TO BE READ (row 836, L8): « Marquer comme vu » takes it out of the count, addressed by the
  // card's own journey. A card no journey serves cannot be marked: it offers « Voir la fiche ».
  if (cause === "closed") {
    if (idOffered(card.journeyId))
      return orSheet(offeredActs<CardAct>([{
        label: i18next.t("panels.journey.markSeen"), attributes: { "data-closure-seen": card.title, ...onJourney(card) },
      }], card, rights), card);
    // A DOWNLOAD COMPLETE THAT WILL NEVER BE FILED: the act that ends its request, where the account may end
    // it (its own film or one-off) — the card stood here with no way out but qBittorrent.
    // A FOLLOWED SHOW'S EPISODE has its own act: « Ne plus attendre cet épisode », the follow going on.
    const drop = requestDropCardAct(card, card.title, rights.id) ?? episodeSetAsideCardAct(card, card.title);
    return orSheet(drop === undefined ? [] : offeredActs([drop], card, rights), card);
  }
  // NO FOLDER TO RESOLVE, EVERY RELEASE REJECTED: his profile is the way out, the releases screen lists none (row 615).
  // UNLESS A COST LIMIT REFUSED THEM: the profile lifts no ceiling, and the setting is where it is settled.
  // THE RELEASES KEPT FOR A PERSON'S PICK are listed there: the profile refused none of them.
  if (opensProfile(card) && waitsForAPick(card.searchRefusals))
    return offeredActs<CardAct>([{ label: i18next.t("screens.acquisition.pickDoor"), attributes: { "data-releases": card.title, [`data-${FOLLOW_KEY}`]: carriedId(followKeyOf(card)) } }],
      card, rights);
  const cost = opensProfile(card) ? costDoor(card.searchRefusals, i18next.t) : null;
  if (cost !== null)
    return offeredActs<CardAct>([{ label: cost.label, attributes: { "data-open-setting": cost.setting }, ...readUnless(rights, ["configuration.write"]) }], card, rights);
  // NOTHING THE PROFILE REFUSED: its door would change nothing, and there is no folder to resolve either.
  if (opensProfile(card) && !liftedByProfile(card.searchRefusals)) {
    const drop = askedOnce(card) ? requestDropCardAct(card, card.title, rights.id) : undefined;
    return drop === undefined ? [] : offeredActs([drop], card, rights);
  }
  if (opensProfile(card)) {
    const profile = { label: i18next.t("screens.releases.openProfile"), attributes: { "data-profile": card.title, [`data-${FOLLOW_KEY}`]: carriedId(followKeyOf(card)) } };
    // A SEASON ASKED ONCE has the same page, and keeps its own way out beside it.
    const drop = askedOnce(card) ? requestDropCardAct(card, card.title, rights.id) : undefined;
    return offeredActs(drop === undefined ? [profile] : [profile, drop], card, rights);
  }
  if (cause === "resolve" && keyRefusedOnly(card)) {
    const trackers = trackersListDoor(rights);
    return trackers === undefined ? [] : [trackers];
  }
  if (cause === "resolve")
    return offeredActs([resolveAct(card)], card, rights);
  // AN EXTERNAL BLOCK: the door to where its cause is settled.
  const door = blockDoor(card, rights);
  return door === undefined ? [] : [door];
}
