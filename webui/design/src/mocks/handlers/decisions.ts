// What the scrape could not decide alone.
import { GET, POST, route, text } from "./shared";
import { mockState } from "../state";
import { refused, type MockRoute } from "../router";
import { scenario } from "../scenario";
import type { components } from "../../contract/types";
import { onTheWire, type HeldCard, type HeldPendingDecision } from "../held-card";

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

const MILLISECONDS_PER_SECOND = 1000;

// A DECISION'S FOLDER WHOSE CARD IS TITLED OTHERWISE: the layer names a staged medium by its card's
// title, and these three arrivals' cards are titled by their medium, not by their folder.
const CARD_TITLE_OF_FOLDER: Record<string, string> = {
  "Furious.S01E01.MULTi.1080p.WEB-DL": "Furious",
  "President.Curtis.S01E02.1080p.WEB": "President Curtis",
  "The.Alabama.Solution.2025.1080p": "The Alabama Solution",
};

/**
 * The staged medium a decision's folder is, as its card serves it — read off the card, so a decision
 * and its card agree.
 *
 * @param folder The decision's folder.
 * @returns The card's `mediaId`, or null when no staged card is the folder's.
 */
function mediumOfFolder(folder: string): string | null {
  const state = mockState();
  const title = CARD_TITLE_OF_FOLDER[folder] ?? folder;
  const staged: HeldCard[] = [
    state.stuck, state.stuckLoaded, state.movingReel, state.moving, state.settled, state.settledLoaded,
    state.blocked,
  ].flat();
  const card = staged.find((one) => one.title === title);
  return card === undefined ? null : onTheWire(card).mediaId;
}

/**
 * One decision as the wire carries it: its staged medium given.
 *
 * @param decision The decision the layer holds.
 * @returns The served decision.
 */
function withMedium<Held extends { folder: string }>(decision: Held): Held & { mediaId: string | null } {
  return { ...decision, mediaId: mediumOfFolder(decision.folder) };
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
 * @param folder The staging folder the decision is about.
 * @param state The state it settles into.
 * @param chosen The candidate the operator picked, when there was one.
 * @returns The decision's new state, or null when no decision answers.
 */
function settle(
  folder: string,
  state: DecisionState,
  chosen?: { provider: string; providerId: number },
): unknown {
  const held = mockState();
  const found = held.pendingDecisions.find((decision) => decision.folder === folder);
  if (found === undefined) return null;
  held.pendingDecisions = held.pendingDecisions.filter((decision) => decision !== found);
  // A settled decision is not a pending one with a field blanked: the contract
  // gives it its own shape, and the fields it keeps are named here so a reader
  // sees which of them survive the move.
  // The choice names the candidate the decision was OFFERED, found in its own
  // candidate list: the title comes from the data rather than from the request,
  // which carries only an identity.
  const candidate =
    chosen === undefined
      ? undefined
      : found.candidates.find(
          (offered) =>
            offered.provider === chosen.provider && offered.id === chosen.providerId,
        );
  held.settledDecisions = [
    {
      // The mocks address a decision by its folder, so its id is the folder.
      id: found.folder,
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
        ? {}
        : {
            choice: {
              title: candidate.title,
              provider: candidate.provider,
              id: candidate.id,
              via: PICKED,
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
  settle(found.folder, RESOLVED, candidate && { provider: candidate.provider, providerId: candidate.id });
  return true;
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
    decisionId: decision.folder,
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
  return { decisionId: settled.folder, folder: settled.folder, candidatesCount: candidates.length };
}

/** Every route this subject answers. */
export function decisionRoutes(): MockRoute[] {
  return [
    route("readDecisions", GET, "/decisions/", () => {
      const held = mockState();
      return { pending: held.pendingDecisions.map(withMedium), settled: held.settledDecisions.map(withMedium) };
    }),
    route("resolveDecision", POST, "/decisions/{decisionId}/resolve", (request) => {
      const provider = text(request.body, "provider");
      const providerId = Number(text(request.body, "providerId"));
      return settle(
        request.parameters.decisionId,
        RESOLVED,
        provider === "" ? undefined : { provider, providerId },
      );
    }),
    route("dismissDecision", POST, "/decisions/{decisionId}/dismiss", (request) =>
      settle(request.parameters.decisionId, DISMISSED),
    ),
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
      const found = mockState().pendingDecisions.find(
        (decision) => decision.folder === request.parameters.decisionId,
      );
      const offered = found?.candidates ?? [];
      const wanted = text(request.body, "query").toLowerCase();
      if (wanted === "") return offered;
      return offered.filter((candidate) =>
        candidate.title.toLowerCase().includes(wanted),
      );
    }),
  ];
}
