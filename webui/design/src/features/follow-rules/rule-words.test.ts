// What is typed of a rule, and what is said of one.
import { beforeEach, describe, expect, it } from "vitest";

import i18next from "../../i18n";
import { askedOf } from "./rule-create-screen";
import { estimateLine, ruleLine, yearTyped } from "./rule-words";

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("askedOf", () => {
  it("reads an IMDb identifier alone or in its page's address, and nothing else", () => {
    expect(askedOf("imdb", " https://www.imdb.com/title/tt1160419/?ref=x ")).toBe("tt1160419");
    expect(askedOf("imdb", "tt1160419")).toBe("tt1160419");
    expect(askedOf("imdb", "Dune")).toBeNull();
  });

  it("asks for a title's words from three letters, a name from two, spaces and signs left out", () => {
    expect(askedOf("title", " a - b ")).toBeNull();
    expect(askedOf("title", "  green   lantern ")).toBe("green lantern");
    expect(askedOf("studio", "DC")).toBe("DC");
    expect(askedOf("director", "D.")).toBeNull();
  });
});

describe("yearTyped", () => {
  it("tells no year from one that does not read", () => {
    expect(yearTyped("  ")).toBeNull();
    expect(yearTyped("2005")).toBe(2005);
    for (const wrong of ["205", "1700", "20O5", "20055"]) expect(yearTyped(wrong), wrong).toBeUndefined();
  });
});

describe("what is said", () => {
  it("never gives a size where nothing tells one", () => {
    expect(estimateLine({ bytes: 0, unknown: 3 })).toBe(i18next.t("screens.rules.sizeUnknown"));
    expect(estimateLine({ bytes: 5_000_000_000, unknown: 0 })).not.toContain("(");
    expect(estimateLine({ bytes: 5_000_000_000, unknown: 2 })).toContain("2");
  });

  it("says a rule's pause and its first year on its line", () => {
    const line = ruleLine({ criterion: "title", kinds: "movie", sinceYear: 2005, paused: true } as never);
    expect(line).toContain("2005");
    expect(line).toContain(i18next.t("screens.rules.pausedMark"));
  });
});
