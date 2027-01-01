// Maintenance's words and lines, composed from ids and facts.
//
// THE WIRE CARRIES NO WORD (K8-G3, G4): an action is an id the interface titles
// and describes in both languages, a journal row is what was done, to what, by
// what and when.
import i18next from "i18next";

import { dayStampOf } from "../../lib/clock";
import type { FactRow } from "../../ui/fact-rows";
import type { DeletionJournal } from "./types";

/**
 * An action's title and description.
 *
 * @param id The action.
 * @returns Both; the id itself as the title of an action the interface has no
 *     word for, so a row is never blank.
 */
export function actionWords(id: string): { title: string; description: string } {
  const key = `screens.maintenance.actions.${id}`;
  return {
    title: i18next.t(`${key}.title`, { defaultValue: id }),
    description: i18next.t(`${key}.description`, { defaultValue: "" }),
  };
}

/** The path of a row deleted from the index, which names no folder. */
const INDEX_PATH = "index:";

/**
 * What a command's row says under its title.
 *
 * @param action The command's id, and whether it may be long.
 * @returns Its description, and the « may be long » mark with no full stop before it.
 */
export function actionLine(action: { id: string; long: boolean }): string {
  const { description } = actionWords(action.id);
  return action.long
    ? description.replace(/\.$/, "") + i18next.t("screens.maintenance.mayBeLong")
    : description;
}

// A file written beside a medium's video: its sheet, its artwork, its subtitles.
const SIDECAR_FILE = /\.(nfo|jpe?g|png|webp|tbn|srt|ass|ssa|sub|idx|xml)$/i;

// A folder below a medium's own: a season's, by either language's word for it, or its trailers'.
const BELOW_MEDIUM = /^(?:(?:saison|season)\s*\d+|specials?|trailers)$/i; // french-ok: the names of the disk's folders

/**
 * What a journal row is about: the medium, else the folder, else the index entry.
 *
 * @param row The entry.
 * @returns The name.
 */
function subjectOf(row: DeletionJournal["rows"][number]): string {
  if (row.title !== null) return row.title;
  const segments = row.path.split("/").filter(Boolean);
  // A SIDECAR IS NAMED BY THE FOLDER IT LIES IN: the title comes from the live index, so a line about a medium
  // deleted since has none, and « Nosferatu.nfo » stood for the film whose sheets were regenerated.
  // NOR IS A SEASON'S FOLDER A NAME: « Saison 03 · fichier supprimé » said of no show which one it was.
  const below = segments.findIndex((segment, at) => at > 0 && BELOW_MEDIUM.test(segment));
  if (below > 0) return segments[below - 1];
  const sidecar = segments.length > 1 && SIDECAR_FILE.test(segments[segments.length - 1]);
  const last = (sidecar ? segments[segments.length - 2] : segments[segments.length - 1]) ?? row.path;
  return row.path.startsWith(INDEX_PATH)
    ? i18next.t("screens.maintenance.indexEntry", { id: last })
    : last;
}

/**
 * What was done, in the words that fit what it was done to (row 536 D20).
 *
 * WHAT WAS REALLY WRITTEN, as the row recorded it: one sentence said « métadonnées et visuels » of every refresh, over
 * a rescrape that had written the sheet alone (replayed on dev, 2026-12-26). A row written before the record says so,
 * and names no kind: what it wrote was never kept.
 *
 * A SERIES' SENTENCE IS NOT A FILM'S: « aucun épisode écrasé » under a film claims episodes it never had. A film,
 * and a medium the index does not know (`kind` null), are worded without an episode; only a show, or a row from a
 * server that predates the field (`kind` absent), keeps the series' sentence.
 *
 * @param row The entry.
 * @returns The sentence.
 */
function opWords(row: DeletionJournal["rows"][number]): string {
  // AN ACT THAT STOPPED PART-WAY SAYS SO: « dossier supprimé » of a folder half of which is still on the disk told
  // the reader that nothing was left to look at.
  if (row.partial) {
    return row.op === "delete" && row.removed === "library-folder"
      ? i18next.t("screens.maintenance.partial.library-folder")
      : i18next.t("screens.maintenance.partial.other", { sentence: wholeWords(row) });
  }
  // NOR IS ONE WHOSE END NOTHING RECORDS told as done: it still runs, or it was cut in the middle.
  if (row.unconfirmed) {
    return row.op === "delete" && row.removed === "library-folder"
      ? i18next.t("screens.maintenance.unconfirmed.library-folder")
      : i18next.t("screens.maintenance.unconfirmed.other", { sentence: wholeWords(row) });
  }
  return wholeWords(row);
}

/**
 * What was done, as an act done whole is worded.
 *
 * @param row The entry.
 * @returns The sentence.
 */
function wholeWords(row: DeletionJournal["rows"][number]): string {
  // WHAT A CORRECTION DID TO THE FILES OF ITS FOLDER: where they were kept is the application's own affair.
  if (row.kept) {
    const said = row.kept === "exchanged" && row.op === "delete" ? "exchanged-deleted" : row.kept;
    return i18next.t(`screens.maintenance.kept.${said}`, { file: row.path.split("/").at(-1) });
  }
  // A DELETION SAYS WHAT WAS DELETED: « supprimé » under a film's file name read as the film lost, when only its
  // download had gone with its torrent (preprod reading, 2026-12-27).
  if (row.op === "delete" && row.removed) return i18next.t(`screens.maintenance.removed.${row.removed}`);
  // A RENAME SAYS BOTH NAMES: the line is titled by its medium, so neither was anywhere on the page.
  if (row.op === "move" && row.renamedTo) {
    return i18next.t("screens.maintenance.renamed", { before: row.path.split("/").at(-1), after: row.renamedTo });
  }
  // A SHOW'S FOLDER IS MERGED INTO, never replaced whole: the row stands for the episodes the new ones took the place of.
  if (row.op === "overwrite" && row.kind !== "movie" && row.kind !== null) return i18next.t("screens.maintenance.op.overwrite-show");
  const said = i18next.t(`screens.maintenance.op.${row.op}`);
  if (row.op !== "metadata-refresh") return said;
  const what = (row.rewritten ?? []).map((kind) => i18next.t(`screens.maintenance.rewritten.kind.${kind}`));
  const sentence = what.length === 0 ? said : i18next.t("screens.maintenance.rewritten.named", { what: what.join(", ") });
  return row.kind === "movie" || row.kind === null ? sentence
    : i18next.t("screens.maintenance.rewritten.noEpisode", { sentence });
}

/**
 * What did a row's act, and who asked for it.
 *
 * @param row The entry.
 * @returns « depuis l'interface, demandé par … ».
 */
function actorWords(row: DeletionJournal["rows"][number]): string {
  const actor = i18next.t(`screens.maintenance.actor.${row.actor}`, { defaultValue: row.actor });
  return row.askedBy ? i18next.t("screens.maintenance.askedBy", { actor, name: row.askedBy }) : actor;
}

/**
 * One row of the deletion journal.
 *
 * @param row The entry.
 * @returns The medium (or the folder), when, and what was done by what.
 */
export function journalRow(row: DeletionJournal["rows"][number]): FactRow {
  return {
    label: subjectOf(row),
    // A FOLDER AS THE DISK SPELLS IT, often with no space: it breaks inside a token at 390.
    labelWraps: true,
    value: dayStampOf(row.at),
    secondaryLine: [
      opWords(row),
      actorWords(row),
    ].join(" · "),
  };
}

/** How far apart, in seconds, two rows of one act may be: the same correction made again is another act. */
const ACT_PAUSE = 120;

/** From how many rows an act is told in one line: fewer are shorter told each. */
const ACT_ROWS = 3;

/** One line of the journal: a row, or what one act did to a medium's files. */
export type JournalLine = FactRow & {
  /** What the act did to each file, newest first; absent for a row that stands alone. */
  each?: string[];
  /** The line's own name in the list, whatever is journalled above it. */
  id: string;
};

/**
 * What one act did, counted.
 *
 * @param rows Its rows.
 * @returns « 150 fichiers rendus à leur dossier, dont 140 … ».
 */
function actWords(rows: DeletionJournal["rows"]): string {
  const counts = new Map<string, number>();
  for (const row of rows) {
    const did = row.kept ? (row.kept === "exchanged" && row.op === "delete" ? "exchanged-deleted" : row.kept) : "renamed";
    counts.set(did, (counts.get(did) ?? 0) + 1);
  }
  return ["kept-apart", "vertical-trailer", "put-back", "given-back", "exchanged-deleted", "exchanged", "renamed"]
    .filter((did) => counts.has(did))
    .map((did) => i18next.t(`screens.maintenance.act.${did}`, { count: counts.get(did) }))
    .join(", ");
}

/**
 * The journal's lines, one act on one medium told once.
 *
 * ONE CORRECTION WROTE 150 ROWS, the return of its files 300: every other change was pushed out of sight, and a person
 * reads what was done to a show, not to each of its images. Each row stays a tap away.
 *
 * @param rows The rows held, newest first.
 * @param more Whether older ones are still to be read: the last act may hold more than is counted.
 * @returns The lines.
 */
export function journalLines(rows: DeletionJournal["rows"], more: boolean): JournalLine[] {
  const acts: DeletionJournal["rows"][] = [];
  for (const row of rows) {
    const last = acts[acts.length - 1];
    const before = last?.[last.length - 1];
    // AN ACT CUT ON THE WAY IS NEVER COUNTED AMONG THOSE DONE: its row stands alone, and says so.
    const joins = before !== undefined && row.act && row.act === before.act && row.actor === before.actor && row.askedBy === before.askedBy
      && !row.partial && !row.unconfirmed && !before.partial && !before.unconfirmed && before.at - row.at <= ACT_PAUSE;
    if (joins) last.push(row);
    else acts.push([row]);
  }
  return acts.flatMap((act, index): JournalLine[] => {
    if (act.length < ACT_ROWS) return act.map((row) => ({ ...journalRow(row), id: `${row.at} ${row.op} ${row.path}` }));
    // A RETURN IS NAMED BY THE MEDIUM THE FILES ARE OF, not by the one whose images they took the place of.
    const [first] = act;
    const named = act.find((row) => row.kept === "given-back") ?? first;
    const sentence = actWords(act);
    return [{
      ...journalRow(named),
      value: dayStampOf(first.at),
      secondaryLine: [
        more && index === acts.length - 1 ? i18next.t("screens.maintenance.act.more", { sentence }) : sentence,
        actorWords(first),
      ].join(" · "),
      each: act.map(opWords),
      id: `${first.at} ${first.act}`,
    }];
  });
}
