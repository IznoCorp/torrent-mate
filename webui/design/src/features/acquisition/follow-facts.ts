// WHAT IS TRUE ABOUT ONE MEDIUM, gathered once.
//
// The follow panel's every action is derived from these facts and nothing else
// — never from the screen the panel was opened from. That is what makes the
// panel THE SAME OBJECT everywhere, instead of a family of look-alikes, and it
// is the sentence the engine's producer carried at the top of its own body.
//
// SPLIT OUT OF THE PRODUCER on a SUBJECT rather than on a line count
// — the answer this repository has now taken three times, and it is written
// down in `scripts/frontend_size_ledger.py`'s own reason for existing: a file is
// split on a SUBJECT, never on a line count. What is true about a medium is one
// question, and what the panel OFFERS about it is another.
//
// READ FROM THE SAME DERIVATIONS the urgency sections read. A section that
// computes what is to be grabbed while the panel computes it separately is two
// answers to one question, and they part company on the first change (§13).
import { heldIdentity, providerAddress } from "../../lib/held-identity";
import { membershipQuery, type Membership } from "../../lib/membership";
import { completenessHeld, completenessQuery, heldOverTotal, seasonsQuery, seasonsHeld, type FollowCompleteness, type SeasonsAnswer } from "../../lib/season-rows";
import { queueKey, queueNow, type AcquisitionQueue } from "../../lib/queue";
import { store } from "../../lib/store-access";
import { currentRung, rungName } from "../../lib/current-rung";
import i18next from "i18next";
import type { PanelCache } from "../../ui/panel/contract";
import type { QueueCard } from "../../lib/engine-queue";
import { followsQuery, incompleteShowsQuery } from "./queries";

// THE FEATURE'S OWN RECORD, not a looser copy of it. A slice declared here
// would be a second shape of one thing, and the vocabulary the panel hands on —
// `followStatusLabel`, `STATUS_TONE`, the seasons block — is typed against the real one. The
// fallback below therefore fills every required field rather than leaving them
// undefined, which is what the engine's object literal did in practice.
import type { Follow, FollowSubject } from "./types";
import { followFraction, UNKNOWN_FRACTION } from "./follow-vocabulary";
import { followKeyOf } from "../../lib/follow-key";
import { acquisitionKey, inFlightCards, keyTitle, liveCards, setAsideCards, todoCards } from "../../lib/arrival-slots";
import { originLine, plexFoundNothing } from "./card-markup";
import { followOffered } from "./follow-offer";
import { opensProfile } from "./todo-order";

// The contract's tokens for a season asked once, in the application: standing, or its request removed (row 627).
const ASKED_ONCE = new Set(["request", "requestRemoved"]);

export type { Follow };

/** What is true about the medium a follow panel is about. */
export type FollowFacts = {
  follow: FollowSubject;
  /** Number, episodes aired (null when the answer gives no count), episodes held. */
  seasons: [number, number | null, number][];
  /** The medium has an identity and its seasons read has not landed yet. */
  seasonsPending: boolean;
  isFilm: boolean;
  /**
   * Something says what the medium is: a follow, its card or the library. False for a release nothing
   * identifies and no card types (`isFilm` is then only the fall-back that draws it no seasons): the
   * panel says neither « Film » nor « Série » of it.
   */
  kindKnown: boolean;
  /** In the library and missing episodes. */
  incomplete: boolean;
  /** Watched: something is looking for it. */
  isFollowed: boolean;
  inLibrary: boolean;
  /**
   * The rung a medium nobody follows stands on while its acquisition is in
   * flight — what its chip says — « clos » for a closed tunnel not yet seen,
   * or null.
   */
  stage: string | null;
  /** Waiting to be taken. */
  toTake: boolean;
  /** Waiting for the operator to resolve it. */
  toResolve: boolean;
  /** Blocked with no staged folder behind it: the door is the quality profile, never the identification (row 615). */
  toProfile: boolean;
  /** In « À traiter », a Plex match to confirm or correct. */
  plexMatch: boolean;
  /** And Plex shows no item for the folder: nothing to confirm, corrected or checked again. */
  plexNotFound: boolean;
  /**
   * In « À traiter », a step that cannot finish: relaunched or abandoned, never resolved. Read over
   * EVERY card there answering to the subject, never the first one: their order says nothing.
   */
  tunnelError: boolean;
  /**
   * The staged medium of each card the panel acts on (row 106) — the card in error « Abandonner »
   * quarantines, the card set aside « Supprimer » deletes, the card « Résoudre » continues: the
   * card's own `mediaId`, carried by the act, never re-found by title at the tap. Null where the
   * card serves none, and where the cards answering to the subject do not serve one single id
   * (`oneMediumOf`).
   */
  errorMedium: string | null;
  setAsideMedium: string | null;
  resolveMedium: string | null;
  /** In « À traiter », a tunnel closed and not yet seen (Q8, Q9): its acquisition's key, else null. */
  closure: string | null;
  /**
   * The ids the panel's acts address by (served-state P1): the journey's key of the card a tunnel's act
   * (Plex, relaunch) acts on, the closed tunnel's own, the follow's key, and the acquisition id of the
   * card « Récupérer maintenant » takes. Each is the id the cards answering to the subject serve — null
   * where none is served, or where they serve several (two cards of one title): the act is then not
   * offered, never found by the title.
   */
  journeyId: string | null;
  closureJourneyId: string | null;
  followKey: string | null;
  takeAcquisitionId: string | null;
  /** In the folded « Mis de côté »: kept on the disk until he deletes it or handles it. */
  setAside: boolean;
  /** It has a media sheet — an unidentified release has none. */
  hasSheet: boolean;
  /** An arrived series nobody follows: « Suivre » is proposed (ruling 1), with its identity. */
  followOffer: Record<string, unknown> | null;
  /** Episodes held over episodes aired, or null for a film. */
  fraction: string | null;
  /** Where its acquisition came from, whole — the line its card may truncate. */
  origin: string | null;
  /**
   * The journey « Voir le parcours » opens (Q14 = A): the running recovery of a
   * whole season if there is one, else its acquisition, else the title.
   */
  journey: string;
};

/**
 * The cards a panel's subject names: those its acquisition's key names, else every card of its title.
 *
 * Args:
 *     cards: The cards of one section the act reads.
 *     subject: The panel's subject, a title or an acquisition's key.
 *
 * Returns:
 *     The answering cards, none when no card answers to the subject.
 */
function answeringCards(cards: readonly QueueCard[], subject: string): readonly QueueCard[] {
  const keyed = cards.filter((one) => acquisitionKey(one) === subject);
  if (keyed.length > 0) return keyed;
  const title = keyTitle(subject);
  return cards.filter((one) => one.title === title);
}

/**
 * The one staged medium the cards answering to a panel's subject serve (row 106).
 *
 * A panel is addressed by a title — or, from a closed card, by its acquisition's key — and two
 * cards of one title (two episodes of a series) name two folders: the first one's id would let
 * « Abandonner » or « Supprimer » move or destroy a folder the operator did not tap. The cards its
 * key names answer first, else every card of its title; they must all serve the same id, as
 * `heldMediaIdOf` asks of a door opened from no card. A null carried makes the verb refuse.
 *
 * Args:
 *     cards: The cards of one section the act reads.
 *     subject: The panel's subject, a title or an acquisition's key.
 *
 * Returns:
 *     Their one `mediaId`, or null when none or several are served.
 */
function oneMediumOf(cards: readonly QueueCard[], subject: string): string | null {
  const served = new Set(answeringCards(cards, subject).map((one) => one.mediaId ?? null));
  const [only] = served;
  return served.size === 1 ? only ?? null : null;
}

/**
 * The one id a field of the cards answering to a panel's subject serves.
 *
 * @param cards The cards of one section the act reads.
 * @param subject The panel's subject, a title or an acquisition's key.
 * @param field Which id.
 * @returns The id every answering card serves; null when none answers, none serves one, or they differ.
 */
function oneIdOf(cards: readonly QueueCard[], subject: string, field: "journeyId" | "acquisitionId"): string | null {
  const served = new Set(answeringCards(cards, subject).map((one) => one[field] ?? null));
  const [only] = served;
  return served.size === 1 ? only ?? null : null;
}

/**
 * The one medium key the cards answering to a panel's subject serve.
 *
 * @param cards The cards of one section the act reads.
 * @param subject The panel's subject, a title or an acquisition's key.
 * @returns Their `<provider>:<providerId>`; null when none answers, none names a provider, or they differ.
 */
function oneKeyOf(cards: readonly QueueCard[], subject: string): string | null {
  const served = new Set(answeringCards(cards, subject).map((one) => followKeyOf(one)));
  const [only] = served;
  return served.size === 1 ? only ?? null : null;
}

/**
 * Gathers what is true about one medium.
 *
 * THE FALLBACK CHAIN IS THE ENGINE'S, unchanged: a follow if one is watched, an
 * incomplete series if the library holds one with holes, and otherwise a
 * synthetic record saying the medium is up to date. A panel opened about a
 * medium nobody follows still has facts to state.
 *
 * Args:
 *     subject: The medium's title — or, from a closed tunnel's card, the
 *         acquisition's key (« Silo|S03E07 »), which names the closure.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The facts, or null while the follows have not landed — the one read this
 *     panel cannot draw without.
 */
export function followFacts(subject: string, cache: PanelCache): FollowFacts | null {
  const title = keyTitle(subject);
  const followed = cache.held<Follow[]>(followsQuery().queryKey);
  // NOT BEFORE WHAT IT STATES HAS LANDED: a panel drawn without the membership
  // or the incomplete shows says « not in the library » and « complete » about
  // a medium it simply has not asked about yet.
  const membership = cache.held<Membership>(membershipQuery(title).queryKey);
  const incompleteAnswer = cache.held<{ title: string; owned: number; aired: number }[]>(
    incompleteShowsQuery.queryKey);
  if (followed === undefined || membership === undefined || incompleteAnswer === undefined)
    return null;
  // THE SERVED ANSWERS, every one of them: the incomplete shows, the
  // membership and the seasons are read from the cache the layer fills, never
  // from a copy the layer does not write.
  const incompleteShows = incompleteAnswer;
  const scenario = String(store.read().state.scen) === "loaded" ? "loaded" : "";
  const answer = cache.held<AcquisitionQueue>(queueKey(scenario));
  const todo = answer ? todoCards(answer).find((one) => one.title === title) : undefined;
  const arrival = answer?.arrivals.find((one) => one.title === title);
  // THE CLOSED TUNNEL THE TOUCHED CARD STANDS FOR, not yet seen — beside a new
  // one, when the medium came back (Q8). BY ITS KEY, never its title: a pack
  // and an episode of it closed together are two closures of one title (M1).
  const closed = answer
    ? todoCards(answer).find((one) => acquisitionKey(one) === subject && one.closure != null)
    : undefined;
  const acquisition = todo ?? (answer ? inFlightCards(answer).find((one) => one.title === title) : undefined);
  // A MEDIUM IN FLIGHT IS NOT « À JOUR » NOR « ACQUIS »: until its ladder's last
  // rung is passed it is being acquired, at the rung its card stands on.
  const ladder = (acquisition ?? arrival)?.ladder;
  const standing = ladder !== undefined && ladder.length > 0
    ? acquisition?.foundNothing
      // THE CARD'S OWN WORDS: releases that all failed the profile read « hors profil », not « rien trouvé ».
      ? i18next.t(acquisition.allFiltered === true ? "surfaces.ladder.allFiltered" : "surfaces.ladder.foundNothing")
      : rungName(ladder[currentRung(ladder)].rung, ladder[currentRung(ladder)].state)
    : null;
  const nothingFound = plexFoundNothing(todo?.plexMatch);
  const inFlight = ladder !== undefined && ladder.length > 0 && ladder[ladder.length - 1].state !== "done";
  const carried = (acquisition ?? arrival)?.kind ?? membership.kind ?? null;
  const known = carried !== null || followed.some((one) => one.title === title)
    || incompleteShows.some((show) => show.title === title);
  const follow: FollowSubject =
    followed.find((one) => one.title === title) ??
    incompleteShows
      .map((show) => ({
        title: show.title, kind: "show", year: "", status: "to_grab", owned: show.owned, aired: show.aired,
      }))
      .find((one) => one.title === title) ??
    // THE KIND IS THE MEDIUM'S OWN: its acquisition card carries it — a film
    // added by hand and still in flight was drawn as a series (B-612) — else
    // the library answers it for this very title (B-581), and a series only
    // when one of them says so. A release dropped by hand in the ingest
    // directory is served `kind: null` (nothing says it, row 106) and the
    // library does not know it: it draws no seasons, as a film does — « Série · —
    // épisodes » and « Aucune donnée de saison » were claims nothing made (row
    // 147) — and `kindKnown` is false, so the panel says no « Film » either
    // (row 529). The server types what a name or a directory says (`kind`).
    {
      title,
      kind: carried ?? "movie",
      year: "",
      status: inFlight ? "acquiring" : "up_to_date",
    };
  const address = providerAddress(follow.ids ?? heldIdentity(title)?.ids, follow.kind);
  const seasonsAnswer = address
    ? cache.held<SeasonsAnswer>(seasonsQuery(address.provider, address.id, address.kind).queryKey)
    : undefined;
  const isFollowed = followed.some((one) => one.title === title);
  // A FOLLOWED SERIES READS THE ENGINE'S OWN COMPLETENESS (NE-DOIT-PAS-1): the
  // Médiathèque sheet reads the same answer, so the two cannot disagree. A
  // medium nobody follows keeps the figures its seasons read crosses.
  const completeness = isFollowed
    ? cache.held<FollowCompleteness>(completenessQuery(title).queryKey)
    : undefined;
  const seasons = (isFollowed ? completenessHeld(completeness) : seasonsHeld(seasonsAnswer))
    .slice()
    .sort((one, other) => other[0] - one[0]);
  const isFilm = follow.kind === "movie";
  const incomplete = incompleteShows.some((show) => show.title === title);
  const inLibrary = incomplete || membership.inLibrary;
  const queue = queueNow();
  const toTake = queue.takeable.some((one) => one.title === title);
  // A WHOLE SEASON'S RECOVERY OF IT, running — the journey « Voir le parcours » opens first.
  const recovery = answer ? liveCards(answer).find((one) => one.title === title && one.season != null
    && one.episode == null) : undefined;
  // WHAT MAY BE OFFERED « Suivre »: an arrival, or a season asked once — a
  // one-off acquisition of a series nobody follows (round 10 Q2).
  const offered = arrival ?? (ASKED_ONCE.has(acquisition?.requester?.via ?? "") ? acquisition : undefined);
  const resolvable = queue.blocked.concat(queue.stuck ?? []);
  const resolving = resolvable.filter((one) => one.title === title);
  const toResolve = resolving.length > 0;
  const toProfile = toResolve && resolving.every(opensProfile);
  const setAsideCard = answer ? setAsideCards(answer).find((one) => one.title === title) : undefined;
  const held = seasons.reduce((total, season) => total + season[2], 0);
  // A TOTAL IS KNOWN ONLY WHEN EVERY SEASON'S IS: an unknown summed as zero printed « 5/0 » (row 628), and a
  // partial sum is no total either — the held count is then said alone.
  const aired = seasons.some((season) => season[1] == null)
    ? null
    : seasons.reduce((total, season) => total + (season[1] ?? 0), 0);
  return {
    follow,
    seasons,
    seasonsPending: (address !== null && seasonsAnswer === undefined) || (isFollowed && completeness === undefined),
    isFilm,
    kindKnown: known,
    incomplete,
    isFollowed,
    inLibrary,
    // A CLOSED TUNNEL SAYS « CLOS », as its card does — never the rung it
    // stopped on, which reads as one still running.
    // AND A CHECK PLEX FOUND NOTHING IN never reads « vérifié dans Plex » alone (NE-DOIT-PAS-1):
    // its card's own words.
    stage: closed !== undefined
      ? i18next.t("surfaces.ladder.closed")
      : !isFollowed && inFlight
      ? nothingFound ? i18next.t("surfaces.ladder.notFound", { rung: standing }) : standing
      : null,
    toTake,
    toResolve,
    toProfile,
    // THE SAME CARD, THE SAME ANSWERS: what « À traiter » offers at a card's
    // foot, its panel offers too (R43, one card, one behaviour).
    plexMatch: todo?.plexMatch !== undefined,
    plexNotFound: nothingFound,
    tunnelError: answer
      ? answeringCards(todoCards(answer), subject).some((one) => one.failedStep !== undefined)
      : false,
    // OVER EVERY ANSWERING CARD, in error or not: beside a card of another folder, the panel names
    // none, so « Abandonner » opened from that other card moves no folder.
    errorMedium: answer ? oneMediumOf(todoCards(answer), subject) : null,
    setAsideMedium: answer ? oneMediumOf(setAsideCards(answer), subject) : null,
    resolveMedium: oneMediumOf(resolvable, subject),
    closure: closed === undefined ? null : acquisitionKey(closed),
    journeyId: answer ? oneIdOf(todoCards(answer), subject, "journeyId") : null,
    closureJourneyId: closed?.journeyId ?? null,
    // THE FOLLOW'S OWN KEY, read off the follow the panel is about — a served follow carries its identity — or,
    // for a medium nobody follows that waits to be taken, the key its one takeable card serves.
    followKey: followKeyOf(follow) ?? oneKeyOf(queue.takeable, subject),
    takeAcquisitionId: oneIdOf(queue.takeable, subject, "acquisitionId"),
    setAside: setAsideCard !== undefined,
    hasSheet: (follow.ids ?? heldIdentity(title)?.ids) != null,
    // THE SAME OFFER THE CARD'S FOOT MAKES, from the same derivation (R43).
    followOffer: offered !== undefined && followOffered(offered, followed) ? offered.ids ?? null : null,
    // AND A FOLLOW SEVERAL ACCOUNTS ASKED FOR says who (round 9 Q16), where no
    // card of it stands in a list to say it.
    origin: acquisition
      ? originLine(acquisition) ?? null
      : (follow.requesters?.length ?? 0) > 1 ? originLine({ requesters: follow.requesters }) ?? null : null,
    journey: acquisitionKey(recovery ?? acquisition ?? { title }),
    // ONE DERIVATION: the card's fraction, the header's, and the sum of the
    // season headers all read this computation.
    fraction: isFilm
      ? null
      : seasons.length
        ? heldOverTotal(held, aired)
        : (followFraction(follow) ?? UNKNOWN_FRACTION),
  };
}
