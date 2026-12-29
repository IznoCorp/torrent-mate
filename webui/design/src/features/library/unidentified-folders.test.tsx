// The library lists the folders no provider id names, with their path, and says what each is on « Identifier ».
//
// WHAT MAKES THIS NON-VACUOUS. Such a folder was on no screen: every listing serves identified rows only,
// while the System page counted it. The server test (`test_read_items.py`) holds the read; this one holds
// the drawing — the path is printed, and the one act names the folder by it: nothing else addresses a medium with no id.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const may = vi.hoisted(() => ({ decide: true }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => may.decide }) }));

const { UnidentifiedFolders } = await import("./unidentified-folders");

/** The section's markup over these folders, French. */
function section(folders: Parameters<typeof UnidentifiedFolders>[0]["folders"]): string {
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(UnidentifiedFolders, { folders }));
}

beforeEach(() => void (may.decide = true));

describe("the library's folders with no identity", () => {
  it("lists each with its path", () => {
    const html = section([
      { title: "Home Video", kind: "movie", path: "/disk1/films/Home Video" },
      { title: "Nameless Show", kind: "show", path: null },
    ]);
    expect(html).toContain("Home Video");
    expect(html).toContain("/disk1/films/Home Video");
    expect(html).toContain(i18next.t("screens.library.unidentifiedNoPath"));
    expect(html).toContain(i18next.t("screens.library.unidentifiedHeading", { count: 2 }));
  });

  it("offers « Identifier » on a folder whose place is known, named by that place, and nothing else", () => {
    const html = section([
      { title: "Home Video", kind: "movie", path: "/disk1/films/Home Video" },
      { title: "Nameless Show", kind: "show", path: null },
    ]);
    expect(html.match(/<button/g)).toHaveLength(1);
    expect(html).toContain('data-library-identify="/disk1/films/Home Video"');
    expect(html).toContain(i18next.t("screens.library.unidentifiedActOf", { title: "Home Video" }));
    expect(html).not.toMatch(/<a |data-panel|data-mediasheet|data-del/);
  });

  it("offers it to an account that decides for the pipeline alone", () => {
    may.decide = false;
    expect(section([{ title: "Home Video", kind: "movie", path: "/disk1/films/Home Video" }])).not.toContain("<button");
  });

  it("draws nothing when every folder is identified", () => {
    expect(section([])).toBe("");
  });
});
