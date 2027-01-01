// The view an address carries, so that « Retour » gives the list back as it was left.
import { describe, expect, it } from "vitest";

import { changed, exploreView } from "./view";

describe("the view on the address", () => {
  it("keeps the filters, the order, the search, the layout and what stands open, and drops what it does not know", () => {
    expect(exploreView({
      kind: "show", only: "missing", part: "small", all: "1", year: "2019", job: "directing", sort: "title", mode: "list", q: "mer", other: 1,
    })).toEqual({ kind: "show", only: "missing", part: "small", all: true, year: 2019, job: "directing", sort: "title", mode: "list", q: "mer" });
    expect(exploreView({ kind: "x", only: "all", year: "soon", sort: "newest", mode: "grid", q: "" })).toEqual({});
  });

  it("reads what is to come the soonest first, or by title alone", () => {
    expect(exploreView({ part: "upcoming", sort: "oldest" })).toEqual({ part: "upcoming" });
    expect(exploreView({ part: "upcoming", sort: "title" })).toEqual({ part: "upcoming", sort: "title" });
  });

  it("reads a search made of figures, which an address gives back as a number", () => {
    expect(exploreView({ q: 1984 })).toEqual({ q: "1984" });
  });

  it("leaves a field back at its opening value out of the address", () => {
    expect(changed({ only: "held", all: true, q: "a" }, { only: "all", all: false, q: "", kind: "show" })).toEqual({ kind: "show" });
  });
});
