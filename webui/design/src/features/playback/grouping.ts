// The history's rows: viewings that follow one another share one. Done over the FLAT list, so a group cut by the end
// of a page is completed by the next one.
import type { Schemas } from "../../lib/contract-schemas";

type Viewing = Schemas["Viewing"];

/** One row of the history: its viewings, newest first. */
export type Row = { viewings: Viewing[]; marked: boolean };

/** How far apart two viewings may stand and still be one sitting, seconds. */
const APART = 30 * 60;

/** When a viewing is said to have happened: when it started, else when Plex marked it. */
export const instantOf = (viewing: Viewing): number => viewing.startedAt ?? viewing.endedAt ?? 0;

const endOf = (viewing: Viewing): number => viewing.endedAt ?? viewing.startedAt ?? 0;

const showOf = (viewing: Viewing): string | undefined => viewing.played.kind === "episode"
  ? viewing.played.medium?.providerId ?? viewing.played.showTitle ?? undefined
  : undefined;

/** Whether an older viewing is of the same sitting as the oldest one already in the row. */
function follows(newer: Viewing, older: Viewing): boolean {
  const show = showOf(newer);
  return show !== undefined && show === showOf(older) && newer.person.id === older.person.id
    && newer.marked === older.marked && (newer.marked || newer.device?.id === older.device?.id)
    && instantOf(newer) - endOf(older) < APART;
}

/**
 * The rows of a list of viewings.
 *
 * @param viewings The viewings, newest first.
 * @returns The rows, in the same order.
 */
export function grouped(viewings: readonly Viewing[]): Row[] {
  const rows: Row[] = [];
  for (const viewing of viewings) {
    const last = rows.at(-1);
    if (last && follows(last.viewings[last.viewings.length - 1], viewing)) last.viewings.push(viewing);
    else rows.push({ viewings: [viewing], marked: viewing.marked });
  }
  return rows;
}
