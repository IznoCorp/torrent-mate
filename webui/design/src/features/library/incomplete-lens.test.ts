// An incomplete show whose year nothing states (N1 of the K2-11 correction round).
//
// WHAT MAKES THIS NON-VACUOUS. The contract serves `IncompleteShow.year` nullable,
// as the backend does: the line used to interpolate it whatever it was, so a
// year-less show read « null · il manque 3 épisodes ».
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { IncompleteShow } from "./types";

// THE LENS AS THE PAGE MOUNTS IT: the store's state and the categories are the only reads it makes, so they are the
// only two doors faked. The rest (the card markup, the tile markup, the filter) is the lens's own.
const shell = vi.hoisted(() => ({ libMode: "list" as "list" | "grid" }));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useUiState: () => ({ libMode: shell.libMode, libCat: "all", q: "" }),
}));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useLibraryCategories: () => ({ data: [] }),
}));

const { IncompleteLens, emptyIncompleteLead, incompleteFraction, incompleteLine } = await import("./incomplete-lens");

/** An incomplete show, owning one of four aired episodes, in a given year. */
function show(year: number | null): IncompleteShow {
  return { title: "Silo", owned: 1, aired: 4, year, ids: { tvdb: 1 }, poster: null, category: "tv_shows", kind: "show", onItsWay: 0 };
}

describe("an incomplete show's line", () => {
  it("names its year, then what it is missing", () => {
    expect(incompleteLine(show(2023))).toBe(i18next.t("screens.library.incompleteSubMany", { year: 2023, count: 3 }));
  });

  it("counts what is on its way apart, and says nothing missing once all of it comes", () => {
    const line = incompleteLine({ ...show(2023), onItsWay: 2 });
    expect(line).toBe(i18next.t("screens.library.incompleteSubOne", { year: 2023, count: 1 }));
    expect(incompleteLine({ ...show(2023), onItsWay: 3 })).toBe("2023");
    expect(incompleteFraction({ ...show(2023), onItsWay: 3 })).toBe(`1/4 · ${i18next.t("common.onItsWay", { count: 3 })}`);
  });

  it("says only what is missing when nothing states its year", () => {
    const line = incompleteLine(show(null));
    expect(line).toBe(i18next.t("screens.library.incompleteSubNoYearMany", { count: 3 }));
    expect(line).not.toMatch(/null|·/);
  });
});

// A held count is never printed over a zero total (row 628, row 625 item 3).
describe("an incomplete show's fraction", () => {
  it("keeps held over aired where something aired", () => {
    expect(incompleteFraction(show(2023))).toBe("1/4");
  });

  it("says what is held in words, never « 1/0 », where nothing is counted as aired", () => {
    const said = incompleteFraction({ ...show(2023), aired: 0 });
    expect(said).toBe(i18next.t("common.heldEpisodes", { count: 1 }));
    expect(said).not.toContain("/");
  });
});

// PLAYED: « Aucun média incomplet dans cette vue. » stood over a list still on its way, and over a read refused.
describe("the Incomplets lens before its list is read", () => {
  const drawn = (read: object): string => renderToStaticMarkup(createElement(IncompleteLens, { rows: undefined, ...read }));

  it.each(["list", "grid"] as const)("draws placeholders while the read is out, never an empty list (%s)", (mode) => {
    shell.libMode = mode;
    const html = drawn({});
    expect(html).toContain("data-skeleton");
    expect(html).not.toContain('data-part="empty-state"');
  });

  it("says that the read failed and offers to ask again, never an empty list", () => {
    const html = drawn({ failed: true, failure: { status: 500 } });
    expect(html).toContain('data-part="surface-error"');
    expect(html).toContain('data-part="surface-error/retry"');
    expect(html).not.toContain('data-part="empty-state"');
  });
});

/** The text the lens draws for these shows, as its cards (`list`) or as its tiles (`grid`). */
function lensText(mode: "list" | "grid", rows: IncompleteShow[]): string {
  shell.libMode = mode;
  return renderToStaticMarkup(createElement(IncompleteLens, { rows })).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
}

// THE CALL SITES, not only the helper: the card's fraction and the tile's subtitle are what a reader sees, and putting
// « owned/aired » back at either keeps the helper's tests green (row 628, finding 2 of the review).
describe("the Incomplets lens, drawn for a show with nothing counted as aired", () => {
  const HELD = (): string => i18next.t("common.heldEpisodes", { count: 1 });
  const NOTHING_AIRED: IncompleteShow = { ...show(2023), aired: 0 };

  it("says the held count in words on its card, never « 1/0 »", () => {
    const drawn = lensText("list", [NOTHING_AIRED]);
    expect(drawn).toContain(HELD());
    expect(drawn).not.toContain("1/0");
  });

  it("says the held count in words on its tile, never « 1/0 »", () => {
    const drawn = lensText("grid", [NOTHING_AIRED]);
    expect(drawn).toContain(HELD());
    expect(drawn).not.toContain("1/0");
  });

  it("keeps the fraction on its card and its words on its tile where something aired", () => {
    expect(lensText("list", [show(2023)])).toContain("1/4");
    expect(lensText("grid", [show(2023)])).toContain(i18next.t("screens.library.incompleteEpisodes", { owned: 1, all: 4 }));
  });
});

// The rehearsal's screen reading (finding 13): « Aucun média incomplet dans tout. »
describe("the empty lens' sentence", () => {
  it("names no place under the pill that keeps every category", () => {
    expect(emptyIncompleteLead({ id: "all", label: "Tout" })).toBe(i18next.t("screens.library.emptyIncompleteEvery"));
    expect(emptyIncompleteLead({ id: "all", label: "Tout" })).not.toMatch(/tout/i);
  });

  it("names the category of any other pill, and « cette vue » when none is known", () => {
    expect(emptyIncompleteLead({ id: "tv", label: "Séries" })) // french-ok: a category pill's label
      .toBe(i18next.t("screens.library.emptyIncompleteLead", {
        category: i18next.t("screens.library.categoryNamed", { label: "Séries" }), // french-ok: the label, as the pill writes it
      }));
    expect(emptyIncompleteLead(undefined)).toBe(i18next.t("screens.library.emptyIncompleteLead", {
      category: i18next.t("screens.library.emptyCategoryFallback"),
    }));
  });
});

describe("the empty « Incomplets » lens under a category", () => {
  it("quotes the category as its pill writes it, never lower-cased after « dans » (preprod reading)", () => {
    const said = emptyIncompleteLead({ id: "anim", label: "Animation" });
    expect(said).toContain(i18next.t("screens.library.categoryNamed", { label: "Animation" }));
    expect(said).not.toContain("animation");
  });
});
