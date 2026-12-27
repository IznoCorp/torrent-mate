// « Vérifier maintenant » — the ask, the run it names, and the figures it ends with.
//
// ONE VERB, TWO EMITTERS. The « ⋮ » sheet's panel and the levers section carry
// the same `data-watch-now`, and it is registered here ONCE. §13 is one
// derivation per question, not one button per act — and a verb registered per
// surface is how one of them comes to work while the other says a sentence and
// sends nothing, which is the register row this closes.
//
// THE FIGURES ARE NOT IN THE ANSWER, AND THAT IS THE POINT. The ask is accepted
// with the run's identifier — a run takes minutes, and an answer carrying its
// results at once would be a lie about a machine that has not finished. The
// interface keeps the identifier and reads the RUN; what makes the numbers
// arrive is the stream, never a clock of this file's own (NE-DOIT-PAS-8).
import { useQuery } from "@tanstack/react-query";
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { toast } from "../../lib/shell-doors";
import { sayWriteFailure, sayWriteHeld } from "../../lib/say-write-failure";
import { heldRights } from "../../lib/account";
import { checkScope } from "../../lib/check-scope";
import { IN_FLIGHT, fly, useFlights } from "../../lib/acts-in-flight";

/** « Vérifier maintenant »'s act: in flight from the tap until the server names the run or refuses. */
export const WATCH_NOW = "watch-now";
import { HELD, read, send, sharedQueryClient } from "../../lib/query-client";
import type { components } from "../../contract/types";

type RunDetail = components["schemas"]["RunDetail"];

/** The history, and the run the veille last launched inside it. */
const HISTORY = "/api/v1/pipeline/history";
const LAUNCHED = ["veille/launched"];
/** What holds the pipeline, which a veille takes while it runs. */
const LOCKS = ["/api/v1/maintenance/locks"];

/** What the interface holds about the run it asked for. */
type Launched = { runUid?: string; failed?: boolean };

/**
 * Asks for a veille, and keeps the run the server named.
 *
 * A REFUSAL IS KEPT TOO. « It failed » is a state the block must draw — loudly,
 * and with no success word anywhere near it — so it is recorded here rather
 * than swallowed into a promise nobody reads.
 *
 * @param refused Told why the server refused, for a surface that draws no block.
 * @returns Whether the server accepted the veille.
 */
async function launchTheWatch(refused?: (failure: unknown) => void): Promise<boolean> {
  try {
    const answer = await send<{ runUid: string }>("POST", "/api/v1/acquisition/detect");
    // KEPT BY THE OUTBOX ([850]): no veille started, and a press answered by nothing read as one not taken.
    if (answer === HELD) {
      sayWriteHeld();
      return false;
    }
    if (answer === undefined) return false;
    sharedQueryClient?.setQueryData(LAUNCHED, { runUid: answer.runUid } satisfies Launched);
  } catch (failure) {
    sharedQueryClient?.setQueryData(LAUNCHED, { failed: true } satisfies Launched);
    refused?.(failure);
    return false;
  }
  // THE HISTORY IS A PREFIX OF THE RUN'S OWN KEY, so invalidating it reaches
  // the detail as well: one invalidation, and the list and the run cannot show
  // two different truths about the same passage.
  await sharedQueryClient?.invalidateQueries({ queryKey: [HISTORY] });
  // AND THE LOCKS: a veille is a maintenance run, and it takes the pipeline's
  // lock for its whole run — the block saying « Libre » over it would be the
  // same disagreement a pass started from Arrivées once caused.
  await sharedQueryClient?.invalidateQueries({ queryKey: LOCKS });
  return true;
}

/** The outcomes of a run that has not ended. */
const NOT_ENDED: ReadonlySet<string | null | undefined> = new Set(["queued", "running"]);

/**
 * Whether the veille this session asked for has not ended: accepted and not read yet, waiting, or running.
 *
 * A RUN NOBODY COULD READ holds nothing back: its button would stay busy over a check the screen knows nothing of.
 *
 * @param launched What the interface holds about the run it asked for.
 * @param run The run, once read.
 * @param unread Whether its read failed.
 * @returns True while it goes.
 */
const stillGoes = (launched: Launched | undefined, run: Pick<RunDetail, "outcome"> | undefined, unread: boolean): boolean =>
  launched?.runUid !== undefined && (run === undefined ? !unread : NOT_ENDED.has(run.outcome));

/** The same question for a tap, over what the reads hold now. */
function checkGoes(): boolean {
  const launched = sharedQueryClient?.getQueryData<Launched>(LAUNCHED);
  const held = sharedQueryClient?.getQueryState<RunDetail>([HISTORY, launched?.runUid]);
  return stillGoes(launched, held?.data, held?.status === "error");
}

// THE ACT ANSWERS WHERE THE FINGER PRESSED (DOIT-4). The message is the
// verb's, so it says the same from either emitter — a refusal too. A named
// state launching a veille goes through `watchNow` and raises none.
registerVerb("watch-now", () => {
  // ONE ASK AT A TIME, drawn busy by the block while it is out: a second press launched a second veille.
  // AND NONE WHILE ITS CHECK GOES: each press of the button given back at the answer sent the ask again.
  if (checkGoes()) return;
  void fly(WATCH_NOW, "", () => launchTheWatch(sayWriteFailure)).then((launched) => {
    if (launched === IN_FLIGHT || !launched) return;
    // AN ACCOUNT THAT MAY NOT SEARCH IS TOLD OF A DETECTION, never of a search its tap does not start.
    const detectsOnly = checkScope(heldRights()) === "detects";
    toast?.show({ message: i18next.t(detectsOnly ? "verbs.system.watchLaunchedDetects" : "verbs.system.watchLaunched") });
  });
});

declare global {
  interface Window {
    /** Asks for a veille. Registered here, called by a named state. */
    __watchNow?: () => void;
  }
}

/** Asks for a veille — the door a named state goes through. */
export const watchNow = () => {
  void launchTheWatch();
};

/** What the interface holds about the run the veille last launched. */
export function useLaunchedWatch(): Launched | undefined {
  const { data } = useQuery({
    queryKey: LAUNCHED,
    queryFn: async () => sharedQueryClient?.getQueryData<Launched>(LAUNCHED) ?? null,
    staleTime: Infinity,
  });
  return data ?? undefined;
}

/**
 * The run the veille launched, as the server now describes it.
 *
 * @param runUid The run's identifier, when one has been named.
 * @returns The run, or undefined while nothing has been asked for.
 */
export function useWatchRun(runUid: string | undefined) {
  return useQuery({
    queryKey: [HISTORY, runUid],
    queryFn: async () => (await read(`${HISTORY}/${runUid}`)) as RunDetail,
    enabled: runUid !== undefined,
  });
}

/**
 * The words of the check's button while it takes no press, for the surfaces that draw it.
 *
 * @returns The key of what it says: the ask is out, or its check goes; undefined when a press asks a check.
 */
export function useCheckBusy(): "screens.system.watchAsked" | "screens.system.watchRunning" | undefined {
  const asking = useFlights().has(WATCH_NOW);
  const launched = useLaunchedWatch();
  const { data: run, isError: unread } = useWatchRun(launched?.runUid);
  if (asking) return "screens.system.watchAsked";
  return stillGoes(launched, run, unread) ? "screens.system.watchRunning" : undefined;
}
