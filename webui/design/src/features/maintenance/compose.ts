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

/**
 * One row of the deletion journal.
 *
 * @param row The entry.
 * @returns The medium (or the folder), when, and what was done by what.
 */
export function journalRow(row: DeletionJournal["rows"][number]): FactRow {
  return {
    label: row.title ?? row.path.split("/").filter(Boolean).pop() ?? row.path,
    value: dayStampOf(row.at),
    secondaryLine: [
      i18next.t(`screens.maintenance.op.${row.op}`),
      i18next.t(`screens.maintenance.actor.${row.actor}`, { defaultValue: row.actor }),
    ].join(" · "),
  };
}
