// The names on a sheet: each a real link to its page, a network never called a studio, no link without an id.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../../i18n";
import { MediaCast } from "./media-cast";

const ui = vi.hoisted(() => ({ rights: [] as string[] }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: (right: string) => ui.rights.includes(right) }) }));

const SHEET = {
  kind: "movie", directors: ["Ivo Karsten"], creators: [], directorPeople: [{ id: 5, name: "Ivo Karsten" }],
  cast: [{ name: "Solène Marchetti", role: "Maud", personId: 9 }, { name: "Tarek Belloumi", role: "Yanis" }],
  studios: [{ id: 41, name: "Grand Large", logo: null }], networks: [{ id: 7, name: "Canal Aubépine", logo: null }],
  saga: { id: 3, name: "Marées" },
};
const drawn = () => renderToStaticMarkup(createElement(MediaCast, { sheet: SHEET as never, isFilm: true, inFlight: false, failed: false }));

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  ui.rights = ["acquisition.request"];
});

describe("the names of a sheet", () => {
  it("lead to their pages by id", () => {
    const html = drawn();
    for (const href of ["/person/5", "/person/9", "/studio/41", "/studio/7?of=network", "/saga/3?name=Mar%C3%A9es"]) {
      expect(html).toContain(`href="${href}"`);
    }
  });

  it("without an id is a name and no link", () => {
    expect(drawn().match(/href="\/person\//g)).toHaveLength(2);
  });

  it("call a network a channel, never a studio", () => {
    expect(/data-part="key-value\/networks"><span>([^<]*)/.exec(drawn())?.[1]).toBe("Chaîne");
  });

  it("offer the saga only to an account that may ask for a title", () => {
    ui.rights = [];
    expect(drawn()).not.toContain("/saga/");
  });
});
