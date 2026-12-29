// The library lists the folders no provider id names, with their path, and says what each is on « Identifier ».
//
// WHAT MAKES THIS NON-VACUOUS. Such a folder was on no screen: every listing serves identified rows only,
// while the System page counted it. The server test (`test_read_items.py`) holds the read; this one holds
// the drawing — the path is printed, and the one act names the folder by it: nothing else addresses a medium with no id.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const may = vi.hoisted(() => ({ decide: true, acts: [] as unknown[] }));
vi.mock("../../lib/queued-acts", async (original) => ({
  ...(await original<object>()), useQueuedActs: () => ({ data: { acts: may.acts } }),
}));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => may.decide }) }));

const { UnidentifiedFolders } = await import("./unidentified-folders");

/** The section's markup over these folders, French. */
function section(folders: Parameters<typeof UnidentifiedFolders>[0]["folders"]): string {
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(UnidentifiedFolders, { folders }));
}

beforeEach(() => void Object.assign(may, { decide: true, acts: [] }));

describe("the library's folders with no identity", () => {
  it("lists each with its path", () => {
    const html = section([
      { title: "Home Video", kind: "movie", path: "/disk1/films/Home Video", disk: "disk1", diskAway: false },
      { title: "Nameless Show", kind: "show", path: null, disk: "disk1", diskAway: false },
    ]);
    expect(html).toContain("Home Video");
    expect(html).toContain("/disk1/films/Home Video");
    expect(html).toContain(i18next.t("screens.library.unidentifiedNoPath"));
    expect(html).toContain(i18next.t("screens.library.unidentifiedHeading", { count: 2 }));
  });

  it("offers « Identifier » on a folder whose place is known, named by that place, and nothing else", () => {
    const html = section([
      { title: "Home Video", kind: "movie", path: "/disk1/films/Home Video", disk: "disk1", diskAway: false },
      { title: "Nameless Show", kind: "show", path: null, disk: "disk1", diskAway: false },
    ]);
    expect(html.match(/<button/g)).toHaveLength(1);
    expect(html).toContain('data-library-identify="/disk1/films/Home Video"');
    expect(html).toContain(i18next.t("screens.library.unidentifiedActOf", { title: "Home Video" }));
    expect(html).not.toMatch(/<a |data-panel|data-mediasheet|data-del/);
  });

  it("offers it to an account that decides for the pipeline alone", () => {
    may.decide = false;
    expect(section([{ title: "Home Video", kind: "movie", path: "/disk1/films/Home Video", disk: "disk1", diskAway: false }])).not.toContain("<button");
  });

  it("says that a folder's disk is away, and offers nothing that would fail there", () => {
    const html = section([{ title: "Home Video", kind: "movie", path: "/disk1/films/Home Video", disk: "disk1", diskAway: true }]);
    expect(html).toContain(i18next.t("screens.library.unidentifiedAway", { disk: "disk1" }).replace(/'/g, "&#x27;"));
    expect(html).not.toContain("<button");
  });

  it("says an identification asked already in place of its act, and offers it again once it is over", () => {
    const folder = { title: "Home Video", kind: "movie" as const, path: "/disk1/films/Home Video", disk: "disk1", diskAway: false };
    const act = { uid: "tunnel-1", verb: "correct_identity", folder: folder.path, state: "queued", waitReason: "behind_run", outcome: null };
    may.acts = [act];
    expect(section([folder])).not.toContain("<button");
    expect(section([folder])).toContain("attend la fin de l&#x27;exécution"); // french-ok: the words of the catalogue
    may.acts = [{ ...act, folder: "/disk1/films/Another" }];
    expect(section([folder])).toContain("<button");
  });

  it("draws nothing when every folder is identified", () => {
    expect(section([])).toBe("");
  });
});
