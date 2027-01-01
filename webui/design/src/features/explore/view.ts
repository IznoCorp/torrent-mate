// WHAT THE ADDRESS SAYS OF A LIST: its filters, its order, its search, its layout and what stands open.
// On the address so that « Retour » from a sheet gives the list back as it was left.
import type { Sort } from "./order";
import type { Only } from "./shape";
import type { Job, Kind } from "./types";

/** The list's view, each absent field being the opening one. */
export type ExploreView = {
  /** Films alone or shows alone; neither, both together. */
  kind?: Kind;
  only?: Only;
  job?: Job;
  year?: number;
  all?: boolean;
  sort?: Sort;
  mode?: "list";
  q?: string;
  ahead?: boolean;
  own?: boolean;
  small?: boolean;
};

const JOBS: readonly string[] = ["acting", "directing", "writing", "producing"];
const FIRST_YEAR = 1890;

/**
 * Reads the view off an address's query; anything else is dropped.
 *
 * @param raw The query, parsed.
 * @returns The view.
 */
export function exploreView(raw: Record<string, unknown>): ExploreView {
  const year = Number(raw.year);
  const flag = (value: unknown) => value === true || value === "1" || value === 1;
  return {
    ...(raw.kind === "movie" || raw.kind === "show" ? { kind: raw.kind } : {}),
    ...(raw.only === "missing" || raw.only === "held" ? { only: raw.only } : {}),
    ...(typeof raw.job === "string" && JOBS.includes(raw.job) ? { job: raw.job as Job } : {}),
    ...(Number.isInteger(year) && year >= FIRST_YEAR ? { year } : {}),
    ...(flag(raw.all) ? { all: true } : {}),
    ...(raw.sort === "oldest" || raw.sort === "title" ? { sort: raw.sort } : {}),
    ...(raw.mode === "list" ? { mode: "list" as const } : {}),
    // AN ADDRESS GIVES FIGURES BACK AS A NUMBER: « 1984 » typed is still a search.
    ...((typeof raw.q === "string" || typeof raw.q === "number") && raw.q !== "" ? { q: String(raw.q) } : {}),
    ...(flag(raw.ahead) ? { ahead: true } : {}),
    ...(flag(raw.own) ? { own: true } : {}),
    ...(flag(raw.small) ? { small: true } : {}),
  };
}

/**
 * The view after a change, its emptied fields left out of the address.
 *
 * @param view The view.
 * @param change What changes; `undefined`, `false` or nothing typed takes a field off.
 * @returns The new view.
 */
export function changed(view: ExploreView, change: Partial<ExploreView>): ExploreView {
  const next = { ...view, ...change } as Record<string, unknown>;
  for (const [name, value] of Object.entries(next)) {
    if (value === undefined || value === false || value === "" || (name === "only" && value === "all")) delete next[name];
  }
  return next as ExploreView;
}
