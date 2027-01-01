// The view an address carries, so that « Retour » gives the list back as it was left.
import { describe, expect, it } from "vitest";

import { changed, exploreView } from "./view";

describe("the view on the address", () => {
  it("keeps the tab, the filter and what stands open, and drops what it does not know", () => {
    expect(exploreView({ tab: "show", only: "missing", own: "1", year: "2019", job: "directing", other: 1 }))
      .toEqual({ tab: "show", only: "missing", own: true, year: 2019, job: "directing" });
    expect(exploreView({ tab: "x", only: "all", year: "soon" })).toEqual({});
  });

  it("leaves a field back at its opening value out of the address", () => {
    expect(changed({ only: "held", own: true }, { only: "all", own: false, tab: "show" })).toEqual({ tab: "show" });
  });
});
