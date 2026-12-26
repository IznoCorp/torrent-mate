// A maintenance command's result, in the reader's words.
//
// Many commands end on one JSON line, and the panel printed it as it came: « {"dry_run": true, "older_than_days": 30,
// "rows_to_delete": 0} » (played on dev, 2026-12-26). Each field is worded by its key; `test_command_result_words.py`
// holds the words to what the commands print. What has no words is never printed raw: a sentence says where it is,
// the run's page, which keeps the output whole.
import i18next from "i18next";

/** The fields the panel says otherwise: the outcome's own sentence, or the run's page. */
const SAID_ELSEWHERE = new Set(["dry_run", "apply", "status", "mode", "scan_run_id", "rebuild", "no_enqueue"]);

/** Where the words live. */
const WORDS = "panels.maintenance.result";

type Named = Record<string, unknown>;

/** What a result says: its lines, and whether some of it had no words. */
type Told = { lines: string[]; untold: boolean };

/**
 * Whether a value is a JSON object.
 *
 * @param value The value.
 * @returns True for an object, never for a list or null.
 */
const isObject = (value: unknown): value is Named => typeof value === "object" && value !== null && !Array.isArray(value);

/**
 * One fact, as « label : value ».
 *
 * @param label Its label.
 * @param value Its value.
 * @returns The line.
 */
const fact = (label: string, value: string | number): string => i18next.t(`${WORDS}.fact`, { label, value });

/**
 * A line that belongs to the fact above it.
 *
 * @param line Its words.
 * @returns The line, set in.
 */
const under = (line: string): string => `  · ${line}`;

/**
 * The name a person knows an entry of a list by.
 *
 * @param entry The entry.
 * @returns A title, a folder's name, a disk or a provider's id; null when it only holds internal numbers.
 */
function nameOf(entry: unknown): string | null {
  if (typeof entry === "string") return entry;
  if (!isObject(entry)) return null;
  if (typeof entry.provider === "string") return `${entry.provider} ${String(entry.provider_id)}`;
  const name = entry.title ?? entry.disk;
  if (typeof name === "string") return name;
  const folder = entry.dispatch_path ?? entry.folder;
  return typeof folder === "string" ? (folder.split("/").filter(Boolean).pop() ?? null) : null;
}

/**
 * The words a field's key is said in.
 *
 * SOME COMMANDS PRINT ONE KEY FOR A TRIAL AND FOR A REAL RUN: a trial's count is what would change, never what did.
 *
 * @param key Its name in the command's output.
 * @param trial Whether the run was a trial, which changes nothing.
 * @returns Its label.
 */
const labelOf = (key: string, trial: boolean): string =>
  i18next.t(trial && i18next.exists(`${WORDS}.trial.${key}`) ? `${WORDS}.trial.${key}` : `${WORDS}.fields.${key}`);

/**
 * Says one field of a result.
 *
 * @param key Its name in the command's output.
 * @param value Its value.
 * @param trial Whether the run was a trial, which changes nothing.
 * @returns Its lines, none when nothing is owed.
 */
function told(key: string, value: unknown, trial: boolean): Told {
  if (SAID_ELSEWHERE.has(key) || value === null || value === false) return { lines: [], untold: false };
  if (!i18next.exists(`${WORDS}.fields.${key}`)) return { lines: [], untold: true };
  const label = labelOf(key, trial);
  // A FLAG IS A SENTENCE, said when it is true.
  if (value === true) return { lines: [label], untold: false };
  if (typeof value === "number" || typeof value === "string") return { lines: [fact(label, value)], untold: false };
  if (Array.isArray(value)) {
    if (key === "errors" && value.length === 0) return { lines: [], untold: false };
    const names = value.map(nameOf).filter((name) => name !== null);
    return { lines: [fact(label, value.length), ...names.map(under)], untold: false };
  }
  // COUNTS BY REASON: the sum, then the reasons that hold something.
  const counts = Object.entries(value as Named).filter((entry): entry is [string, number] => typeof entry[1] === "number" && entry[1] > 0);
  const worded = counts.filter(([reason]) => i18next.exists(`${WORDS}.reasons.${reason}`));
  return {
    lines: [
      fact(label, counts.reduce((sum, [, count]) => sum + count, 0)),
      ...worded.map(([reason, count]) => under(fact(i18next.t(`${WORDS}.reasons.${reason}`), count))),
    ],
    untold: worded.length < counts.length,
  };
}

/**
 * Says one result.
 *
 * @param result The JSON object a command printed.
 * @returns Its lines; the sober sentence alone when no field has words.
 */
function resultLines(result: Named): string[] {
  const trial = result.dry_run === true || result.apply === false;
  const fields = Object.entries(result).map(([key, value]) => told(key, value, trial));
  const lines = fields.flatMap((field) => field.lines);
  if (lines.length === 0) return [i18next.t(`${WORDS}.untold`)];
  return fields.some((field) => field.untold) ? [...lines, i18next.t(`${WORDS}.more`)] : lines;
}

/**
 * The object one line holds.
 *
 * @param line The line.
 * @returns The object, or null when it is not JSON.
 */
function parsed(line: string): Named | null {
  try {
    const value: unknown = JSON.parse(line);
    return isObject(value) ? value : null;
  } catch {
    return null;
  }
}

/** A line that opens a representation, or the tail of one the output's cap cut at its head. */
const REPRESENTATION = /^\s*[{[](?:["'{}\]]|\s*$)|"\w+": .*[}\]]\s*$/;

/**
 * How many brackets a line leaves open.
 *
 * @param line The line.
 * @returns The count, negative when it closes more than it opens.
 */
const opened = (line: string): number => (line.match(/[{[]/g)?.length ?? 0) - (line.match(/[}\]]/g)?.length ?? 0);

/**
 * A command's output, its results in words and its own sentences as they are.
 *
 * A LINE OPENING ON A BRACE THAT IS NO JSON is a representation of the program's (a run of before this wording, or a
 * payload cut by the output's cap): from there to the line that closes it, the sober sentence stands for it.
 *
 * @param output What the command wrote.
 * @returns The text a person reads.
 */
export function resultInWords(output: string): string {
  const kept: string[] = [];
  const lines = output.split("\n");
  for (let at = 0; at < lines.length; at += 1) {
    const line = lines[at];
    if (!REPRESENTATION.test(line)) {
      kept.push(line);
      continue;
    }
    const result = parsed(line);
    if (result !== null) {
      kept.push(...resultLines(result));
      continue;
    }
    for (let open = opened(line); open > 0 && at < lines.length - 1; open += opened(lines[at])) at += 1;
    kept.push(i18next.t(`${WORDS}.untold`));
  }
  return kept.join("\n");
}
