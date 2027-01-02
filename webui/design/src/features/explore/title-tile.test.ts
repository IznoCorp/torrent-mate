// A listed title as the library's tile: the tick of what is held, the sheet under the tap, the panel under the press.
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

  it("carries one tick where the library holds it, whole or in part, with its words and no control of its own", () => {
    for (const html of [tile({ state: "held" }), tile({ kind: "show", state: "partial", heldSeasons: 1, totalSeasons: 3 })]) {
      expect(html.match(/data-part="poster\/held"/g)).toHaveLength(1);
      expect(html).not.toMatch(/<button|tile\/badge|1\/3/);
    }
    expect(tile({ state: "held" })).toContain('role="img" aria-label="in library"');
    expect(tile({ kind: "show", state: "partial", heldSeasons: 1, totalSeasons: 3 })).toContain('aria-label="1 season of 3"');
  });

  it("says any other standing in words under it, and nothing of a title only absent", () => {
    expect(titleTileMarkup(icons, aTitle(), new Set(["movie:tmdb:1"]), false)).toMatch(/tile\/detail">followed</);
    expect(tile({})).not.toMatch(/poster\/held|tile\/detail/);
  });

  it("writes the year and the kind, then the role where roles are written", () => {
    expect(tile({ kind: "show" })).toContain("2020 · ");
    expect(tile({})).not.toContain("tile/detail");
    expect(tile({ refused: true }, true)).toMatch(/tile\/detail">refused · /);
  });
});

describe("the role of a listed title", () => {
  it("is said in the reader's language, as on a sheet", async () => {
    await i18next.changeLanguage("fr");
    const own = aTitle({ roles: ["Self - Host", "Marge (voice)"] });
    for (const html of [titleTileMarkup(icons, own, none, true), titleCardMarkup(icons, own, none, true)]) {
      expect(html).toContain("Marge (");
      expect(html).not.toMatch(/Self|voice/);
    }
  });
});

describe("a title nobody could look for in the library", () => {
  it("leaves the role its line, and says nothing of what is not known: its panel does", () => {
    expect(tile({ state: "unknown" }, true)).toMatch(/tile\/detail">Irène</); // french-ok: an invented role
    expect(tile({ state: "unknown" })).not.toContain("tile/detail");
    expect(titleCardMarkup(icons, aTitle({ state: "unknown" }), none, true)).not.toContain("not checked");
  });
});

describe("the card of a listed title", () => {
  it("opens the sheet from its poster and the panel from the rest, its standing said in words", () => {
    const html = titleCardMarkup(icons, aTitle({ state: "held" }), none, true);
    expect(html).toContain("data-mediasheet");
    expect(html).toContain('data-panel="media:movie:tmdb:1"');
    expect(html).toContain(">in library<");
  });
});
