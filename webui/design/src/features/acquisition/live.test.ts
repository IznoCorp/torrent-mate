// A folder put back by hand is read again by every open page, not only by the one that asked.
//
// WHAT MAKES THIS NON-VACUOUS. « Annuler » of « Ce n'est pas un média » emits `StagingChanged` and nothing else that
// names the queue: a rule refreshing the staging list alone left the folder out of the other pages' queues.
import { describe, expect, it } from "vitest";
import { JOURNEYS_KEY, QUEUE_KEY, STAGING_KEY } from "../../lib/query-keys";
import { acquisitionLiveRules as liveRules } from "./live";

describe("a folder moved by hand", () => {
  it("has the queue and the journeys read again, with the staging list", () => {
    const keys = liveRules.filter((rule) => rule.types.includes("StagingChanged")).flatMap((rule) => rule.keys);

    for (const key of [STAGING_KEY, QUEUE_KEY, JOURNEYS_KEY]) expect(keys).toContainEqual(key);
  });
});
