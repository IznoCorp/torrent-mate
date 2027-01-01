// The follow rules (torrent-mate#193): stated, matched against the deck's own titles, answered.
//
// THE TITLES ARE THE SUGGESTIONS' SEED, its posters and its identities with it: no provider is asked here, so a studio
// is given a stable slice of them, a title's words the ones that hold them. What a title's state is comes from the same
// records the other surfaces read — the follows, the library, the account's rejections — as the server derives it.
import EXPLORE from "../seeds/explore.json" with { type: "json" };
import SUGGESTIONS from "../seeds/suggestions.json";
import type { components } from "../../contract/types";
import { today } from "../../lib/clock";
import { signedInId } from "../identity";
import { refused, type MockRequest, type MockRoute, type Refusal } from "../router";
import { mockState } from "../state";
import { emit } from "../stream";
import { newFollow } from "./new-follow";
import { DELETE, GET, PATCH, POST, field, route } from "./shared";

type Schemas = components["schemas"];
type Rule = Schemas["FollowRule"];
type Match = Schemas["RuleMatch"];
type Stated = Pick<Rule, "criterion" | "value" | "kinds" | "sinceYear">;
type Held = ReturnType<typeof mockState>["followRules"][number];

const NOT_FOUND = 404;
const CONFLICT = 409;
const NO_RULE = "this account has no such rule, or it matched no such title";
const NO_VALUE = "that value is not in its criterion's format";
const ALREADY = "this account already has a rule on the same thing";
const FULL = "this account has as many rules as one may";
const FILM_ONLY = new Set(["director", "collection"]);
const MATCH_ID = /^(movie|show):tmdb:\d+$/;
const MOST_ASKED = 10;
const MOST_WEEKLY = 10;
const MOST_RULES = 30;
const SECOND = 1000;

// ABOUT WHAT A FILM AND AN EPISODE WEIGH, and how many episodes a seeded show counts: invented, no index is read.
const FILM_BYTES = 9_300_000_000;
const EPISODE_BYTES = 1_900_000_000;
const EPISODES = 24;
// One title in this many is still to come, on a date of its own; and a studio lists more than it was read.
const AHEAD_EVERY = 6;
const SLICES = 3;
const BEYOND = 40;
// Of a rule whose week is taken, one title in this many came out two days ago and waits its turn.
const WAITING_EVERY = 4;
// A show has this many seasons more than the week's number allows, of a rule that asks by itself.
const SEASONS_MORE = 3;
const TWO_DAYS_AGO = 172_800_000;
// The studio whose shows are not all read, and how many are missing.
const UNREAD: Record<string, number> = { "10342": 2 };

/** What the search of a name answers: invented studios, people and collections. */
const SUBJECTS: Record<string, Omit<Schemas["RuleSubject"], "image">[]> = {
  studio: [
    { value: "9993", name: "DC Entertainment", detail: "US" },
    { value: "41077", name: "A24", detail: "US" },
    { value: "10342", name: "Studio Ghibli", detail: "JP" },
  ],
  director: [
    { value: "137427", name: "Denis Villeneuve", detail: "Premier Contact · Dune" },
    { value: "608", name: "Hayao Miyazaki", detail: "Le Voyage de Chihiro" },
  ],
  actor: [
    { value: "900001", name: EXPLORE.people["900001"].name, detail: `${EXPLORE.words[0]} ${EXPLORE.tails[0]}` },
  ],
  collection: [
    { value: "468552", name: "Wonder Woman — Saga", detail: "" },
    { value: "8091", name: "Alien — Saga", detail: "" },
  ],
};

/**
 * Splits a title into the words it is compared by.
 *
 * @param title The title.
 * @returns Its words, without accent nor case.
 */
const wordsOf = (title: string): string[] =>
  title.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];

/**
 * Whether one seeded title matches what a rule states.
 *
 * @param title The title.
 * @param index Its place in the seed.
 * @param stated The rule.
 * @returns True when it does.
 */
function matches(title: (typeof SUGGESTIONS)[number], index: number, stated: Stated): boolean {
  if (stated.kinds !== "both" && title.kind !== stated.kinds) return false;
  if (stated.sinceYear !== null && title.year !== null && title.year < stated.sinceYear) return false;
  if (stated.criterion === "imdb") return (title.ids as Record<string, unknown>).imdb === stated.value;
  if (stated.criterion === "title") {
    const held = new Set(wordsOf(title.title));
    return wordsOf(stated.value).every((word) => held.has(word));
  }
  return index % SLICES === Number(stated.value) % SLICES;
}

/**
 * The titles a rule states, each where it stands for the signed-in account.
 *
 * @param stated The rule.
 * @param requested What it asked for already.
 * @param week The number it may ask for by itself in a week, null when it may not.
 * @param taken How many of them are taken.
 * @returns The titles, the proposals first.
 */
function titlesOf(stated: Stated, requested: readonly string[], week: number | null = null, taken = 0): Match[] {
  const state = mockState();
  const rejected = state.rejectedSuggestions[signedInId()] ?? [];
  const order = ["proposed", "requested", "held", "refused"];
  return SUGGESTIONS.map((title, index): Match | null => {
    if (!matches(title, index, stated)) return null;
    const known = (ids: object | null | undefined) => (ids as { tmdb?: number } | null)?.tmdb === (title.ids as { tmdb?: number }).tmdb;
    const stands: Match["state"] = requested.includes(title.id) || state.follows.some((one) => known(one.ids)) ? "requested"
      : state.library.some((one) => known(one.ids)) ? "held" : rejected.includes(title.id) ? "refused" : "proposed";
    const byItself = week !== null && stands === "proposed" && Math.floor(index / SLICES) % WAITING_EVERY === 1;
    const seasonsBeyond = byItself && title.kind === "show" ? week + SEASONS_MORE : null;
    const waiting = byItself && seasonsBeyond === null && taken >= week;
    // THE OTHERS IT MAY ASK FOR, the week not taken, are the ones whose request failed.
    const autoFailure = byItself && seasonsBeyond === null && !waiting ? "request_failed" : null;
    const episodes = title.kind === "show" ? EPISODES : null;
    return {
      id: title.id, title: title.title, kind: title.kind as Match["kind"], year: title.year,
      releaseDate: byItself ? new Date(Date.parse(today()) - TWO_DAYS_AGO).toISOString().slice(0, 10) : index % AHEAD_EVERY === AHEAD_EVERY - 1 ? `2027-0${1 + (index % 9)}-14` : title.year === null ? null : `${title.year}-05-02`,
      poster: title.poster, ids: title.ids as Match["ids"], episodes, state: stands, automatic: false, waiting, seasonsBeyond, autoFailure,
      estimatedBytes: stands !== "proposed" ? null : episodes === null ? FILM_BYTES : episodes * EPISODE_BYTES,
    };
  }).filter((one) => one !== null).sort((one, other) => order.indexOf(one.state) - order.indexOf(other.state));
}

/** What the proposals among some titles weigh together. */
const estimateOf = (titles: Match[]): Schemas["SizeEstimate"] =>
  ({ bytes: titles.reduce((sum, one) => sum + (one.estimatedBytes ?? 0), 0), unknown: 0 });

/** How many titles the provider counts: a studio's catalogue is wider than what is read of it. */
const totalOf = (criterion: string, read: number): number => (criterion === "studio" && read > 0 ? read + BEYOND : read);

/** How many shows a rule could not read. */
const unreadOf = ({ criterion, value, kinds }: Stated): number =>
  (criterion === "studio" && kinds !== "movie" ? UNREAD[value] ?? 0 : 0);

/**
 * A rule as it is served.
 *
 * @param held The rule held.
 * @returns The rule with its titles counted.
 */
function served(held: Held): Rule {
  const titles = heldTitles(held);
  const count = (state: Match["state"]) => titles.filter((one) => one.state === state).length;
  return {
    ...held.rule, total: totalOf(held.rule.criterion, titles.length), read: titles.length, unread: unreadOf(held.rule), possessionUnknown: false,
    counts: { proposed: count("proposed"), requested: count("requested"), held: count("held"), refused: count("refused") },
  };
}

/** A stored rule's titles. */
const heldTitles = ({ rule, requested }: Held): Match[] =>
  titlesOf(rule, requested, rule.paused ? null : rule.autoPerWeek, rule.automaticThisWeek);

/** The signed-in account's rules, the newest first. */
const own = (): Held[] =>
  mockState().followRules.filter((one) => one.account === signedInId()).sort((one, other) => other.rule.id - one.rule.id);

/**
 * The rule an address names.
 *
 * @param request The request.
 * @returns The rule, or the refusal.
 */
function named(request: MockRequest): Held | Refusal {
  return own().find((one) => String(one.rule.id) === request.parameters.ruleId) ?? refused(NOT_FOUND, NO_RULE, "rule.not_found");
}

/** Says that the account's proposals moved, as the server does. */
const moved = (): void => { emit("SuggestionsChanged", { accountIds: [signedInId()] }); };

/**
 * Reads a rule as it is stated, or says what cannot be read.
 *
 * @param stated The rule.
 * @returns The rule, its kinds brought to what its criterion lists; or the refusal.
 */
function checked(stated: Stated): Stated | Refusal {
  const good = stated.criterion === "imdb" ? /^tt\d{5,12}$/.test(stated.value)
    : stated.criterion === "title" ? wordsOf(stated.value).join("").length >= 3 : /^\d+$/.test(stated.value);
  if (!good) return refused(400, NO_VALUE, "request.invalid", { fields: ["value"] });
  return FILM_ONLY.has(stated.criterion) ? { ...stated, kinds: "movie" } : stated;
}

/** Whether a stated rule was refused. */
const isRefused = (one: Stated | Held | Refusal): one is Refusal => "status" in one && "detail" in one;

/** The rule the account already has on the same thing. */
const standing = (stated: Stated): Held | undefined =>
  own().find((one) => one.rule.criterion === stated.criterion && one.rule.value.toLowerCase() === stated.value.toLowerCase());

/** Every route this subject answers. */
export function followRuleRoutes(): MockRoute[] {
  return [
    route("readFollowRules", GET, "/acquisition/rules", () => own().map(served)),
    route("createFollowRule", POST, "/acquisition/rules", (request) => {
      const body = request.body as Partial<Rule> & Pick<Rule, "criterion" | "value">;
      const stated = checked({
        criterion: body.criterion, value: body.value, kinds: body.kinds ?? "both", sinceYear: body.sinceYear ?? null,
      });
      if (isRefused(stated)) return stated;
      const already = standing(stated);
      if (already !== undefined) return refused(CONFLICT, ALREADY, "rule.already_exists", { label: already.rule.label });
      if (own().length >= MOST_RULES) return refused(CONFLICT, FULL, "rule.too_many", { count: MOST_RULES });
      const now = Math.floor(Date.now() / SECOND);
      const state = mockState();
      const held: Held = {
        account: signedInId(),
        rule: {
          ...stated, id: Math.max(0, ...state.followRules.map((one) => one.rule.id)) + 1,
          label: body.label ?? (stated.criterion === "imdb" ? titlesOf(stated, [])[0]?.title : undefined) ?? stated.value,
          paused: false, autoPerWeek: body.autoPerWeek ?? null, automaticThisWeek: 0, createdAt: now, matchedAt: now,
          failure: null,
        },
        requested: [],
      };
      state.followRules.push(held);
      moved();
      return served(held);
    }),
    route("searchRuleSubjects", GET, "/acquisition/rules/subjects", (request) => {
      const asked = wordsOf(request.query.get("query") ?? "").join(" ");
      return (SUBJECTS[request.query.get("criterion") ?? ""] ?? [])
        .filter((one) => wordsOf(one.name).join(" ").includes(asked)).map((one) => ({ ...one, image: null }));
    }),
    route("previewFollowRule", GET, "/acquisition/rules/preview", (request) => {
      const year = request.query.get("sinceYear");
      const stated = checked({
        criterion: request.query.get("criterion") as Rule["criterion"], value: request.query.get("value") ?? "",
        kinds: (request.query.get("kinds") ?? "both") as Rule["kinds"], sinceYear: year === null ? null : Number(year),
      });
      if (isRefused(stated)) return stated;
      const titles = titlesOf(stated, []);
      return {
        matches: titles, total: totalOf(stated.criterion, titles.length), read: titles.length, unread: unreadOf(stated), possessionUnknown: false,
        estimate: estimateOf(titles),
        existingRuleId: standing(stated)?.rule.id ?? null,
      };
    }),
    route("updateFollowRule", PATCH, "/acquisition/rules/{ruleId}", (request) => {
      const held = named(request);
      if (isRefused(held)) return held;
      const patch = request.body as Partial<Rule>;
      const weekly = patch.autoPerWeek;
      if (typeof weekly === "number" && !(weekly >= 1 && weekly <= MOST_WEEKLY)) {
        return refused(400, NO_VALUE, "request.invalid", { fields: ["autoPerWeek"] });
      }
      Object.assign(held.rule, patch);
      moved();
      return served(held);
    }),
    route("deleteFollowRule", DELETE, "/acquisition/rules/{ruleId}", (request) => {
      const held = named(request);
      if (isRefused(held)) return held;
      const state = mockState();
      state.followRules = state.followRules.filter((one) => one !== held);
      moved();
      return { ok: true };
    }),
    route("readFollowRuleMatches", GET, "/acquisition/rules/{ruleId}/matches", (request) => {
      const held = named(request);
      if (isRefused(held)) return held;
      const titles = heldTitles(held);
      return { rule: served(held), matches: titles, estimate: estimateOf(titles) };
    }),
    route("requestRuleMatches", POST, "/acquisition/rules/{ruleId}/requests", (request) => {
      const held = named(request);
      if (isRefused(held)) return held;
      const asked = (field(request.body, "matchIds") ?? []) as string[];
      if (asked.length < 1 || asked.length > MOST_ASKED || !asked.every((one) => MATCH_ID.test(one))) {
        return refused(400, NO_VALUE, "request.invalid", { fields: ["matchIds"] });
      }
      const titles = titlesOf(held.rule, held.requested);
      const found = asked.map((id) => titles.find((one) => one.id === id));
      if (found.some((one) => one === undefined)) return refused(NOT_FOUND, NO_RULE, "rule.not_found");
      const outcomes = (found as Match[]).map((one) => {
        if (one.state === "held") return { id: one.id, result: "held" };
        if (one.state === "requested") return { id: one.id, result: "already_requested" };
        held.requested.push(one.id);
        // THE FOLLOW EXISTS, and says which rule asked for it.
        mockState().follows.push({
          ...newFollow(one.title, one.kind, one.year ?? "", one.ids as Schemas["Follow"]["ids"], one.poster),
          rule: { label: held.rule.label, automatic: false },
        });
        return { id: one.id, result: "requested" };
      });
      moved();
      return outcomes;
    }),
    route("refuseRuleMatch", POST, "/acquisition/rules/{ruleId}/matches/{matchId}/refusal", (request) => {
      const held = named(request);
      if (isRefused(held)) return held;
      const rejected = (mockState().rejectedSuggestions[signedInId()] ??= []);
      const id = decodeURIComponent(request.parameters.matchId);
      if (!titlesOf(held.rule, held.requested).some((one) => one.id === id)) return refused(NOT_FOUND, NO_RULE, "rule.not_found");
      if (!rejected.includes(id)) rejected.push(id);
      moved();
      return { ok: true };
    }),
    route("undoRuleMatchRefusal", DELETE, "/acquisition/rules/{ruleId}/matches/{matchId}/refusal", (request) => {
      const held = named(request);
      if (isRefused(held)) return held;
      const rejected = mockState().rejectedSuggestions[signedInId()] ?? [];
      const at = rejected.indexOf(decodeURIComponent(request.parameters.matchId));
      if (at < 0) return refused(NOT_FOUND, NO_RULE, "rule.not_found");
      rejected.splice(at, 1);
      moved();
      return { ok: true };
    }),
  ];
}
