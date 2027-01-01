// Where a listed title stands, what a filter keeps and what the head counts.
import { describe, expect, it } from "vitest";

import { kept, markOf, tallied, titleKey } from "./shape";
import { aTitle } from "./title-sample";

const none = new Set<string>();

describe("where a title stands", () => {
  it("never draws a doubt as an absence", () => {
    const doubt = aTitle({ state: "unknown" });
    expect(markOf(doubt, none)).toBe("unknown");
  });

  it("reads « followed » from the follows of now, not from the list served before", () => {
    const title = aTitle({ state: "none" });
    expect(markOf(title, new Set([titleKey(title)]))).toBe("followed");
    expect(markOf(aTitle({ state: "followed", followed: true }), none)).toBe("missing");
    expect(markOf(aTitle({ state: "followed", followed: true }), undefined)).toBe("followed");
  });

  it("keeps a held title held whatever is followed", () => {
    const title = aTitle({ state: "held" });
    expect(markOf(title, new Set([titleKey(title)]))).toBe("held");
  });

  it("tells a film from a show of the same number", () => {
    expect(markOf(aTitle({ tmdbId: 5 }), new Set(["show:tmdb:5"]))).toBe("missing");
  });
});

describe("the filters", () => {
  const titles = [aTitle({ tmdbId: 1, state: "held" }), aTitle({ tmdbId: 2 }), aTitle({ tmdbId: 3, state: "partial" }),
    aTitle({ tmdbId: 4, state: "unknown" })];

  it("« Chez vous » keeps what is held, whole or in part; « Pas chez vous » never a doubt", () => {
    expect(kept(titles, "held", none).map((one) => one.tmdbId)).toEqual([1, 3]);
    expect(kept(titles, "missing", none).map((one) => one.tmdbId)).toEqual([2]);
    expect(kept(titles, "all", none)).toHaveLength(4);
  });
});

describe("the head's figures", () => {
  it("move a title from « à découvrir » to « suivi » at the tap", () => {
    const title = aTitle({ tmdbId: 2 });
    expect(tallied({ held: 3, followed: 0, missing: 5 }, [title], new Set([titleKey(title)])))
      .toEqual({ held: 3, followed: 1, missing: 4 });
  });
});
