// What the scrape could not decide alone.
import { GET, POST, field, route, text } from "./shared";
import { mockState } from "../state";
import { refused, type MockRoute } from "../router";
import { continueMedia } from "./continued";
import { forgetLadder } from "./ladder";
import { scenario } from "../scenario";
import type { components } from "../../contract/types";
import { onTheWire, type HeldCard, type HeldPendingDecision, type HeldSettledDecision } from "../held-card";

/** Where a decision has got to, as the contract's own enum names it. */
type DecisionState = components["schemas"]["DecisionState"];

/** How a candidate was reached, as the contract's own enum names it. */
type DecisionRoute = components["schemas"]["DecisionRoute"];

// The engine keys its French labels by these same tokens (`DECISION_STATE`,
// classified `interface` — the labels are the interface's, the tokens are the
// contract's). The type above is what refuses a misspelling of one.
const RESOLVED: DecisionState = "resolved";
const DISMISSED: DecisionState = "dismissed";

/** Who settled a decision, as the contract's own enum names it. */
type DecisionAuthor = components["schemas"]["DecisionAuthor"];

/** A decision settled through this screen is the operator's. */
const OPERATOR: DecisionAuthor = "operator";

/** How a candidate was reached when it came from the offered list. */
const PICKED: DecisionRoute = "pick";

/** How a candidate was reached when a manual search found it. */
const SEARCHED: DecisionRoute = "search_override";

/** The routes a resolve may name, as the contract's own enum names them (row 141). */
const ROUTES: ReadonlySet<string> = new Set<DecisionRoute>([PICKED, SEARCHED]);

/** An address, or a body, the contract refuses. */
const INVALID = 400;

const MILLISECONDS_PER_SECOND = 1000;

/**
 * The card staged in a decision's folder, as the wire serves it — so a decision and its card agree
 * (the server reads both off one staging, row 126, and off one tunnel store, row 141).
 *
 * @param folder The decision's folder.
 * @returns The served card, or undefined when no staged card is in the folder.
 */
function cardOfFolder(folder: string) {
  const state = mockState();
  const staged: HeldCard[] = [
    state.stuck, state.stuckLoaded, state.movingReel, state.moving, state.settled, state.settledLoaded,
    state.blocked,
  ].flat();
  const card = staged.find((one) => (one.stagedFolder ?? one.title) === folder);
  return card === undefined ? undefined : onTheWire(card);
}

/**
 * The staged medium a decision's folder is, as its card serves it.
 *
 * @param folder The decision's folder.
 * @returns The card's `mediaId`, or null when no staged card is in the folder.
 */
function mediumOfFolder(folder: string): string | null {
  return cardOfFolder(folder)?.mediaId ?? null;
}

/**
 * The address the layer gives a decision: its folder, as a settled seed's `id` already is.
 *
 * ONE ROW PER FOLDER, as the server's store keeps it: the id a pending decision serves is the one it
 * keeps once settled, so « Corriger » and the resolve's inverse reach the decision a resolve settled.
 * The interface reads it off the decision and never composes it (row 141).
 *
 * @param decision The decision the layer holds.
 * @returns Its id.
 */
function idOf(decision: { folder: string }): string {
  return decision.folder;
}

/**
 * One decision as the wire carries it: its staged medium and its journey given (rows 126, 141).
 *
 * THE JOURNEY IS ITS FOLDER'S CARD'S, the tunnel the layer's card stands for; none where no card
 * carries the folder, as a server answers null where no tunnel does.
 *
 * @param decision The decision the layer holds.
 * @returns The served decision.
 */
function served<Held extends { folder: string }>(
  decision: Held,
): Held & { mediaId: string | null; journeyId: string | null } {
  const card = cardOfFolder(decision.folder);
  return { ...decision, mediaId: card?.mediaId ?? null, journeyId: card?.journeyId ?? null };
}

/**
 * One pending decision as the wire carries it: its own address given, beside its medium and journey.
 *
 * @param decision The pending decision the layer holds.
 * @returns The served decision.
 */
function servedPending(decision: HeldPendingDecision) {
  return { id: idOf(decision), ...served(decision) };
}

/**
 * The pending decision an address names, as `resolveDecision`, `dismissDecision` and
 * `searchForDecision` read it.
 *
 * @param decisionId The id the decision served.
 * @returns The decision, or undefined when none waits under that id.
 */
function pendingOf(decisionId: string): HeldPendingDecision | undefined {
  return mockState().pendingDecisions.find((decision) => idOf(decision) === decisionId);
}

/**
 * The settled decision an address names: a decision keeps its id once settled.
 *
 * @param decisionId The id the decision served.
 * @returns The decision, or undefined when none is settled under that id.
 */
function settledOf(decisionId: string): HeldSettledDecision | undefined {
  return mockState().settledDecisions.find((decision) => decision.id === decisionId);
}

/**
 * The decision of a folder left as it is, waiting again: its card is still staged.
 *
 * @param decisionId The id the decision served.
 * @returns The decision, pending again; undefined where that id names no folder left in the staging.
 */
function takenUp(decisionId: string): HeldPendingDecision | undefined {
  const left = settledOf(decisionId);
  if (left === undefined || left.state !== DISMISSED || mediumOfFolder(left.folder) === null) return undefined;
  reopen(decisionId);
  return pendingOf(decisionId);
}

/**
 * The refusal of an address no pending decision answers, as the server's routes answer it: a
 * settled decision is no longer pending (409, review of torrent-mate#997, finding 2); an id no
 * decision has is an invalid request (they declare no 404).
 *
 * @param decisionId The id asked.
 * @returns The refusal.
 */
function noDecision(decisionId: string) {
  return settledOf(decisionId) === undefined
    ? refused(INVALID, "no decision has this id", "request.invalid")
    : refused(CONFLICT, "the decision is not pending", "decision.not_pending");
}

// A resolve past its inverse's window, as the contract's status says it.
const CONFLICT = 409;

/**
 * The moment a decision is settled, as the contract carries one: epoch seconds (K4b-G3).
 *
 * A DECISION SETTLED NOW READS NOW. It carried the pending decision's creation
 * — « 15 juillet » for a choice just made, older than the card's « arrivé ».
 * The day is the layer's frozen clock, the one every date-derived state reads;
 * the hour is the wall clock's, the one moment the layer has for « now ».
 *
 * @returns The frozen day at the wall clock's hour and minute, epoch seconds.
 */
export function settledNow(): number {
  const [year, month, day] = scenario().now.split("-").map(Number);
  const clock = new Date();
  const moment = new Date(year, month - 1, day, clock.getHours(), clock.getMinutes());
  return Math.floor(moment.getTime() / MILLISECONDS_PER_SECOND);
}

/**
 * Moves one decision from the pending list to the settled one.
 *
 * THE ARBITRATION IS RECORDED, and it was not. `resolveDecision` carries the
 * provider and the identifier of the candidate that was picked, and writing
 * only the new STATE lost the whole subject of the screen: which candidate the
 * operator chose became unrecoverable from the next read.
 *
 * AND HOW IT WAS REACHED (row 141): a candidate a manual search found is settled
 * `search_override`, one the decision offered `pick`.
 *
 * @param found The pending decision.
 * @param state The state it settles into.
 * @param chosen The candidate the operator picked, and its route, when there was one.
 * @returns The decision's new state.
 */
function settle(
  found: HeldPendingDecision,
  state: DecisionState,
  chosen?: { provider: string; providerId: number; via: DecisionRoute; title?: string },
): unknown {
  const held = mockState();
  held.pendingDecisions = held.pendingDecisions.filter((decision) => decision !== found);
  // A settled decision is not a pending one with a field blanked: the contract
  // gives it its own shape, and the fields it keeps are named here so a reader
  // sees which of them survive the move.
  // The choice names the candidate the decision was OFFERED, found in its own
  // candidate list; one a search found is named by the title the request carries, as the server keeps it.
  const candidate =
    chosen === undefined
      ? undefined
      : found.candidates.find(
          (offered) =>
            offered.provider === chosen.provider && offered.id === chosen.providerId,
        );
  held.settledDecisions = [
    {
      // The id it served while pending: one row per folder, as the server keeps it.
      id: idOf(found),
      folder: found.folder,
      kind: found.kind,
      title: found.title,
      reason: found.reason,
      at: settledNow(),
      year: found.year ?? undefined,
      state,
      candidates: found.candidates,
      settledBy: OPERATOR,
      ...(candidate === undefined
        ? chosen?.title ? {
            choice: { title: chosen.title, provider: chosen.provider, id: chosen.providerId, via: chosen.via, poster: null },
          } : {}
        : {
            choice: {
              title: candidate.title,
              provider: candidate.provider,
              id: candidate.id,
              via: chosen!.via,
              // The candidate's own picture: the choice IS that candidate.
              poster: candidate.poster,
            },
          }),
    },
    ...held.settledDecisions,
  ];
  // A RESOLVE CAN BE UNDONE (K4b-G5): the pending decision it settled is kept, to be put back whole.
  // Any other settle of that folder closes an earlier resolve's window.
  if (state === RESOLVED) held.undoableResolves[found.folder] = found;
  else delete held.undoableResolves[found.folder];
  return { state };
}

/**
 * Undoes a resolve: the decision waits again, as it waited before (K4b-G5).
 *
 * « REMETTRE EN ATTENTE » — the « Annuler » of a candidate just picked (B-393). Only a resolve
 * this layer settled is undone, and once: a decision seeded settled, dismissed, or undone already
 * is past the window (O-14), and is corrected through « Corriger ».
 *
 * @param decisionId The settled decision.
 * @returns The acknowledgement, or a refusal when no resolve can be undone under that id.
 */
function unresolve(decisionId: string): unknown {
  const held = mockState();
  const pending = held.undoableResolves[decisionId];
  if (pending === undefined) return refused(CONFLICT, "no resolve of that decision can be undone");
  delete held.undoableResolves[decisionId];
  held.settledDecisions = held.settledDecisions.filter((decision) => decision.id !== decisionId);
  held.pendingDecisions = [pending, ...held.pendingDecisions.filter((decision) => decision.folder !== pending.folder)];
  return { ok: true };
}

/**
 * Settles the decision a staged medium waits on with the candidate chosen by its title.
 *
 * The queue's « continue » carries the candidate's TITLE, which is what the
 * screen's pick names; the decision records it by provider and id, from its
 * own candidate list.
 *
 * @param mediaId The staged medium.
 * @param chosenTitle The candidate's title, or an empty string.
 * @returns Whether a pending decision was settled.
 */
export function settleChosen(mediaId: string, chosenTitle: string): boolean {
  const found = mockState().pendingDecisions.find((decision) => mediumOfFolder(decision.folder) === mediaId);
  const candidate = found?.candidates.find((offered) => offered.title === chosenTitle);
  if (found === undefined) return false;
  settle(found, RESOLVED, candidate && { provider: candidate.provider, providerId: candidate.id, via: PICKED });
  return true;
}

/**
 * Dismisses the decision a staged medium waits on: its folder is left as it is.
 *
 * @param mediaId The staged medium.
 */
export function settleLeft(mediaId: string): void {
  const found = mockState().pendingDecisions.find((decision) => mediumOfFolder(decision.folder) === mediaId);
  if (found !== undefined) settle(found, DISMISSED);
}

/** Why a folder sent to arbitration by hand is waiting, as the contract's token. */
const SENT_BY_HAND = "manual";

/** The status of an enqueue that finds nothing to send. */
const NOT_FOUND = 404;

/**
 * Sends a staged medium to arbitration: a pending decision, with candidates.
 *
 * IDEMPOTENT, the one refusal DOIT-4 allows: a folder already waiting answers
 * the decision it has. A medium the engine identified alone leaves the settled
 * list — its identification is what is being doubted — and waits again with
 * the candidates its own decision offered, the engine's pick among them marked
 * as kept.
 *
 * @param mediaId The staged medium, as its card and its decision serve it.
 * @returns The enqueue's answer, or a refusal when no decision names that staged medium.
 */
function enqueue(mediaId: string): unknown {
  const held = mockState();
  const names = (decision: { folder: string }) => mediumOfFolder(decision.folder) === mediaId;
  const waiting = held.pendingDecisions.find(names);
  const identified = held.settledDecisions.find((decision) => decision.settledBy === "engine" && names(decision));
  if (waiting === undefined && identified === undefined) {
    return refused(NOT_FOUND, "no staged medium the engine identified is named by that id");
  }
  // THE DECISION MOVED ON: a resolve it carried is past its window (the contract's 409).
  delete held.undoableResolves[(waiting ?? identified)!.folder];
  const decision: HeldPendingDecision = waiting ?? {
    folder: identified!.folder,
    kind: identified!.kind,
    title: identified!.title,
    reason: SENT_BY_HAND,
    at: identified!.at,
    year: identified!.year ?? null,
    candidates: identified!.candidates,
    kept: identified!.choice,
  };
  if (waiting === undefined) {
    held.settledDecisions = held.settledDecisions.filter((settled) => settled !== identified);
    held.pendingDecisions = [decision, ...held.pendingDecisions];
  }
  return {
    ok: true,
    mediaKind: decision.kind === "movie" ? "movie" : "tvshow",
    title: decision.title,
    decisionId: idOf(decision),
    candidatesCount: decision.candidates.length,
    candidatesSeeded: decision.candidates.length > 0,
  };
}

/**
 * Re-opens a decision the operator settled: it waits again, with candidates.
 *
 * « CORRIGER » ON THE OPERATOR'S OWN CHOICE (L24 OPEN 7 = A) — in Acquisition,
 * and on a shelved medium's sheet (OPEN 8 = A). The settled row leaves the
 * settled list and is pending again, with THE CANDIDATES IT OFFERED — never a
 * search's, which answered one card for « Parmi 3 candidats » — its earlier
 * choice marked as kept; the choice among them is the operator's again.
 *
 * @param decisionId The settled decision.
 * @returns The re-opened decision's address, or a refusal when none is settled under that id.
 */
function reopen(decisionId: string): unknown {
  const held = mockState();
  const settled = held.settledDecisions.find((decision) => decision.id === decisionId);
  if (settled === undefined) return refused(NOT_FOUND, "no settled decision carries that id");
  const candidates = settled.candidates;
  // THE DECISION MOVED ON: a resolve it carried is past its window (the contract's 409).
  delete held.undoableResolves[settled.folder];
  held.settledDecisions = held.settledDecisions.filter((decision) => decision !== settled);
  held.pendingDecisions = [
    {
      folder: settled.folder,
      kind: settled.kind,
      title: settled.title,
      reason: settled.reason,
      at: settled.at,
      year: settled.year ?? null,
      candidates,
      kept: settled.choice,
    },
    ...held.pendingDecisions.filter((decision) => decision.folder !== settled.folder),
  ];
  return { decisionId: settled.id, folder: settled.folder, candidatesCount: candidates.length };
}

/** A medium of the library a decision names, as its correction reads it. */
export type DecidedMedium = Pick<HeldPendingDecision, "folder" | "kind" | "title" | "candidates">
  & { year?: number | null; current?: components["schemas"]["HeldIdentity"][] };

/**
 * The filed medium a decision names.
 *
 * @param decisionId The id the decision served.
 * @returns It; undefined for no such decision, or one whose medium is still staged.
 */
export function decidedMedium(decisionId: string): DecidedMedium | undefined {
  const found = pendingOf(decisionId) ?? settledOf(decisionId);
  return found === undefined || mediumOfFolder(found.folder) !== null ? undefined : found;
}

/**
 * Settles a filed medium's correction: its own decision again, or one opened for it.
 *
 * @param medium The medium.
 * @param chosen What it was said to be.
 */
export function settleCorrection(
  medium: DecidedMedium, chosen: { provider: string; providerId: number; via: DecisionRoute; title?: string },
): void {
  const held = mockState();
  const settled = held.settledDecisions.find((one) => one.folder === medium.folder);
  if (settled !== undefined) reopen(settled.id);
  const waiting = held.pendingDecisions.find((one) => one.folder === medium.folder);
  settle(waiting ?? {
    folder: medium.folder, kind: medium.kind, title: medium.title, reason: SENT_BY_HAND, at: settledNow(),
    year: medium.year ?? null, candidates: medium.candidates,
  }, RESOLVED, chosen);
}

/** Every route this subject answers. */
export function decisionRoutes(): MockRoute[] {
  return [
    route("readDecisions", GET, "/decisions/", () => {
      const held = mockState();
      return { pending: held.pendingDecisions.map(servedPending), settled: held.settledDecisions.map(served) };
    }),
    route("resolveDecision", POST, "/decisions/{decisionId}/resolve", (request) => {
      // A FOLDER LEFT AS IT IS IS ANSWERED TOO: the server takes it up again, then resolves it.
      // SO IS A FILED MEDIUM'S SETTLED DECISION: the choice corrects it, re-opened and settled in one request.
      const settledHere = settledOf(request.parameters.decisionId);
      if (settledHere !== undefined && settledHere.state === RESOLVED && mediumOfFolder(settledHere.folder) === null) {
        reopen(request.parameters.decisionId);
      }
      const found = pendingOf(request.parameters.decisionId) ?? takenUp(request.parameters.decisionId);
      if (found === undefined) return noDecision(request.parameters.decisionId);
      const provider = text(request.body, "provider");
      // THE CONTRACT'S `providerId` IS AN INTEGER: read as text, it was always lost, and the choice with it.
      const providerId = Number(field(request.body, "providerId"));
      // THE ROUTE THE CANDIDATE WAS REACHED BY (row 141): absent, a pick among those offered.
      const via = text(request.body, "via") || PICKED;
      if (!ROUTES.has(via)) return refused(INVALID, "via is one of pick, search_override", "request.invalid");
      const settled = settle(
        found,
        RESOLVED,
        provider === "" ? undefined
          : { provider, providerId, via: via as DecisionRoute, title: text(request.body, "title") || undefined },
      );
      // THE SERVER'S RESOLVE RESUMES THE FOLDER'S TUNNEL FROM ITS SCRAPE: the card leaves « À traiter » and
      // goes back through the pipeline, as the `continue` of a candidate did. Its title is the candidate's
      // where the decision offered it, the folder's own where a search found it.
      const medium = mediumOfFolder(found.folder);
      if (medium !== null) {
        const offered = found.candidates.find((one) => one.provider === provider && one.id === providerId);
        // A MEDIUM A SEARCH FOUND IS NOT RETITLED (the layer knows ids, not the search's titles): its ladder
        // is laid again where its card now stands, as the retitled card's fresh one is.
        if (offered === undefined) forgetLadder(medium);
        continueMedia(medium, offered?.title ?? "");
      }
      return { ...(settled as object), queued: false };
    }),
    route("dismissDecision", POST, "/decisions/{decisionId}/dismiss", (request) => {
      const found = pendingOf(request.parameters.decisionId);
      return found === undefined ? noDecision(request.parameters.decisionId) : settle(found, DISMISSED);
    }),
    route("enqueueForResolution", POST, "/staging/media/{mediaId}/enqueue", (request) =>
      enqueue(request.parameters.mediaId),
    ),
    route("reopenDecision", POST, "/decisions/{decisionId}/reopen", (request) =>
      reopen(request.parameters.decisionId),
    ),
    route("unresolveDecision", POST, "/decisions/{decisionId}/unresolve", (request) =>
      unresolve(request.parameters.decisionId),
    ),
    route("searchForDecision", POST, "/decisions/{decisionId}/search", (request) => {
      // A manual search over data that already exists: the candidates a
      // decision was offered, filtered by what was typed. Nothing is invented,
      // which is why an empty query answers the whole offered list.
      // ANY DECISION IS SEARCHED, settled or not, as the server's search refuses none it has.
      const found = pendingOf(request.parameters.decisionId) ?? settledOf(request.parameters.decisionId);
      if (found === undefined) return refused(INVALID, "no decision has this id", "request.invalid");
      const offered = found.candidates;
      const wanted = text(request.body, "query").toLowerCase();
      if (wanted === "") return offered;
      return offered.filter((candidate) =>
        candidate.title.toLowerCase().includes(wanted),
      );
    }),
  ];
}
