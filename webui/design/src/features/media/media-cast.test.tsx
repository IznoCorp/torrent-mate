// Who made a medium: everyone the sheet names, on one line, under a label that agrees with their number.
//
// WHAT MAKES THIS NON-VACUOUS. The sheet carried one creator of the four « Ted Lasso » has.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { MediaCast } from "./media-cast";

const said = fr.screens.media;

/**
 * The credits of a sheet, as text.
 *
 * @param isFilm Its kind.
 * @param people Who made it.
 * @returns The drawn text, its parts set apart.
 */
function drawn(isFilm: boolean, people: { directors: string[]; creators: string[] }): string {
  const sheet = { ...people, cast: [] } as never;
  return renderToStaticMarkup(createElement(MediaCast, { sheet, isFilm, inFlight: false, failed: false })).replace(/<[^>]*>/g, "|");
}

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("who made a medium", () => {
  it("names every creator of a show, in the plural", () => {
    const text = drawn(false, { directors: [], creators: ["Ann One", "Bea Two", "Cid Three"] });
    expect(text).toContain(`|${said.creators_other}|`);
    expect(text).toContain("|Ann One, Bea Two, Cid Three|");
  });

  it("names a film's director in the singular, and says one nobody knows the same way", () => {
    expect(drawn(true, { directors: ["Ann One"], creators: [] })).toContain(`|${said.directors_one}|`);
    const unknown = drawn(true, { directors: [], creators: [] });
    expect(unknown).toContain(`|${said.directors_one}|`);
    expect(unknown).toContain(`|${said.unknown}|`);
  });
});

describe("the people, where only what is known is drawn", () => {
  const known = (sheet: Record<string, unknown>) => renderToStaticMarkup(
    createElement(MediaCast, { sheet: sheet as never, isFilm: true, inFlight: false, failed: false, knownOnly: true }));

  it("draws no credit and no note for what is not known", () => {
    expect(known({ directors: [], creators: [], cast: [] })).toBe("");
    expect(known({ directors: ["Ann One"], cast: [] })).not.toContain('data-part="no-info"');
    expect(known({ directors: [], cast: [{ name: "Bea Two" }] })).not.toContain('data-part="key-value"');
  });
});

describe("the names that lead to a page", () => {
  const sheet = (cast: number) => renderToStaticMarkup(createElement(MediaCast, {
    sheet: {
      directors: ["Ann One"], directorPeople: [{ id: 1, name: "Ann One" }],
      cast: Array.from({ length: cast }, (_, at) => ({ name: `Player ${at}` })),
    } as never,
    isFilm: true, inFlight: false, failed: false,
  }));

  it("stand on one right edge", () => {
    expect(sheet(1)).toContain("items-end!");
  });

  it("says how many columns share the cast out over balanced rows", () => {
    expect([3, 5, 6, 7, 9, 14].map((cast) => /--cast-columns:(\d+)/.exec(sheet(cast))?.[1]))
      .toEqual(["4", "3", "3", "4", "5", "5"]);
    // A WIDE PLACE holds five or six in one row, and two rows past that.
    expect([3, 5, 6, 7, 9, 14].map((cast) => /--cast-wide-columns:(\d+)/.exec(sheet(cast))?.[1]))
      .toEqual(["5", "5", "6", "4", "5", "6"]);
  });
});
