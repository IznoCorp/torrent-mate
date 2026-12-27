// What a command wrote, as its panel draws it: its own sentences first, the log's lines folded under them.
//
// THE SUMMARY IS THE ANSWER. « Indexer la médiathèque » writes one raw log line per folder it skips, in English,
// before its summary: the panel opened on them, and the summary waited at the bottom of a small scrolling box
// (rehearsal, 2026-12-27). THE LOG'S WARNINGS ARE KEPT, COUNTED ON THEIR FOLD: they say something went wrong, which
// the summary may not. Its debug and info lines are the program talking to itself, left to « Voir le passage ».
import type { ReactElement } from "react";
import i18next from "i18next";
import { Disclosure } from "../../ui/disclosure";
import { ruleNote, runLog } from "../../ui/variants";
import { resultInWords } from "./command-result";

/** A structured-log line as the CLI's console renderer writes it, its timestamp drawn or not; its level is captured. */
const LOG_LINE = /^(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\s+)?\[(debug|info|warning|error|critical|exception)\s*\]\s/;

/** The levels nobody reads in a panel. */
const QUIET = new Set(["debug", "info"]);

/** What a run's output holds: the command's own text, null when it wrote none, and the log's warnings and errors. */
export type SplitOutput = { written: string | null; log: string[] };

/**
 * Parts what the command wrote from the program's log.
 *
 * @param output The run's output tail, or null.
 * @returns Both parts, each in the order written.
 */
export function splitOutput(output: string | null): SplitOutput {
  const written: string[] = [];
  const log: string[] = [];
  for (const line of (output ?? "").split("\n")) {
    const level = LOG_LINE.exec(line)?.[1];
    if (level === undefined) written.push(line);
    else if (!QUIET.has(level)) log.push(line.trim());
  }
  const text = written.join("\n").trim();
  return { written: text === "" ? null : text, log };
}

/**
 * One run's output: what the command says, then the log's warnings, folded.
 *
 * @param props.output The run's output tail, or null.
 * @param props.nothing What is said when the command wrote no text of its own.
 * @param props.data-part The text's part, for the rules that read it.
 * @returns The output.
 */
export function CommandOutput({ output, nothing, "data-part": part }: {
  output: string | null;
  nothing: string;
  "data-part": string;
}): ReactElement {
  const { written, log } = splitOutput(output);
  return (
    <>
      {written === null ? <p className={ruleNote()} data-part={part}>{nothing}</p> : (
        <pre className={runLog({ inPanel: true })} data-part={part} tabIndex={0}>{resultInWords(written)}</pre>
      )}
      {log.length === 0 ? null : (
        <Disclosure summary={i18next.t("panels.maintenance.outcome.rawLog", { count: log.length })} data-part="maintenance/raw-log">
          <pre className={runLog({ inPanel: true })} data-part="maintenance/raw-log-lines" tabIndex={0}>{log.join("\n")}</pre>
        </Disclosure>
      )}
    </>
  );
}
