// What a command wrote, its own text parted from the program's log: its panel and its run's page both read it.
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
