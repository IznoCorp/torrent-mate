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
  const said = i18next.t(`screens.maintenance.op.${row.op}`);
  if (row.op !== "metadata-refresh") return said;
  const what = (row.rewritten ?? []).map((kind) => i18next.t(`screens.maintenance.rewritten.kind.${kind}`));
  const sentence = what.length === 0 ? said : i18next.t("screens.maintenance.rewritten.named", { what: what.join(", ") });
  return row.kind === "movie" || row.kind === null ? sentence
    : i18next.t("screens.maintenance.rewritten.noEpisode", { sentence });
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
      i18next.t(`screens.maintenance.actor.${row.actor}`, { defaultValue: row.actor }),
    ].join(" · "),
  };
}
