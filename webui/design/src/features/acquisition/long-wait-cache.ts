// A show proposed to leave, out of « À traiter » the moment it is answered: kept (`panel-long-wait.ts`) or left
// (`queries.ts`, wherever the follow is removed from). The queue read again says what the server holds.
import type { QueryClient } from "@tanstack/react-query";
import { longWaitCards } from "../../lib/arrival-slots";
import { QUEUE_KEY } from "../../lib/query-keys";
import type { AcquisitionQueue } from "../../lib/queue";

/**
 * Takes a show's proposal out of every queue read held.
 *
 * @param client The query client, where one is installed.
 * @param key The follow's key.
 * @returns What the cache held before, to put back on a refusal.
 */
export function takeWaitOut(
  client: QueryClient | null | undefined, key: string,
): [readonly unknown[], AcquisitionQueue | undefined][] {
  const held = client?.getQueriesData<AcquisitionQueue>({ queryKey: QUEUE_KEY }) ?? [];
  for (const [address, queue] of held) {
    if (queue === undefined || longWaitCards(queue).length === 0) continue;
    client?.setQueryData<AcquisitionQueue>(address,
      { ...queue, longWaits: longWaitCards(queue).filter((one) => one.key !== key) });
  }
  return held;
}
