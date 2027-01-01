// The tunnel's verbs, as the layer answers them.
//
// A FILE OF ITS OWN, and not a growth of `acquisition.ts`. That module is at
// 233 non-blank lines against a soft warning at 250, and these three
// operations are one subject — what the operator DOES to a tunnel — beside its
// subject, which is what is wanted and what is being fetched. Invariant 6 asks
// for the cut before the ceiling, not after it.
//
// WHAT MAKES THESE THREE DIFFERENT FROM THEIR NEIGHBOURS: they must MOVE
// SOMETHING. A verb is proved by the state it changes, never by the message it
// answers, so a handler here that acknowledged and mutated nothing would let a
// rule pass over a build that called the operation and threw the answer away —
// which is exactly what `data-take` did for a whole wave under a green gate.
// Each one below writes the state the surface reads back.
//
// A FOLLOW IS ADDRESSED BY ITS MEDIUM'S KEY (`../follow-key`), a journey by its
// subject, which the layer still holds as a title; the backend wants an info
// hash for the latter, and the demand register carries that.
import { filmYearOf } from "../../lib/film-year";
import { asksAnother, asksAudio, asksYear, abandonedInPlace, mayKeep, mayLeaveBroken, mayLookAgain } from "../../lib/reasons";
import { answerQueued } from "./queued-acts";
import SEASONS from "../seeds/seasons.json";
import INCOMPLETE_SHOWS from "../seeds/incomplete-shows.json";
import { POST, route } from "./shared";
import { mediumOfKey } from "../follow-key";
import { forgetLadder, ladderOf } from "./ladder";
import { SETTLED_LISTS, beginCheck, waitsOnPlex } from "./plex-question";
import { acquisitionKey } from "../../lib/arrival-slots";
import { openSearchRun } from "../search-runs";
import { mockState } from "../state";
import { emit } from "../stream";
import { accountName } from "../account";
import { refused, type MockRoute } from "../router";
import type { components } from "../../contract/types";
import { NO_JOURNEY, closedAcquisition, keyOfJourney, type HeldCard } from "../held-card";
import { seasonsAnswer } from "./media";
import { queueSeasonSearch, recoverSeason, takeAloneEpisodes } from "./season-recovery";
import { askReplacement } from "./replacement";

type Schemas = components["schemas"];

// The pipeline is BUSY unless it is idle. DOIT-4 turns on this one word: an ask
// that arrives while the machine is working is queued VISIBLY — « En file —
// pipeline en cours » — and never refused. The backend answers 409 for the same
// case; NE-DOIT-PAS-3 forbids the interface showing it, so the layer answers
// what the interface requires and the difference is a demand.
const IDLE = "idle";

// The stage tokens the journey's pips are drawn from. They are the contract's
// own `JourneyStage.state` values, carried like every other token here — the
// VALUES are the layer's data, the NAMES are code and are English.
const DONE = "done";
const RUNNING_NOW = "now";
const UPCOMING = "pending";
const MILLISECONDS_PER_SECOND = 1000;

// What a follow being acquired reads as — the contract's own `Follow.status`
// token, carried like every other token in this layer.
const BEING_ACQUIRED = "acquiring";

// Who asked for a one-off season: the account, once, in the application — the
// contract's own `Requester.via` token.
const ASKED_ONCE = "request";
// Who launched a season asked for on a sheet: a person — the contract's own
// `QueueCard.trigger` token.
const ASKED_BY_HAND = "manual";
// A one-off card's line names its season the way an episode line does: « S03 ».
const SEASON_MARK = "S";
const SEASON_DIGITS = 2;
const DIGITS_FILL = "0";

// A refused ask's status and its developer line, as the server answers them.
const CONFLICT = 409;
const SEASON_UNKNOWN = "The episode list of that show is not known yet.";
const JOURNEY_ENDED = "That journey has ended.";
const JOURNEY_RUNNING = "That journey is running.";
const NO_YEAR_AWAITED = "That journey waits on no year.";
const NO_AUDIO_AWAITED = "That journey asks nothing about its audio.";
const JOURNEY_NOT_FILED = "That journey's medium is not filed.";

// AN ABANDONED JOURNEY IS HELD AGAINST THE STATE it was abandoned on: a reset forgets it with
// everything else. Its card is gone, so only this says « ended » rather than « no such card ».
const REFUSAL_LINES = {
  "journey.ended": JOURNEY_ENDED,
  "journey.running": JOURNEY_RUNNING,
  "journey.not_filed": JOURNEY_NOT_FILED,
} as const;

const abandoned = new WeakMap<ReturnType<typeof mockState>, Set<string>>();

// The seeds this module derives from, named at their shapes. A handler holds no
// data literal: what it answers traces to one of these or to the request.
const SEASON_COUNT = SEASONS as Record<
  string,
  { season: number; aired: number; owned: number }[]
>;

/**
 * Whether the machine is working, and an ask therefore waits.
 *
 * READ FROM THE LAYER'S OWN PIPELINE STATE, which is what `runPipeline`,
 * `pausePipeline` and `killPipeline` write. It is deliberately NOT the engine's
 * `pipe` field: that lives in the interface's store, and a layer deciding what
 * to answer from a value the interface holds would be answering its own
 * question.
 *
 * @returns True when the ask is queued rather than started now.
 */
function queued(): boolean {
  return mockState().pipelineState !== IDLE;
}

/**
 * One medium's ladder — laid and held by `./ladder`, which the queue's cards
 * read too.
 *
 * @param subject The medium the journey followed.
 * @returns Its stages — the same array on every call, so a verb that moves them
 *   moves what the next read answers.
 */
export function stagesOf(subject: string) {
  return ladderOf(subject);
}

/**
 * Puts a journey back into the queue, or back onto the scrape.
 *
 * THE TWO ARE NOT THE SAME MOVE, and the difference is what makes either one
 * visible. §20's « reprend là où il s'est arrêté » is a thing the operator
 * WATCHES on the strip, so a verb whose effect the strip cannot show has not
 * been proved by anything:
 *
 * - **Requeued**, the item is WAITING again. Every stage from the first
 *   unfinished one becomes still-to-come: nothing is running, it sits in the
 *   queue. That is also what DOIT-4 draws when the machine is busy.
 * - **Re-scraped**, the passage is running again FROM that stage: the first
 *   unfinished stage becomes the one running and everything after it is still
 *   to come.
 *
 * A FIRST VERSION MOVED NOTHING AT ALL and the rule caught it. It set the first
 * unfinished stage to `now` — which it already was, for the only journey the
 * fixture holds — and copied that stage's own words onto itself. « Restarted »
 * and « still running » looked identical, so a build that called the operation
 * and one that ignored it read the same.
 *
 * Args:
 *     subject: The medium the journey followed.
 *     running: Whether the passage runs again now, or waits in the queue.
 */
function restart(subject: string, running: boolean): void {
  const stages = stagesOf(subject);
  const resumeAt = stages.findIndex((stage) => stage.state !== DONE);
  const from = resumeAt === -1 ? 0 : resumeAt;
  stages.forEach((stage, index) => {
    if (index < from) return;
    stage.state = running && index === from ? RUNNING_NOW : UPCOMING;
    // AND ITS TIME WITH IT (K4b-G3): the stage running again runs since now; one still to come has none.
    stage.at = stage.state === RUNNING_NOW ? Math.floor(Date.now() / MILLISECONDS_PER_SECOND) : null;
  });
}

/**
 * How many episode-level asks a season's ask absorbs.
 *
 * DERIVED FROM THE SEED THE INTERFACE ITSELF DRAWS FROM, and that is the whole
 * correction. A first version crossed the sheet's provider CATALOGUE with the
 * owned-episode seed and answered **10** for Silo's season 3 — while the panel
 * beside it printed « 6/7 · 1 manquant ». The catalogue says how many episodes
 * a season will have (ten announced); `seasons.json` says how many have AIRED
 * and how many are held, which is what the matrix is drawn from and what a
 * season grab is actually for. An interface that says « 1 manquant » and then
 * « 10 épisodes à récupérer » contradicts itself in two adjacent sentences.
 *
 * A season nothing is known about absorbs nothing, which is the honest answer
 * rather than a guess.
 *
 * @param title The follow.
 * @param season The season, 1-based.
 * @returns How many episodes the ask covers.
 */
function episodesMissingFromSeason(title: string, season: number): number {
  const counted = (SEASON_COUNT[title] ?? []).find(
    (one) => one.season === season);
  // A SEASON THAT TABLE DOES NOT CARRY is counted the way the season surfaces
  // draw it — aired by the scenario's date, less what is held — so the answer
  // never says « aucun épisode » beside a card reading « 0/23 ».
  const drawn = seasonsAnswer([title]);
  const aired = counted?.aired ?? drawn.aired[String(season)] ?? 0;
  const missing = aired - (counted?.owned ?? (drawn.owned[String(season)] ?? []).length);
  return missing > 0 ? missing : 0;
}

/**
 * A whole season's acquisition, as the queue holds it — followed or not, ONE
 * card of the same shape (« uniformiser les comportements »).
 *
 * @param title The show.
 * @param season The season asked for, 1-based.
 * @param follow The follow that asks for it, or undefined for a series nobody
 *     follows — a one-off, asked by the account, once, in the application.
 * @returns Its card: the show's identity and poster, the season on its line and
 *     in its fields, and a person's ask as its trigger.
 */
function seasonCard(
  title: string, season: number, follow: { ids?: unknown; poster?: string | null } | undefined,
): HeldCard {
  const show = follow ?? (INCOMPLETE_SHOWS as {
    title: string; ids: Record<string, string | number> | null; poster: string | null;
  }[]).find((one) => one.title === title);
  return {
    title,
    secondaryLine: SEASON_MARK + String(season).padStart(SEASON_DIGITS, DIGITS_FILL),
    // A SEASON IS ASKED OF A SERIES, always.
    kind: "show",
    season,
    episode: null,
    trigger: ASKED_BY_HAND,
    ids: (show?.ids ?? null) as Schemas["QueueCard"]["ids"],
    poster: show?.poster ?? null,
    strip: [0, 0, 0, 0, 0],
    // A FOLLOW'S CARD NAMES THE FOLLOW as its requester, read where every card's
    // is; a one-off names the account's ask.
    ...(follow === undefined ? { requester: { name: accountName(), via: ASKED_ONCE } } : {}),
  };
}

/**
 * Closes the journey of a filed medium whose Plex check waits: its card leaves the settled lists, and
 * so « À traiter ». NOTHING ON DISK MOVES: no quarantine, no other release searched, the follow kept.
 *
 * @param key The acquisition's key.
 */
function closeFiledJourney(key: string): void {
  const state = mockState();
  for (const list of SETTLED_LISTS) state[list] = state[list].filter((card) => acquisitionKey(card) !== key);
  state.blocked = state.blocked.filter((card) => acquisitionKey(card) !== key);
  forgetLadder(key);
  abandoned.set(state, (abandoned.get(state) ?? new Set<string>()).add(key));
}

/** How long the layer takes to set a release's files aside, in milliseconds. */
const SET_ASIDE_MILLISECONDS = 500;

/**
 * Sets a journey's release aside and asks the search of another, which the journey then names (`SearchAsked`).
 *
 * @param key The key its card served.
 */
function searchAnother(key: string): void {
  const ladder = structuredClone(stagesOf(key));
  closeFiledJourney(key);
  const now = Date.now() / 1000;
  const asked = { reason: "step_error" as const, since: now, resumedAt: now, search: { runUid: openSearchRun(), refused: null } };
  if (ladder.length > 0) ladder[0].blocks = [...(ladder[0].blocks ?? []), asked];
  mockState().journeyStages[key] = ladder;
  setTimeout(() => emit("TunnelDone"), SET_ASIDE_MILLISECONDS);
}

/**
 * Why a journey cannot be abandoned, in the server's order: ended, then not filed, then running.
 *
 * @param key The key its card served.
 * @returns The refusal's code, or null when it can be abandoned.
 */
function abandonRefusal(key: string): "journey.ended" | "journey.running" | "journey.not_filed" | null {
  if (closedAcquisition(key) !== null || abandoned.get(mockState())?.has(key) === true) return "journey.ended";
  if (mockState().blocked.some((card) => acquisitionKey(card) === key && abandonedInPlace(card))) return null;
  if (!waitsOnPlex(key)) return "journey.not_filed";
  return stagesOf(key).some((stage) => stage.state === RUNNING_NOW) ? "journey.running" : null;
}

/** Every route the tunnel's verbs answer. */
export function acquisitionVerbRoutes(): MockRoute[] {
  return [
    // A HELD FILM REPLACED: its follow asks it again, `replacing` raised (row 1012).
    route("askReplacement", POST, "/acquisition/replacements", askReplacement),
    route(
      "grabSeasonForFollow",
      POST,
      "/acquisition/follows/{followedId}/seasons/{season}/grab",
      (request) => {
        // THE KEY NAMES THE MEDIUM, followed or not (K3-G1): a season is asked
        // of a series nobody follows as well, and a key nothing known answers to is a 404.
        const medium = mediumOfKey(request.parameters.followedId);
        if (medium === null) return refused(404, "no medium answers to that key", "acquisition.not_found");
        const title = medium.title;
        const season = Number(request.parameters.season);
        const state = mockState();
        // THE FOLLOW'S STATE MOVES, and that is what the rule reads. A season
        // asked for is a season being acquired; the interface has no per-season
        // status to write — `Follow.status` is the whole follow's — and the
        // register carries that as a demand rather than this file inventing
        // one.
        const found = medium.follow;
        // A ONE-OFF NOBODY CAN COUNT IS REFUSED, never answered 0: its show's
        // episode list is not known. A follow is not, whatever the mark says.
        if (found === undefined && state.uncataloguedShows.includes(title)) {
          return refused(CONFLICT, SEASON_UNKNOWN, "acquisition.season_unknown",
            { followedId: request.parameters.followedId });
        }
        const missing = episodesMissingFromSeason(title, season);
        // ONLY WHEN THE SEASON HAD SOMETHING TO GET. An answer of zero moved an
        // up-to-date follow to being acquired: « 5/5 · En cours d'acquisition »
        // on the follow's row and panel, beside the sentence « aucun épisode à
        // récupérer » just said. Nothing is acquired, so nothing moves.
        if (found !== undefined && !queued() && missing > 0) found.status = BEING_ACQUIRED;
        // THE SEASON'S RECOVERY IS ONE CARD, followed or not (Q5): a series
        // nobody follows begins no follow (round 10 Q2) and its card is a
        // one-off; a followed series' card is the follow's. The ask moves the
        // world — never a success over an unchanged one (B-378) — and the
        // episodes of that season it covers leave « En cours » (Q6). ONE ITEM,
        // ONE CARD: a second ask queues nothing more, and says so.
        const recovery = found !== undefined && missing === 0
          ? { reused: false }
          : recoverSeason(seasonCard(title, season, found));
        // AN ASK THAT WAITS SAYS SO ON ITS CARD, as the server's does (`searchQueued`).
        if (queued()) queueSeasonSearch(title, season);
        return {
          season,
          absorbedCount: missing,
          queued: queued(),
          reused: recovery.reused,
          // NULL, ALWAYS, and it is not a placeholder. The layer holds no run
          // identifier at all — `runPipeline` answers `uid: null` for the same
          // reason — and the register asks the backend for one.
          runUid: null,
        };
      },
    ),
    route(
      "takeSeasonEpisodes",
      POST,
      "/acquisition/follows/{followedId}/seasons/{season}/episodes",
      (request) => {
        const medium = mediumOfKey(request.parameters.followedId);
        if (medium === null) return refused(404, "no medium answers to that key", "acquisition.not_found");
        const season = Number(request.parameters.season);
        const asked = takeAloneEpisodes(medium.title, season);
        if (asked === null)
          return refused(CONFLICT, "no episode of the season is left to take", "acquisition.nothing_to_take");
        return { season, absorbedCount: asked, queued: false, reused: false, runUid: null };
      },
    ),
    route(
      "requeueJourney",
      POST,
      "/acquisition/journeys/{journeyId}/requeue",
      (request) => {
        // BY THE KEY ITS CARD SERVED (K4b-G1), never by a title.
        const key = keyOfJourney(request.parameters.journeyId);
        if (key === null) return refused(400, NO_JOURNEY, "request.invalid");
        // QUEUED, so nothing runs: every unfinished stage is waiting. A PLEX CHECK asked again is under
        // way, and only it: what was filed is not climbed again.
        if (waitsOnPlex(key)) beginCheck(key);
        else restart(key, false);
        return { queued: queued(), runUid: null };
      },
    ),
    route(
      "setJourneyYear",
      POST,
      "/acquisition/journeys/{journeyId}/year",
      (request) => {
        const key = keyOfJourney(request.parameters.journeyId);
        if (key === null) return refused(400, NO_JOURNEY, "request.invalid");
        const year = filmYearOf(String((request.body as { year?: unknown }).year));
        if (year === null)
          return refused(400, "No film is of that year.", "request.invalid", { fields: ["year"] });
        // ASKED, or typed before and corrected while the film is still here.
        const card = mockState().blocked.find((one) => acquisitionKey(one) === key
          && (asksYear(one.failedReason) || one.typedYear !== undefined));
        if (card === undefined) return refused(CONFLICT, NO_YEAR_AWAITED, "journey.year_not_awaited");
        // DATED, so its step no longer fails: it goes on from its verification.
        delete card.failedStep;
        delete card.failedReason;
        card.typedYear = year;
        restart(key, true);
        return { queued: queued(), runUid: null };
      },
    ),
    route(
      "answerJourneyAudio",
      POST,
      "/acquisition/journeys/{journeyId}/audio",
      (request) => {
        const key = keyOfJourney(request.parameters.journeyId);
        if (key === null) return refused(400, NO_JOURNEY, "request.invalid");
        const { answer } = request.body as { answer?: unknown };
        if (answer !== "keep" && answer !== "replace" && answer !== "leave")
          return refused(400, "No such answer.", "request.invalid", { fields: ["answer"] });
        const card = mockState().blocked.find((one) => acquisitionKey(one) === key && (asksAudio(one.failedReason) || asksAnother(one.failedReason)));
        if (card === undefined || (answer === "replace" && !mayLookAgain(card.failedReason))
          || (answer === "keep" && !mayKeep(card.failedReason)) || (answer === "leave" && !mayLeaveBroken(card.failedReason)))
          return refused(CONFLICT, NO_AUDIO_AWAITED, "journey.audio_not_awaited");
        // SET ASIDE, its journey ends and another is searched for; KEPT, or its other episodes filed, it goes on to the library.
        if (answer === "replace") searchAnother(key);
        else {
          delete card.failedStep;
          delete card.failedReason;
          restart(key, true);
        }
        return { queued: queued(), runUid: null };
      },
    ),
    route(
      "rescrapeJourney",
      POST,
      "/acquisition/journeys/{journeyId}/rescrape",
      (request) => {
        const key = keyOfJourney(request.parameters.journeyId);
        if (key === null) return refused(400, NO_JOURNEY, "request.invalid");
        // RUNNING AGAIN, from the stage the passage stopped at.
        restart(key, true);
        return { queued: queued(), runUid: null };
      },
    ),
    route(
      "abandonJourney",
      POST,
      "/acquisition/journeys/{journeyId}/abandon",
      (request) => {
        const key = keyOfJourney(request.parameters.journeyId);
        if (key === null) return refused(400, NO_JOURNEY, "request.invalid");
        // ONLY A FILED MEDIUM, or one whose folder is not found: one still in the staging is abandoned by its folder (`discardStagedMedia`).
        // The layer reads « filed, not ended » off the Plex check still waiting; each refusal by its code.
        const why = abandonRefusal(key);
        // WHILE ITS CHECK RUNS IT WAITS ITS TURN (§ 6).
        if (why === "journey.running")
          return answerQueued({
            verb: "abandon_journey", title: mediumOfKey(key)?.title ?? key, journeyId: request.parameters.journeyId, subject: key,
            waitReason: "items_held", held: () => abandonRefusal(key) === "journey.running",
            run: () => {
              const now = abandonRefusal(key);
              if (now === null) closeFiledJourney(key);
              return now === null ? {} : now === "journey.ended" ? { reason: now } : { outcome: "refused", reason: now };
            },
          });
        if (why !== null) return refused(CONFLICT, REFUSAL_LINES[why], why);
        closeFiledJourney(key);
        return { ok: true };
      },
    ),
  ];
}
