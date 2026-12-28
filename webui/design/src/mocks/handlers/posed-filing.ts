// A copy onto a disk under way, posed for the harness.
//
// THE BACKEND SERVES IT SO. The dispatch reads its own copy and keeps where it stands
// (`personalscraper/dispatch/filing_progress.py`); the queue's ladder carries it on « rangé » while that rung runs,
// the run that makes the copy on its own line and page. The seeds are a snapshot in which nothing is being copied,
// so an INVENTED film, and an invented run, are laid here.
import { acquisitionKey } from "../../lib/arrival-slots.ts";
import type { HeldCard } from "../held-card.ts";
import { mockState } from "../state.ts";
import type { components } from "../../contract/types";

type Filing = components["schemas"]["FilingProgress"];
type RunDetail = components["schemas"]["RunDetail"];

/** The copies posed, by the acquisition's key, per state of the layer — renewed by a reset. */
const posed = new WeakMap<object, Map<string, Filing>>();

// Where the card stands: every rung before « rangé » passed, that one running (the seed's five positions).
const SHELVING = [1, 1, 1, 1, "now"];
// The passage a run of the pipeline is. A run records a step once it ENDED: while it copies, its steps are the ones
// before the dispatch.
const PIPELINE = "pipeline";
const RUNNING = "running";
const PASSED = "success";
const BEFORE_THE_DISPATCH = ["ingest", "sort", "clean", "scrape", "cleanup", "enforce", "verify", "trailers"];

/**
 * Poses a film being copied onto its disk, until the layer is next reset.
 *
 * @param title The invented film's title.
 * @param filing What the server serves of the copy.
 */
export function poseFiling(title: string, filing: Filing): void {
  const owner = mockState();
  const card = {
    title, acquisitionId: `wanted-${title.toLowerCase().replace(/\W+/g, "-")}`, secondaryLine: "2024 · 1080p", kind: "movie", strip: SHELVING, ids: null, poster: null,
  } as unknown as HeldCard;
  owner.inFlight = [card, ...owner.inFlight.filter((one) => one.title !== title)];
  const held = posed.get(owner) ?? new Map<string, Filing>();
  held.set(acquisitionKey(card), filing);
  posed.set(owner, held);
}

/**
 * The copy posed for an acquisition.
 *
 * @param subject The acquisition, by key.
 * @returns The copy, or undefined when none of it is posed.
 */
export function filingOf(subject: string): Filing | undefined {
  return posed.get(mockState())?.get(subject);
}

/**
 * Poses a pipeline run that is copying a medium, the newest of the history, until the layer is next reset.
 *
 * @param runUid The invented run's identifier.
 * @param startedAt When it started, ISO 8601.
 * @param filing What the server serves of the copy.
 */
export function poseRunFiling(runUid: string, startedAt: string, filing: Filing): void {
  const owner = mockState();
  const run: RunDetail = {
    runUid, trigger: "web", dryRun: false, startedAt, endedAt: null, outcome: RUNNING, durationS: null,
    kind: PIPELINE, command: null, steps: BEFORE_THE_DISPATCH.map((name) => ({ name, status: PASSED, successCount: 12 })),
    error: null,
    optionsJson: null, outputTail: null, subject: null, filing,
  };
  owner.pipelineRuns = [run, ...owner.pipelineRuns.filter((one) => one.runUid !== runUid)];
}
