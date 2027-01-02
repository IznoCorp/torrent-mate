// The shows « À traiter » proposes to leave, and « Garder » (`keepFollow`), as the server holds them
// (`personalscraper/app/acquisition/long_waits.py`): served to each follower for itself, and kept by each alone.
import type { Schemas } from "../../lib/contract-schemas";
import { followForKey, keyOfMedium } from "../follow-key";
import { requestersOf, signedInId } from "../identity";
import { refused, type MockRoute } from "../router";
import { mockState } from "../state";
import { POST, route } from "./shared";

const NOT_FOUND = 404;
const FORBIDDEN = 403;

// WHEN THE LAST EPISODE OF A SEEDED SHOW AIRED, by its follow's key: the follows' seed carries no aired day, and the one
// show it holds that ended is named here.
const LAST_AIRED: Readonly<Record<string, string>> = { "tvdb:292174": "2017-08-25" };

/**
 * The shows the signed-in account follows that nothing has come of for two years, those it kept left out.
 *
 * @returns The queue's `longWaits`.
 */
export function servedLongWaits(): Schemas["LongWait"][] {
  const kept = mockState().keptFollows[signedInId()] ?? [];
  return mockState().follows.flatMap((follow) => {
    const key = keyOfMedium(follow);
    const lastAired = key === null ? undefined : LAST_AIRED[key];
    if (key === null || lastAired === undefined || kept.includes(key)) return [];
    if (!requestersOf(follow.title).some((one) => one.id === signedInId())) return [];
    return [{ key, title: follow.title, year: follow.year == null ? null : Number(follow.year), poster: follow.poster ?? null, lastAired }];
  });
}

/** The route of a proposal: « Garder ». */
export function longWaitRoutes(): MockRoute[] {
  return [
    route("keepFollow", POST, "/acquisition/followed/{followedId}/keep", (request) => {
      const follow = followForKey(request.parameters.followedId);
      if (follow === undefined) return refused(NOT_FOUND, "no follow answers to that key", "acquisition.not_found");
      if (!requestersOf(follow.title).some((one) => one.id === signedInId())) {
        return refused(FORBIDDEN, "the caller did not ask for that follow", "acquisition.not_requester");
      }
      const kept = (mockState().keptFollows[signedInId()] ??= []);
      if (!kept.includes(request.parameters.followedId)) kept.push(request.parameters.followedId);
      return { ok: true };
    }),
  ];
}
