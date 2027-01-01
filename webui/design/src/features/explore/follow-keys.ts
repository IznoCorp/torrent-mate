// This account's follows as the keys a list is marked by.
import { followsIt } from "../../lib/co-followers";
import type { Rights } from "../../lib/rights";
import type { Schemas } from "../../lib/contract-schemas";
import type { FollowedKeys } from "./shape";

/**
 * The keys of what this account follows.
 *
 * @param follows The follows as read, undefined while unread.
 * @param rights What the account may do: who sees the others' requests reads rows that are not his.
 * @returns The keys, undefined while unread.
 */
export function followedKeys(follows: readonly Schemas["Follow"][] | undefined, rights: Rights): FollowedKeys {
  if (follows === undefined) return undefined;
  return new Set(follows
    .filter((follow) => followsIt(follow, rights) && follow.ids?.tmdb != null)
    .map((follow) => `${follow.kind}:tmdb:${String(follow.ids?.tmdb)}`));
}
