// The library's checks, as the server answers them: the list with each one's last result, and one check's findings.
//
// THE LIST'S KEY PREFIXES EVERY CHECK'S, so what refreshes the list refreshes the findings with it (`live.ts`).
import { useQuery } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import type { Schemas } from "../../lib/contract-schemas";

/** The checks' address, and their query key. */
export const CHECKS_KEY = ["/api/v1/maintenance/checks"] as const;

/** Every check with its last result, as a query DEFINITION: the page and the panel read it. */
export const checksQuery = {
  queryKey: CHECKS_KEY,
  queryFn: async () => read<Schemas["MaintenanceCheck"][]>(CHECKS_KEY[0]),
};

/** Every check with its last result. */
export function useChecks() {
  return useQuery(checksQuery);
}

/**
 * One check with the media it found fault with.
 *
 * @param check The check.
 */
export function useCheckReport(check: string) {
  return useQuery({
    queryKey: [...CHECKS_KEY, check],
    queryFn: async () => read<Schemas["MaintenanceCheckReport"]>(`${CHECKS_KEY[0]}/${encodeURIComponent(check)}`),
  });
}
