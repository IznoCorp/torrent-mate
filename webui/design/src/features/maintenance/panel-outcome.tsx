// What a command's panel says once it was launched: the run it asked, in what state, and what it wrote.
//
// IT SAID NOTHING (row 536 D19). « Lancer » queued the command and the panel went on looking as it had: the
// outcome was in the history, on a screen nobody was sent to. The block follows the run the server NAMED when it
// accepted the ask, by its identifier, under the history's own key — so the stream's invalidation of the history
// reaches it, and no clock of this file's own decides when the words change.
//
// THE OUTPUT IS TEXT. The server stores it with no escape and no object repr; this block prints what the command
// wrote, and says so when it wrote nothing. THE CLI'S OWN INFO LOG IS LEFT TO « VOIR LE PASSAGE »: a timestamped
// `[info]` line is the program talking to itself, and it buried the command's result under it (D19, dev audit 2).
// A COMMAND'S OWN READABLE RESULT (« 12 fichiers sans NFO ») is not here: each command writes its own lines, and a
// sentence per command is a follow-up, not this block.
import type { ReactElement } from "react";
import i18next from "i18next";
import { useQuery } from "@tanstack/react-query";
import { isRequestFailure, read } from "../../lib/query-client";
import { registerBlock, type PanelBlockMap } from "../../ui/panel/contract";
import { SurfaceError } from "../../ui/state-surfaces";
import { actionButton, ruleNote, runLog, sheetActions } from "../../ui/variants";
import type { components } from "../../contract/types";
import { trialDrawnAbove, trialQuery } from "./trial";

type RunDetail = components["schemas"]["RunDetail"];

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    commandOutcome: { action: string; underTrial?: boolean };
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

/** What the interface keeps of an ask the server accepted. */
export type LaunchedRun = { uid: string; dry: boolean };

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

/** A structured-log line of the debug or info level, as the CLI's console renderer writes it. */
const LOG_LINE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z? \[(?:debug|info)\s*\]/;

/**
 * What a command wrote, without the program's own info log.
 *
 * Warnings and errors stay: they say something went wrong, which the command's result may not.
 *
 * @param output The run's output tail, or null.
 * @returns The lines the command wrote, or null when nothing is left.
 */
export function writtenBy(output: string | null): string | null {
  if (output === null) return null;
  const kept = output.split("\n").filter((line) => !LOG_LINE.test(line)).join("\n").trim();
  return kept === "" ? null : kept;
}

/**
 * The block's drawing, from the run alone.
 *
 * @param props.uid The run the last ask named, or null when none was asked.
 * @param props.run The run as the server describes it, once read.
 * @param props.failure Why the run could not be read, when its read failed.
 * @param props.outputAbove Whether the run's output is already drawn above, as the open trial's.
 * @returns The block; nothing before an ask.
 */
export function CommandOutcomeView(
  { uid, run, failure, outputAbove = false }:
  { uid: string | null; run: RunDetail | undefined; failure?: ReadFailure | null; outputAbove?: boolean },
): ReactElement | null {
  if (uid === null) return null;
  const say = (key: string) => i18next.t(`panels.maintenance.outcome.${key}`);
  // A FAILED READ IS SAID, NEVER « ASKED » FOREVER: « asked » is the state before the run is read, and a read
  // that failed will not turn it into anything. A run the server does not hold has no screen to link.
  if (run === undefined && failure) {
    return (
      <div data-part="maintenance/outcome" data-state={failure}>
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
  const output = writtenBy(run?.outputTail ?? null);
  const settled = run !== undefined && run.outcome !== "queued" && run.outcome !== "running";
  return (
    <div data-part="maintenance/outcome" data-state={run?.outcome ?? "asked"}>
      <p className={ruleNote()} data-part="maintenance/outcome-said">{say(stateKey(run))}</p>
      {run?.error ? <SurfaceError tone="danger" part="maintenance/outcome-error">{run.error}</SurfaceError> : null}
      {/* ONE RUN'S OUTPUT IS DRAWN ONCE: the open trial's stands above, under « Lancer pour de vrai ». */}
      {!settled || outputAbove ? null : output ? (
        <pre className={runLog({ inPanel: true })} data-part="maintenance/outcome-output" tabIndex={0}>{output}</pre>
      ) : (
        <p className={ruleNote()} data-part="maintenance/outcome-output">{say("wroteNothing")}</p>
      )}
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
function CommandOutcomeBlock({ block }: { block: PanelBlockMap["commandOutcome"] }): ReactElement | null {
  const { data: launched } = useQuery({
    queryKey: launchedRunQuery(block.action),
    queryFn: async () => null as LaunchedRun | null,
    staleTime: Infinity,
  });
  const uid = launched?.uid ?? null;
  const { data: run, isError, error } = useQuery({
    queryKey: [HISTORY, uid],
    queryFn: async () => (await read(`${HISTORY}/${uid}`)) as RunDetail,
    enabled: uid !== null,
  });
  // THE TRIAL THE PANEL HOLDS, read from the cache alone: the block above asks for it.
  const { data: trial } = useQuery({ ...trialQuery(block.action), enabled: false });
  const outputAbove = block.underTrial === true && trialDrawnAbove(trial, uid, Date.now());
  return <CommandOutcomeView uid={uid} run={run} failure={isError ? failureOf(error) : null} outputAbove={outputAbove} />;
}

// KEYED BY THE COMMAND: another command's panel is another block, never this one's outcome.
registerBlock("commandOutcome", (block) => <CommandOutcomeBlock key={block.action} block={block} />);
