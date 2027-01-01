// The selection being made on a list: what is taken, its weight, and the act on all of it.
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { followSelection, weightWords, type FollowPorts } from "./follow-acts";
import { estimateQuery } from "./queries";
import { askable, markOf, MOST_PICKED, picking, titleKey, type FollowedKeys } from "./shape";
import type { ExploreTitle } from "./types";

/**
 * The selection of one list.
 *
 * @param titles The titles it may take from.
 * @param followed This account's follows: what another screen followed meanwhile leaves the selection.
 * @param ports The acts.
 * @returns Whether it is being made, what it holds and what it does.
 */
export function useSelection(titles: readonly ExploreTitle[], followed: FollowedKeys, ports: FollowPorts) {
  const [selecting, setSelecting] = useState(false);
  const [keys, setKeys] = useState<string[]>([]);
  const taken = titles.filter((title) => keys.includes(titleKey(title)) && askable(markOf(title, followed)));
  const estimate = useQuery({ ...estimateQuery(taken.map(titleKey)), enabled: taken.length > 0 });
  const end = () => {
    setSelecting(false);
    setKeys([]);
  };
  return {
    selecting,
    count: taken.length,
    full: taken.length >= MOST_PICKED,
    weight: weightWords(estimate.data?.estimate),
    toggle: () => (selecting ? end() : setSelecting(true)),
    end,
    pickOf: (title: ExploreTitle) => {
      const key = titleKey(title);
      return {
        picked: keys.includes(key),
        full: taken.length >= MOST_PICKED,
        key,
        toggle: () => setKeys((now) => picking(now, key)),
      };
    },
    follow: () => {
      const asked = [...taken];
      const read = estimate.data;
      end();
      void followSelection(asked, read, ports);
    },
  };
}
