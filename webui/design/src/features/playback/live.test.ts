// What an event of the stream refreshes of « Lecture ».
import { describe, expect, it } from "vitest";
import { MEDIUM_VIEWINGS_KEY, PLAYBACK_NOW_KEY, REMOTE_KEY, VIEWINGS_KEY } from "../../lib/query-keys";
import { choicesQuery, filtersOf, latestQuery, playbacksQuery, sameMediumQuery, viewersQuery, viewingsQuery } from "./queries";
import { playbackLiveRules } from "./live";

const refreshedBy = (type: string) => playbackLiveRules.filter((rule) => rule.types.includes(type)).flatMap((rule) => rule.keys);
const under = (key: readonly unknown[], keys: readonly (readonly unknown[])[]) =>
  keys.some((prefix) => prefix.every((part, index) => key[index] === part));

describe("the reads of « Lecture » follow the events", () => {
  it("has what plays read again on a playback that moved", () => {
    expect(refreshedBy("PlaybackChanged")).toEqual([PLAYBACK_NOW_KEY]);
    // THE REMOTE'S READER IS NOT TOLD OF PLAYBACKS: the server says a move of its own.
    expect(refreshedBy("RemoteMoved")).toEqual([REMOTE_KEY]);
    expect(under(playbacksQuery.queryKey, refreshedBy("PlaybackChanged"))).toBe(true);
  });

  it("has every list of viewings read again on a viewing written", () => {
    const keys = refreshedBy("ViewingRecorded");
    expect(keys).toEqual([VIEWINGS_KEY, MEDIUM_VIEWINGS_KEY]);
    for (const query of [viewingsQuery(filtersOf({})), latestQuery, choicesQuery, sameMediumQuery(1, { provider: "tvdb", providerId: "7" }, "episode"),
      viewersQuery("tvdb", "1", "show")]) {
      expect(under(query.queryKey, keys)).toBe(true);
    }
  });
});

describe("what an account saw of a title", () => {
  it("is asked by the medium's ids, and not asked at all of a medium nobody knows", () => {
    const asked = sameMediumQuery(1, { provider: "tvdb", providerId: "7" }, "episode");
    expect(asked.enabled).toBe(true);
    expect(asked.queryKey).toContain("7");
    expect(sameMediumQuery(1, null, "movie").enabled).toBe(false);
  });
});
