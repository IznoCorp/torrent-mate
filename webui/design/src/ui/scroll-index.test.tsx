// The scroll index: when a list has one, what it writes, and what it says to a screen reader.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../i18n";
import { NO_MARKS, type ScrollMarks } from "../lib/scroll-marks";
import { firstBelow } from "./indexed-rows";
import { rowInView } from "./row-in-view";
import { isIndexed, LONG_LIST_ROWS, markOf, railWords, ScrollIndexed } from "./scroll-index";

const letters = (word: string): ScrollMarks =>
  ({ by: "letter", marks: [...word].map((value, rank) => ({ value, position: rank * 10 })) });
const months = (...values: string[]): ScrollMarks =>
  ({ by: "month", marks: values.map((value, position) => ({ value, position })) });

describe("whether a list has an index", () => {
  it("has one when it is long and its order has landmarks", () => {
    expect(isIndexed(letters("ABC"), LONG_LIST_ROWS)).toBe(true);
  });

  it("has none when short, without landmarks, or with too few to choose from", () => {
    expect(isIndexed(letters("ABC"), LONG_LIST_ROWS - 1)).toBe(false);
    expect(isIndexed(NO_MARKS, 500)).toBe(false);
    expect(isIndexed(letters("AB"), 500)).toBe(false);
  });
});

describe("the landmark a row stands under", () => {
  it("is the last one starting at the row or above it", () => {
    expect([0, 9, 10, 29, 400].map((row) => markOf(letters("ABC"), row))).toEqual([0, 0, 1, 2, 2]);
  });
});

describe("what the rail writes", () => {
  it("writes every letter where it fits, and thins them evenly where it does not", () => {
    expect(railWords(letters("ABCDE"), 20)).toEqual(["A", "B", "C", "D", "E"]);
    expect(railWords(letters("ABCDE"), 8)).toEqual(["A", null, "C", null, "E"]);
  });

  it("writes a year once, at its first month", () => {
    expect(railWords(months("2026-12", "2026-11", "2025-08", "2025-01", ""), 20)).toEqual(["2026", null, "2025", null, null]);
  });
});

describe("the rail for the keyboard and a screen reader", () => {
  const drawn = (index: ScrollMarks, row = 0) => {
    void i18next.changeLanguage("fr");
    const inView = rowInView();
    inView.say(row);
    return renderToStaticMarkup(createElement(ScrollIndexed, { index, total: 60, inView, onGo: () => undefined, children: "rows" }));
  };

  it("is a named range that says its landmark", () => {
    const html = drawn(letters("#AB"), 12);
    expect(html).toContain('type="range"');
    expect(html).toContain(`aria-label="${i18next.t("surfaces.scrollIndex.letters").replaceAll("'", "&#x27;")}"`);
    expect(html).toContain('aria-valuetext="A"');
    expect(drawn(letters("#AB"))).toContain(`aria-valuetext="${i18next.t("surfaces.scrollIndex.noLetter")}"`);
  });

  it("says a month in words", () => {
    expect(drawn(months("2026-12", "2026-11", "2026-10"))).toContain('aria-valuetext="décembre 2026"'); // french-ok: the month as the French interface says it
  });

  it("is not in the document for a list without landmarks", () => {
    expect(drawn(NO_MARKS)).not.toContain("range");
  });
});

describe("the first row on screen of a list drawn whole", () => {
  it("is the first one ending below the line", () => {
    const ends = [100, 200, 300, 400];
    const at = (line: number) => firstBelow(ends.length, (rank) => ends[rank], line);
    expect([at(0), at(100), at(250), at(999)]).toEqual([0, 1, 2, 3]);
  });
});
