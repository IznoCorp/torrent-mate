// What the library holds.
//
// The whole of this subject is a DEMAND on the backend: there is no library
// endpoint of any kind in `frontend/openapi.json` — no listing, no categories,
// no recents, no incompletes. The register computed by
// `scripts/compare-contracts.py` says so, operation by operation.
import LIBRARY_CATEGORIES from "../seeds/library-categories.json";
import INCOMPLETE_SHOWS from "../seeds/incomplete-shows.json";
import LIBRARY_TOTAL from "../seeds/library-total.json";
import SYNOPSES from "../seeds/synopses.json";
import RECENT from "../seeds/recent.json";
import { letterMarks } from "../../lib/scroll-marks";
import { compareTitles } from "../../lib/title-order";
import { saysSomething, searched } from "../../lib/title-search";
import { DELETE, GET, POST, field, route } from "./shared";
import { mockState } from "../state";
import { settledNow } from "./decisions";
import { identityRoutes } from "./library-identity";
import { queueAct } from "./queued-acts";
import { refused, type MockRequest, type MockRoute } from "../router";
import { holdersOf, incompleteHolding, type MediaRef } from "./membership";
import type { Schemas } from "../../lib/contract-schemas";

/** The tracker a kept medium's seeding rules are not written for, in the mock's answers. */
const UNWRITTEN_RULES_TRACKER = "tracker-one";

// How many rows one page carries. A page size belongs to the interface, not to
// a server — the register classifies it `interface` — so the layer states its
// own rather than seeding one.
const PAGE_SIZE = 24;

// The orders, as the contract's `sort` parameter names them, and the
// token its `reversed` parameter carries for « the other way round ». Named
// rather than written inline: the handler guard reads a schema's enum and not a
// parameter's, so a constant is what stops these being four bare strings that
// nobody can tie back to the contract.
const BY_TITLE = "az";
const BY_YEAR = "year";
const BY_KIND = "kind";
const BY_WHAT_IS_MISSING = "missing";
const REVERSED = "1";

// The providers an identity is read at, as the contract's `MediaRef` names them.
const PROVIDERS: readonly string[] = ["tvdb", "tmdb", "imdb"];

// What a title neither source knows about answers. It sorts last, and it is the
// engine's own answer rather than a default chosen here.
const NOTHING_SAYS = -1;

/**
 * How many episodes a title is still missing, for the « ce qu'il manque » order.
 *
 * READ FROM THE INCOMPLETE REGISTER, the aired catalogue's own answer: a row
 * carries facts, never a line to read a fraction off. A title it does not name
 * answers -1, which sorts it last — « unknown », never « complete ».
 *
 * @param row The library row.
 * @returns How many are missing, or -1 when nothing says.
 */
function missing(row: { title: string }): number {
  const known = INCOMPLETE_SHOWS.find((show) => show.title === row.title);
  return known === undefined ? NOTHING_SAYS : known.aired - known.owned;
}

/**
 * Orders the rows the way the interface asks for them.
 *
 * THE ORDERING MOVED HERE FROM THE INTERFACE, and that is what makes paging
 * mean anything: a page of an unsorted set, sorted afterwards, is a page of the
 * wrong rows. It is the engine's own `sortLibrary`, term for term — the French
 * collation for the alphabetical order, the two-source derivation above for
 * what is missing, and the SOURCE's own order for « ajout récent », which has no
 * comparator at all.
 *
 * REVERSING IS A SECOND PASS, never a second comparator. « Récent » is never
 * compared, so a direction has to be expressible on a list nothing ordered.
 *
 * @param rows The rows to order.
 * @param key Which order, as the interface names it.
 * @param reversed Whether to read it the other way round.
 * @returns The rows, ordered.
 */
function ordered<Row extends { title: string; year: number | null; kind: string }>(
  rows: Row[], key: string, reversed: boolean,
): Row[] {
  const held = rows.slice();
  if (key === BY_TITLE) {
    held.sort((left, right) => compareTitles(left.title, right.title));
  }
  else if (key === BY_YEAR) {
    // THE NEWEST FIRST, A TITLE WITHOUT A YEAR LAST, and one year's titles from A to Z, as the server's.
    held.sort((left, right) => (right.year ?? NOTHING_SAYS) - (left.year ?? NOTHING_SAYS) || compareTitles(left.title, right.title));
  }
  else if (key === BY_KIND) {
    held.sort((left, right) => left.kind.localeCompare(right.kind) || compareTitles(left.title, right.title));
  }
  else if (key === BY_WHAT_IS_MISSING) {
    held.sort((left, right) => missing(right) - missing(left));
  }
  return reversed ? held.reverse() : held;
}

/**
 * The rows a listing's question keeps, in the order it asks for.
 *
 * @param request The request: `query`, `category`, `sort`, `reversed`.
 * @returns The rows, and whether anything narrowed them.
 */
function asked(request: MockRequest) {
  const state = mockState();
  const wanted = request.query.get("query") ?? "";
  const leaves = request.query.getAll("category");
  let rows = state.library;
  let filtered = false;
  if (saysSomething(wanted)) filtered = true;
  // THE ENGINE'S LEAVES, repeated: the lens is the interface's, and no leaf
  // asked keeps every category.
  if (leaves.length > 0) {
    rows = rows.filter((row) => leaves.includes(row.category));
    filtered = true;
  }
  // ORDERED BEFORE IT IS PAGED. The interface used to hold the whole filtered
  // set and sort it itself, which is the only arrangement under which a page
  // index means nothing; now the order is asked for and the page is a page of
  // that order.
  const inOrder = ordered(rows, request.query.get("sort") ?? "", request.query.get("reversed") === REVERSED);
  // THE BEST ANSWERS FIRST, whatever the order asked, as the server's.
  return { rows: searched(inOrder, (row) => [row.title], wanted), filtered };
}

/**
 * Where each letter starts in the listing the same question pages.
 *
 * THE DEFAULT ORDER HAS NO MONTH TO MARK HERE: a seeded row carries no date it was added at, so the
 * layer marks none rather than inventing one, as it does for « ce qu'il manque » and for a search.
 *
 * @param request The request.
 * @returns The marks.
 */
function listingIndex(request: MockRequest): Schemas["LibraryIndex"] {
  if (request.query.get("sort") !== BY_TITLE || saysSomething(request.query.get("query") ?? "")) return { by: null, matching: null, marks: [] };
  const { rows } = asked(request);
  return { by: "letter", matching: rows.length, marks: [...letterMarks(rows.map((row) => row.title)).marks] };
}

/**
 * Answers one page of the listing, filtered and sorted as the query asks.
 *
 * @param request The request.
 * @returns The page, and how many titles there are in all.
 */
function listing(request: MockRequest): unknown {
  const state = mockState();
  const { rows, filtered } = asked(request);
  // An UNREADABLE page is not the end of the list. `Number("abc")` is NaN and
  // `slice(NaN, NaN)` answers an empty array, which reads exactly like having
  // scrolled past the last row.
  const wanted = Number(request.query.get("page") ?? 0);
  const page = Number.isInteger(wanted) && wanted >= 0 ? wanted : 0;
  return {
    // HOW MANY ROWS THIS QUESTION MATCHES, which is what a page is a page of.
    // It is neither of the two below, and conflating it with `total` is what
    // made the end of the list unreachable: paging stopped when the rows so far
    // reached 1 861, a number the source never had, so `hasNextPage` stayed
    // true over an empty page for ever and the end mark was never drawn.
    matching: rows.length,
    // HOW MANY THE LAYER REALLY HOLDS, whatever is being filtered for. It is
    // NOT `total`: the library claims 1 861 titles and the prototype carries
    // 345 of them, and the end mark says the second — « you have reached the
    // end of what there is », which a filtered count would make a lie under
    // every search. The engine answered it from `world.lib.length`; the
    // interface cannot derive it from a page, so the layer states it.
    loaded: state.library.length,
    // The library's own total when nothing filters, and the size of the result
    // set when something does. Answering 1 861 over a search for two rows made
    // the count describe the library rather than the answer.
    total: filtered ? rows.length : LIBRARY_TOTAL,
    // The sample library holds no folder without an identity.
    unidentified: [],
    items: rows.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).map((row) => ({
      ...row,
      // Where the ENGINE attaches it: a library row carries its synopsis on the
      // card, and the media sheet carries its own. Substituting one for the
      // other made 213 of 259 sheets answer a different text, some of them in
      // English.
      overview: (SYNOPSES as Record<string, string>)[row.title],
    })),
  };
}

/**
 * The medium and the folder an act on an identifier several folders hold names, or its refusal.
 *
 * @param request The request.
 * @param named The body's field naming the folder.
 * @returns The medium and its folder, or the refusal: held twice no more, another state, no such folder.
 */
function sameIdAsked(request: MockRequest, named: "keep" | "folder"):
  { medium: Schemas["SameIdMedium"]; folder: Schemas["SameIdFolder"] } | { refusal: unknown } {
  const ref = field(request.body, "ref");
  const medium = mockState().sameIdMedia.find((one) =>
    one.ref.provider === field(ref, "provider") && one.ref.providerId === field(ref, "providerId")
    && one.kind === field(request.body, "kind"));
  if (medium === undefined) return { refusal: refused(404, "this id is not held twice", "media.not_found") };
  if (medium.seen !== field(request.body, "seen"))
    return { refusal: refused(409, "the folders changed", "library.folders_changed") };
  const folder = medium.folders.find((one) => one.id === field(request.body, named));
  if (folder === undefined)
    return { refusal: refused(400, "no folder has that name", "request.invalid", { fields: [named] }) };
  return { medium, folder };
}

const keyOf = (ref: MediaRef) => `${ref.provider}:${ref.providerId}`;

/** Whether a run holds what a deletion would touch. */
const runHoldsIt = () => mockState().pipelineSince !== null;

/** Whether a deletion would keep a medium, whatever holds it: said at once, it waits for nothing. */
const isKept = (ref: MediaRef) => mockState().deletionKept[keyOf(ref)] !== undefined;

/** The title a medium reads in the library, or its id where the seed names none. */
const titleOf = (ref: MediaRef) => holdersOf(mockState().library, ref)[0]?.title ?? incompleteHolding(ref)?.title ?? ref.providerId;

/**
 * Queues one medium's deletion behind the run that holds it.
 *
 * @param ref The medium.
 * @param title Its title.
 * @returns The layer's answer for it.
 */
function queuedDeletion(ref: MediaRef, title: string): Schemas["LibraryDeletion"] {
  const act = queueAct({
    verb: "delete_library", title, ref, subject: keyOf(ref), waitReason: "behind_run", held: runHoldsIt,
    // JUDGED AGAIN AT ITS TURN: what is owed by then keeps it.
    run: () => {
      const { outcome, reason, owedUntil, tracker, foldersDeleted, foldersPartlyDeleted } = deleteOne(ref);
      return outcome === "kept" ? { outcome, reason, owedUntil, tracker, foldersDeleted, foldersPartlyDeleted } : {};
    },
  });
  return {
    ref, outcome: "queued", reason: null, owedUntil: null, tracker: null, foldersDeleted: 0, foldersPartlyDeleted: 0, plexFollows: false,
    foldersOfAnotherMedium: [], act,
  };
}

/**
 * Deletes one medium, or keeps it and says why.
 *
 * @param one The medium.
 * @returns The layer's answer for it.
 */
function deleteOne(one: MediaRef): Schemas["LibraryDeletion"] {
  const state = mockState();
  const rows = holdersOf(state.library, one);
  const show = incompleteHolding(one);
  const none = { ref: one, foldersDeleted: 0, foldersPartlyDeleted: 0, plexFollows: false, foldersOfAnotherMedium: [], act: null };
  const kept = state.deletionKept[keyOf(one)];
  if (kept !== undefined)
    return {
      ...none,
      outcome: "kept",
      reason: kept.reason,
      owedUntil: kept.reason === "seed_owed" ? kept.owedUntil : null,
      // A tracker whose seeding rules are not written is named (row 832).
      tracker: kept.reason === "seed_rules_unwritten" ? UNWRITTEN_RULES_TRACKER : null,
      foldersOfAnotherMedium: kept.reason === "another_medium" ? [`${rows[0]?.category ?? "tv_shows"}/${rows[0]?.title ?? show?.title ?? ""}`] : [],
    };
  state.library = state.library.filter((row) => !rows.includes(row));
  // AND THE SHEETS ARE TOLD. Ownership on a media sheet comes from a seed
  // keyed by title, so filtering the listing left every sheet answering as
  // before — and a reader who reopened one after confirming was offered
  // « Supprimer » a second time, over a toast saying it was done.
  // An incomplete series the seed holds no row of still goes as one medium.
  for (const title of [...rows.map((row) => row.title), ...(show ? [show.title] : [])])
    if (!state.deletedTitles.includes(title)) state.deletedTitles.push(title);
  return { ...none, outcome: "deleted", reason: null, owedUntil: null, tracker: null, foldersDeleted: 1 };
}

/** Every route this subject answers. */
export function libraryRoutes(): MockRoute[] {
  return [
    route("readLibraryItems", GET, "/library/items", listing),
    route("readLibraryIndex", GET, "/library/index", listingIndex),
    route("readLibraryCategories", GET, "/library/categories", () => LIBRARY_CATEGORIES),
    route("readLibraryRecent", GET, "/library/recent", () => RECENT),
    route("readLibraryIncomplete", GET, "/library/incomplete", () => INCOMPLETE_SHOWS),
    route("readLibraryDuplicates", GET, "/library/duplicates", () => mockState().sameIdMedia),
    route("keepLibraryFolder", POST, "/library/duplicates/keep", (request) => {
      const held = sameIdAsked(request, "keep");
      if ("refusal" in held) return held.refusal;
      const { medium, folder } = held;
      if (medium.folders.some((one) => one.block !== null))
        return refused(409, "a folder cannot be read whole", "library.folder_unreadable");
      const going = medium.folders.filter((one) => one !== folder && one.kept !== "another_medium");
      const foldersOfAnotherMedium = medium.folders.filter((one) => one !== folder && one.kept === "another_medium").map((one) => one.folder);
      const none = { ref: medium.ref, owedUntil: null, tracker: null, foldersDeleted: 0, foldersPartlyDeleted: 0, foldersOfAnotherMedium: [], act: null };
      // ALL OF THEM OR NONE: one that is kept keeps them all.
      const kept = going.find((one) => one.kept !== null);
      if (kept !== undefined)
        return { ...none, outcome: "kept", reason: kept.kept, owedUntil: kept.owedUntil, tracker: kept.tracker };
      if (mockState().pipelineSince !== null) {
        const act = queueAct({
          verb: "keep_folder", title: medium.title, ref: medium.ref, subject: `${medium.kind}:${keyOf(medium.ref)}`,
          waitReason: "behind_run", held: runHoldsIt,
          run: () => { mockState().sameIdMedia = mockState().sameIdMedia.filter((one) => one !== medium); return {}; },
        });
        return { ...none, outcome: "queued", reason: null, act };
      }
      mockState().sameIdMedia = mockState().sameIdMedia.filter((one) => one !== medium);
      return { ...none, outcome: "deleted", reason: null, foldersDeleted: going.length, foldersOfAnotherMedium };
    }),
    ...identityRoutes(),
    route("reidentifyLibraryFolder", POST, "/library/duplicates/reidentify", (request) => {
      const held = sameIdAsked(request, "folder");
      if ("refusal" in held) return held.refusal;
      const { medium, folder } = held;
      if (folder.block !== null) return refused(409, "the folder cannot be read whole", "library.folder_unreadable");
      const state = mockState();
      if (!state.pendingDecisions.some((one) => one.folder === folder.folder))
        state.pendingDecisions = [
          { folder: folder.folder, kind: medium.kind, title: medium.title, reason: "manual", at: settledNow(), year: null, candidates: [] },
          ...state.pendingDecisions,
        ];
      return { decisionId: folder.folder, folder: folder.folder, candidatesCount: 0 };
    }),
    // THE VERDICT BEFORE THE ACT: what the deletion below would answer for each medium, nothing
    // deleted. It reads the same library, the same duplicates and the same dial as the deletion.
    route("previewLibraryDeletion", GET, "/library/deletion-preview", (request) => {
      const state = mockState();
      const media = request.query.getAll("media").map((one) => {
        const [provider, ...rest] = one.split(":");
        return { provider, providerId: rest.join(":") } as MediaRef;
      });
      if (media.length === 0 || media.some((one) => !PROVIDERS.includes(one.provider) || one.providerId === ""))
        return refused(400, "media must name each medium as provider:providerId", "request.invalid");
      const previews: Schemas["LibraryDeletionPreview"][] = media.map((one) => {
        const rows = holdersOf(state.library, one);
        const show = incompleteHolding(one);
        const none = { owedUntil: null, tracker: null, folders: [], foldersGone: 0, foldersOfAnotherMedium: [], state: null };
        if (rows.length === 0 && show === undefined)
          return { ref: one, verdict: "refused", reason: "media.not_found", ...none };
        if (rows.length > 1) return { ref: one, verdict: "refused", reason: "media.ambiguous", ...none };
        const folders = [`${rows[0]?.category ?? "tv_shows"}/${rows[0]?.title ?? show?.title ?? ""}`];
        const kept = state.deletionKept[`${one.provider}:${one.providerId}`];
        if (kept === undefined) return { ref: one, verdict: "deletes", reason: null, ...none, folders, state: folders.join() };
        return {
          ref: one,
          verdict: "keeps",
          reason: kept.reason,
          owedUntil: kept.reason === "seed_owed" ? kept.owedUntil : null,
          tracker: kept.reason === "seed_rules_unwritten" ? UNWRITTEN_RULES_TRACKER : null,
          folders,
          foldersGone: 0,
          foldersOfAnotherMedium: kept.reason === "another_medium" ? folders : [],
          state: null,
        };
      });
      return { media: previews };
    }),
    route("deleteLibraryItems", DELETE, "/library/items", (request) => {
      const state = mockState();
      const asked = field(request.body, "media");
      const media: MediaRef[] = Array.isArray(asked)
        ? asked.map((one) => ({ provider: String(field(one, "provider")), providerId: String(field(one, "providerId")) }) as MediaRef)
        : [];
      if (media.length === 0 || media.some((one) => !PROVIDERS.includes(one.provider) || one.providerId === ""))
        return refused(400, "media must name each medium by provider and providerId", "request.invalid");
      // EVERY MEDIUM IS JUDGED BEFORE ANY GOES: a refusal deletes nothing.
      for (const one of media) {
        const rows = holdersOf(state.library, one).length;
        if (rows === 0 && incompleteHolding(one) === undefined)
          return refused(404, `no library row holds ${one.provider} ${one.providerId}`, "media.not_found", { ...one });
        // O-5 B: an identity held twice is not deleted until the duplicate is settled.
        if (rows > 1)
          return refused(409, `${rows} library rows hold ${one.provider} ${one.providerId}`, "media.ambiguous", { ...one });
      }
      // WHAT A RUN HOLDS WAITS ITS TURN, never refused for it (§ 6): the dispatch may be writing the very folder.
      // MEDIUM BY MEDIUM, each answered (operator ruling R2): one that is kept —
      // a tracker still owed its seeding, its disk unplugged, a folder that would
      // not go — stays whole, and the others still go. A medium named twice, by
      // one id twice or by two of its ids, is answered once.
      const answered: Schemas["LibraryDeletion"][] = [];
      const seen = new Set<unknown>();
      for (const one of media) {
        const rows = holdersOf(state.library, one);
        const show = incompleteHolding(one);
        const medium = rows[0] ?? show ?? one;
        if (seen.has(medium)) continue;
        seen.add(medium);
        answered.push(state.pipelineSince !== null && !isKept(one) ? queuedDeletion(one, titleOf(one)) : deleteOne(one));
      }
      return { media: answered };
    }),
  ];
}
