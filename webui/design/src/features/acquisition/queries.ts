// What the Acquisition deck asks the server for, beyond the shared queue.
//
// THE QUEUE ITSELF IS `lib/queue.ts` — two surfaces read it, and invariant 7
// forbids one feature importing another. What is here is this surface's alone:
// the reserve of suggestions its deck draws, and the follows it lists.
import i18next from "i18next";
import { accountQuery, heldRights, useRights, type Account } from "../../lib/account";
import { isOwn, mayRead, rightsOf } from "../../lib/rights";
import { followedByOthers, followedWith, othersOf } from "../../lib/co-followers";
import { followKeyOf, followSegment } from "../../lib/follow-key";
import { isSameMedium } from "../../lib/adds-out";
import { hashKey, useQuery, type QueryClient } from "@tanstack/react-query";
import { HELD, isRequestFailure, read, send, sharedQueryClient } from "../../lib/query-client";
import type { Schemas } from "../../lib/contract-schemas";
import type { ActOutcome, AddOutcome, Follow } from "./types";
import { queueKey, useAcquisitionQueue, type AcquisitionQueue } from "../../lib/queue";
import { store, useUiState } from "../../lib/store-access";
import { drawnFor } from "../../lib/arrival-slots";
import { todoCount } from "./todo-list";
import { fillFollowedMediaDoor, fillOthersFollowingDoor, fillSearchScheduledDoor, fillStopFollowDoor } from "../../lib/shell-doors";
import { scheduleInWords } from "../../lib/setting-words";
import { unreadIn } from "../../lib/unread";
import { sentIdentity } from "./sent-identity";
import { followKeptAdds } from "./kept-adds";
import { followReserve } from "./reserve-positions";
import { recommendationSourcesQuery } from "../../lib/recommendation-sources";
import { triggerOff, type PipelineStatus, type TriggerOff } from "./trigger-wait";
import { withStops } from "./follow-stop";
import { takeWaitOut } from "./long-wait-cache";
import { discoverKindInForce, isListApart } from "./discover-kind";
import { readsTheMocksSample } from "../../lib/mock-sample";
import { ACQUISITION_STATUS_KEY, FOLLOWS_KEY, INCOMPLETE_KEY, PIPELINE_KEY, QUEUE_KEY, SCHEDULERS_KEY, SUGGESTIONS_KEY } from "../../lib/query-keys";

/**
 * The suggestions the discover deck draws, as a query definition.
 *
 * ONE READ, NOT THE WHOLE DECK. The layer pages it by the cursor it issues; the
 * deck asks for one batch, because its own paging is by INDEX into a list it
 * holds, and rewriting that is rewriting the deck — drawing, which is L13's.
 * What this lot takes away is the FIXTURE.
 *
 * WHAT THE CACHE HOLDS IS A PAGE THAT GROWS: every card read so far, and the
 * cursor the last answer gave. The cursor lives with the cards it continues, so
 * whatever empties or re-reads the one does the same to the other.
 *
 * IT IS A DEFINITION RATHER THAN A HOOK BECAUSE NO COMPONENT HOLDS IT. The deck
 * is drawn by the engine, so there is nobody to subscribe: the boot asks for it
 * once and the seam below reads what landed. A hook with no caller would be
 * machinery nobody could justify.
 */
export const suggestionsQuery = {
  queryKey: SUGGESTIONS_KEY,
  right: "acquisition.request" as const,
  queryFn: async () => {
    // ONE BATCH, and the rest is asked for. This drained the layer — twenty
    // pages in a loop — so that the deck, which indexes into a list it holds,
    // would never run out. The cost was that « Charger 30 de plus » had
    // nothing left to load: the engine's branch answered it by CLEARING what
    // the operator had dismissed and reshuffling the same reserve, then saying
    // « 30 suggestions de plus », which was true of nothing it did.
    //
    // So the reserve GROWS instead. `loadMoreSuggestions` appends the next
    // page, indices already held keep their meaning, and what was dismissed
    // stays dismissed because `sugGone` holds positions into this same list.
    // A RE-READ of this one query moves them, and `reserve-positions.ts` carries
    // them onto the cards they named.
    //
    // AND A RE-READ GIVES BACK AS FAR AS THE READER HAD COME. A medium followed has the deck read again: answered
    // with the first page alone, a list read down to its third page closed up under the finger, back to twenty.
    const reached = suggestionsCache?.getQueryData<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey)?.suggestions.length ?? 0;
    let whole = await suggestionPage(null);
    while (whole.nextCursor !== null && whole.suggestions.length < reached) {
      const next = await suggestionPage(whole.nextCursor);
      if (next.suggestions.length === 0) break;
      whole = joined(whole, next);
    }
    return whole;
  },
};

/**
 * Reads one page of the deck.
 *
 * @param cursor The cursor the page before gave, sent back as it came; null for the first page.
 * @returns The page.
 */
function suggestionPage(cursor: string | null): Promise<Schemas["SuggestionPage"]> {
  const parameters = new URLSearchParams();
  if (cursor !== null) parameters.set("cursor", cursor);
  // THE SERVER FILTERS: the deck is paged, so a kind is asked for, never picked out of a page.
  // Before the store is installed, what the device remembers speaks.
  const kind = discoverKindInForce(store?.read().state ?? {});
  if (isListApart(kind)) parameters.set("of", kind);
  else if (kind !== "all") parameters.set("kind", kind);
  return read<Schemas["SuggestionPage"]>("/api/v1/acquisition/suggestions", parameters);
}

/**
 * The deck held, with its next page at its end.
 *
 * A CARD ALREADY HELD IS NOT TAKEN TWICE: the positions name cards, and the deck may have moved between two pages.
 *
 * @param held What is held.
 * @param page The page that continues it.
 * @returns Both, as one page.
 */
function joined(held: Schemas["SuggestionPage"], page: Schemas["SuggestionPage"]): Schemas["SuggestionPage"] {
  const known = new Set(held.suggestions.map((one) => one.id));
  return {
    suggestions: [...held.suggestions, ...page.suggestions.filter((one) => !known.has(one.id))],
    nextCursor: page.nextCursor,
    // THE SOURCE THAT FED THE DECK (row 924) is the last page's: every page of one deck says the same.
    source: page.source,
    // WHAT THE DECK'S FIRST PAGE SAID OF ITSELF stays said: only that page carries it, and an append must not drop it.
    ...(held.unavailable ? { unavailable: held.unavailable } : {}),
    // THE TOTALS ARE THE FIRST PAGE'S (row 939): a later page carries none, and the header takes this reading's
    // rejections off them.
    ...(held.totals ? { totals: held.totals } : {}),
    ...(held.refresh ? { refresh: held.refresh } : {}),
  };
}

// The cache the deck's paging reads, captured where it is already handed over.
// A module-level hold rather than another `window.__` seam: the verb that asks
// for more lives in this same feature and can simply be given a function, and
// a seam that does not have to exist is one L13 does not have to remove.
let suggestionsCache: QueryClient | null = null;

// WHETHER THE LAYER HAS SAID THE RESERVE IS EXHAUSTED — the last load answered
// nothing. The deck's message says it once; the end mark has to go on saying
// it, and it cannot learn it from the reserve's length, which is the same
// before the empty answer and after. Cleared when a page arrives.
let reserveExhausted = false;

/** Whether the reserve has been answered: before that, an empty list says nothing of it. */
export function isReserveRead(): boolean {
  return suggestionsCache?.getQueryData(suggestionsQuery.queryKey) !== undefined;
}

/**
 * Why the deck cannot be refilled, when the layer said so on its first page (dev audit D25).
 *
 * Returns:
 *     The reason with each source and what it lacks, or undefined when the layer said nothing of it.
 */
export function reserveUnavailable(): Schemas["SuggestionsUnavailable"] | undefined {
  return suggestionsCache?.getQueryData<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey)?.unavailable ?? undefined;
}

/**
 * How often the deck is rebuilt, in words.
 *
 * HOW OFTEN IT IS REBUILT IS THE SCHEDULE'S TO SAY, as Système says it: a fixed « chaque semaine » stood over a
 * daily job. A read that does not tell it says nothing of it.
 *
 * @param page The deck's first page; the one held by default.
 * @returns The sentence, or undefined when the layer said nothing of it.
 */
export function rebuiltWords(
  page = suggestionsCache?.getQueryData<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey),
): string | undefined {
  const schedule = page?.refresh;
  if (schedule == null) return undefined;
  return schedule.cron === null ? i18next.t("discover.about.notRebuilt")
    : i18next.t("discover.about.rebuilt", { schedule: scheduleInWords(schedule.cron) });
}

/** Whether the layer holds more cards than the ones read: the last page gave a cursor, and no load answered nothing. */
export function hasMoreSuggestions(): boolean {
  const held = suggestionsCache?.getQueryData<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey);
  return held !== undefined && held.nextCursor !== null && !reserveExhausted;
}

/** Whether the last load of suggestions answered nothing. */
export function isReserveExhausted(): boolean {
  return reserveExhausted;
}

/**
 * Drops the cards held and reads the deck from its head: what the filter changes.
 *
 * @returns Once the deck is read again.
 */
export async function restartReserve(): Promise<void> {
  reserveExhausted = false;
  await suggestionsCache?.resetQueries({ queryKey: suggestionsQuery.queryKey });
}

/**
 * Asks the layer for the next page of suggestions and appends it.
 *
 * IT APPENDS, and everything about the deck depends on that. `sugGone` and
 * `sugOrder` hold POSITIONS into the reserve, so a list that grew at the end
 * leaves every position already spoken for meaning what it meant — which is
 * how « nothing already dismissed comes back » is true by construction rather
 * than by a step that puts it back.
 *
 * Returns:
 *     How many arrived. ZERO means the reserve is spent, and the caller says
 *     so rather than announcing a number nobody added.
 */
export async function loadMoreSuggestions(): Promise<number> {
  if (suggestionsCache === null) return 0;
  const held = suggestionsCache.getQueryData<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey);
  // NO CURSOR ON A PAGE HELD IS THE END OF THE DECK: asking without one would
  // read the first page again and append what is already there.
  if (held !== undefined && held.nextCursor === null) {
    reserveExhausted = true;
    return 0;
  }
  const page = await suggestionPage(held?.nextCursor ?? null);
  // THE DECK MAY HAVE BEEN READ AGAIN MEANWHILE: a page that continues what is no longer held is not appended.
  const now = suggestionsCache.getQueryData<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey);
  if (now?.nextCursor !== held?.nextCursor) return 0;
  reserveExhausted = page.suggestions.length === 0;
  suggestionsCache.setQueryData<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey,
    now === undefined ? page : joined(now, page));
  return page.suggestions.length;
}

/** What the feed draws again when the sources' outcome lands (row 916): `discover-feed` hands it over. */
let sourcesLanded: (() => void) | undefined;

/**
 * Names what draws the feed again once the recommendation sources' outcome lands.
 *
 * @param draw The feed's redraw.
 */
export function onSourcesLanded(draw: () => void): void {
  sourcesLanded = draw;
}

/**
 * Publishes the suggestions for the dying engine's deck to read synchronously.
 *
 * The deck indexes into this list from a click handler that cannot await, the
 * same shape as the decision lookup. It reports an empty list before the query
 * has answered, and the deck draws nothing for an empty list — which is what it
 * already did for a batch that had been fully seen.
 *
 * @param queryClient The cache the surfaces read.
 */
export function installSuggestionsLookup(queryClient: QueryClient): void {
  suggestionsCache = queryClient;
  followReserve(queryClient, suggestionsQuery.queryKey);
  // THE FEED'S EMPTY MARK AND FOOT READ THE SOURCES' OUTCOME FROM THE CACHE (row 916), and the feed is the engine's,
  // not a component's: nothing re-renders it when that outcome lands after the deck did. Measured, the
  // empty deck kept « Aucune suggestion pour le moment » under the refusal note. It is drawn again when it lands.
  const sourcesHash = hashKey(recommendationSourcesQuery.queryKey);
  queryClient.getQueryCache().subscribe((event) => {
    if (event.type === "updated" && event.action.type === "success" && event.query.queryHash === sourcesHash) {
      sourcesLanded?.();
    }
  });
  suggestions = () =>
    queryClient.getQueryData<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey)?.suggestions ?? [];
  // AND IT IS ASKED FOR, because nothing else will. Every other read in this
  // file belongs to a component that subscribes; the deck belongs to the
  // engine, and a seam over a cache nobody filled answers empty for ever.
  reserveExhausted = false;
  // BY AN ACCOUNT THAT MAY (an Invité was refused 403 on every page), and once it may: at the account's landing, and
  // again when the right is gained with the page open.
  let may = false;
  const askWhereMay = () => {
    const was = may;
    may = mayRead(suggestionsQuery, () => rightsOf(queryClient.getQueryData<Account>(accountQuery.queryKey)));
    if (may && !was) void queryClient.prefetchQuery(suggestionsQuery);
  };
  queryClient.getQueryCache().subscribe((event) => {
    if (event.query.queryKey[0] === accountQuery.queryKey[0]) askWhereMay();
  });
  askWhereMay();
}

/**
 * The worlds the follows are read in: the real one, and the dense one the
 * store's `scen` can name.
 *
 * ONLY AN INTERFACE ON ITS MOCKS HAS THE DENSE ONE. The real server ignores `?scenario=`: read there, it is the same
 * list twice, and the second, which nothing reads again, said of a show just followed that it was not (a play,
 * 2027-01-01).
 *
 * @param designHost Whether this is the design host's build.
 * @param mocksBuiltIn Whether the mock layer answers.
 * @returns The worlds, as `followsQuery` names them.
 */
export function followWorlds(
  designHost: boolean = __DESIGN_HOST__, mocksBuiltIn: boolean = __MOCKS_BUILT_IN__,
): readonly string[] {
  return readsTheMocksSample(mocksBuiltIn, designHost) ? ["", "loaded"] : [""];
}

/** The world the store's `scen` names now — the key the queue is cached under carries it. */
function currentWorld(): string {
  return String(store.read().state.scen) === "loaded" ? "loaded" : "";
}

/**
 * What the operator follows, as a query DEFINITION.
 *
 * A DEFINITION AND NOT ONLY A HOOK: the follows tab subscribes, and the follow
 * PANEL is produced from a long press — and from a cold load at
 * `?panel=follow:<title>`, where no tab has mounted. One definition, so the two
 * cannot drift into two shapes of one answer (§13).
 *
 * PER WORLD, as the queue is: a follow's status reads what is on its way in the
 * world the dial names — Silo's season recovery, seeded in the dense world, runs
 * nowhere in the real one, and its follow must not say it does there.
 *
 * @param world The world asked for, « loaded » or empty for the real one; by
 *     default the one the dial names now.
 * @returns The query definition.
 */
export function followsQuery(world: string = currentWorld()) {
  return {
    queryKey: [...FOLLOWS_KEY, world],
    queryFn: async () =>
      read<Follow[]>("/api/v1/acquisition/followed", new URLSearchParams(world ? { scenario: world } : {})),
  };
}

/**
 * The shows the library holds incomplete, asked for the IDENTITY they carry.
 *
 * A medium the library holds and nobody follows has its provider identity in
 * this list and in no other, and the follow panel reads three things from that
 * identity: whether a sheet stands behind the title, which episodes are owned,
 * and the poster at its head. The Médiathèque asks for it for its own list; on
 * every other page nothing did, so the follow panel's producer declares it.
 *
 * THE SAME KEY AND THE SAME PROJECTION as the library feature's own read, and
 * written here rather than imported: two features never import each other
 * (invariant 7). Both read the answer as the contract's schema types it, so
 * the cache holds one answer whichever of the two asked first.
 */
export const incompleteShowsQuery = {
  queryKey: INCOMPLETE_KEY,
  queryFn: async () =>
    read<Schemas["IncompleteShow"][]>("/api/v1/library/incomplete"),
};

/**
 * The scheduled jobs and when each last and next runs, as Système reads them.
 *
 * WRITTEN HERE RATHER THAN IMPORTED (invariant 7): the « ⋮ » sheet reads the detection job's last and next
 * pass off it. The key is Système's own, so one cached answer serves both and the schedulers' live rule
 * refreshes it.
 */
export const schedulersQuery = {
  queryKey: SCHEDULERS_KEY,
  queryFn: async () => read<Schemas["SchedulerFact"][]>("/api/v1/maintenance/schedulers"),
  right: "system.view" as const,
};

/** What the scheduler answers about the acquisition engine: its cadence, and where an asked run stands. */
export type AcquisitionStatus = {
  cadence: string;
  nextSearch: string | null;
  runState: "queued" | "running" | "settled" | null;
};

/** The scheduler's answer, one key for the follows' cards and the follow's sheet. */
export const acquisitionStatusQuery = {
  queryKey: ACQUISITION_STATUS_KEY,
  queryFn: () => read<AcquisitionStatus>("/api/v1/acquisition/status"),
};

/**
 * When the next search runs, as the server states it.
 *
 * Returns:
 *     The query; its data is the ISO 8601 instant with its offset, ``null`` when the environment schedules
 *     no search, undefined until the read lands. Never derived from the cadence: dev answers prod's cadence
 *     with no next search.
 */
export function useGrabNextSearch() {
  return useQuery({
    ...acquisitionStatusQuery,
    select: (status: AcquisitionStatus) => status.nextSearch,
  });
}

/**
 * Why the automatic trigger is off, from the pipeline's status.
 *
 * THE SAME KEY AND THE SAME SHAPE AS SYSTÈME'S, deliberately: one address, one cached answer, read
 * through the operation rather than through that feature (invariant 7). An account that may not
 * read the status does not ask for it, and nothing is asserted.
 *
 * Returns:
 *     The reason, or null when the trigger is on or its status is not read.
 */
export function useTriggerOff(): TriggerOff | null {
  const rights = useRights();
  const { data } = useQuery({
    queryKey: PIPELINE_KEY,
    queryFn: async () => read<PipelineStatus>("/api/v1/pipeline/status"),
    enabled: rights.holds("system.view"),
  });
  return triggerOff(data);
}

/** What the operator follows. */
export function useFollows() {
  const world = useUiState().scen === "loaded" ? "loaded" : "";
  // EACH FOLLOW WITH WHAT STOPS IT, read off the queue « À traiter » draws: one answer for every surface.
  const queue = useAcquisitionQueue(world).data;
  return useQuery({ ...followsQuery(world), select: (follows) => withStops(follows, queue) });
}

// The status a refusal by the account's rights answers with (§ 17).
const FORBIDDEN = 403;
/** The status an act on a follow that is gone answers with: it was removed from another tab, or by someone else. */
export const NOT_FOUND = 404;

/**
 * Installs the follows' verbs — the one place a follow is written.
 *
 * THE CALLERS ARE ON BOTH SIDES NOW: the acts that left the engine call
 * these directly, and what is left of the engine's delegation still calls
 * them for the surfaces it has not given up.
 *
 * EACH ONE WRITES THE CACHE FIRST. Pausing a follow, removing one, adding one:
 * the list on screen changes in the same task as the tap, and the layer is
 * asked afterwards. If it refuses, what was there goes back — which is the only
 * way an optimistic path is honest rather than a lie that usually holds.
 *
 * THE UNDO BELONGS TO THE VERB IT UNDOES, and it moved with it. This said the
 * opposite while the acts were the engine's, and it was true then; the pause
 * and the removal offer their own undo now, from the feature that performs
 * them, and each calls back through here to do it. What a message DRAWS is
 * still the shell's.
 *
 * @param queryClient The cache the surfaces read.
 */
export function installFollowActions(queryClient: QueryClient): void {
  const held = () => queryClient.getQueryData<Follow[]>(followsQuery().queryKey) ?? [];
  const write = (follows: Follow[]) => queryClient.setQueryData(followsQuery().queryKey, follows);
  const refresh = () => void queryClient.invalidateQueries({ queryKey: FOLLOWS_KEY });
  fillFollowedMediaDoor(
    // UNREAD IS NOT NONE: the reader of this door says which it is.
    () => queryClient.getQueryData<Follow[]>(followsQuery().queryKey),
    () => queryClient.ensureQueryData(followsQuery()).then(() => undefined, () => undefined),
  );
  // WHO ELSE FOLLOWS IT, for the same reader: a deletion stops no follow of theirs.
  fillOthersFollowingDoor((key) => {
    const found = held().find((follow) => followKeyOf(follow) === key);
    if (found === undefined) return null;
    const theirs = followedByOthers(found, heldRights());
    const others = theirs ?? followedWith(found, heldRights());
    return others === null ? null : { others, mine: theirs === null };
  });
  // WHETHER A SEARCH IS SCHEDULED, for the same reader: its warning promises no « prochaine recherche »
  // where the scheduler names none. Undefined while unread — nothing is asserted of an answer not held.
  fillSearchScheduledDoor(() => {
    const status = queryClient.getQueryData<AcquisitionStatus>(acquisitionStatusQuery.queryKey);
    return status === undefined ? undefined : status.nextSearch !== null;
  });
  // THE LIBRARY'S « SUPPRIMER ET ARRÊTER LE SUIVI » STOPS IT HERE (B-689), through
  // the same removal the follows offer — the cache first, then the layer — so the
  // sheet, the follow panel and Suivis all read it gone.
  fillStopFollowDoor((key) => void followActions?.remove(key));
  // AND THE FOLLOWS ARE ASKED FOR HERE, because two readers of that door have
  // no component to ask: an addressed follow panel resolving on a cold load,
  // and the Médiathèque's delete dialog.
  // THE SCHEDULER'S ANSWER WITH THEM: the dialog's warning reads whether a search is scheduled.
  followWorlds().forEach((world) => void queryClient.prefetchQuery(followsQuery(world)));
  void queryClient.prefetchQuery(acquisitionStatusQuery);
  // A FOLLOW IS ADDRESSED BY ITS MEDIUM'S KEY (K3-G1), the one its act carried (served-state P1): the
  // row it names is the one whose own key it is, never the first of a title two media share.
  const isFollowOf = (key: string) => (follow: Follow) => followKeyOf(follow) === key;
  // A FOLLOW LEFT OR PUT BACK CHANGES WHAT « À TRAITER » PROPOSES: the queue is asked again once the server answered.
  const withQueue = async (answered: Promise<ActOutcome>): Promise<ActOutcome> => {
    const outcome = await answered;
    if (outcome !== "held") void queryClient.invalidateQueries({ queryKey: QUEUE_KEY });
    return outcome;
  };
  // ONE ANSWER FOR THE PAUSE AND THE REMOVAL: a refusal puts back what was
  // there and says which refusal it was, and every answer but a held one
  // re-reads the list against the server.
  // A FOLLOW THAT IS GONE IS NOT PUT BACK (`on`, the follow acted on): its row and its sheet's pause came back over a
  // removal made in another tab, and the next tap was refused again.
  const settle = (asked: Promise<unknown>, before: Follow[], on?: string): Promise<ActOutcome> =>
    asked.then(
      (outcome) => {
        if (outcome === HELD) return "held" as const;
        refresh();
        return "done" as const;
      },
      (refusal: unknown) => {
        const gone = on !== undefined && isRequestFailure(refusal) && refusal.status === NOT_FOUND;
        write(gone ? before.filter((follow) => !isFollowOf(on)(follow)) : before);
        refresh();
        if (gone) return "gone" as const;
        return isRequestFailure(refusal) && refusal.status === FORBIDDEN ? "forbidden" as const : "refused" as const;
      });

  followActions = {
    // BOTH ANSWER THEIR CALLER, as `add` does: the row moves in the tap's own
    // task, and what is SAID waits for the layer — a pause or a removal the
    // layer refused was announced as done, and the row came back with nothing
    // said (the reader's L18 round, a 403 behind « retiré »).
    setStatus: (key, status) => {
      const before = held();
      if (!before.some(isFollowOf(key))) return Promise.resolve("gone" as const);
      // A RESUMED FOLLOW IS BEING CHECKED UNTIL THE SERVER SAYS WHERE IT STANDS: the status sent only asks for the
      // resumption, and « À jour » drawn from it was a verdict nobody had given.
      const drawn: Follow["status"] = status === "disabled" ? "disabled" : "verifying";
      write(before.map((follow) => isFollowOf(key)(follow) ? { ...follow, status: drawn } : follow));
      return settle(send("PATCH", `/api/v1/acquisition/followed/${followSegment(key)}`,
                         { status }), before, key);
    },
    remove: (key) => {
      const before = held();
      if (!before.some(isFollowOf(key))) return Promise.resolve("gone" as const);
      // LEFT, NOT ENDED, WHERE OTHERS FOLLOW IT: whoever may see their follows keeps the row, no longer theirs.
      const rights = heldRights();
      const without = (follow: Follow): Follow[] => {
        const others = othersOf(follow, rights);
        return others.length === 0 || !rights.holds("acquisition.see.others") ? []
          : [{ ...follow, requesters: [...others], ownPaused: false }];
      };
      write(before.flatMap((follow) => (isFollowOf(key)(follow) ? without(follow) : [follow])));
      takeWaitOut(queryClient, key);
      return withQueue(settle(send("DELETE", `/api/v1/acquisition/followed/${followSegment(key)}`), before, key));
    },
    // PUTTING A REMOVED FOLLOW BACK IS NOT ADDING ONE. `add` posts a title and
    // a kind, which is all a NEW follow has; a restored one has a year, a date
    // it has been followed since and a count of searches, and a create cannot
    // carry any of them — so an undo built on `add` returned a stranger
    // wearing the same name (B-353). This calls the operation that restores.
    //
    // THE WHOLE FOLLOW IS PASSED, not its title, because the optimistic write
    // happens here: the row is back in the same task as the tap, and the
    // layer's own record replaces it when the refetch lands.
    restore: (follow) => {
      // A FOLLOW WITH NO IDENTITY CANNOT BE ADDRESSED, and none is ever served
      // (B-366): nothing is written for one that somehow arrives.
      const key = followKeyOf(follow);
      if (key === null) return Promise.resolve("refused" as const);
      const before = held();
      write([follow as Follow, ...before.filter((one) => !isFollowOf(key)(one))]);
      // ITS CALLER SAYS WHAT CAME OF IT, as for the two others: a refusal took the row away again without a word.
      return withQueue(settle(send("POST", `/api/v1/acquisition/followed/${followSegment(key)}/restore`), before));
    },
    // AND THIS ONE ANSWERS ITS CALLER, alone among the four. Every act here
    // writes the cache first and asks the layer after, and a refusal put back
    // what was there and said NOTHING — so a create the layer refused was
    // announced as « ajouté », the row kept its done word, and the list snapped
    // back three seconds later with no reason given. Saying why is the
    // surface's half, and the surface cannot say what it is never told: the
    // outcome travels back, and `follow-verbs.ts` draws it.
    //
    // THREE ANSWERS AND NOT TWO. A HELD act (offline, the outbox) has not
    // failed — it has not departed — so it keeps the message it has always had
    // and its optimistic write stands; only a layer that ANSWERED a refusal is
    // a refusal.
    add: (follow, profile) => {
      const before = held();
      // ASKED AGAIN, a film another one came for is drawn once: its former row leaves with the ask.
      // JOINED, NOT REPLACED, WHERE OTHERS FOLLOW IT: its row stays what it is, with one follower more.
      const theirs = before.find((one) => one.answeredBy === undefined && isSameMedium(one, follow));
      const me = queryClient.getQueryData<Account>(accountQuery.queryKey);
      // A SHOW FOLLOWED ANEW IS VERIFIED BY THE SERVER AT ONCE: drawn « Non vérifié » until it answered, its sheet offered // french-ok: the UI's words
      // a season's take while « Suivis » elsewhere already said « Vérification en cours ». // french-ok: the UI's words
      const fresh = (follow.kind === "show" ? { ...follow, status: "verifying" } : follow) as Follow;
      const drawn = theirs === undefined || me === undefined || followedByOthers(theirs, heldRights()) === null ? fresh
        : { ...theirs, requesters: [...(theirs.requesters ?? []), { id: me.id, name: me.name }] };
      write([drawn, ...before.filter((one) => !isSameMedium(one, follow))]);
      // THE IDENTITY IS SENT when the act carried one: the layer joins the
      // title against what it serves otherwise, and refuses a create it can
      // identify from neither (B-366). A provider identifier the contract can
      // carry is a NUMBER, so a title-shaped one (imdb) is not the one sent.
      return send("POST", "/api/v1/acquisition/followed", {
        title: follow.title, kind: follow.kind, ...sentIdentity(follow.ids), ...(profile === undefined ? {} : { profile }),
      })
        .then((outcome) => {
          // KEPT BY THE DEVICE, nothing verifies it yet.
          if (outcome === HELD && drawn === fresh) {
            // By its medium: the cache shares its structure, and the row written is not always the object drawn.
            write(held().map((one) => one === drawn || isSameMedium(one, follow) ? follow as Follow : one));
          }
          if (outcome !== HELD) {
            // THE FOLLOW AS THE SERVER HOLDS IT TAKES THE PLACE OF THE ONE DRAWN AT THE TAP, before the add is over: that
            // one says nobody asked for it, and its sheet offered two pauses to its only requester until the next read.
            write(held().map((one) => one === drawn || isSameMedium(one, follow)
              ? { ...one, ...(outcome as Partial<Follow> | undefined) } : one));
            refresh();
          }
          return outcome === HELD ? { came: "held" as const } : { came: "added" as const, follow: outcome as Partial<Follow> };
        },
              // AND ON A REFUSAL. The `.finally` this replaced ran on both paths;
              // only the HELD skip was intended, and the refused one was dropped by
              // accident — leaving a row restored from a local snapshot and never
              // re-synced against the server that refused it.
              (failure: unknown) => { write(before); refresh(); return { came: "refused" as const, failure }; });
    },
    // AN ADD KEPT BY THE DEVICE AND SENT SINCE: the follows are read again, and the follow answered stands among them
    // until a read carries it (one that was already out when the add left does not).
    adopt: async (follow) => {
      await queryClient.invalidateQueries({ queryKey: FOLLOWS_KEY });
      const now = queryClient.getQueryData<Follow[]>(followsQuery().queryKey);
      if (now !== undefined && !now.some((one) => isSameMedium(one, follow))) write([follow, ...now]);
    },
    all: () => held(),
    unread: () => unreadIn(queryClient, followsQuery().queryKey),
  };
  followKeptAdds(queryClient);
}

declare global {
  interface Window {
    /** The follows' verbs, called by the dying engine's delegation. */
    __followActions?: {
      /** Both are addressed by the follow's key (`<provider>:<providerId>`), the one its act carried. */
      setStatus: (key: string, status: string) => Promise<ActOutcome>;
      remove: (key: string) => Promise<ActOutcome>;
      /**
       * Adds a follow, or puts a removed one back.
       *
       * THE PARAMETER IS A WHOLE FOLLOW MINUS WHAT A NEW ONE CANNOT KNOW. A
       * medium followed for the first time has no year the caller holds and
       * no history; a medium being RESTORED has both, and handing back only
       * the three fields an addition needs would restore a different follow —
       * one with no year and no « suivi depuis ».
       *
       * What was chosen of its quality profile goes with the create, so that its first search reads it.
       */
      add: (follow: Partial<Follow> & Pick<Follow, "title" | "kind" | "status">, profile?: Schemas["ChosenProfile"])
        => Promise<AddOutcome>;
      /** Puts a removed follow back as it was — never a create (B-353). */
      restore: (follow: Follow) => Promise<ActOutcome>;
      /** Puts among the follows the one the server answered an add with, once they have been read again without it. */
      adopt: (follow: Follow) => Promise<void>;
      all: () => Follow[];
      /** Whether they could not be read: none held is then no answer. */
      unread: () => boolean;
    };
    /** The discover deck's cards, read synchronously by the dying engine. */
    __suggestions?: () => Schemas["Suggestion"][];
  }
}

/** The discover deck's cards, read synchronously — filled at install. */
export let suggestions: Window["__suggestions"];
/** The follows' verbs — filled at install. */
export let followActions: Window["__followActions"];

/**
 * What awaits the operator on this page — the navigation table's badge.
 *
 * WHAT « À TRAITER » HOLDS, and only that (ruling 10): what waits to be taken
 * no longer reaches the bar. It is one derivation, `todoCards`,
 * read by the tab bar, by the drawer and — while it still draws them — by the
 * engine, through the seam. §13: one derivation per question.
 *
 * SYNCHRONOUS, over the query cache, because the engine asks in the middle of
 * its own task and cannot await a hook. It answers what the cache holds, and
 * zero where it holds nothing, which is the honest answer before anything has
 * been fetched.
 *
 * Returns:
 *     How many cards of « À traiter » the account can do something of.
 */
export function acquisitionBadge(): number {
  // THE ANSWER AS IT WAS READ, arrivals included: « À traiter » holds them too.
  const scenario = String(store.read().state.scen ?? "") === "loaded" ? "loaded" : "";
  const queue = sharedQueryClient?.getQueryData<AcquisitionQueue>(queueKey(scenario));
  // THE CARDS THE ACCOUNT CAN DO SOMETHING OF, as the tab counts them (`todoCount`).
  // AND ONLY UNDER THE RIGHT TO SEE THEM (round 9 Q13): a count of a tab the
  // account cannot open is a number it cannot explain.
  const rights = heldRights();
  if (!rights.holds("acquisition.todo.view")) return 0;
  // THE TRIGGER'S HOLD IS ONE CARD of it, as an outage is (row 403).
  const off = triggerOff(sharedQueryClient?.getQueryData<PipelineStatus>(PIPELINE_KEY));
  return queue ? todoCount(queue, rights, off) : 0;
}

/**
 * The acquisition of the card « À traiter » draws for one a landing names (`drawnFor`), over what the cache holds.
 *
 * @param acquisitionId The acquisition the landing names.
 * @returns The id its drawn card serves; the one named while no answer is held.
 */
export function cardDrawnFor(acquisitionId: string): string {
  const scenario = String(store.read().state.scen ?? "") === "loaded" ? "loaded" : "";
  const queue = sharedQueryClient?.getQueryData<AcquisitionQueue>(queueKey(scenario));
  const rights = heldRights();
  return queue ? drawnFor(queue, acquisitionId, (card) => isOwn(card, rights)) : acquisitionId;
}

/**
 * Observes the answer `acquisitionBadge` derives from, for as long as the frame
 * draws the row.
 *
 * A SYNCHRONOUS READ IS NOT AN OBSERVER. An answer nobody observes is not
 * refetched when a live event invalidates it, so the badge froze on every page
 * that does not draw « À traiter » itself.
 */
export function useAcquisitionBadgeReads(): void {
  const scenario = useUiState().scen === "loaded" ? "loaded" : "";
  useAcquisitionQueue(scenario);
  // AND THE TRIGGER'S STATUS: its hold is one card the badge counts.
  useTriggerOff();
}
