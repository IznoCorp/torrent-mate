// A listed title as the library's tile: where it stands on its corner, the sheet under the tap, the panel under the press.
import { beforeEach, describe, expect, it } from "vitest";

import i18next from "../../i18n";
import type { EngineDrawing } from "../../lib/engine-drawing";
import { aTitle } from "./title-sample";
import { titleCardMarkup, titleTileMarkup } from "./title-tile";

// The drawing alone is read: no icon is looked at.
const icons = new Proxy({}, { get: () => "<path/>" }) as EngineDrawing["icons"];
const none = new Set<string>();
const tile = (over: Parameters<typeof aTitle>[0], role = false) => titleTileMarkup(icons, aTitle(over), none, role);

beforeEach(async () => {
  await i18next.changeLanguage("en");
});

describe("the tile of a listed title", () => {
  it("is a link whose tap opens the sheet before its panel", () => {
    const html = tile({});
    expect(html).toMatch(/^<a /);
    expect(html.indexOf("data-mediasheet")).toBeLessThan(html.indexOf("data-panel"));
  });

  it("says held, followed, held in part and not checked in one corner, and nothing of an absent one", () => {
    expect(tile({ state: "held" })).toContain('data-tone="success" role="img" aria-label="held"');
    expect(titleTileMarkup(icons, aTitle(), new Set(["movie:tmdb:1"]), false)).toContain('data-tone="info" role="img" aria-label="followed"');
    expect(tile({ kind: "show", state: "partial", heldSeasons: 1, totalSeasons: 3 })).toMatch(/aria-label="1 season of 3">1\/3</);
    expect(tile({ state: "unknown" })).toContain('aria-label="not checked"');
    expect(tile({})).not.toContain("tile/badge");
  });

  it("writes the year and the kind, then the role where roles are written", () => {
    expect(tile({ kind: "show" })).toContain("2020 · ");
    expect(tile({})).not.toContain("tile/detail");
    expect(tile({ refused: true }, true)).toMatch(/tile\/detail">refused · /);
  });
});

describe("the card of a listed title", () => {
  it("opens the sheet from its poster and the panel from the rest, its standing said in words", () => {
    const html = titleCardMarkup(icons, aTitle({ state: "held" }), none, true);
    expect(html).toContain("data-mediasheet");
    expect(html).toContain('data-panel="media:movie:tmdb:1"');
    expect(html).toContain(">held<");
  });
});
