// What a follow's last search found, said once for the two screens that say it: the card of « Suivis » and the
// releases screen of the same follow (row 857) — two features, so it lives here (invariant 7). Each says it from the follow the server serves — its verdict flags
// and its `searchRefusals` — so the two never word one fact two ways.
//
// THE SET OF ACCEPTED AUDIO IS THE SERVER'S (`acceptedAudio`), as the search ran with it: the client never guesses
// what the profile or the general setting accepts.
import type { TFunction } from "i18next";
import type { components } from "../contract/types";
import { written } from "./byte-size";
import { dayOf, isToday, momentOf, timeOfDay } from "./clock";

type Follow = components["schemas"]["Follow"];

type SearchRefusals = NonNullable<Follow["searchRefusals"]>;

/** The cause a search names when no release carried the audio it accepts. */
const LANGUAGE_CAUSE = "language";

/** The cause a search names for a release that names another film (row 970). */
const TITLE_CAUSE = "title";

/** The cause a replacement's search names for a release the ranking does not score above the copy in place (row 1012). */
const NOT_BETTER_CAUSE = "not_better";
/** The cause it names for one scored above the copy in place, which this title's own profile alone set aside. */
const BETTER_OFF_PROFILE_CAUSE = "better_off_profile";
/** A release found that is the very copy a replacement would replace. */
const HELD_COPY_CAUSE = "held_copy";

/** The cause a film's search names when no release left states a year and another film bears its title. */
const YEAR_CAUSE = "year";

/** The cause a search names when every release left is too light for the length of what it is to hold. */
const UNDERSIZED_CAUSE = "undersized";

/** The causes whose releases are kept for a person's pick, the engine taking none. */
const PICK_CAUSES: readonly string[] = [YEAR_CAUSE, UNDERSIZED_CAUSE];

/** The cause a search names for a release too few people share. */
const SEEDERS_CAUSE = "seeders";

/** The cause a search names for a release a former grab of the request took already and that failed. */
const TRIED_CAUSE = "tried";

/** The cause it names for one that did not fail: somebody removed its download. */
const REMOVED_CAUSE = "removed";

/**
 * The sentence of each cause that says one thing whatever the profile accepts, by its cause as the server names it.
 * The language is worded apart (its sentence names the accepted set), and so is the title (it is set aside first).
 */
const CAUSE_SENTENCES: Readonly<Record<string, string>> = {
  resolution: "screens.acquisition.refused.resolution.belowProfile",
  source: "screens.acquisition.refused.source.notKept",
  codec: "screens.acquisition.refused.codec.notKept",
  track: "screens.acquisition.refused.track.notKept",
  stereo_3d: "screens.acquisition.refused.stereo_3d.only",
  seeders: "screens.acquisition.refused.seeders.tooFew",
  tried: "screens.acquisition.refused.tried.only",
  removed: "screens.acquisition.refused.removed.only",
  not_video: "screens.acquisition.refused.not_video.only",
  disc: "screens.acquisition.refused.disc.only",
  extras: "screens.acquisition.refused.extras.only",
  recorded: "screens.acquisition.refused.recorded.only",
  too_small: "screens.acquisition.refused.too_small.only",
  adult: "screens.acquisition.refused.adult.only",
  identity: "screens.acquisition.refused.identity.anotherMedium",
  not_the_season: "screens.acquisition.refused.not_the_season.none",
  not_the_episode: "screens.acquisition.refused.not_the_episode.none",
};

/** The cause a search names for a release above the size ceiling of the configuration. */
const OVER_SIZE_CAUSE = "over_size";

/** The cause a search names for a release that is not freeleech on a tracker the configuration lists freeleech-only. */
const NOT_FREELEECH_CAUSE = "not_freeleech";

/** The causes that are demands of the quality profile: where one refused every release, the profile is the way out. */
const PROFILE_CAUSES: readonly string[] = [LANGUAGE_CAUSE, "resolution", "source", "codec", "track", "stereo_3d"];

/**
 * The causes no quality profile lifts: another medium, another season or episode, a file nobody can play or share, a
 * release taken before. A profile that widens everything still refuses them, so its door would help nobody.
 */
const NOT_LIFTED_BY_PROFILE: ReadonlySet<string> = new Set([TITLE_CAUSE, "not_the_season", "not_the_episode",
  SEEDERS_CAUSE, "not_video", "disc", "extras", "recorded", "too_small", "adult", "identity", TRIED_CAUSE, REMOVED_CAUSE]);

/** Every cause this client words, those of a replacement's search apart. */
const KNOWN_CAUSES: ReadonlySet<string> =
  new Set([...Object.keys(CAUSE_SENTENCES), LANGUAGE_CAUSE, TITLE_CAUSE, OVER_SIZE_CAUSE, NOT_FREELEECH_CAUSE]);

/**
 * How many releases one cause refused.
 *
 * @param refusals What the search stored.
 * @param cause The cause.
 * @returns Its count, 0 when the search names none.
 */
const countOf = (refusals: SearchRefusals, cause: string): number =>
  refusals.causes.find((one) => one.cause === cause)?.count ?? 0;

/** A size ceiling as it was set, spelled as the interface's language does. */
const ceilingFigure = (ceiling: number): string =>
  written(ceiling, String(ceiling).split(".")[1]?.length ?? 0);

/** What a request asks: each has its own size ceiling. */
type AskedKind = NonNullable<SearchRefusals["maxReleaseSizeFor"]>;

/**
 * What the size ceiling of a search was the ceiling of.
 *
 * @param refusals What the search stored.
 * @returns The kind; for a search of before the three ceilings, the one its row tells, null where it tells none.
 */
function askedKind(refusals: SearchRefusals): AskedKind | null {
  if (refusals.maxReleaseSizeFor !== undefined) return refusals.maxReleaseSizeFor;
  if (refusals.episode !== undefined) return "episode";
  return refusals.season === undefined ? null : "season";
}

/**
 * What one cost limit of the configuration says of the releases it refused.
 *
 * THE CEILING AND THE TRACKERS ARE THE SERVER'S, as the search ran with them: a refusal that does not carry what
 * its sentence names says nothing here.
 *
 * @param refusals What the search stored.
 * @param cause The cost cause.
 * @param count How many releases it refused.
 * @param t The translation function.
 * @returns The sentence; null for a cause that is no cost limit, or whose ceiling or trackers are not served.
 */
function costSentence(refusals: SearchRefusals, cause: string, count: number, t: TFunction): string | null {
  if (cause === OVER_SIZE_CAUSE) {
    const ceiling = refusals.maxReleaseSizeDecimalGigabytes;
    if (ceiling === undefined) return null;
    const said = { count, size: ceilingFigure(ceiling) };
    const kind = askedKind(refusals);
    return t(kind === null ? "screens.acquisition.refused.over_size.aboveCeiling" : `screens.acquisition.refused.over_size.${kind}`, said);
  }
  if (cause === NOT_FREELEECH_CAUSE) {
    const trackers = refusals.freeleechOnlyTrackers ?? [];
    if (trackers.length === 0) return null;
    return t("screens.acquisition.refused.not_freeleech.onTrackers", { count, trackers: trackers.join(", ") });
  }
  return null;
}

/**
 * What a replacement's search found beside the very copy it would replace.
 *
 * THE COPY IN PLACE IS NOBODY'S REFUSAL: whatever else was found is what a person can act on (a dead swarm, a release
 * above the ceiling), so its cause and its way out are read as if the copy had not been found.
 *
 * @param refusals What the search stored.
 * @returns The same, the copy in place set aside.
 */
function besideHeldCopy(refusals: SearchRefusals): SearchRefusals {
  const inPlace = countOf(refusals, HELD_COPY_CAUSE);
  if (inPlace === 0) return refusals;
  return {
    ...refusals,
    rawCount: refusals.rawCount - inPlace,
    causes: refusals.causes.filter((one) => one.cause !== HELD_COPY_CAUSE),
  };
}

/**
 * How many releases a demand of the quality profile refused.
 *
 * @param refusals What the search stored.
 * @returns Their count.
 */
const offProfile = (refusals: SearchRefusals): number =>
  PROFILE_CAUSES.reduce((sum, cause) => sum + countOf(refusals, cause), 0);

/**
 * What each cause refused, where several share the releases found: every demand is named with its count, so that a
 * person knows which one to change (the operator, 2026-12-23).
 *
 * « Aucune ne passe le profil » named none of them, and « hors profil » beside a ceiling neither.
 *
 * @param refusals What the search stored.
 * @param t The translation function.
 * @returns The causes, the one that refused the most first, those of another film set aside; null when a release is
 *   left unexplained: a cause this client does not word, or a limit whose figure is not served.
 */
function eachCause(refusals: SearchRefusals, t: TFunction): string | null {
  const left = refusals.causes.filter((one) => one.count > 0 && one.cause !== TITLE_CAUSE)
    .sort((one, other) => other.count - one.count);
  const explained = left.reduce((sum, one) => sum + one.count, 0);
  if (explained !== refusals.rawCount - countOf(refusals, TITLE_CAUSE)) return null;
  const parts = left.map(({ cause, count }) => {
    if (cause === OVER_SIZE_CAUSE || cause === NOT_FREELEECH_CAUSE) return costSentence(refusals, cause, count, t);
    if (!KNOWN_CAUSES.has(cause)) return null;
    // FRENCH ALONE is the common case, and says it plainly: any other set is the profile's.
    const french = cause === LANGUAGE_CAUSE && refusals.acceptedAudio.join() === "VF";
    return t(`screens.acquisition.refused.part.${french ? "french" : cause}`, { count });
  });
  return parts.includes(null) ? null : parts.join(", ");
}

// The setting each size ceiling is written in, by its key in the configuration.
const CEILINGS: Readonly<Record<AskedKind, string>> = {
  episode: "acquire.max_episode_size_gb",
  movie: "acquire.max_film_size_gb",
  season: "acquire.max_season_size_gb",
};

/**
 * The cost limit of the configuration that refused every release left, those of another film set aside.
 *
 * Where the two limits share them, the one that refused the most: it is the first to look at.
 *
 * @param found What the search stored, if it stored anything.
 * @returns The cause as the server names it; null when a demand of the profile, or another filter, refused one too.
 */
function costCause(found: SearchRefusals | null | undefined): string | null {
  const refusals = found == null ? null : besideHeldCopy(found);
  if (refusals === null || refusals.rawCount === 0) return null;
  const tooLarge = countOf(refusals, OVER_SIZE_CAUSE);
  const counted = countOf(refusals, NOT_FREELEECH_CAUSE);
  const rest = refusals.rawCount - countOf(refusals, TITLE_CAUSE);
  const sole = soleCause(refusals);
  if (sole === OVER_SIZE_CAUSE || sole === NOT_FREELEECH_CAUSE) return sole;
  if (sole !== null || tooLarge === 0 || counted === 0 || tooLarge + counted !== rest) return null;
  return tooLarge >= counted ? OVER_SIZE_CAUSE : NOT_FREELEECH_CAUSE;
}

/**
 * The cost limit that refused some of the releases of a search whose others the quality profile refused.
 *
 * @param refusals What the search stored, if it stored anything.
 * @returns The limit that refused the most; null when no limit, or no demand of the profile, refused any.
 */
function costBesideProfile(refusals: SearchRefusals | null | undefined): string | null {
  if (refusals == null || offProfile(refusals) === 0) return null;
  const tooLarge = countOf(refusals, OVER_SIZE_CAUSE);
  const counted = countOf(refusals, NOT_FREELEECH_CAUSE);
  if (tooLarge + counted === 0) return null;
  return tooLarge >= counted ? OVER_SIZE_CAUSE : NOT_FREELEECH_CAUSE;
}

/**
 * The door of the cost limit that refused some releases beside the profile: offered WITH the profile's, since neither
 * setting alone lets a release through.
 *
 * @param refusals What the search stored, if it stored anything.
 * @param t The translation function.
 * @returns The door's words and the setting it opens; null when no limit stands beside the profile.
 */
export function costDoorBesideProfile(
  refusals: SearchRefusals | null | undefined, t: TFunction,
): { label: string; setting: string } | null {
  return doorOf(refusals, "limitAndProfile", t);
}

/**
 * Whether the releases a search kept for a person are so for their size: each is too light for its length.
 *
 * @param refusals What the search stored, if it stored anything.
 * @returns True when the picker says so of its list.
 */
export function keptForTheirSize(refusals: SearchRefusals | null | undefined): boolean {
  return refusals != null && countOf(refusals, UNDERSIZED_CAUSE) > 0;
}

/**
 * Whether a search kept releases for a person alone: none of their names states the year and another film bears the
 * title, or each is too light for its length. The release picker lists them, and the engine takes none.
 *
 * @param refusals What the search stored, if it stored anything.
 * @returns True when the way out is the release picker.
 */
export function waitsForAPick(refusals: SearchRefusals | null | undefined): boolean {
  return refusals != null && PICK_CAUSES.some((cause) => countOf(refusals, cause) > 0);
}

/** The door of the cost limit a search's reason names: its words and its setting, null where the reason is another. */
function doorOf(
  refusals: SearchRefusals | null | undefined, wanted: Reason["is"], t: TFunction,
): { label: string; setting: string } | null {
  const reason = refusals == null ? null : reasonOf(refusals);
  if (reason?.limit === undefined || reason.is !== wanted) return null;
  if (refusals == null || reason.limit === NOT_FREELEECH_CAUSE)
    return { label: t("screens.acquisition.costDoor.not_freeleech"), setting: "acquire.freeleech_only_trackers" };
  // Only a film's row tells neither season nor episode.
  const kind = askedKind(refusals) ?? "movie";
  return { label: t(`screens.acquisition.costDoor.over_size.${kind}`), setting: CEILINGS[kind] };
}

/**
 * Where a refusal by a cost limit is settled: the setting's own panel in Réglages, never the quality profile, which
 * lifts none of it.
 *
 * @param refusals What the search stored, if it stored anything.
 * @param t The translation function.
 * @returns The door's words and the setting it opens; null when no cost limit accounts for the refusal.
 */
export function costDoor(
  refusals: SearchRefusals | null | undefined, t: TFunction,
): { label: string; setting: string } | null {
  return doorOf(refusals, "limit", t);
}

/** Why a search that found releases took none, with the cost limit it names, if any. */
type Reason = {
  is: "betterSetAside" | "noneBetter" | "yearUnsaid" | "undersized" | "copyInPlace" | "limit" | "limitAndProfile" | "profile" | "sources" | "tried" | "removed" | "others";
  limit?: string;
};

/**
 * The reason that matters of a search that took nothing: THE ONE CHOICE its short word, its sentence and its door follow.
 *
 * Each picked by itself, a card said « pas meilleure que la version en place » beside « hors profil et au-dessus de
 * 0,18 Go » (dev, 2026-12-30).
 *
 * A better release the title's profile set aside speaks first: « none better » beside it is false, and hides the way
 * out. Then a release that passed every demand and is no better than the copy in place: that is why nothing was taken,
 * whatever was refused beside it. Then those kept for a person's pick, whose names state no year. The copy in place
 * itself is nobody's refusal: it speaks only where nothing else but another film was found.
 *
 * @param refusals What the search stored; one of before the causes names none, and is the profile's.
 * @returns The reason.
 */
function reasonOf(refusals: SearchRefusals): Reason {
  if (countOf(refusals, BETTER_OFF_PROFILE_CAUSE) > 0) return { is: "betterSetAside" };
  if (countOf(refusals, NOT_BETTER_CAUSE) > 0) return { is: "noneBetter" };
  if (countOf(refusals, YEAR_CAUSE) > 0) return { is: "yearUnsaid" };
  if (countOf(refusals, UNDERSIZED_CAUSE) > 0) return { is: "undersized" };
  const beside = besideHeldCopy(refusals);
  if (beside !== refusals && beside.rawCount <= countOf(beside, TITLE_CAUSE)) return { is: "copyInPlace" };
  const alone = costCause(beside);
  if (alone !== null) return { is: "limit", limit: alone };
  const shared = costBesideProfile(beside);
  if (shared !== null) return { is: "limitAndProfile", limit: shared };
  // A CAUSE THIS CLIENT DOES NOT KNOW, and none at all, say what a filtered search has always said.
  const known = beside.causes.length > 0 && beside.causes.every(({ cause }) => KNOWN_CAUSES.has(cause));
  if (!known || offProfile(beside) > 0) return { is: "profile" };
  const sole = soleCause(beside);
  if (sole === SEEDERS_CAUSE) return { is: "sources" };
  if (sole === REMOVED_CAUSE) return { is: "removed" };
  const left = beside.causes.filter(({ cause }) => cause !== TITLE_CAUSE);
  const taken = left.length > 0 && left.every(({ cause }) => cause === TRIED_CAUSE || cause === REMOVED_CAUSE);
  return { is: taken ? "tried" : "others" };
}

/** The short word of each reason that names no cost limit. */
const REASON_WORDS: Readonly<Record<Exclude<Reason["is"], "limit" | "limitAndProfile">, string>> = {
  betterSetAside: "surfaces.ladder.allFiltered",
  noneBetter: "surfaces.ladder.nothingBetter",
  yearUnsaid: "surfaces.ladder.yearUnsaid",
  undersized: "surfaces.ladder.undersized",
  copyInPlace: "surfaces.ladder.nothingBetter",
  profile: "surfaces.ladder.allFiltered",
  sources: "surfaces.ladder.tooFewSources",
  tried: "surfaces.ladder.alreadyTried",
  removed: "surfaces.ladder.downloadRemoved",
  others: "surfaces.ladder.foundOthers",
};

/**
 * The short word of the profile's demand that refused every release: the one its sentence names.
 *
 * « HORS PROFIL » BESIDE « AUCUNE EN FRANÇAIS » named one cause twice, in two ways. // french-ok: the UI's words
 *
 * @param refusals What the search stored.
 * @returns The word's key; the profile's own where several demands refused, or one its sentence says by the profile.
 */
function demandWord(refusals: SearchRefusals): string {
  const cause = soleCause(besideHeldCopy(refusals));
  if (cause === "stereo_3d") return "surfaces.ladder.allStereo";
  const accepted = [...refusals.acceptedAudio].sort().join(",");
  if (cause === LANGUAGE_CAUSE && accepted === "VF") return "surfaces.ladder.noneInFrench";
  return cause === LANGUAGE_CAUSE && accepted === "VF,VOSTFR" ? "surfaces.ladder.noneInFrenchNorSubtitled" : REASON_WORDS.profile;
}

/**
 * The short word of a search that found releases and kept none.
 *
 * ONE WORD for the queue's chip, the follow's card, the panel and the season's row, of the reason their sentence says
 * (`reasonOf`): « hors profil » over a release the size ceiling refused sent its reader to a profile that
 * refuses nothing.
 *
 * @param refusals What the search stored, if it stored anything.
 * @param t The translation function.
 * @returns The word.
 */
export function filteredWord(refusals: SearchRefusals | null | undefined, t: TFunction): string {
  if (refusals == null) return t(REASON_WORDS.profile);
  const { is, limit } = reasonOf(refusals);
  if (is === "profile") return t(demandWord(refusals));
  if (is !== "limit" && is !== "limitAndProfile") return t(REASON_WORDS[is]);
  const said = limitWord(limit ?? null, refusals, t);
  if (said === null) return t(REASON_WORDS.profile);
  return is === "limit" ? said : t("surfaces.ladder.filteredAndLimit", { limit: said });
}

/**
 * The short word of a search that ended with nothing to take, for the queue's chip, the panel, the season's row and the
 * film's button.
 *
 * « RIEN TROUVÉ » IS SAID WHEN ZERO RELEASES CAME BACK, and then alone: releases of another season, another episode or
 * another film are releases found, none of which is the one asked.
 *
 * @param held What the card says of its last search.
 * @param t The translation function.
 * @returns The word.
 */
export function nothingToTakeWord(
  held: { allFiltered?: boolean; searchRefusals?: SearchRefusals }, t: TFunction,
): string {
  if (held.allFiltered === true) return filteredWord(held.searchRefusals, t);
  return t((held.searchRefusals?.rawCount ?? 0) > 0 ? "surfaces.ladder.foundOthers" : "surfaces.ladder.foundNothing");
}

/** The word of a cost limit; null without one, or where the ceiling it names is not served. */
function limitWord(cause: string | null, refusals: SearchRefusals | null | undefined, t: TFunction): string | null {
  if (cause === OVER_SIZE_CAUSE && refusals?.maxReleaseSizeDecimalGigabytes !== undefined)
    return t("surfaces.ladder.overSize", { size: ceilingFigure(refusals.maxReleaseSizeDecimalGigabytes) });
  return cause === NOT_FREELEECH_CAUSE ? t("surfaces.ladder.notFreeleech") : null;
}

/**
 * What the search that TOOK a release refused beside it, for the cost limits of the configuration.
 *
 * The one release under the size ceiling is taken, and the others are left: the follow's panel says how many the
 * ceiling refused and how many a freeleech-only tracker did, each with its figure. Any other cause says nothing
 * here: a release was taken, and the profile's demands are read on the quality screen.
 *
 * @param follow The follow.
 * @param t The translation function.
 * @returns The sentence, or null when the follow serves nothing set aside by a cost limit.
 */
export function setAsideSentence(follow: Pick<Follow, "searchSetAside">, t: TFunction): string | null {
  const setAside = follow.searchSetAside;
  if (setAside === undefined) return null;
  const causes = [OVER_SIZE_CAUSE, NOT_FREELEECH_CAUSE]
    .map((cause) => [cause, countOf(setAside, cause)] as const)
    .filter(([, count]) => count > 0)
    .map(([cause, count]) => costSentence(setAside, cause, count, t))
    .filter((sentence): sentence is string => sentence !== null);
  return causes.length === 0 ? null : t("screens.acquisition.setAsideByLastSearch", { causes: causes.join(", ") });
}

/** The rungs a choice stands on: the search pass's, then the grab's own. */
type Rungs = readonly Pick<components["schemas"]["JourneyStage"], "unansweredTrackers">[];

/**
 * The trackers that did not answer the search that chose a release, by what the server serves of the medium.
 *
 * THE RELEASE IS TAKEN AT ONCE all the same: the best of what was read, never held for a tracker that is down.
 *
 * @param follow Its follow, if any: the last search that kept a release.
 * @param cards Its cards: each ladder names them on the rung of the choice.
 * @returns Their names, each once.
 */
export function unansweredOf(
  follow: Pick<Follow, "searchSetAside"> | null | undefined, cards: readonly { ladder?: Rungs }[],
): string[] {
  const named = [
    ...(follow?.searchSetAside?.unansweredTrackers ?? []),
    ...cards.flatMap((card) => (card.ladder ?? []).flatMap((rung) => rung.unansweredTrackers ?? [])),
  ];
  return [...new Set(named)].sort();
}

/**
 * What says that trackers did not answer the search that chose a release.
 *
 * ONE SENTENCE for the follow's panel, the journey and the release picker.
 *
 * @param trackers Their names.
 * @param t The translation function.
 * @returns The sentence, or null when all answered.
 */
export function unansweredSentence(trackers: readonly string[] | undefined, t: TFunction): string | null {
  return trackers === undefined || trackers.length === 0 ? null
    : t("screens.acquisition.unanswered", { count: trackers.length, trackers: trackers.join(", ") });
}

/** Why the release a person picked was not taken (the contract's `HeldPick`). */
type HeldPick = components["schemas"]["HeldPick"];

/**
 * What a row held for a person's pick says: the limit that refused the release, or that it is gone or failed.
 *
 * ONE SENTENCE for the follow's card, its panel, the queue's card and the release picker: the limit is said on
 * screen, never left in the log (the film journey), and a release a cost limit refuses is never said « gone ».
 *
 * @param pickHeld The hold the server serves, if any.
 * @param t The translation function.
 * @returns The sentence, or null when no pick holds the row.
 */
export function heldPickSentence(pickHeld: HeldPick | null | undefined, t: TFunction): string | null {
  return pickHeld == null ? null : t(`screens.acquisition.pickHeld.${pickHeld}`);
}

/** Why a request still waits after a grab (the contract's `GrabFailure`). */
type GrabFailure = components["schemas"]["GrabFailure"];

/**
 * What a request that a grab left without a torrent says, on the follow's card, its panel and the queue's card.
 *
 * @param grabFailed The reason the server serves, if any.
 * @param t The translation function.
 * @returns The sentence, or null when no grab left a reason.
 */
export function grabFailedSentence(grabFailed: GrabFailure | null | undefined, t: TFunction): string | null {
  return grabFailed == null ? null : t(`screens.acquisition.grabFailed.${grabFailed}`);
}

/** Two digits, as a season or an episode is numbered in a release name. */
const twoDigits = (value: number): string => String(value).padStart(2, "0");

/**
 * The row a refused search was of, as a release name numbers it: `S02E03`, or `S02` for a whole season.
 *
 * @param season The row's season.
 * @param episode The row's episode, undefined for a season row.
 * @returns The code.
 */
function rowCode(season: number, episode: number | undefined): string {
  return episode === undefined ? `S${twoDigits(season)}` : `S${twoDigits(season)}E${twoDigits(episode)}`;
}

/**
 * What a concluded search that kept nothing says, when one cause accounts for every release found.
 *
 * Nothing found on the trackers says so; every release of another film says so (row 970); every release refused for
 * its audio says how many and which set the profile accepted (French alone, French or French subtitles, any other
 * set); every release refused by one other filter (the resolution floor, the 3D exclusion, the seeders minimum, the
 * tracker's category or identifier) says that one; a cost limit of the configuration (the size ceiling, a
 * freeleech-only tracker) says how many it refused, with the ceiling or the trackers. Where some are of another film
 * and the rest are all refused by one cause, the rest are counted: five found, three of another film, two without
 * French says « 2 trouvées, aucune en français ». Any other mix names every cause with its count (`eachCause`).
 *
 * WHICH REASON SPEAKS IS `reasonOf`'s, the short word's too: a replacement's search that found nothing better says so
 * with its own count (row 1012), and the copy in place is said with what refused the releases beside it.
 *
 * @param refusals What the search stored.
 * @param t The translation function.
 * @returns The sentence, or null.
 */
export function refusalVerdict(refusals: SearchRefusals, t: TFunction): string | null {
  if (refusals.rawCount === 0) return t("screens.acquisition.noReleaseOnTrackers");
  // COUNTED WITH NO CAUSE, by a search of before the causes: how many came back is known, and « rien trouvé » is false.
  if (refusals.causes.length === 0) return t("screens.acquisition.refused.noneKept", { count: refusals.rawCount });
  const inPlace = countOf(refusals, HELD_COPY_CAUSE);
  switch (reasonOf(refusals).is) {
    case "betterSetAside":
      return t("screens.acquisition.refused.better_off_profile.setAside", { count: countOf(refusals, BETTER_OFF_PROFILE_CAUSE) });
    case "noneBetter":
      return t("screens.acquisition.refused.not_better.none", { count: countOf(refusals, NOT_BETTER_CAUSE) + inPlace });
    case "yearUnsaid":
      return t("screens.acquisition.refused.year.notStated", { count: countOf(refusals, YEAR_CAUSE) });
    case "undersized":
      return t("screens.acquisition.refused.undersized.kept", { count: countOf(refusals, UNDERSIZED_CAUSE) });
    default:
      if (inPlace > 0) return heldCopyVerdict(refusals, inPlace, t);
  }
  const ofAnotherFilm = countOf(refusals, TITLE_CAUSE);
  if (ofAnotherFilm === refusals.rawCount) {
    return t("screens.acquisition.refused.title.anotherFilm", { count: ofAnotherFilm });
  }
  const count = refusals.rawCount - ofAnotherFilm;
  const cause = soleCause(refusals);
  if (cause === null) {
    const kinds = eachCause(refusals, t);
    return kinds === null ? null : t("screens.acquisition.refused.several", { total: count, kinds });
  }
  const worded = CAUSE_SENTENCES[cause];
  if (worded !== undefined) return t(worded, { count });
  if (cause !== LANGUAGE_CAUSE) return costSentence(refusals, cause, count, t);
  const accepted = [...refusals.acceptedAudio].sort().join(",");
  if (accepted === "VF") return t("screens.acquisition.refused.language.vf", { count });
  if (accepted === "VF,VOSTFR") return t("screens.acquisition.refused.language.vfVostfr", { count });
  return t("screens.acquisition.refused.language.profile", { count });
}

/**
 * What a replacement's search says when it found the copy in place and nothing to take.
 *
 * Found alone, or beside releases of another film, it is all there is. Beside a dead swarm or a release above the size
 * ceiling, THE OTHER CAUSE IS SAID TOO: the copy in place alone hid what a person can act on.
 *
 * @param refusals What the search stored.
 * @param inPlace How many releases are the copy in place.
 * @param t The translation function.
 * @returns The sentence.
 */
function heldCopyVerdict(refusals: SearchRefusals, inPlace: number, t: TFunction): string {
  const beside = besideHeldCopy(refusals);
  const others = beside.rawCount - countOf(beside, TITLE_CAUSE);
  if (others <= 0) return t("screens.acquisition.refused.held_copy.only", { count: inPlace });
  const cause = soleCause(beside) === null ? eachCause(beside, t) : refusalVerdict(beside, t);
  return cause === null
    ? t("screens.acquisition.refused.held_copy.besideSeveral", { count: others })
    : t("screens.acquisition.refused.held_copy.beside", { cause });
}

/**
 * What the follow's latest refused search says, naming its row and its hour on a show.
 *
 * A show has many rows, and the follow serves the refusal of the one searched last: the sentence names that row and
 * when it ran, so it never passes for the search of the row a screen shows. A film has one row: nothing to name.
 *
 * THE RELEASES KEPT FOR A PICK OUTLIVE A SEARCH THAT CONCLUDED NOTHING, and the server goes on serving their cause:
 * it opens the way to them (`waitsForAPick`), and is no word of what that search met.
 *
 * @param follow The follow.
 * @param t The translation function.
 * @returns The sentence, or null when the follow serves no refusal one cause accounts for.
 */
export function refusalSentence(
  follow: Pick<Follow, "searchRefusals" | "searchInconclusive">, t: TFunction,
): string | null {
  const served = follow.searchRefusals;
  if (served === undefined) return null;
  const refusals = follow.searchInconclusive === true
    ? { ...served, causes: served.causes.filter((one) => !PICK_CAUSES.includes(one.cause)) } : served;
  // THE DOUBT ON THE YEAR WAS ALL IT HELD: what that search met is not known.
  if (served.causes.length > 0 && refusals.causes.length === 0) return null;
  const verdict = refusalVerdict(refusals, t);
  if (verdict === null || refusals.season === undefined) return verdict;
  const row = rowCode(refusals.season, refusals.episode);
  return refusals.searchedAt === undefined
    ? t("screens.acquisition.lastRefusedSearchRow", { row, verdict })
    : t("screens.acquisition.lastRefusedSearch", { row, moment: momentOf(refusals.searchedAt), verdict });
}

/**
 * The one cause that accounts for every release found, those of another film set aside.
 *
 * @param refusals What the search stored.
 * @returns The cause as the server names it; null when nothing is left once the other films are set aside, or when
 *   no single cause refused all that is left.
 */
function soleCause(refusals: SearchRefusals): string | null {
  const rest = refusals.rawCount - countOf(refusals, TITLE_CAUSE);
  if (rest <= 0) return null;
  return refusals.causes.find((one) => one.cause !== TITLE_CAUSE && one.count === rest)?.cause ?? null;
}

/**
 * Whether the follow's last search found releases and one demand of the quality profile refused every one of the
 * wanted film (its audio, its resolution, a 3D encode) — the profile is then the way out, as a link: nothing found on
 * the trackers, a release of another film, a dead swarm or a category is no matter of the profile.
 *
 * @param follow The follow.
 * @returns True when one demand of the profile accounts for every release found, those of another film set aside,
 *   and at least one is left.
 */
export function refusedByProfile(follow: Pick<Follow, "searchRefusals">): boolean {
  const refusals = follow.searchRefusals === undefined ? undefined : besideHeldCopy(follow.searchRefusals);
  if (refusals === undefined || refusals.rawCount === 0) return false;
  if (countOf(refusals, BETTER_OFF_PROFILE_CAUSE) > 0) return true;
  const cause = soleCause(refusals);
  return cause !== null && PROFILE_CAUSES.includes(cause);
}

/**
 * Whether the quality profile can lift any of what a search refused. One that kept no cause says nothing against it.
 *
 * @param refusals What the search stored, if it stored anything.
 * @returns False when every release was refused for what no profile changes.
 */
export function liftedByProfile(refusals: SearchRefusals | null | undefined): boolean {
  return refusals == null || refusals.causes.length === 0
    || refusals.causes.some((one) => !NOT_LIFTED_BY_PROFILE.has(one.cause));
}

/**
 * Why a follow's asks that concluded nothing did so, where the server says it or its refusals do.
 *
 * « SANS CONCLUSION » ALONE left a person with no idea what had happened. // french-ok: the UI's words
 * A DEAD SWARM is the one such search that read releases: its refusals are its sentence.
 *
 * @param follow The follow.
 * @param t The translation function.
 * @returns The sentence without its full stop, or null.
 */
export function unreadSentence(follow: Partial<Pick<Follow, "searchRefusals" | "searchUnread">>, t: TFunction): string | null {
  if (follow.searchUnread !== undefined) return t(`screens.acquisition.searchUnread.${follow.searchUnread}`);
  const refusals = follow.searchRefusals;
  return refusals !== undefined && countOf(refusals, SEEDERS_CAUSE) > 0
    ? refusalSentence({ searchRefusals: refusals, searchInconclusive: true }, t) : null;
}

/**
 * Whether a follow's last search met releases and none better than the copy in place: the copy alone, or beside
 * releases no better than it.
 *
 * @param follow The follow.
 * @returns True when another quality is the only thing left to ask for.
 */
export function nothingBetter(follow: Pick<Follow, "searchRefusals">): boolean {
  const refusals = follow.searchRefusals;
  if (refusals === undefined || refusals.rawCount === 0 || refusals.causes.length === 0) return false;
  const { is } = reasonOf(refusals);
  return is === "noneBetter" || is === "copyInPlace";
}

/**
 * Whether the trackers hold nothing of what a follow waits for: every ask was searched, and none met a release.
 *
 * THE COUNTS SPEAK WHERE NO SEARCH OF THIS VERSION STORED ITS REFUSALS: a follow carried from the version before
 * serves its asks alone. One ask filtered, inconclusive or never searched, and nothing is claimed of them all.
 *
 * @param follow The follow.
 * @returns True when no profile, however wide, would list a release.
 */
export function nothingOnTrackers(follow: Pick<Follow, "askCounts" | "searchRefusals" | "searchInconclusive">): boolean {
  const { askCounts: asks, searchRefusals: refusals } = follow;
  if (follow.searchInconclusive === true || (refusals !== undefined && refusals.rawCount > 0)) return false;
  if (asks === undefined) return refusals !== undefined;
  return asks.foundNothing > 0 && (asks.foundOthers ?? 0) === 0 && asks.allFiltered + asks.inconclusive + asks.notSearched === 0;
}

/**
 * When a follow is searched next, in a sentence, for the screens that do not read the scheduler.
 *
 * @param follow The follow.
 * @param t The translation function.
 * @returns The sentence, or null when the server gives no date.
 */
export function ownNextSearchSentence(follow: Pick<Follow, "nextSearchAt">, t: TFunction): string | null {
  const at = follow.nextSearchAt;
  if (at === undefined) return null;
  return isToday(at) ? t("screens.acquisition.nextSearch", { at: timeOfDay(at) })
    : t("screens.acquisition.nextSearchOn", { day: dayOf(at) });
}

/**
 * What a follow says when its last search concluded nothing: the trackers refused the identifier, or did not answer.
 *
 * SAID APART because `searches` counts concluded searches alone: a follow whose every search met an outage serves 0,
 * and is not a follow nobody searched for.
 *
 * A REFUSED IDENTIFIER IS NOT AN OUTAGE ([888]): « n'a rien conclu » sent its reader to wait for what only the
 * trackers' settings repair. The server names it beside the inconclusive search, and it speaks first.
 *
 * @param follow The follow.
 * @param t The translation function.
 * @returns The sentence; null where the profile refused every release, where a stored refusal says more, or where the
 *   last search concluded.
 */
export function unconcludedSentence(
  follow: Pick<Follow, "allFiltered" | "searchKeyRefused" | "searchInconclusive" | "searchRefusals">, t: TFunction,
): string | null {
  if (follow.allFiltered === true) return null;
  if (follow.searchKeyRefused === true) return t("screens.acquisition.searchKeyRefused");
  return follow.searchInconclusive === true && refusalSentence(follow, t) === null
    ? t("screens.acquisition.searchInconclusive") : null;
}

/**
 * What a follow says of a search several causes refused between them, none of them alone.
 *
 * @param refusals What the search stored, if it stored anything.
 * @param t The translation function.
 * @returns The profile's sentence where the profile refused one, or where no cause is known; the short word's otherwise.
 *   Heard only for a cause this client does not know, or a limit whose figure is not served.
 */
function severalCausesSentence(refusals: SearchRefusals | null | undefined, t: TFunction): string {
  return refusals == null || reasonOf(refusals).is !== "others" ? t("screens.acquisition.noConformRelease")
    : t("surfaces.card.searchRefusedBare", { verdict: filteredWord(refusals, t) });
}

/**
 * What a pending follow says of its last search, from what the server serves — never one sentence for all.
 *
 * Releases exist and the profile rejects them all (`allFiltered`) wins; then a search that concluded nothing about
 * what the trackers hold (`searchInconclusive`: an outage, a broken key — never « rien trouvé » — the broken key
 * named by `searchKeyRefused`, which says its own sentence); then a search that
 * found nothing; else it was not searched yet. Where the server says what refused the releases, or that the trackers
 * returned none, that sentence stands in for the bare one — for an inconclusive search too: the server serves a
 * refusal there only for a dead swarm, whose releases it read and counted.
 *
 * @param follow The pending follow.
 * @param t The translation function.
 * @returns The sentence for its last outcome.
 */
export function outcomeSentence(follow: Follow, t: TFunction): string {
  // ON THE CARD THE VERDICT IS A SENTENCE AMONG OTHERS (the next search follows it): it ends as one.
  const verdict = refusalSentence(follow, t);
  const refused = verdict === null ? null : t("screens.acquisition.verdictSentence", { verdict });
  if (follow.allFiltered === true) return refused ?? severalCausesSentence(follow.searchRefusals, t);
  const unconcluded = unconcludedSentence(follow, t);
  if (unconcluded !== null) return unconcluded;
  if (follow.searchInconclusive === true || follow.searches > 0) {
    // A SEARCH WHOSE REFUSALS WERE NOT KEPT may still have met releases: the asks say so.
    const met = (follow.askCounts?.foundOthers ?? 0) > 0;
    return refused ?? (met ? t("surfaces.card.searchRefusedBare", { verdict: t("surfaces.ladder.foundOthers") })
      : t("surfaces.card.searchVerdictBare"));
  }
  return t("screens.acquisition.notSearchedYet");
}

// The statuses of a follow that wants nothing: every episode aired is held, and nothing is being looked for.
const WANTS_NOTHING: ReadonlySet<string> = new Set(["up_to_date", "ended"]);

/**
 * Whether a follow in this status is looking for nothing.
 *
 * A search or a release list asked of such a follow can only answer empty: the engine holds no open ask for it.
 * The surfaces that offer a search or the releases read this, so neither is offered where it can only disappoint.
 *
 * @param status The follow's status, as the server serves it.
 * @returns True when nothing is sought under it.
 */
export function nothingSought(status: string): boolean {
  return WANTS_NOTHING.has(status);
}
