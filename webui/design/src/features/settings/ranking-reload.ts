// The ranking read again after a conflict, the typed weights kept.
//
// THE LIST IS WRITTEN WHOLE, composed over the file as read now with the typed weights in place: so a reload keeps
// another writer's other criteria, and only a weight both changed needs saying (`changedWeight`).
import type { QueryClient } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import type { Schemas } from "../../lib/contract-schemas";
import { RANKING_FILE_KEY } from "../../lib/query-keys";
import { SETTINGS_STATE } from "./state";

/** The weights the operator typed, by criterion, as typed. */
export type TypedByCriterion = Record<string, string>;

/** The ranking file, as a query definition. */
export const rankingFileQuery = {
  queryKey: RANKING_FILE_KEY,
  queryFn: async () => read<Schemas["ConfigurationFileContent"]>(RANKING_FILE_KEY[0]),
};

/**
 * Under what a typed weight's first value is kept (`SETTINGS_STATE.bases`).
 *
 * @param file The file's name.
 * @param field The criterion.
 * @returns The key.
 */
export function weightBaseKey(file: string, field: string): string {
  return `${file}#${field}`;
}

/**
 * Whether another writer changed a weight this person typed over, to something else than what was typed.
 *
 * @param file The file's name.
 * @param criterion The criterion as now in place.
 * @param typed What was typed for it.
 * @returns True when the weight now in place must be said.
 */
export function changedWeight(file: string, criterion: Schemas["RankingCriterion"], typed: string | undefined): boolean {
  const base = SETTINGS_STATE.bases.get(weightBaseKey(file, criterion.field));
  return typed !== undefined && base !== undefined && base !== criterion.weight && Number(typed) !== criterion.weight;
}

/**
 * Reads the file again and pins the version read, keeping what was typed.
 *
 * @param client The query client.
 * @param typed The typed weights.
 * @returns The weights still to save: a criterion gone from the file, or already holding the typed weight, leaves.
 *     Undefined when the file could not be read: nothing is pinned then.
 */
export async function reloadRanking(client: QueryClient, typed: TypedByCriterion): Promise<TypedByCriterion | undefined> {
  let file: Schemas["ConfigurationFileContent"];
  try {
    file = await client.fetchQuery({ ...rankingFileQuery, staleTime: 0, retry: false });
  } catch {
    return undefined;
  }
  SETTINGS_STATE.digests.set(file.name, file.digest);
  const criteria = (file.values as { ranking?: { criteria?: Schemas["RankingCriterion"][] } }).ranking?.criteria ?? [];
  return Object.fromEntries(Object.entries(typed).filter(([field, value]) => {
    const criterion = criteria.find((one) => one.field === field);
    return criterion !== undefined && (value.trim() === "" || Number(value) !== criterion.weight);
  }));
}
