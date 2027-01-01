// WHY A SEARCH CONCLUDED NOTHING, where no tracker is switched on: no one was asked, so « sans conclusion » named no
// cause. Known from the trackers' read, by an account that may see them; the server says it of no search.
import { useQuery } from "@tanstack/react-query";
import { useRights } from "../../lib/account";
import type { Schemas } from "../../lib/contract-schemas";
import { read } from "../../lib/query-client";
import { TRACKERS_KEY } from "../../lib/query-keys";

/**
 * Whether the trackers are read and none of them is switched on.
 *
 * @param asked Whether the screen needs to know: a search concluded nothing.
 * @returns True only when it is known.
 */
export function useNoTrackerOn(asked: boolean): boolean {
  const maySee = useRights().holds("trackers.view");
  const { data } = useQuery({
    queryKey: TRACKERS_KEY,
    queryFn: async () => read<Schemas["Tracker"][]>(TRACKERS_KEY[0]),
    enabled: asked && maySee,
  });
  return asked && data !== undefined && !data.some((tracker) => tracker.enabled);
}
