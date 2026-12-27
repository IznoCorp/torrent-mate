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
import { resultInWords } from "./command-result";
import { loggedErrors } from "./variants";

/** A structured-log line as the CLI's console renderer writes it, its timestamp drawn or not; its level is captured. */
const LOG_LINE = /^(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\s+)?\[(debug|info|warning|error|critical|exception)\s*\]\s/;

/** The levels nobody reads in a panel. */
const QUIET = new Set(["debug", "info"]);

/** The levels that say something failed. */
const FAILED = new Set(["error", "critical", "exception"]);

/** The title of the box an exception's traceback is drawn in, whatever its rules are drawn with. */
const TRACEBACK = /^\W+ Traceback \(most recent call last\) \W+$/;

/** What a traceback goes on with after a blank line: the exception it led to, or one of a group's. */
const CAUSE = /^(?:The above exception was the direct cause|During handling of the above exception)/;
const SUB_EXCEPTION = /^\W+ Sub-exception #\d+ \W+$/;

/** A line of a traceback's box: its rules, and what stands between them. */
const BOXED = /^[╭│╰+|]/;

/** What a run's output holds. */
export type SplitOutput = {
  /** The command's own text, null when it wrote none. */
  written: string | null;
  /** The errors it logged, one entry each: what failed and the exception's name, without the traceback. */
  errors: string[];
  /** The warnings it logged, one entry each, with their traceback. */
  log: string[];
};

/**
 * Where the traceback of a log line ends.
 *
 * THE LOGGER CLOSES EACH EXCEPTION WITH A BLANK LINE: past the last one the text is the command's.
 *
 * @param lines The output's lines.
 * @param from The line after the log line.
 * @returns The first line that is not the traceback's: `from` itself when the log line has none.
 */
function tracebackEnd(lines: readonly string[], from: number): number {
  if (!TRACEBACK.test(lines[from] ?? "")) return from;
  const pastBlanks = (at: number) => {
    let next = at;
    while (next < lines.length && lines[next].trim() === "") next += 1;
    return next;
  };
  let end = from;
  for (;;) {
    while (end < lines.length && lines[end].trim() !== "") end += 1;
    const next = pastBlanks(end);
    const line = lines[next] ?? "";
    if (CAUSE.test(line)) end = pastBlanks(next + 1);
    else if (SUB_EXCEPTION.test(line)) end = next;
    else return end;
  }
}

/**
 * Parts what the command wrote from the program's log.
 *
 * @param output The run's output tail, or null.
 * @returns The parts, each in the order written.
 */
export function splitOutput(output: string | null): SplitOutput {
  const lines = (output ?? "").split("\n");
  const written: string[] = [];
  const errors: string[] = [];
  const log: string[] = [];
  let at = 0;
  while (at < lines.length) {
    const line = lines[at];
    at += 1;
    const heading = LOG_LINE.exec(line);
    if (heading === null) {
      written.push(line);
      continue;
    }
    const end = tracebackEnd(lines, at);
    const trace = lines.slice(at, end);
    at = end;
    if (FAILED.has(heading[1])) {
      const named = trace.filter((one) => one.trim() !== "" && !BOXED.test(one));
      errors.push([line.slice(heading[0].length).trim(), ...named].join("\n"));
    } else if (!QUIET.has(heading[1])) {
      log.push([line.trim(), ...trace].join("\n"));
    }
  }
  const text = written.join("\n").trim();
  return { written: text === "" ? null : text, errors, log };
}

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
        <pre className={runLog({ inPanel: true })} data-part={part} tabIndex={0}>{resultInWords(written)}</pre>
      ) : errors.length === 0 ? <p className={ruleNote()} data-part={part}>{nothing}</p> : null}
      {log.length === 0 ? null : (
        <Disclosure summary={i18next.t("panels.maintenance.outcome.rawLog", { count: log.length })} data-part="maintenance/raw-log">
          <pre className={runLog({ inPanel: true })} data-part="maintenance/raw-log-lines" tabIndex={0}>{log.join("\n")}</pre>
        </Disclosure>
      )}
    </>
  );
}
