// What a command's panel says once it was launched: the run it asked, in what state, and what it wrote.
//
// IT SAID NOTHING (row 536 D19). « Lancer » queued the command and the panel went on looking as it had: the
// outcome was in the history, on a screen nobody was sent to. The block follows the run the server NAMED when it
// accepted the ask, by its identifier, under the history's own key — so the stream's invalidation of the history
// reaches it, and no clock of this file's own decides when the words change.
//
// THE OUTPUT IS TEXT. The server stores it with no escape and no object repr; this block prints what the command
// wrote, and says so when it wrote nothing. The program's own log is parted from it by `command-output.tsx`.
// A COMMAND'S OWN SENTENCES (« 12 fichiers sans NFO ») are printed as they are; a result it returned as data is worded
// by `lib/command-result.ts`.
import { useEffect, type ReactElement } from "react";
import i18next from "i18next";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { isRequestFailure, read } from "../../lib/query-client";
import { runErrorInWords } from "../../lib/reasons";
import { panel } from "../../lib/shell-doors";
import { registerBlock, type PanelBlockMap } from "../../ui/panel/contract";
import { SurfaceError } from "../../ui/state-surfaces";
import { actionButton, ruleNote, sheetActions } from "../../ui/variants";
import type { components } from "../../contract/types";
import { CommandOutput } from "./command-output";
import { trialDrawnAbove, trialQuery } from "./trial";
import { outcomePlace, outcomeText } from "./variants";
import { LOCKS_ADDRESS, LOCKS_KEY, waitingWords } from "./waiting";

type RunDetail = components["schemas"]["RunDetail"];

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    commandOutcome: { action: string; writes?: boolean; underTrial?: boolean };
  }
}

/** The history, whose key the run is read under so its invalidation reaches it. */
const HISTORY = "/api/v1/pipeline/history";

/**
 * Where the interface keeps the run a command's last ask named.
 *
 * @param action The command's id.
 * @returns The query key.
 */
export const launchedRunQuery = (action: string) => ["maintenance/launched", action];

/**
 * Where the interface keeps that a command's real run was asked and not answered: from the tap, what the last run
 * left (« Terminée à blanc : rien n'a été modifié ») is no longer what stands.
 *
 * @param action The command's id.
 * @returns The query key.
 */
export const askingRealQuery = (action: string) => ["maintenance/asking-real", action];

/** The HTTP status a run nobody holds is answered with. */
const NOT_FOUND = 404;

/**
 * Why the run the ask named cannot be shown, when its read failed.
 *
 * `missing`: the server holds no such run (a request given up before a worker took it left none): the command
 * never ran. `unreadable`: the read itself failed, which says nothing of the command.
 */
export type ReadFailure = "missing" | "unreadable";

/**
 * Sorts a failed read of the launched run.
 *
 * @param error What the read threw.
 * @returns `missing` for the server's 404, `unreadable` for any other failure.
 */
export function failureOf(error: unknown): ReadFailure {
  return isRequestFailure(error) && error.status === NOT_FOUND ? "missing" : "unreadable";
}

/**
 * What the interface keeps of an ask the server accepted: its run, whether it was blank, and whether it is OVER —
 * settled, or unreadable. Until it is, the panel offers no run of the command (`panel-action.ts`).
 */
export type LaunchedRun = { uid: string; dry: boolean; over?: boolean };

/**
 * The words of a run's state.
 *
 * @param run The run, or undefined while it is not read yet.
 * @returns The `fr.json` key under `panels.maintenance.outcome`.
 */
function stateKey(run: RunDetail | undefined): string {
  if (run === undefined) return "asked";
  return run.outcome === "success" && run.dryRun ? "successDry" : (run.outcome ?? "running");
}

/**
 * Whether a run has ended.
 *
 * @param run The run, or undefined while it is not read.
 * @returns True once it neither waits nor runs.
 */
function ended(run: RunDetail | undefined): boolean {
  return run !== undefined && run.outcome != null && run.outcome !== "queued" && run.outcome !== "running";
}

/**
 * The block's drawing, from the run alone.
 *
 * ITS PLACE IS KEPT FROM THE OPENING, at one height whatever it says. The panel is anchored at the bottom of a phone:
 * an outcome added under the buttons moved them up, and « Lancer » came to stand where « Lancer à blanc » had just
 * been tapped (dev, 2026-12-26: a third tap at the same point ran the command for real).
 *
 * @param props.uid The run the last ask named, or null when none was asked.
 * @param props.run The run as the server describes it, once read.
 * @param props.failure Why the run could not be read, when its read failed.
 * @param props.waiting Why a queued run has not started, once known.
 * @param props.outputAbove Whether the run's output is already drawn above, as the open trial's.
 * @param props.asking Whether a real run is asked and not answered.
 * @returns The block; before an ask, where its outcome will stand.
 */
export function CommandOutcomeView(
  { uid, run, failure, waiting, outputAbove = false, asking = false }:
  {
    uid: string | null; run: RunDetail | undefined; failure?: ReadFailure | null; waiting?: string; outputAbove?: boolean;
    asking?: boolean;
  },
): ReactElement {
  const say = (key: string) => i18next.t(`panels.maintenance.outcome.${key}`);
  if (asking) {
    return (
      <div className={outcomePlace()} data-part="maintenance/outcome" data-state="asking" role="status">
        <p className={ruleNote()} data-part="maintenance/outcome-said">{say("askingReal")}</p>
      </div>
    );
  }
  if (uid === null) {
    return (
      <div className={outcomePlace()} data-part="maintenance/outcome" data-state="none">
        <p className={ruleNote()} data-part="maintenance/outcome-said">{say("none")}</p>
      </div>
    );
  }
  // A FAILED READ IS SAID, NEVER « ASKED » FOREVER: « asked » is the state before the run is read, and a read
  // that failed will not turn it into anything. A run the server does not hold has no screen to link, even one
  // read before as waiting or running: its request was settled without ever running. A read that failed for
  // any other reason keeps what was last read.
  if (failure === "missing" || (run === undefined && failure)) {
    return (
      <div className={outcomePlace()} data-part="maintenance/outcome" data-state={failure} role="status">
        <p className={ruleNote()} data-part="maintenance/outcome-said">{say(failure === "missing" ? "neverRan" : "unreadable")}</p>
        {failure === "missing" ? null : (
          <div className={sheetActions({ flush: true })} data-part="sheet/actions">
            <button className={actionButton({ kind: "panelAction", tone: "plain" })} data-part="sheet/action" data-run={uid}>
              {say("seeRun")}
            </button>
          </div>
        )}
      </div>
    );
  }
  // THE FAILURE IN THE READER'S WORDS; the engine's own text is on the run's page, folded.
  const error = run === undefined ? null : runErrorInWords(run);
  return (
    <div className={outcomePlace()} data-part="maintenance/outcome" data-state={run?.outcome ?? "asked"} role="status">
      <div className={outcomeText()} tabIndex={0}>
        <p className={ruleNote()} data-part="maintenance/outcome-said">
          {run?.outcome === "queued" && waiting !== undefined ? waiting : say(stateKey(run))}
        </p>
        {error !== null ? <SurfaceError tone="danger" part="maintenance/outcome-error">{error}</SurfaceError> : null}
        {/* ONE RUN'S OUTPUT IS DRAWN ONCE: the open trial's stands above, under « Lancer pour de vrai ». */}
        {!ended(run) || outputAbove ? null : (
          <CommandOutput output={run?.outputTail ?? null} nothing={say("wroteNothing")} data-part="maintenance/outcome-output" />
        )}
      </div>
      <div className={sheetActions({ flush: true })} data-part="sheet/actions">
        <button className={actionButton({ kind: "panelAction", tone: "plain" })} data-part="sheet/action" data-run={uid}>
          {say("seeRun")}
        </button>
      </div>
    </div>
  );
}

/**
 * The block: it observes the run the last ask named.
 *
 * @param props.block The command.
 * @returns The block.
 */
function CommandOutcomeBlock({ block }: { block: PanelBlockMap["commandOutcome"] }): ReactElement {
  const client = useQueryClient();
  const { data: launched } = useQuery({
    queryKey: launchedRunQuery(block.action),
    queryFn: async () => null as LaunchedRun | null,
    staleTime: Infinity,
  });
  const uid = launched?.uid ?? null;
  const { data: asking } = useQuery({
    queryKey: askingRealQuery(block.action),
    queryFn: async () => false,
    staleTime: Infinity,
  });
  const { data: run, isError, error } = useQuery({
    queryKey: [HISTORY, uid],
    queryFn: async () => (await read(`${HISTORY}/${uid}`)) as RunDetail,
    enabled: uid !== null,
  });
  // WHAT IT WAITS FOR, read only while it waits, under Système's own key: the queue's events refresh both.
  const { data: locks } = useQuery({
    queryKey: LOCKS_KEY,
    queryFn: async () => (await read(LOCKS_ADDRESS)) as components["schemas"]["Locks"],
    enabled: run?.outcome === "queued",
  });
  const waiting = run?.outcome === "queued" ? waitingWords(run, block.writes === true, locks) : undefined;
  // THE BUTTONS ARE GIVEN BACK WHEN THE RUN IS OVER: they are the descriptor's, drawn again from what is kept here.
  // A run that cannot be read is over too: a hold nobody can end would take the command away.
  const over = ended(run) || isError;
  useEffect(() => {
    if (!over || uid === null) return;
    const kept = client.getQueryData<LaunchedRun | null>(launchedRunQuery(block.action));
    if (!kept || kept.uid !== uid || kept.over) return;
    client.setQueryData(launchedRunQuery(block.action), { ...kept, over: true } satisfies LaunchedRun);
    // OUT OF REACT'S COMMIT, where the door's synchronous flush is refused.
    queueMicrotask(() => panel?.redraw());
  }, [over, uid, block.action, client]);
  // THE TRIAL THE PANEL HOLDS, read from the cache alone: the block above asks for it.
  const { data: trial } = useQuery({ ...trialQuery(block.action), enabled: false });
  const outputAbove = block.underTrial === true && trialDrawnAbove(trial, uid, Date.now());
  return (
    <CommandOutcomeView uid={uid} run={run} failure={isError ? failureOf(error) : null} waiting={waiting} outputAbove={outputAbove}
      asking={asking === true} />
  );
}

// KEYED BY THE COMMAND: another command's panel is another block, never this one's outcome.
registerBlock("commandOutcome", (block) => <CommandOutcomeBlock key={block.action} block={block} />);
