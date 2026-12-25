// The library lists the folders no provider id names, with their path, and offers nothing over them.
//
// WHAT MAKES THIS NON-VACUOUS. Such a folder was on no screen: every listing serves identified rows only,
// while the System page counted it. The server test (`test_read_items.py`) holds the read; this one holds
// the drawing — the path is printed, and the row carries no control: nothing addresses a medium with no id.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { UnidentifiedFolders } from "./unidentified-folders";

/** The section's markup over these folders, French. */
function section(folders: Parameters<typeof UnidentifiedFolders>[0]["folders"]): string {
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(UnidentifiedFolders, { folders }));
}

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

  it("is read-only: no button, no link, no delegated act", () => {
    const html = section([{ title: "Home Video", kind: "movie", path: "/disk1/films/Home Video" }]);
    expect(html).not.toMatch(/<button|<a |data-panel|data-mediasheet|data-del/);
  });

  it("draws nothing when every folder is identified", () => {
    expect(section([])).toBe("");
  });
});
