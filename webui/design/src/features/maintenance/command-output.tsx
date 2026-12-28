// What a command wrote, as its panel draws it: the errors it met, its own sentences, the log's warnings folded.
//
// THE SUMMARY IS THE ANSWER. « Indexer la médiathèque » writes one raw log line per folder it skips, in English,
// before its summary: the panel opened on them, and the summary waited at the bottom of a small scrolling box
// (rehearsal, 2026-12-27). THE LOG'S WARNINGS ARE KEPT, COUNTED ON THEIR FOLD: they say something went wrong, which
// the summary may not. Its debug and info lines are the program talking to itself, left to « Voir le passage ».
//
// AN ERROR IS NEVER FOLDED. A command can log one, carry on and end well, and the panel then offers « Lancer pour de
// vrai » under it: what failed is read before the button. The trial of a deleting command logs nothing under the
// error level at all (`personalscraper/logger.py`, `TRIAL_ENV`).
import type { ReactElement } from "react";
import i18next from "i18next";
import { Disclosure } from "../../ui/disclosure";
import { SurfaceError } from "../../ui/state-surfaces";
import { ruleNote, runLog } from "../../ui/variants";
import { splitOutput } from "../../lib/command-log";
import { ResultView } from "../../ui/result-view";
import { loggedErrors } from "./variants";

/**
 * One run's output: the errors it met, what the command says, then the log's warnings, folded.
 *
 * @param props.output The run's output tail, or null.
 * @param props.nothing What is said when the command wrote no text of its own and met no error.
 * @param props.data-part The text's part, for the rules that read it.
 * @returns The output.
 */
export function CommandOutput({ output, nothing, "data-part": part }: {
  output: string | null;
  nothing: string;
  "data-part": string;
}): ReactElement {
  const { written, errors, log } = splitOutput(output);
  return (
    <>
      {errors.length === 0 ? null : (
        <SurfaceError tone="danger" part="maintenance/logged-errors">
          <b>{i18next.t("panels.maintenance.outcome.loggedErrors", { count: errors.length })}</b>
          <pre className={loggedErrors()} data-part="maintenance/logged-error-lines" tabIndex={0}>{errors.join("\n")}</pre>
        </SurfaceError>
      )}
      {written !== null ? (
        <ResultView output={written} data-part={part} />
      ) : errors.length === 0 ? <p className={ruleNote()} data-part={part}>{nothing}</p> : null}
      {log.length === 0 ? null : (
        <Disclosure summary={i18next.t("panels.maintenance.outcome.rawLog", { count: log.length })} data-part="maintenance/raw-log">
          <pre className={runLog({ inPanel: true })} data-part="maintenance/raw-log-lines" tabIndex={0}>{log.join("\n")}</pre>
        </Disclosure>
      )}
    </>
  );
}
