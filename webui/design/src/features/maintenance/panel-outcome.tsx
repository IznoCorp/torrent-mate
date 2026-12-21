// What a command's panel says once it was launched: the run it asked, in what state, and what it wrote.
//
// IT SAID NOTHING (row 536 D19). « Lancer » queued the command and the panel went on looking as it had: the
// outcome was in the history, on a screen nobody was sent to. The block follows the run the server NAMED when it
// accepted the ask, by its identifier, under the history's own key — so the stream's invalidation of the history
// reaches it, and no clock of this file's own decides when the words change.
//
// THE OUTPUT IS TEXT. The server stores it with no escape and no object repr; this block prints it as it is, and
// says so when the command wrote nothing. A COMMAND'S OWN READABLE RESULT (« 12 fichiers sans NFO ») is not here:
// each command writes its own log, and a sentence per command is a follow-up, not this block.
import type { ReactElement } from "react";
import i18next from "i18next";
import { useQuery } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import { registerBlock, type PanelBlockMap } from "../../ui/panel/contract";
import { SurfaceError } from "../../ui/state-surfaces";
import { actionButton, ruleNote, runLog, sheetActions } from "../../ui/variants";
import type { components } from "../../contract/types";

type RunDetail = components["schemas"]["RunDetail"];

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    commandOutcome: { action: string };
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

/**
 * The block's drawing, from the run alone.
 *
 * @param props.uid The run the last ask named, or null when none was asked.
 * @param props.run The run as the server describes it, once read.
 * @returns The block; nothing before an ask.
 */
export function CommandOutcomeView({ uid, run }: { uid: string | null; run: RunDetail | undefined }): ReactElement | null {
  if (uid === null) return null;
  const say = (key: string) => i18next.t(`panels.maintenance.outcome.${key}`);
  const output = run?.outputTail ?? null;
  const settled = run !== undefined && run.outcome !== "queued" && run.outcome !== "running";
  return (
    <div data-part="maintenance/outcome" data-state={run?.outcome ?? "asked"}>
      <p className={ruleNote()} data-part="maintenance/outcome-said">{say(stateKey(run))}</p>
      {run?.error ? <SurfaceError tone="danger" part="maintenance/outcome-error">{run.error}</SurfaceError> : null}
      {!settled ? null : output ? (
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
  const { data: run } = useQuery({
    queryKey: [HISTORY, uid],
    queryFn: async () => (await read(`${HISTORY}/${uid}`)) as RunDetail,
    enabled: uid !== null,
  });
  return <CommandOutcomeView uid={uid} run={run} />;
}

// KEYED BY THE COMMAND: another command's panel is another block, never this one's outcome.
registerBlock("commandOutcome", (block) => <CommandOutcomeBlock key={block.action} block={block} />);
