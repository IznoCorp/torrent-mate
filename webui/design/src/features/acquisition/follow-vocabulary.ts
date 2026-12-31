// The follow VOCABULARY — how the acquisition page says what state a follow is
// in, how urgent it is, how it groups, and when the next search runs.
//
// All of it is the interface's own language, never server state: the server
// holds the status TOKEN, and the word, the tone, the urgency and the group
// are what this interface makes of it. The words themselves live in
// `i18n/fr.json` under `screens.acquisition`; this file decides only which one.
import i18next from "i18next";
import { escapeHtml } from "../../lib/markup-text";
import { dateLabel, dayOf, isToday, timeOfDay, today } from "../../lib/clock";
import { costDoor, filteredWord, refusalSentence } from "../../lib/follow-outcome";
import { heldOverTotal } from "../../lib/season-rows";
import { onItsWaySaid, seasonStanding } from "../../lib/season-standing";
import { rungStanding } from "../../lib/download-standing";
import { followKeyOf, isOfMedium } from "../../lib/follow-key";
import { asMediaKind } from "../../lib/held-identity";
import type { AcquisitionQueue } from "../../lib/queue";
import type { Follow, FollowSubject } from "./types";

// The status of a follow its requesters paused, as the contract names it.
const PAUSED_STATUS = "disabled";

// The status of a follow that waits on a search: its card and its panel say what the last one met.
const WAITING_STATUS = "pending";

// The status of a follow whose own pass waits its turn, or runs.
const VERIFYING_STATUS = "verifying";

/** The tone of a status chip, by status token. */
export const STATUS_TONE: Record<string, string> = {
  disabled: "neutral",
  verifying: "info",
  announced: "upcoming",
  to_grab: "warning",
  acquiring: "info",
  pending: "waiting",
  unverified: "neutral",
  up_to_date: "success",
  ended: "neutral",
};

/** The order a list sorts by: what asks for something first, what is paused last. */
export const URGENCY: Record<string, number> = {
  to_grab: 0,
  acquiring: 1,
  verifying: 2,
  pending: 3,
  unverified: 4,
  announced: 5,
  up_to_date: 6,
  ended: 7,
  disabled: 8,
};

/**
 * One group of the grouped mode: its heading, its pip's tone, the statuses it gathers, and whether
 * its cards keep their chip — a group of several statuses must, and so must one whose chip says
 * more than its header (the announced date).
 */
export type FollowGroup = { label: string; tone: string; statuses: string[]; keepsChip: boolean };

// The grouped mode's own order. A group gathering several statuses keeps the
// chip on its cards, because its header cannot say which one each card carries.
const GROUPS: { name: string; tone: string; statuses: string[] }[] = [
  { name: "asking", tone: "warning", statuses: ["to_grab", "pending", "unverified"] },
  { name: "moving", tone: "info", statuses: ["acquiring", "verifying"] },
  { name: "announced", tone: "upcoming", statuses: ["announced"] },
  { name: "upToDate", tone: "success", statuses: ["up_to_date"] },
  { name: "ended", tone: "neutral", statuses: ["ended"] },
  { name: "paused", tone: "neutral", statuses: ["disabled"] },
];

/**
 * The grouped mode's groups, in order, each with its heading read from the resources.
 *
 * @returns The five groups.
 */
export function followGroups(): FollowGroup[] {
  return GROUPS.map(({ name, tone, statuses }) => ({
    label: i18next.t(`screens.acquisition.groups.${name}`),
    tone,
    statuses,
    keepsChip: statuses.length > 1 || statuses.includes("announced"),
  }));
}

/**
 * The status a follow is shown with. The engine has no verdict on one whose aired episode was never searched, and
 * « Non vérifié » beside « prochaine recherche à 3 h 10 » read as a fault: it waits for its torrent, like any other.
 *
 * @param follow The follow.
 * @returns The status token its chip, its tone and its tile say.
 */
export function shownStatus(follow: Pick<FollowSubject, "status" | "askCounts">): string {
  const asks = follow.askCounts;
  return follow.status === "unverified" && asks != null && asks.notSearched > 0 && asks.inconclusive === 0
    ? "pending" : follow.status;
}

/**
 * The word a follow's status is said with. A film has its own word for three
 * statuses — a film is « acquis », never « à jour » — and the series word
 * otherwise; an announced show adds the date of its first episode.
 *
 * @param subject The follow.
 * @returns The status word.
 */
export function followStatusLabel(subject: FollowSubject): string {
  const follow = { ...subject, status: shownStatus(subject) };
  // ANOTHER FILM CAME FOR IT: nothing seeks it, and « Non vérifié » said a search was owed.
  if (follow.answeredBy !== undefined && follow.status !== "disabled") return i18next.t("screens.acquisition.movieStatus.answered");
  // A FILM THAT IS NOT OUT YET SAYS WHEN IT IS (row 813): its release date, or that the provider names none.
  if (follow.kind === "movie" && follow.status === "announced") return awaitedReleaseLabel(follow);
  const movieKey = `screens.acquisition.movieStatus.${follow.status}`;
  if (follow.kind === "movie" && i18next.exists(movieKey)) return i18next.t(movieKey);
  // AN ANNOUNCED SHOW SAYS WHEN: the first episode's date, which the server serves as `nextAirDate`.
  const firstAir = follow.status === "announced" ? dateLabel(follow.nextAirDate) : null;
  if (firstAir !== null) return i18next.t("screens.acquisition.announcedOn", { date: firstAir });
  return i18next.t(`screens.acquisition.status.${follow.status}`);
}

/**
 * The day of a followed show's next episode, for the card and the panel to say.
 *
 * NOT OF AN ANNOUNCED SHOW, whose chip says it, nor of a film, whose release has its own words; nor of a day already
 * gone: the catalogue is read once a day, and « prochain » over yesterday's date is false.
 *
 * @param follow The follow.
 * @returns The date in words, or null when none is known.
 */
export function nextEpisodeDay(follow: FollowSubject): string | null {
  if (follow.kind === "movie" || follow.status === "announced" || !follow.nextAirDate || follow.nextAirDate < today()) return null;
  return dateLabel(follow.nextAirDate);
}

/**
 * What a film that is not out yet says: « Sortie prévue le 12 mars 2027 », « Annoncé, date inconnue », or that its date
 * was not read yet: « inconnue » would say the provider was asked and names none.
 *
 * @param subject The follow, or the queue's card: what the server serves of the release.
 * @returns The words.
 */
export function awaitedReleaseLabel(subject: { releaseDate?: string | null; releaseUnread?: boolean }): string {
  const date = dateLabel(subject.releaseDate);
  return date === null
    ? i18next.t(subject.releaseUnread === true ? "screens.acquisition.releaseUnread" : "screens.acquisition.releaseUndated")
    : i18next.t("screens.acquisition.releaseOn", { date });
}

/**
 * The same of a film no date is known for, as a sentence of its card.
 *
 * @param subject The follow, or the queue's card.
 * @returns The sentence: the provider names no date, or nobody asked it yet.
 */
export function awaitedUndatedSentence(subject: { releaseUnread?: boolean }): string {
  return i18next.t(subject.releaseUnread === true ? "surfaces.card.awaitedUnread" : "surfaces.card.awaitedUndated");
}

/**
 * The year a follow is dated by, as it is written on a card or a tile. A medium nothing dates is served
 * `null` (the contract's `Follow.year`) and the maquette's own mocks hold an empty string for it: both say
 * nothing — never the word « null ».
 *
 * @param follow The follow.
 * @returns The year as text, or an empty string when none is known.
 */
export function followYear(follow: Pick<FollowSubject, "year">): string {
  return follow.year == null ? "" : String(follow.year);
}

/** What the fraction says of a series whose catalogue is unknown. */
export const UNKNOWN_FRACTION = "—";

/**
 * A series' « held/aired » fraction. A film has none; a series whose catalogue
 * is unknown says « — » rather than a figure it does not have, and one only
 * announced says nothing: its own word already says that nothing aired.
 *
 * @param follow The follow.
 * @returns The fraction, « — », or null for a film and for an announced series that holds nothing.
 */
export function followFraction(follow: FollowSubject): string | null {
  if (follow.kind === "movie") return null;
  // A TOTAL NOBODY HAS — unknown, or zero (nothing aired) — IS NO DENOMINATOR: what is held is said alone, in words,
  // and a medium that holds nothing says nothing (row 628).
  if (follow.aired == null || follow.aired === 0) {
    if ((follow.owned ?? 0) > 0) return heldOverTotal(follow.owned ?? 0, null);
    // STILL TO COME WHATEVER ITS STATUS: paused, or being checked after a pause, its first episode is as far ahead.
    return follow.status === "announced" || follow.nextAirDate != null ? null : UNKNOWN_FRACTION;
  }
  return heldOverTotal(follow.owned ?? 0, follow.aired);
}

/**
 * A follow's fraction with what is on its way beside it: « 36/46 · 10 en cours », as its card and its tile say it.
 *
 * @param follow The follow.
 * @returns The words, or null where the follow has no fraction.
 */
export function followFigures(follow: FollowSubject): string | null {
  const fraction = followFraction(follow);
  return fraction === null ? null : [fraction, onItsWaySaid(follow.onItsWay, follow.onlyAsked)].filter((part) => part !== null).join(" · ");
}

/**
 * The line the panel's head adds for a series' fraction: the fraction with « épisodes » after it, or the held count
 * in words, which already says it; nothing where the fraction says nothing.
 *
 * @param fraction What `followFraction` answered.
 * @returns The text to append to the head, or an empty string.
 */
export function fractionMeta(fraction: string | null): string {
  if (!fraction || fraction === UNKNOWN_FRACTION) return "";
  return " · " + fraction + (fraction.includes("/") ? i18next.t("panels.follow.episodesSuffix") : "");
}

/**
 * The grid tile's badge: a NUMBER for what is actionable, « • » for a film,
 * « ? » with no verdict, and NOTHING when there is nothing to do — absence is
 * the signal.
 *
 * THE NUMBER IS THE ASKS THE SERVER COUNTS (row 895): the card beside it says « 1 demande », and a tile saying « 10 »
 * for the same follow (ten aired episodes not held, one of them asked) contradicts it. The catalogue's difference is
 * only the fallback where the server counts no ask, less what is on its way (`seasonStanding`), which the line
 * beside it counts apart: « 36/46 · 5 en cours » is a tile of 5. With all of it on its way, the tile is a dot.
 *
 * @param subject The follow.
 * @returns The badge's text and tone, or null.
 */
export function gridBadge(subject: FollowSubject): { txt: string; tone: string } | null {
  const follow = { ...subject, status: shownStatus(subject) };
  if (follow.status === "to_grab" || follow.status === "acquiring" || follow.status === "pending") {
    if (follow.kind === "movie") return { txt: "•", tone: follow.status };
    const counts = follow.askCounts;
    const asks = counts ? counts.foundNothing + counts.allFiltered + counts.inconclusive + counts.notSearched : 0;
    if (asks > 0) return { txt: String(asks), tone: follow.status };
    const { missing, onItsWay } = seasonStanding({
      aired: follow.aired ?? null, held: follow.owned ?? 0, onItsWay: follow.onItsWay,
    });
    return { txt: missing === 0 && onItsWay > 0 ? "•" : String(Math.max(1, missing)), tone: follow.status };
  }
  if (follow.status === "unverified" || follow.status === "verifying") return { txt: "?", tone: "neutral" };
  return null;
}

// The one cron shape this interface can read: a minute, a list of hours, and
// every day. Anything else is said raw, and the sentence says so.
const DAILY_CRON = /^(\d+)\s+([\d,]+)\s+\*\s+\*\s+\*$/;

/**
 * A cron expression turned into the sentence a phone card can say. The
 * scheduler returns it raw; the interface translates it, and falls back to
 * the raw form only when it cannot — saying so rather than inventing.
 *
 * @param cron The expression, as the scheduler returns it.
 * @returns The sentence.
 */
export function cadenceSentence(cron: string): string {
  const matched = DAILY_CRON.exec(String(cron).trim());
  if (!matched) {
    return i18next.t("screens.acquisition.cadence.unread", { expression: escapeHtml(cron) });
  }
  const minute = matched[1].padStart(2, "0");
  const hours = matched[2]
    .split(",")
    .map((hour) => i18next.t("surfaces.clock.timeOfDay", { hour: hour, minute: minute }));
  const when =
    hours.length === 1
      ? i18next.t("screens.acquisition.cadence.atOne", { hour: hours[0] })
      : i18next.t("screens.acquisition.cadence.atMany", {
          hours: hours.slice(0, -1).join(", "),
          last: hours[hours.length - 1],
        });
  const frequency =
    hours.length === 1
      ? i18next.t("screens.acquisition.cadence.onceADay")
      : i18next.t("screens.acquisition.cadence.timesADay", { times: hours.length });
  return i18next.t("screens.acquisition.cadence.sentence", { frequency: frequency, when: when });
}

/**
 * The clock time of the next search the server states, in the browser's local time.
 *
 * @param instant The ISO 8601 instant with its offset, as `nextSearch` carries it.
 * @returns The hour and minute, phrased as the cadence sentence phrases its hours.
 */
export function nextSearchClock(instant: string): string {
  const at = new Date(instant);
  return i18next.t("surfaces.clock.timeOfDay", {
    hour: at.getHours(),
    minute: String(at.getMinutes()).padStart(2, "0"),
  });
}

/**
 * A follow's own next search, when it falls AFTER the scheduler's next fire — the fire then passes over it.
 *
 * The search pass gates every row by its own cadence tier, so the scheduler's next fire is the time the pass RUNS,
 * not the time a waiting row is searched: « à 3 h 40 » beside a row whose back-off runs to the 25th is a lie
 * (row 611, § 13). The follow says its own date, served by the engine from the same tiers the pass reads.
 *
 * @param follow The follow, with the date the engine serves for its waiting rows.
 * @param fire The ISO 8601 instant of the scheduler's next fire, as `nextSearch` carries it.
 * @returns The follow's date, epoch seconds, or null when the next fire is the pass that takes it.
 */
export function ownNextSearchAfter(follow: Pick<Follow, "nextSearchAt">, fire: string): number | null {
  const own = follow.nextSearchAt;
  return own != null && own * 1000 > new Date(fire).getTime() ? own : null;
}

/** The outcomes a follow's asks are counted under, in the order the line says them, with the word of each. */
const ASK_OUTCOMES = [
  ["foundNothing", "surfaces.ladder.foundNothing"],
  ["foundOthers", "surfaces.ladder.foundOthers"],
  ["allFiltered", "surfaces.ladder.allFiltered"],
  ["inconclusive", "screens.acquisition.askInconclusive"],
  ["notSearched", "screens.acquisition.askNotSearched"],
] as const;

/**
 * What a follow's waiting wanted rows say, counted per outcome: « 18 demandes · rien trouvé ».
 *
 * A FACT ABOUT THE ASKS, never about the catalogue (row 633): a follow with no catalogue still says what its rows
 * found, beside « Non vérifié ». One outcome is named once; several are counted apart.
 *
 * @param counts The server's `askCounts` of the follow.
 * @param refusals What its latest refused search said: it words the one ask it is of (« au-dessus de 15 Gio »);
 *   over several, it is one of them alone, and says nothing of the others.
 * @returns The line, or null where no ask is counted.
 */
export function askLine(counts: NonNullable<Follow["askCounts"]>, refusals?: Follow["searchRefusals"]): string | null {
  // THE SERVER COUNTS THE ASKS THAT MET OTHER RELEASES AMONG THOSE THAT FOUND NOTHING OF THEIRS: said apart here.
  const others = counts.foundOthers ?? 0;
  const said = { ...counts, foundNothing: counts.foundNothing - others, foundOthers: others };
  const present = ASK_OUTCOMES.map(([name, key]) => ({
    count: said[name],
    word: name === "allFiltered" && said.allFiltered === 1 ? filteredWord(refusals, i18next.t) : i18next.t(key, { count: said[name] }),
  }))
    .filter((outcome) => outcome.count > 0);
  if (present.length === 0) return null;
  const total = present.reduce((sum, outcome) => sum + outcome.count, 0);
  const detail = present.length === 1
    ? present[0].word
    : present.map((outcome) => i18next.t("screens.acquisition.askCount", { count: outcome.count, outcome: outcome.word })).join(", ");
  return `${i18next.t("screens.acquisition.asks", { count: total })} · ${detail}`;
}

/**
 * That a follow is being searched, as the cards of its requests say it: its pass running, or waiting its turn.
 *
 * THE SERVER WITHHOLDS THE FOLLOW'S DATE WHILE IT SEARCHES, and no date otherwise reads « the next pass takes it »: the
 * card promised 3 h 40 to a search under way. A follow served a date is not being searched, whatever a card read before.
 *
 * @param follow The follow.
 * @param queue The queue's answer, undefined while unread.
 * @returns The sentence, or null where no card of it says a search.
 */
function searchUnderWaySentence(
  follow: Pick<Follow, "nextSearchAt"> & Partial<Pick<Follow, "ids" | "kind">>,
  queue: AcquisitionQueue | undefined,
): string | null {
  const key = followKeyOf(follow);
  if (follow.nextSearchAt != null || key === null || queue === undefined) return null;
  const searched = [...queue.inFlight, ...queue.arrivals]
    .filter((card) => isOfMedium(card, key, asMediaKind(follow.kind)))
    .flatMap((card) => (card.ladder ?? []).filter((rung) => rung.rung === "searched")
      .map((rung) => ({ state: rung.state, queued: card.searchQueued === true })));
  if (searched.some((rung) => rung.state === "now")) {
    const word = rungStanding({ rung: "searched", state: "now" });
    return `${word.charAt(0).toUpperCase()}${word.slice(1)}.`;
  }
  return searched.some((rung) => rung.queued) ? `${i18next.t("screens.media.seasonWaitingOnPipeline")}.` : null;
}

/**
 * When the follow is searched next, in a sentence: its own date where the pass that fires next skips it, the slot of
 * that fire otherwise, that none is scheduled, or that it is being searched now.
 *
 * @param follow The follow, with the date the engine serves for its waiting rows.
 * @param fire The scheduler's next fire as `nextSearch` carries it: null when none is scheduled, undefined while unread.
 * @param queue The queue's answer, whose cards say a search under way; undefined while unread.
 * @returns The sentence, or null while the schedule is unread.
 */
export function nextSearchSentence(
  follow: Pick<Follow, "nextSearchAt" | "releaseDate"> & Partial<Pick<Follow, "ids" | "kind">>
    & { status?: string; releaseUndated?: boolean; releaseUnread?: boolean },
  fire: string | null | undefined,
  queue?: AcquisitionQueue,
): string | null {
  // NO PASS TAKES A PAUSED FOLLOW: an hour promised there was never kept. A film not out yet says its date, paused or
  // not, since its chip then says « En pause » and nothing else on the card says when it is released.
  if (follow.status === PAUSED_STATUS) {
    if (follow.releaseDate != null)
      return i18next.t("surfaces.card.awaitedRelease", { date: dateLabel(follow.releaseDate) ?? follow.releaseDate });
    const paused = i18next.t("screens.acquisition.noSearchWhilePaused");
    return follow.releaseUndated === true ? `${awaitedUndatedSentence(follow)} ${paused}` : paused;
  }
  // A FILM WHOSE RELEASE IS AHEAD IS NOT SEARCHED BEFORE IT (row 813): no hour is promised, the wait is said.
  // ONE ANNOUNCED WITH NO DATE NEITHER: the pass leaves it alone until its provider dates it or says it is out.
  if (follow.releaseDate != null || follow.releaseUndated === true)
    return i18next.t("screens.acquisition.noSearchBeforeRelease");
  const underWay = searchUnderWaySentence(follow, queue);
  if (underWay !== null) return underWay;
  if (fire === undefined) return null;
  if (!fire) return i18next.t("screens.acquisition.nextSearchNone");
  const own = ownNextSearchAfter(follow, fire);
  if (own !== null && isToday(own)) return i18next.t("screens.acquisition.nextSearch", { at: timeOfDay(own) });
  return own === null
    ? i18next.t("screens.acquisition.nextSearch", { at: nextSearchClock(fire) })
    : i18next.t("screens.acquisition.nextSearchOn", { day: dayOf(own) });
}

/**
 * What a follow's asks say, with the next search when one is scheduled: « 18 demandes · rien trouvé. Prochaine recherche à 15 h 40. »
 *
 * @param follow The follow.
 * @param fire The scheduler's next fire, as `nextSearchSentence` reads it.
 * @param queue The queue's answer, as `nextSearchSentence` reads it.
 * @returns The sentence, or null where the server counts no ask for the follow.
 */
export function askSentence(
  follow: Pick<Follow, "askCounts" | "nextSearchAt" | "releaseDate">
    & Partial<Pick<Follow, "searchRefusals" | "ids" | "kind">>
    & { status?: string; releaseUndated?: boolean; releaseUnread?: boolean },
  fire: string | null | undefined,
  queue?: AcquisitionQueue,
): string | null {
  // WHILE ITS PASS RUNS, its seasons are searched one after the other: « pas encore cherchées. Prochaine recherche à
  // 3 h 40 » denied the search under way (preprod, 2026-12-30). // french-ok: rendered copy quoted
  if (follow.status === VERIFYING_STATUS) return null;
  const line = follow.askCounts === undefined ? null : askLine(follow.askCounts, follow.searchRefusals);
  if (line === null) return null;
  // RELEASES CAME BACK, NONE OF THEM THE ONE ASKED: the latest search says how many. A follow that waits says it in its
  // own sentence, on its card and in its panel.
  const others = (follow.askCounts?.foundOthers ?? 0) > 0 && (follow.searchRefusals?.rawCount ?? 0) > 0
    && follow.status !== undefined && follow.status !== WAITING_STATUS;
  // SEVERAL ASKS REFUSED: the latest search says which row a cost limit refused, and by how much.
  const costly = (follow.askCounts?.allFiltered ?? 0) > 1 && costDoor(follow.searchRefusals, i18next.t) !== null;
  const latest = others || costly
    ? refusalSentence(follow, i18next.t) : null;
  return [`${line}.`, latest === null ? null : `${latest}.`, nextSearchSentence(follow, fire, queue)].filter(Boolean).join(" ");
}
