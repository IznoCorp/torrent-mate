// WHAT A FOLLOW PANEL OFFERS, and in what order.
//
// Split out of the producer on a SUBJECT: `follow-facts.ts` answers what is
// TRUE about a medium, and this answers what one may DO about it. Every entry
// below is derived from those facts and from nothing else.
//
// NO VERB IS ADDED HERE. « Récupérer cette saison », « Remettre en file » and
// « Re-scraper » from the journey belong to the lot that wires the tunnel's
// verbs; what this file does is offer exactly what the engine's producer did.
import { repairAskAction } from "./search-again-act";
import { TRACKERS_PAGE, TRACKERS_TAB, trackersListDoor } from "./card-markup";
import { icons } from "../../lib/shell-doors";
import i18next from "i18next";
import type { Action } from "../../ui/panel/contract";
import type { FollowFacts } from "./follow-facts";
import { STAGED_MEDIUM, carriedMedium } from "../../lib/queue";
import { ACQUISITION_ID, FOLLOW_KEY, JOURNEY_ID, carriedId, idOffered } from "../../lib/act-ids";
import type { Rights } from "../../lib/rights";
import { actOffered, profileDoor } from "./act-rights";
import { ownPauses, PAUSED, pauseAct, type PausableFollow } from "./follow-pause";
import { othersOf, stillFollowed } from "../../lib/co-followers";
import { heldRights } from "../../lib/account";
import { nothingSought } from "../../lib/follow-outcome";
import { today } from "../../lib/clock";
import { journeysAct, readableJourneys } from "./journeys";

const say = (key: string) => i18next.t(`panels.follow.${key}`);

// THE IDS THE PANEL'S ACTS CARRY BESIDE THEIR VERB (served-state P1): the tunnel's journey key, the
// follow's key, the acquisition's id. An act whose id the facts do not hold is NOT OFFERED — it is never
// found again by the title, which two media share.
const onJourney = (facts: FollowFacts, journeyId: string | null = facts.journeyId) => ({ [JOURNEY_ID]: carriedId(journeyId) });
const onFollow = (facts: FollowFacts) => ({ [FOLLOW_KEY]: carriedId(facts.followKey) });

/**
 * Whether a panel's medium has a quality page: it is followed, or a season of it was asked once.
 *
 * @param facts The panel's facts.
 * @returns True when the page has something to set.
 */
const hasProfile = (facts: FollowFacts) => facts.isFollowed || (facts.askedOnce === true && idOffered(facts.followKey));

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

/**
 * What names the one card an act is of, at its far end — nothing where the panel stands for that card alone.
 *
 * @param item The season, or the episode.
 * @returns The act's mention.
 */
const ofItem = (item: string | null | undefined): Pick<Action, "mention"> => (item == null ? {} : { mention: item });

/**
 * « Voir le parcours », or « Voir les parcours (5) » where several are under way.
 *
 * @param facts What is true about the medium.
 * @returns The act, or null where no journey is served.
 */
function seeJourney(facts: FollowFacts): Action | null {
  const readable = facts.journeys === undefined ? 0 : readableJourneys(facts.journeys);
  // OR ONE ALONE, SETTLED: no list holds its card any more, and it is still read from here.
  if (facts.journeys !== undefined && (readable > 1 || (readable === 1 && facts.journey === null))) return journeysAct(facts.journeys);
  return facts.journey === null ? null : { text: say("seeJourney"), icone: icons.list, target: { journey: facts.journey } };
}

/**
 * The act that answers a card's question in its own journey: that card's, or the list where several ask.
 *
 * @param facts What is true about the medium.
 * @param text The act's words.
 * @returns The act, or null where no journey is served.
 */
function answerInJourney(facts: FollowFacts, text: string): Action | null {
  const asking = facts.askingJourney === undefined ? facts.journey : facts.askingJourney;
  if (asking === null) return seeJourney(facts);
  return { text, icone: icons.list, target: { journey: asking }, ...ofItem(facts.stopItem) };
}

/** An act as the panel's first one. */
const led = (act: Action | null): Action | null => (act === null ? null : { ...act, ton: "primary" });

/** Whether an act already leads to the medium's journeys. */
const leadsToJourneys = (act: Action | null): boolean =>
  act?.target?.journey !== undefined || String(act?.target?.panel ?? "").startsWith("journeys:");

// The status of a follow whose grab is running.
const BEING_ACQUIRED = "acquiring";
// WHAT « COMPLÉTER » CARRIES ON A FOLLOWED SERIES WHOSE SEARCH THIS ACCOUNT IS NOT OFFERED (row 836, L1): the verb
// then says so instead of sending a search the server refuses (pilot, own-scoped).
export const COMPLETE_SEARCH = "complete-search";
export const SEARCH_NOT_OFFERED = "not-offered";

/**
 * « Suivre », as every panel offers it: the act a search result's « + » takes, by the medium's identity.
 *
 * @param title The medium.
 * @param ids Its identity.
 * @param isFilm Whether it is a film: one is added, a series is followed (§ 5).
 * @returns The act, or null where no identity names the medium — the server follows an identity, never a title.
 */
function followAct(
  title: string, ids: Record<string, unknown> | null | undefined, { isFilm = false, held = false } = {},
): Action | null {
  if (ids == null || Object.keys(ids).length === 0) return null;
  return {
    text: isFilm ? i18next.t("panels.suggestion.addFilm") : say(held ? "relaunchFollow" : "offerFollow"),
    icone: held ? icons.refresh : icons.plus, ton: "primary",
    target: { follow: title, "follow-ids": JSON.stringify(ids), ...(isFilm ? { fkind: "movie" } : {}) },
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
      text: say("plexRecheck"), icone: icons.refresh, ton: "primary", ...ofItem(facts.stopItem),
      target: { "journey-requeue": follow.title, ...onJourney(facts) },
    };
  if (facts.plexNotFound && idOffered(facts.journeyId))
    return {
      text: say("plexCorrect"), icone: icons.search, ton: "primary", ...ofItem(facts.stopItem),
      target: { "plex-correct": follow.title, ...onJourney(facts) },
    };
  // WHAT « À TRAITER » ASKS OF THIS CARD comes first, and never an identity
  // pick: a match is confirmed, a step that cannot finish is relaunched.
  if (facts.plexMatch && !facts.plexNotFound && idOffered(facts.journeyId))
    return {
      text: say("plexConfirm"), icone: icons.check, ton: "primary", ...ofItem(facts.stopItem),
      target: { "plex-confirm": follow.title, ...onJourney(facts) },
    };
  // A CLOSED TUNNEL ASKS TO BE READ, once (Q8, Q9): « Marquer comme vu » is the
  // card's own act, in its panel and never as a « × » on it (DECIDED 2).
  // BY WHOM IT IS ABOUT: a mere reader is led by what the medium offers next.
  if (facts.closure !== null && facts.closureSeen !== true && idOffered(facts.closureJourneyId)
    && (rights === undefined || actOffered("closure-seen", follow, rights)))
    return {
      text: i18next.t("panels.journey.markSeen"), icone: icons.check, ton: "primary", ...ofItem(facts.closureItem),
      target: { "closure-seen": facts.closure, ...onJourney(facts, facts.closureJourneyId) },
    };
  const answered = facts.asksAudio && rights !== undefined && actOffered("audio-keep", follow, rights)
    ? answerInJourney(facts, i18next.t("screens.acquisition.todoAudioFoot"))
    : facts.asksYear && rights !== undefined && actOffered("journey-year", follow, rights)
    ? answerInJourney(facts, i18next.t("screens.acquisition.todoYearFoot")) : null;
  if (answered !== null) return { ...answered, ton: "primary" };
  // A FILM FAR TOO SHORT is refused again as it is: another version is looked for in its place.
  if (facts.asksAnother === true && idOffered(facts.journeyId) && rights !== undefined && actOffered("audio-replace", follow, rights))
    return {
      text: i18next.t("panels.journey.audioReplace"), icone: icons.search, ton: "primary", ...ofItem(facts.stopItem),
      target: { "audio-replace": follow.title, ...onJourney(facts) },
    };
  if (facts.tunnelError && idOffered(facts.journeyId))
    return {
      text: say("requeue"), icone: icons.refresh, ton: "primary", ...ofItem(facts.stopItem),
      target: { "journey-requeue": follow.title, ...onJourney(facts) },
    };
  // CRITERIA NOTHING CAN READ: no other act of a search would do anything.
  if ((follow.criteriaUnreadable === true || facts.criteriaUnreadable === true) && idOffered(facts.followKey)
    && rights !== undefined && actOffered("search-again", follow, rights))
    return repairAskAction(follow.title, facts.followKey);
  const trackers = facts.keyRefused === true && rights !== undefined ? trackersListDoor(rights) : undefined;
  if (trackers !== undefined)
    return {
      text: trackers.label, icone: icons.sort, ton: "primary",
      target: { go: TRACKERS_PAGE, dial: TRACKERS_TAB },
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
  // A PROFILE IS A STANDING ACQUISITION'S: a follow's, or a season asked once.
  if (facts.toProfile && facts.profileHelps !== false && hasProfile(facts))
    return {
      text: i18next.t("screens.releases.openProfile"), icone: icons.sort, ton: "primary",
      target: { profile: follow.title, ...onFollow(facts) },
    };
  // SEVERAL TO RESOLVE: the act names none of them, and their list says which wait.
  const oneToResolve = facts.resolveMedium !== null || facts.resolveJourney !== null || (facts.journeys?.cards.length ?? 0) < 2;
  if (facts.toResolve && !facts.toProfile && oneToResolve)
    return {
      text: say("resolve"), icone: icons.play, ton: "primary", ...ofItem(facts.resolveItem),
      target: { resolution: follow.title, [STAGED_MEDIUM]: carriedMedium(facts.resolveMedium), [JOURNEY_ID]: carriedId(facts.resolveJourney) },
    };
  if (facts.toTake && idOffered(facts.followKey) && idOffered(facts.takeAcquisitionId))
    return {
      text: say("takeNow"), icone: icons.play, ton: "primary", ...ofItem(facts.takeItem),
      target: { take: follow.title, ...onFollow(facts), [ACQUISITION_ID]: facts.takeAcquisitionId },
    };
  // A TITLE THE LIBRARY LACKS AND NOBODY ASKED FOR, out of a catalogue's list: asked for here, never from the list.
  if (facts.absent !== null && (rights === undefined || actOffered("follow", follow, rights))) {
    const offer = followAct(follow.title, facts.absent, { isFilm: facts.isFilm });
    if (offer !== null) return offer;
  }
  // AN INCOMPLETE SERIES NOBODY FOLLOWS HAS NO SEARCH TO ASK: « Compléter » opened an empty Acquisition and advised a
  // « Suivre » nothing offered (preprod reading, 2026-12-27). Following it IS what searches for what is missing.
  if (facts.incomplete && !facts.isFollowed) {
    const offer = followAct(follow.title, follow.ids, { held: facts.inLibrary });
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
  if (facts.isFollowed && follow.status === BEING_ACQUIRED) return led(seeJourney(facts));
  // A PAUSED FOLLOW IS NOT SEARCHED: the engine skips it, and « recherche en file » promised a result that never
  // came. What a tap can do for it is resume it, and that is what the panel leads with.
  if (facts.isFollowed && idOffered(facts.followKey) && follow.status === PAUSED)
    // ONE'S OWN FIRST, where others follow it too: resumed for one, it goes on again.
    return { ...((rights === undefined ? undefined : ownPauses(follow as PausableFollow, rights)[0]) ?? pauseAct(follow, facts.followKey, facts.isFilm)), ton: "primary" };
  // ANOTHER FILM CAME FOR IT: this search would open nothing. The panel's own « Chercher à nouveau » asks it anew.
  if (facts.isFollowed && follow.answeredBy !== undefined) return null;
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
  return led(seeJourney(facts));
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
  const sought = !noReleaseYet(follow) && follow.answeredBy === undefined
    && ((facts.isFollowed && (!nothingSought(follow.status) || facts.incomplete)) || facts.toTake);
  const rights = heldRights();
  const lead = primaryAction(facts, rights);
  // OTHERS FOLLOW IT TOO: leaving takes only this account off, and says who still does.
  const others = facts.isFollowed ? othersOf(follow, rights) : [];
  // THE COST LIMIT THAT REFUSED THEM, alone or beside the profile: neither setting lets a release through without the
  // other then, so the panel offers both.
  const limitDoor = facts.costDoor ?? facts.costDoorBeside;
  return [
    // « Suivre », PROPOSED on an arrived series nobody follows (ruling 1).
    // NOT TWICE: an incomplete series nobody follows already leads with it.
    facts.followOffer && lead?.target?.follow === undefined ? followAct(follow.title, facts.followOffer, { held: facts.inLibrary }) : null,
    // ITS QUALITY PROFILE, CHOSEN BEFORE IT IS ADDED, as a search result's panel offers it.
    facts.absent === null ? null : profileDoor({ title: follow.title, kind: isFilm ? "movie" : "show", ids: follow.ids }, rights),
    // The second answer « À traiter » offers at the card's foot.
    facts.plexNoSection ? null : facts.plexNotFound && idOffered(facts.journeyId)
      ? { text: say("plexRecheck"), icone: icons.refresh, ...ofItem(facts.stopItem), target: { "journey-requeue": follow.title, ...onJourney(facts) } }
      // NOT OVER THE RIGHT IDENTIFIER UNDER ANOTHER TITLE: there a correction changes nothing.
      : facts.plexMatch && !facts.plexNotFound && !facts.plexTitleSuspect && idOffered(facts.journeyId)
      ? { text: say("plexCorrect"), icone: icons.search, ...ofItem(facts.stopItem), target: { "plex-correct": follow.title, ...onJourney(facts) } }
      : null,
    // PLEX MAY HAVE READ THE FOLDER SINCE it answered: the card's third foot.
    facts.plexMatch && !facts.plexNotFound && !facts.plexTitleSuspect && idOffered(facts.journeyId)
      ? { text: say("plexRecheck"), icone: icons.refresh, ...ofItem(facts.stopItem), target: { "journey-requeue": follow.title, ...onJourney(facts) } }
      : null,
    // A filed medium is abandoned by its journey, a staged one in error by its folder.
    // A CLOSED TUNNEL HAS NOTHING LEFT TO ABANDON (row 869): the act is absent on its panel, whatever a sibling of
    // the same title reads.
    facts.plexNotFound && idOffered(facts.journeyId) && facts.closure === null
      ? { text: say("abandon"), icone: icons.trash, ton: "danger", ...ofItem(facts.stopItem), target: { "plex-abandon": follow.title, ...onJourney(facts) } }
      : facts.abandonedInPlace && idOffered(facts.journeyId) && facts.closure === null
      ? { text: say("abandon"), icone: icons.trash, ton: "danger", ...ofItem(facts.stopItem), target: { "lost-abandon": follow.title, ...onJourney(facts) } }
      // NOR IS IT OFFERED WITHOUT ONE FOLDER TO SET ASIDE: none, or several, which their own cards each offer.
      : facts.tunnelError && facts.errorMedium !== null && facts.closure === null
      ? { text: say("abandon"), icone: icons.trash, ton: "danger", ...ofItem(facts.stopItem), target: { "journey-abandon": follow.title, [STAGED_MEDIUM]: carriedMedium(facts.errorMedium), [JOURNEY_ID]: carriedId(facts.journeyId) } }
      : null,
    // The second foot « Mis de côté » offers.
    facts.setAside
      ? { text: say("deleteStaged"), icone: icons.trash, ton: "danger", ...ofItem(facts.setAsideItem), target: { "staging-delete": follow.title, [STAGED_MEDIUM]: carriedMedium(facts.setAsideMedium), [JOURNEY_ID]: carriedId(facts.setAsideJourneyId) } }
      : null,
    // « Voir la fiche » is reachable whenever a sheet exists. It is omitted only
    // when it is ALREADY the primary action, which happens for a medium that is
    // owned and whole.
    facts.hasSheet && lead?.target?.mediasheet === undefined
      && (facts.closure !== null || facts.absent !== null || facts.plexMatch || facts.tunnelError || facts.toResolve || facts.toTake || facts.incomplete || facts.isFollowed)
      ? { text: say("seeSheet"), icone: icons.eye, target: { mediasheet: follow.title, ...facts.sheetTarget } }
      : null,
    // « Voir le parcours » is guarded exactly as « Voir la fiche » is, and for
    // the same reason: it is omitted only when it is ALREADY the primary
    // action, which happens for a medium with no sheet that nothing is
    // chasing. Without this condition the panel drew the same words twice and
    // gave the reader two buttons he could not tell apart (B-313).
    // THE JOURNEY IS WHERE A YEAR TYPED WRONG IS CORRECTED: the door says so to whoever may, sheet or not.
    (facts.hasSheet || facts.toResolve || facts.toTake || facts.incomplete || facts.isFollowed || facts.typedYear)
      && !leadsToJourneys(lead)
      ? facts.typedYear && facts.journey !== null && actOffered("journey-year", follow, heldRights())
        ? { text: i18next.t("panels.journey.yearCorrect"), icone: icons.list, target: { journey: facts.journey } } : seeJourney(facts)
      : null,
    // Chasing a release only means something for a medium still being acquired.
    // Offered on a complete one it is a button that can only disappoint.
    // OMITTED WHEN THE PRIMARY ACT IS THE PROFILE: the releases screen lists none then, and the panel never draws the
    // same door twice.
    // NOR WHILE THE REQUEST HOLDS A FILE TOO SHORT: it takes no pick before that file is set aside.
    sought && facts.holdsTooShort !== true && !facts.toProfile && lead?.target?.releases === undefined
      ? { text: say("otherRelease"), icone: icons.search, target: { releases: follow.title, ...onFollow(facts) } }
      : null,
    // THE COST LIMIT'S SETTING, where the panel does not already lead with it.
    limitDoor != null && lead?.target?.["open-setting"] === undefined
      ? { text: limitDoor.label, icone: icons.sort, target: { "open-setting": limitDoor.setting } }
      : null,
    // A PROFILE IS AN ACQUISITION'S: without one the screen can only say « Média non suivi ».
    // Where it cannot help, it does not lead, and stays among the other acts.
    hasProfile(facts) && (!facts.toProfile || facts.profileHelps === false)
      ? { text: say("qualityProfile"), icone: icons.sort, target: { profile: follow.title, ...onFollow(facts) } }
      : null,
    // BY ITS IDENTITY, and not offered without one: a title names no medium to re-scrape.
    facts.inLibrary && facts.hasSheet
      ? { text: say("rescrape"), icone: icons.refresh, target: { rescrape: follow.title, ...facts.sheetTarget } }
      : null,
    // Pausing or dropping a follow requires a follow. An incomplete series in
    // the library is not one: nothing is watching it, so there is nothing to
    // stop.
    // NOT TWICE: where the panel leads with the resume, it is not offered again below.
    // ITS OWN PAUSE, per requester (round 10 Q6), before the one that stops the follow for everybody.
    ...(facts.isFollowed && idOffered(facts.followKey) && lead?.target?.["pause-own"] === undefined
      ? ownPauses(follow as PausableFollow, rights) : []),
    facts.isFollowed && idOffered(facts.followKey) && lead?.target?.pause === undefined
      ? pauseAct(follow, facts.followKey, isFilm)
      : null,
    facts.isFollowed && idOffered(facts.followKey)
      ? {
          text: others.length > 0 ? say("leave") : say(isFilm ? "removeFilm" : "removeSeries"),
          ...(others.length > 0 ? { detail: stillFollowed(others, follow.kind) } : {}),
          icone: icons.trash, ton: "danger", target: { remove: follow.title, ...onFollow(facts) },
        }
      : null,
    // NO DELETION ON THE PANEL (row 718): its address is a title, and the reference the title resolves to may be
    // another medium's of the same title. It returns when the panel's address carries the medium's own identity.
    // The sheet (its address) and the row's swipe (its row's ids) each delete by their own reference.
  ];
}
