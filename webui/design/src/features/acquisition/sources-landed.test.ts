// The feed is drawn again when the sources' outcome lands after the deck did (row 916).
//
// The feed is the engine's, not a component's: measured on the harness, an empty deck kept « Aucune suggestion pour
// le moment » under the refusal note because nothing drew it again once the outcome arrived.
import { QueryClient } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { recommendationSourcesQuery } from "../../lib/recommendation-sources";
import { installSuggestionsLookup, onSourcesLanded } from "./queries";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the sources' outcome landing", () => {
  it("draws the feed again, once per answer", () => {
    vi.stubGlobal("fetch", () => new Promise(() => undefined));
    const draw = vi.fn();
    const client = new QueryClient();
    onSourcesLanded(draw);
    installSuggestionsLookup(client);

    client.setQueryData(recommendationSourcesQuery.queryKey, [
      { provider: "trakt", outcome: "refused", httpStatus: 403, at: 1_786_347_600 },
    ]);

    expect(draw).toHaveBeenCalledTimes(1);
    client.clear();
  });
});
