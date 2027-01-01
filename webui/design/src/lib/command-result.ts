// A maintenance command's result, in the reader's words.
//
// Many commands end on one JSON line, and the panel printed it as it came: « {"dry_run": true, "older_than_days": 30,
// "rows_to_delete": 0} » (played on dev, 2026-12-26). Each field is worded by its key; `test_command_result_words.py`
// holds the words to what the commands print. What has no words is never printed raw: a sentence says where it is,
// the run's page, which keeps the output whole.
//
// THE THINGS THEMSELVES, NOT ONLY THEIR COUNT. « 25 recommandations » and a file's path on the server told nothing of
// what to improve (dev, 2026-12-27): a list is read entry by entry, each with what is said of it. What is long is
// bounded where it is drawn (`ui/result-view.tsx`), never here.
import i18next from "i18next";
import { sizeOf } from "./byte-size";
import { momentOf } from "./clock";

/** The fields the panel says otherwise: the outcome's own sentence, or the run's page. */
const SAID_ELSEWHERE = new Set(["dry_run", "apply", "status", "mode", "scan_run_id", "rebuild", "no_enqueue"]);

/** Where the words live. */
const WORDS = "panels.maintenance.result";

type Named = Record<string, unknown>;

/** One thing a list holds: what it is known by, and what the command says of it. */
export type ResultEntry = { name: string; notes: string[] };

/** What a result reads as: the command's own lines, or one fact and the things it counts. */
export type ResultBlock =
  | { kind: "text"; lines: string[] }
  | { kind: "fact"; text: string; entries: ResultEntry[] };

/** What one field says, and whether some of it had no words. */
type Told = { blocks: ResultBlock[]; untold: boolean };

const NOTHING: Told = { blocks: [], untold: false };
const UNTOLD: Told = { blocks: [], untold: true };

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
 * A fact's block.
 *
 * @param text Its line.
 * @param entries What it counts.
 * @returns The block.
 */
const factBlock = (text: string, entries: ResultEntry[] = []): ResultBlock => ({ kind: "fact", text, entries });

/** The words of an entry's own facts. */
const said = (key: string, params: Record<string, unknown> = {}): string => i18next.t(`${WORDS}.entry.${key}`, params);

/** An entry that is a value and how many hold it: the key it is carried under, and where its words are. */
const COUNTED: Readonly<Record<string, (value: string) => string | null>> = {
  category: (value) => worded(`reasons.category.${value}`),
  failed_check: (value) => worded(`checks.${value}`),
  hygiene: (value) => worded(`${WORDS}.reasons.${value}`),
  codec: (value) => value.toUpperCase() || i18next.t("states.unknown"),
  audio: (value) => value.toUpperCase(),
};

/**
 * The words of a key, when it has some.
 *
 * @param key The `fr.json` key.
 * @returns Its words, or null.
 */
function worded(key: string): string | null {
  return i18next.exists(key) ? i18next.t(key) : null;
}

/**
 * The checks a medium fails, in words; one nobody worded is left out, never named by its code.
 *
 * @param checks Their codes.
 * @returns The words, joined.
 */
const checksInWords = (checks: unknown): string =>
  (Array.isArray(checks) ? checks : []).map((one) => worded(`checks.${String(one)}`)).filter((one) => one !== null).join(", ");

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
  if (typeof name === "string") return typeof entry.year === "number" ? `${name} (${entry.year})` : name;
  const folder = entry.dispatch_path ?? entry.folder;
  return typeof folder === "string" ? (folder.split("/").filter(Boolean).pop() ?? null) : null;
}

/**
 * One of a command's own sentences. A SIZE IS NEVER WORDED BY THE SERVER: a sentence holding one comes with its exact
 * bytes, and `%size%` stands where the interface's formatter writes them.
 *
 * @param note The sentence, or the sentence and its bytes.
 * @returns The line, none for anything else.
 */
function lineOf(note: unknown): string[] {
  if (typeof note === "string") return [note];
  if (!isObject(note) || typeof note.text !== "string" || typeof note.size_bytes !== "number") return [];
  return [note.text.replace("%size%", sizeOf(note.size_bytes))];
}

/**
 * What a correction did to a medium's folder, or would do.
 *
 * @param entry The medium, with the empty folders taken out and the names changed.
 * @param trial Whether the run was a trial, which changes nothing.
 * @returns One line for each.
 */
function correctionsOf(entry: Named, trial: boolean): string[] {
  const tense = trial ? "would" : "did";
  const removed = Array.isArray(entry.removed) ? entry.removed : [];
  const renamed = Array.isArray(entry.renamed) ? entry.renamed : [];
  return [
    ...removed.map((name) => said(`${tense}Remove`, { name })),
    ...renamed.filter(isObject).map(({ from, to }) => said(`${tense}Rename`, { from, to })),
  ];
}

/**
 * What a list's entry says of the thing it names.
 *
 * @param entry The entry.
 * @param trial Whether the run was a trial, which changes nothing.
 * @returns Its lines, none for a bare name.
 */
function notesOf(entry: unknown, trial: boolean): string[] {
  if (!isObject(entry)) return [];
  const notes: string[] = [];
  const size = typeof entry.size_bytes === "number" ? sizeOf(entry.size_bytes) : null;
  if (typeof entry.items === "number" && size !== null) notes.push(said("diskSpace", { count: entry.items, size }));
  else {
    const facts = [size, typeof entry.priority === "string" ? said(`priority.${entry.priority}`) : null];
    const line = facts.filter((one) => one !== null).join(", ");
    if (line !== "") notes.push(line);
  }
  if (typeof entry.free_bytes === "number") notes.push(said("free", { size: sizeOf(entry.free_bytes) }));
  if (typeof entry.mounted === "boolean") {
    const seen = typeof entry.seen_at === "number" ? said("seen", { moment: momentOf(entry.seen_at) }) : said("neverSeen");
    notes.push(`${said(entry.mounted ? "mounted" : "unmounted")}, ${seen}`);
  }
  if (typeof entry.season === "number") {
    notes.push(said("seasonCount", { season: entry.season, before: entry.old_count, after: entry.actual_count }));
  }
  if (typeof entry.passes_left === "number") notes.push(said("passesLeft", { count: entry.passes_left }));
  const failing = checksInWords(entry.checks);
  if (failing !== "") notes.push(said("failing", { checks: failing }));
  const toImprove = checksInWords(entry.to_improve);
  if (toImprove !== "") notes.push(said("toImprove", { checks: toImprove }));
  notes.push(...correctionsOf(entry, trial));
  if (Array.isArray(entry.notes)) notes.push(...entry.notes.flatMap(lineOf));
  return notes;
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
 * What a check found. WHAT IT COULD NOT READ IS SAID AS SUCH, never as a count of zero, and a disk away by its name.
 *
 * @param check The check, its count, the disks and how many files it could not read, and whether it could read nothing.
 * @returns Its lines.
 */
function foundBy(check: Named): string[] {
  if (check.unread === true) return [said("checkUnread")];
  const disks = Array.isArray(check.disks) ? check.disks : [];
  const count = Number(check.count ?? 0);
  const filesUnread = Number(check.filesUnread ?? 0);
  return [
    ...(count > 0 || (disks.length === 0 && filesUnread === 0) ? [i18next.t(`${WORDS}.check.${String(check.check)}.found`, { count })] : []),
    ...(filesUnread > 0 ? [said("filesUnread", { count: filesUnread })] : []),
    ...(disks.length > 0 ? [said("disksAway", { count: disks.length, disks: disks.join(", ") })] : []),
  ];
}

/**
 * The diagnosis' checks: what is to be looked at first and in full, then what is in order.
 *
 * @param checks The checks, each a name, a status and what it counted.
 * @returns The blocks.
 */
function checksTold(checks: unknown[]): Told {
  const known = checks.filter(isObject).filter((one) => i18next.exists(`${WORDS}.check.${String(one.check)}.name`));
  const name = (one: Named) => i18next.t(`${WORDS}.check.${String(one.check)}.name`);
  const block = (key: string, held: Named[], noted: boolean): ResultBlock[] => held.length === 0 ? [] : [factBlock(
    fact(i18next.t(`${WORDS}.fields.${key}`), held.length),
    held.map((one) => ({
      name: name(one),
      notes: noted ? foundBy(one) : [],
    })),
  )];
  return {
    blocks: [
      ...block("checks_problems", known.filter((one) => one.status === "warn" || one.status === "fail"), true),
      ...block("checks_ok", known.filter((one) => one.status === "ok"), false),
      ...block("checks_skipped", known.filter((one) => one.status === "skip"), false),
    ],
    untold: known.length < checks.length,
  };
}

/**
 * A list's entries that are a value and its count, each on one line.
 *
 * @param entries The list.
 * @returns The entries, or null when the list holds something else.
 */
function countedEntries(entries: unknown[]): { entries: ResultEntry[]; untold: boolean } | null {
  const first = entries[0];
  const key = isObject(first) ? Object.keys(first).find((one) => Object.hasOwn(COUNTED, one)) : undefined;
  if (key === undefined || !isObject(first) || typeof first.files !== "number") return null;
  const lines = entries.filter(isObject).map((one) => ({ value: COUNTED[key](String(one[key])), count: Number(one.files) }));
  const known = lines.filter((one): one is { value: string; count: number } => one.value !== null);
  return { entries: known.map((one) => ({ name: fact(one.value, one.count), notes: [] })), untold: known.length < lines.length };
}

/**
 * Says one field of a result.
 *
 * @param key Its name in the command's output.
 * @param value Its value.
 * @param trial Whether the run was a trial, which changes nothing.
 * @returns What it says, nothing when nothing is owed.
 */
function told(key: string, value: unknown, trial: boolean): Told {
  if (SAID_ELSEWHERE.has(key) || value === null || value === false) return NOTHING;
  if (key === "checks" && Array.isArray(value)) return checksTold(value);
  if (!i18next.exists(`${WORDS}.fields.${key}`)) return UNTOLD;
  const label = labelOf(key, trial);
  const alone = (text: string): Told => ({ blocks: [factBlock(text)], untold: false });
  // A FLAG IS A SENTENCE, said when it is true.
  if (value === true) return alone(label);
  if (typeof value === "number" && key.endsWith("_bytes")) return alone(fact(label, sizeOf(value)));
  // A MOMENT IS IN THE READER'S ZONE: the server sends the instant, never its own clock's words.
  if (typeof value === "number" && key.endsWith("_at")) return alone(fact(label, momentOf(value)));
  if (typeof value === "number" || typeof value === "string") return alone(fact(label, value));
  if (Array.isArray(value)) {
    if (key === "errors" && value.length === 0) return NOTHING;
    const counted = countedEntries(value);
    if (counted !== null) return { blocks: [factBlock(label, counted.entries)], untold: counted.untold };
    return { blocks: [factBlock(fact(label, value.length), entriesOf(value, trial))], untold: false };
  }
  const held = value as Named;
  // A COUNT AND ITS FIRST THINGS: the command names the first of many, and the count says them all.
  if (typeof held.count === "number" && Array.isArray(held.first)) {
    if (held.count === 0) return alone(fact(label, 0));
    const entries = entriesOf(held.first, trial);
    const others = held.count - entries.length;
    if (others > 0) entries.push({ name: said("others", { count: others }), notes: [] });
    return { blocks: [factBlock(fact(label, held.count), entries)], untold: false };
  }
  // COUNTS BY REASON: the sum, then the reasons that hold something.
  const counts = Object.entries(held).filter((entry): entry is [string, number] => typeof entry[1] === "number" && entry[1] > 0);
  const known = counts.filter(([reason]) => i18next.exists(`${WORDS}.reasons.${reason}`));
  return {
    blocks: [factBlock(
      fact(label, counts.reduce((sum, [, count]) => sum + count, 0)),
      known.map(([reason, count]) => ({ name: fact(i18next.t(`${WORDS}.reasons.${reason}`), count), notes: [] })),
    )],
    untold: known.length < counts.length,
  };
}

/**
 * The entries of a list a person can recognise.
 *
 * @param list The list.
 * @param trial Whether the run was a trial, which changes nothing.
 * @returns One entry per thing that has a name.
 */
function entriesOf(list: unknown[], trial: boolean): ResultEntry[] {
  return list.flatMap((one) => {
    const name = nameOf(one);
    return name === null ? [] : [{ name, notes: notesOf(one, trial) }];
  });
}

/**
 * The sentence standing for what has no words, saying where the raw output is.
 *
 * @param onPage Whether it is read on the run's page, which holds the raw output itself.
 * @returns Its block.
 */
const untoldBlock = (onPage: boolean): ResultBlock => factBlock(i18next.t(`${WORDS}.${onPage ? "untoldHere" : "untold"}`));

/**
 * Says one result.
 *
 * @param result The JSON object a command printed.
 * @param onPage Whether it is read on the run's page, which holds the raw output itself.
 * @returns Its blocks; the sober sentence alone when no field has words.
 */
function blocksOf(result: Named, onPage: boolean): ResultBlock[] {
  const trial = result.dry_run === true || result.apply === false;
  const fields = Object.entries(result).map(([key, value]) => told(key, value, trial));
  const blocks = fields.flatMap((field) => field.blocks);
  if (blocks.length === 0) return [untoldBlock(onPage)];
  return fields.some((field) => field.untold)
    ? [...blocks, factBlock(i18next.t(`${WORDS}.${onPage ? "moreHere" : "more"}`))] : blocks;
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
 * @param onPage Whether it is read on the run's page, which holds the raw output itself.
 * @returns What a person reads, in the order written.
 */
export function resultBlocks(output: string, onPage = false): ResultBlock[] {
  const blocks: ResultBlock[] = [];
  const lines = output.split("\n");
  for (let at = 0; at < lines.length; at += 1) {
    const line = lines[at];
    if (!REPRESENTATION.test(line)) {
      const last = blocks.at(-1);
      if (last?.kind === "text") last.lines.push(line);
      else blocks.push({ kind: "text", lines: [line] });
      continue;
    }
    const result = parsed(line);
    if (result !== null) {
      blocks.push(...blocksOf(result, onPage));
      continue;
    }
    for (let open = opened(line); open > 0 && at < lines.length - 1; open += opened(lines[at])) at += 1;
    blocks.push(untoldBlock(onPage));
  }
  return blocks;
}

/**
 * The same, as plain text: one line per fact, what it counts set in under it.
 *
 * @param output What the command wrote.
 * @returns The text.
 */
export function resultInWords(output: string): string {
  return resultBlocks(output).flatMap((block) => block.kind === "text" ? block.lines : [
    block.text,
    ...block.entries.flatMap((entry) => [`  · ${entry.name}`, ...entry.notes.map((note) => `    ${note}`)]),
  ]).join("\n");
}
