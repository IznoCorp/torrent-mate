// RWK's three reads: its room, its last pass, and what each torrent gave back.
import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import type { Schemas } from "../../lib/contract-schemas";
import { read } from "../../lib/query-client";
import { RATIO_KEEPER_KEY, RATIO_PASS_KEY, YIELDS_KEY } from "../../lib/query-keys";
import type { TorrentYield } from "./ratio-measures";

/** The room RWK takes, its bounds, its mode and its trackers. */
export type RatioKeeper = Schemas["RatioKeeper"];

/** The pass waiting or running, and the last one read. */
export type RatioPassState = Schemas["RatioPassState"];

/** RWK's room. */
export function useRatioKeeper(): UseQueryResult<RatioKeeper> {
  return useQuery({ queryKey: RATIO_KEEPER_KEY, queryFn: async () => read<RatioKeeper>(RATIO_KEEPER_KEY[0]) });
}

/** RWK's last pass. */
export function useRatioPass(): UseQueryResult<RatioPassState> {
  return useQuery({ queryKey: RATIO_PASS_KEY, queryFn: async () => read<RatioPassState>(RATIO_PASS_KEY[0]) });
}

/** What each torrent gives back. */
export function useYields(): UseQueryResult<TorrentYield[]> {
  return useQuery({ queryKey: YIELDS_KEY, queryFn: async () => read<TorrentYield[]>(YIELDS_KEY[0]) });
}
