// WHAT A FOLLOW PANEL OFFERS, and in what order.
//
// Split out of the producer on a SUBJECT: `follow-facts.ts` answers what is
// TRUE about a medium, and this answers what one may DO about it. Every entry
// below is derived from those facts and from nothing else.
//
// NO VERB IS ADDED HERE. « Récupérer cette saison », « Remettre en file » and
// « Re-scraper » from the journey belong to the lot that wires the tunnel's
// verbs; what this file does is offer exactly what the engine's producer did.
import { icons } from "../../lib/shell-doors";
import i18next from "i18next";
import type { Action } from "../../ui/panel/contract";
import type { FollowFacts } from "./follow-facts";
import { STAGED_MEDIUM, carriedMedium } from "../../lib/queue";
import { ACQUISITION_ID, FOLLOW_KEY, JOURNEY_ID, carriedId, idOffered } from "../../lib/act-ids";
import type { Rights } from "../../lib/rights";
import { actOffered } from "./act-rights";
import { heldRights } from "../../lib/account";
import { nothingSought } from "../../lib/follow-outcome";
import { today } from "../../lib/clock";

const say = (key: string) => i18next.t(`panels.follow.${key}`);

/** The suffix of the generic pause's words when the follow has more than one requester. */
const FOR_ALL = "ForAll";

/**
 * The suffix that makes the generic pause say it acts for every requester.
 *
 * @param follow The follow, with its requesters when the server serves them.
 * @returns « ForAll » when more than one account asked for it, else nothing.
 */
function forAll(follow: { requesters?: readonly unknown[] }): string {
  return (follow.requesters?.length ?? 0) > 1 ? FOR_ALL : "";
}

// THE IDS THE PANEL'S ACTS CARRY BESIDE THEIR VERB (served-state P1): the tunnel's journey key, the
// follow's key, the acquisition's id. An act whose id the facts do not hold is NOT OFFERED — it is never
// found again by the title, which two media share.
const onJourney = (facts: FollowFacts, journeyId: string | null = facts.journeyId) => ({ [JOURNEY_ID]: carriedId(journeyId) });
const onFollow = (facts: FollowFacts) => ({ [FOLLOW_KEY]: carriedId(facts.followKey) });

// How far ahead of its date a film may still be searched by hand, as the server accepts it (`SEARCH_LEAD_DAYS`).
const SEARCH_LEAD_MS = 30 * 86_400_000;

/**
 * Whether no release of a film can exist yet: announced with no date, or out in more than a month.
 *
 * WHAT A TRACKER ANSWERS THEN IS ANOTHER FILM — « Avatar 5 », announced for 2031, took « Avatar » of 2009 — and the
 * server refuses the search (`follow.not_released`): neither the search nor the choice of a release is offered.
 *
 * @param follow The follow, with the release date still ahead where one is served.
 * @returns True when nothing can be searched yet.
 */
function noReleaseYet(follow: { releaseDate?: string | null; releaseUndated?: boolean }): boolean {
  if (follow.releaseUndated === true) return true;
  return follow.releaseDate != null && Date.parse(follow.releaseDate) - Date.parse(today()) > SEARCH_LEAD_MS;
}

// The status of a follow whose grab is running.
const BEING_ACQUIRED = "acquiring";
// The status of a follow its requesters paused, as the contract names it.
const PAUSED = "disabled";
// WHAT « COMPLÉTER » CARRIES ON A FOLLOWED SERIES WHOSE SEARCH THIS ACCOUNT IS NOT OFFERED (row 836, L1): the verb
// then says so instead of sending a search the server refuses (pilot, own-scoped).
export const COMPLETE_SEARCH = "complete-search";
export const SEARCH_NOT_OFFERED = "not-offered";

/**
 * « Suivre », as every panel offers it: the act a search result's « + » takes, by the medium's identity.
 *
 * @param title The series.
 * @param ids Its identity.
 * @returns The act, or null where no identity names the medium — the server follows an identity, never a title.
 */
function followAct(title: string, ids: Record<string, unknown> | null | undefined): Action | null {
  if (ids == null || Object.keys(ids).length === 0) return null;
  return {
    text: say("offerFollow"), icone: icons.plus, ton: "primary",
    target: { follow: title, "follow-ids": JSON.stringify(ids) },
  };
}

/**
 * The ONE act the panel leads with.
 *
 * IT ANSWERS THE MEDIUM'S STATE, not the screen it was reached from — which is
 * why it is read from the facts and never passed in. Blocked outranks
 * everything: nothing else can happen until it is resolved. Then what can be
 * grabbed, then what is incomplete, then what is merely watched. A medium that
 * is owned and whole has nothing left to chase, so the panel leads to its sheet
 * rather than offering a search that would find nothing.
 *
 * Args:
 *     facts: What is true about the medium.
 *     rights: What the account may do. « Compléter » carries the follow's key, and so searches, only where these
 *         rights are given and offer the follow's search to the account; absent, no search is carried.
 *
 * Returns:
 *     The primary action, or null where the medium offers none (a card no id names).
 */
export function primaryAction(facts: FollowFacts, rights?: Rights): Action | null {
  const { follow } = facts;
  // PLEX FOUND NOTHING: the card's first foot, never a confirmation.
  // NO SECTION OF PLEX COVERS IT: there is no item to correct, the check is run again.
  if (facts.plexNoSection && idOffered(facts.journeyId))
    return {
      text: say("plexRecheck"), icone: icons.refresh, ton: "primary",
      target: { "journey-requeue": follow.title, ...onJourney(facts) },
    };
  if (facts.plexNotFound && idOffered(facts.journeyId))
    return {
      text: say("plexCorrect"), icone: icons.search, ton: "primary",
      target: { "plex-correct": follow.title, ...onJourney(facts) },
    };
  // WHAT « À TRAITER » ASKS OF THIS CARD comes first, and never an identity
  // pick: a match is confirmed, a step that cannot finish is relaunched.
  if (facts.plexMatch && !facts.plexNotFound && idOffered(facts.journeyId))
    return {
      text: say("plexConfirm"), icone: icons.check, ton: "primary",
      target: { "plex-confirm": follow.title, ...onJourney(facts) },
    };
  // A CLOSED TUNNEL ASKS TO BE READ, once (Q8, Q9): « Marquer comme vu » is the
  // card's own act, in its panel and never as a « × » on it (DECIDED 2).
  if (facts.closure !== null && idOffered(facts.closureJourneyId))
    return {
      text: i18next.t("panels.journey.markSeen"), icone: icons.check, ton: "primary",
      target: { "closure-seen": facts.closure, ...onJourney(facts, facts.closureJourneyId) },
    };
  if (facts.asksYear && facts.journey !== null && rights !== undefined && actOffered("journey-year", follow, rights))
    return {
      text: i18next.t("screens.acquisition.todoYearFoot"), icone: icons.list, ton: "primary",
      target: { journey: facts.journey },
    };
  if (facts.tunnelError && idOffered(facts.journeyId))
    return {
      text: say("requeue"), icone: icons.refresh, ton: "primary",
      target: { "journey-requeue": follow.title, ...onJourney(facts) },
    };
  // BLOCKED WITH NO FOLDER (the profile rejected every release found): the identification has nothing to
  // answer and the releases screen lists none, so the primary act opens the quality profile (row 615).
  // OR THE SETTING OF THE COST LIMIT that refused them, which no profile lifts.
  // OR THE PICKER, where the search kept releases only a person can tell apart.
  if (facts.toPick === true && idOffered(facts.followKey))
    return {
      text: i18next.t("screens.acquisition.pickDoor"), icone: icons.list, ton: "primary",
      target: { releases: follow.title, ...onFollow(facts) },
    };
  if (facts.toProfile && facts.costDoor != null)
    return { text: facts.costDoor.label, icone: icons.sort, ton: "primary", target: { "open-setting": facts.costDoor.setting } };
  // A PROFILE IS A STANDING FOLLOW'S: a season asked once has no page for it, nor a folder to identify.
  if (facts.toProfile && facts.isFollowed)
    return {
      text: i18next.t("screens.releases.openProfile"), icone: icons.sort, ton: "primary",
      target: { profile: follow.title, ...onFollow(facts) },
    };
  if (facts.toResolve && !facts.toProfile)
    return {
      text: say("resolve"), icone: icons.play, ton: "primary",
      target: { resolution: follow.title, [STAGED_MEDIUM]: carriedMedium(facts.resolveMedium), [JOURNEY_ID]: carriedId(facts.resolveJourney) },
    };
  if (facts.toTake && idOffered(facts.followKey) && idOffered(facts.takeAcquisitionId))
    return {
      text: say("takeNow"), icone: icons.play, ton: "primary",
      target: { take: follow.title, ...onFollow(facts), [ACQUISITION_ID]: facts.takeAcquisitionId },
    };
  // AN INCOMPLETE SERIES NOBODY FOLLOWS HAS NO SEARCH TO ASK: « Compléter » opened an empty Acquisition and advised a
  // « Suivre » nothing offered (preprod reading, 2026-12-27). Following it IS what searches for what is missing.
  if (facts.incomplete && !facts.isFollowed) {
    const offer = followAct(follow.title, follow.ids);
    if (offer !== null) return offer;
  }
  // A FOLLOWED INCOMPLETE SERIES CARRIES ITS FOLLOW'S KEY: the act searches it (row 836, L1) — where the account is
  // offered that search, as « Chercher maintenant » is (pilot, on its own follow). Elsewhere it carries no key and
  // says the search is not this account's, never a search the server refuses.
  if (facts.incomplete && facts.isFollowed) {
    const searched = idOffered(facts.followKey)
      && rights !== undefined && actOffered("search-again", follow, rights);
    return {
      text: say("complete"), icone: icons.play, ton: "primary",
      target: {
        complete: follow.title,
        ...(searched ? onFollow(facts) : { [COMPLETE_SEARCH]: SEARCH_NOT_OFFERED }),
      },
    };
  }
  // A GRAB ALREADY RUNNING IS NOT SEARCHED AGAIN: the follow leads to the
  // journey of what runs — a whole season's recovery first (Q14 = A).
  // AND WITH NO JOURNEY HELD, it leads to nothing rather than to a search: the grab runs anyway.
  if (facts.isFollowed && follow.status === BEING_ACQUIRED)
    return facts.journey === null ? null : {
      text: say("seeJourney"), icone: icons.list, ton: "primary",
      target: { journey: facts.journey },
    };
  // A PAUSED FOLLOW IS NOT SEARCHED: the engine skips it, and « recherche en file » promised a result that never
  // came. What a tap can do for it is resume it, and that is what the panel leads with.
  if (facts.isFollowed && idOffered(facts.followKey) && follow.status === PAUSED)
    return {
      text: say((facts.isFilm ? "resumeSearchingFilm" : "resumeSeries") + forAll(follow)),
      icone: icons.play, ton: "primary", target: { pause: follow.title, ...onFollow(facts) },
    };
  // A FOLLOW THAT WANTS NOTHING HAS NOTHING TO SEARCH: the search the server queues for it runs idle and says so
  // to nobody. It leads to its sheet, or its journey, below.
  // NOR HAS A FILM NO RELEASE CAN EXIST OF YET.
  if (facts.isFollowed && idOffered(facts.followKey) && !nothingSought(follow.status) && !noReleaseYet(follow))
    return {
      text: say(follow.status === "to_grab" ? "takeNow" : "searchNow"),
      icone: icons.play, ton: "primary",
      target: {
        sheetprim: `${follow.title}|${follow.status}`, ...onFollow(facts),
        [ACQUISITION_ID]: carriedId(facts.takeAcquisitionId),
      },
    };
  if (facts.hasSheet)
    return {
      text: say("seeSheet"), icone: icons.eye, ton: "primary",
      target: { mediasheet: follow.title, ...facts.sheetTarget },
    };
  // AN UNIDENTIFIED RELEASE HAS NO SHEET, and this is the branch it keeps: a
  // FOLLOW without one is refused at its creation now (B-366), but a queued
  // folder nothing has identified yet is drawn through these same facts, and
  // offering it a sheet would be the broken promise B-313 is about. It leads to
  // the journey of its card, by the id the card serves — and to nothing where
  // the card serves none (a direct add no tunnel carries yet): never a button
  // that leads nowhere (served-state P2).
  return facts.journey === null ? null : {
    text: say("seeJourney"), icone: icons.list, ton: "primary",
    target: { journey: facts.journey },
  };
}

/**
 * Everything else the panel offers, in the order it offers it.
 *
 * Args:
 *     facts: What is true about the medium.
 *
 * Returns:
 *     The secondary actions, absences included as nulls — the panel's own
 *     contract tolerates them in place, which is what lets each line state its
 *     condition beside itself.
 */
export function secondaryActions(facts: FollowFacts): (Action | null)[] {
  const { follow, isFilm } = facts;
  // WHAT IS BEING LOOKED FOR, which a follow alone does not say: a series up to date or ended wants no release,
  // and the releases screen can only answer it with an empty list. A SERIES THE LIBRARY HOLDS WITH HOLES AND NOBODY
  // FOLLOWS HAS NO SEARCH RUNNING either: the screen said « rien n'est en cours d'acquisition pour ce titre ».
  const sought = !noReleaseYet(follow)
    && ((facts.isFollowed && (!nothingSought(follow.status) || facts.incomplete)) || facts.toTake);
  const lead = primaryAction(facts);
  // THE COST LIMIT THAT REFUSED THEM, alone or beside the profile: neither setting lets a release through without the
  // other then, so the panel offers both.
  const limitDoor = facts.costDoor ?? facts.costDoorBeside;
  return [
    // « Suivre », PROPOSED on an arrived series nobody follows (ruling 1).
    // NOT TWICE: an incomplete series nobody follows already leads with it.
    facts.followOffer && lead?.target?.follow === undefined ? followAct(follow.title, facts.followOffer) : null,
    // The second answer « À traiter » offers at the card's foot.
    facts.plexNoSection ? null : facts.plexNotFound && idOffered(facts.journeyId)
      ? { text: say("plexRecheck"), icone: icons.refresh, target: { "journey-requeue": follow.title, ...onJourney(facts) } }
      // NOT OVER THE RIGHT IDENTIFIER UNDER ANOTHER TITLE: there a correction changes nothing.
      : facts.plexMatch && !facts.plexNotFound && !facts.plexTitleSuspect && idOffered(facts.journeyId)
      ? { text: say("plexCorrect"), icone: icons.search, target: { "plex-correct": follow.title, ...onJourney(facts) } }
      : null,
    // PLEX MAY HAVE READ THE FOLDER SINCE it answered: the card's third foot.
    facts.plexMatch && !facts.plexNotFound && !facts.plexTitleSuspect && idOffered(facts.journeyId)
      ? { text: say("plexRecheck"), icone: icons.refresh, target: { "journey-requeue": follow.title, ...onJourney(facts) } }
      : null,
    // A filed medium is abandoned by its journey, a staged one in error by its folder.
    // A CLOSED TUNNEL HAS NOTHING LEFT TO ABANDON (row 869): the act is absent on its panel, whatever a sibling of
    // the same title reads.
    facts.plexNotFound && idOffered(facts.journeyId) && facts.closure === null
      ? { text: say("abandon"), icone: icons.trash, ton: "danger", target: { "plex-abandon": follow.title, ...onJourney(facts) } }
      : facts.folderLost && idOffered(facts.journeyId) && facts.closure === null
      ? { text: say("abandon"), icone: icons.trash, ton: "danger", target: { "lost-abandon": follow.title, ...onJourney(facts) } }
      // NOR IS IT OFFERED WITHOUT ONE FOLDER TO SET ASIDE: none, or several, which their own cards each offer.
      : facts.tunnelError && facts.errorMedium !== null && facts.closure === null
      ? { text: say("abandon"), icone: icons.trash, ton: "danger", target: { "journey-abandon": follow.title, [STAGED_MEDIUM]: carriedMedium(facts.errorMedium) } }
      : null,
    // The second foot « Mis de côté » offers.
    facts.setAside
      ? { text: say("deleteStaged"), icone: icons.trash, ton: "danger", target: { "staging-delete": follow.title, [STAGED_MEDIUM]: carriedMedium(facts.setAsideMedium) } }
      : null,
    // « Voir la fiche » is reachable whenever a sheet exists. It is omitted only
    // when it is ALREADY the primary action, which happens for a medium that is
    // owned and whole.
    facts.hasSheet && lead?.target?.mediasheet === undefined
      && (facts.closure !== null || facts.plexMatch || facts.tunnelError || facts.toResolve || facts.toTake || facts.incomplete || facts.isFollowed)
      ? { text: say("seeSheet"), icone: icons.eye, target: { mediasheet: follow.title, ...facts.sheetTarget } }
      : null,
    // « Voir le parcours » is guarded exactly as « Voir la fiche » is, and for
    // the same reason: it is omitted only when it is ALREADY the primary
    // action, which happens for a medium with no sheet that nothing is
    // chasing. Without this condition the panel drew the same words twice and
    // gave the reader two buttons he could not tell apart (B-313).
    // THE JOURNEY IS WHERE A YEAR TYPED WRONG IS CORRECTED: the door says so to whoever may, sheet or not.
    (facts.hasSheet || facts.toResolve || facts.toTake || facts.incomplete || facts.isFollowed || facts.typedYear)
      && lead?.target?.journey === undefined && facts.journey !== null
      ? { text: facts.typedYear && actOffered("journey-year", follow, heldRights())
        ? i18next.t("panels.journey.yearCorrect") : say("seeJourney"), icone: icons.list, target: { journey: facts.journey } }
      : null,
    // Chasing a release only means something for a medium still being acquired.
    // Offered on a complete one it is a button that can only disappoint.
    // OMITTED WHEN THE PRIMARY ACT IS THE PROFILE: the releases screen lists none then, and the panel never draws the
    // same door twice.
    sought && !facts.toProfile && lead?.target?.releases === undefined
      ? { text: say("otherRelease"), icone: icons.search, target: { releases: follow.title, ...onFollow(facts) } }
      : null,
    // THE COST LIMIT'S SETTING, where the panel does not already lead with it.
    limitDoor != null && lead?.target?.["open-setting"] === undefined
      ? { text: limitDoor.label, icone: icons.sort, target: { "open-setting": limitDoor.setting } }
      : null,
    // A PROFILE IS A FOLLOW'S: without one the screen can only say « Média non suivi ».
    facts.isFollowed && !facts.toProfile
      ? { text: say("qualityProfile"), icone: icons.sort, target: { profile: follow.title, ...onFollow(facts) } }
      : null,
    // BY ITS IDENTITY, and not offered without one: a title names no medium to re-scrape.
    facts.inLibrary && facts.hasSheet
      ? { text: say("rescrape"), icone: icons.refresh, target: { rescrape: follow.title, ...facts.sheetTarget } }
      : null,
    // Pausing or dropping a follow requires a follow. An incomplete series in
    // the library is not one: nothing is watching it, so there is nothing to
    // stop.
    // THE ACT TOGGLES, AND ITS LABEL SAYS WHICH WAY (row 817): on a paused follow it resumes, and « Mettre en pause »
    // there named the opposite of what a tap does. The verb, its target and its key are the same either way.
    // AND WHOM IT PAUSES (row 875): with several requesters it stops the follow for every one of them, drawn beside
    // « Mettre en pause pour moi », and the two read alike unless this one says « pour tous ».
    // NOT TWICE: where the panel leads with the resume, it is not offered again below.
    facts.isFollowed && idOffered(facts.followKey) && lead?.target?.pause === undefined
      ? follow.status === PAUSED
        ? {
            text: say((isFilm ? "resumeSearchingFilm" : "resumeSeries") + forAll(follow)),
            icone: icons.play, target: { pause: follow.title, ...onFollow(facts) },
          }
        : {
            text: say((isFilm ? "stopSearchingFilm" : "pauseSeries") + forAll(follow)),
            icone: icons.pause, target: { pause: follow.title, ...onFollow(facts) },
          }
      : null,
    facts.isFollowed && idOffered(facts.followKey)
      ? {
          text: say(isFilm ? "removeFilm" : "removeSeries"),
          icone: icons.trash, ton: "danger", target: { remove: follow.title, ...onFollow(facts) },
        }
      : null,
    // NO DELETION ON THE PANEL (row 718): its address is a title, and the reference the title resolves to may be
    // another medium's of the same title. It returns when the panel's address carries the medium's own identity.
    // The sheet (its address) and the row's swipe (its row's ids) each delete by their own reference.
  ];
}
