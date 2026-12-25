// Four small truths of the sheets and panels (the show sheet's completeness, two lines that ran past
// the panel at 390, « Réaffecter… » with nobody to hand to, a note with no elision).
//
// WHAT MAKES THIS NON-VACUOUS. Each case is what the screen drew: « Complétude 0 % » beside « Possédés 2 »
// (the percentage is floored, 2 of 300 is 0); a release name with no space under a panel's title and a long
// folder name in the Maintenance journal, neither allowed to break inside a token; « Réaffecter… » opening
// a chooser that says no other account can receive; « La demande de Alice ».
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { accountsQuery } from "../../lib/account";
import type { PanelCache } from "../../ui/panel/contract";
import { FactRows } from "../../ui/fact-rows";
import { factName, sheetMeta } from "../../ui/variants";
import { journalRow } from "../maintenance/compose";
import { reassignOffered } from "../acquisition/reassign";
import { MediaLibraryFacts } from "./media-library-facts";

vi.mock("./season-list", () => ({ SeasonList: () => null }));
vi.mock("../acquisition/act-rights", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../acquisition/act-rights")>()),
  heldAcquisition: () => ({ requesters: [{ id: "a", name: "Alice" }, { id: "b", name: "Bob" }] }),
}));

type Props = Parameters<typeof MediaLibraryFacts>[0];

const SHOW: Props = {
  sheet: { kind: "show", title: "One Piece", owned: true, ids: { tvdb: 81797 } } as unknown as Props["sheet"],
  isFilm: false, owns: true, ownershipKnown: true, inFlight: false, followed: false, standing: "inactive",
  followTitle: "One Piece", seasons: [[1, 300, 2]], owned: { "1": [1, 2] }, offCatalogue: {}, own: 2, aired: 300,
  pct: 0, catalog: [], title: "One Piece", seasonsInFlight: false, seasonsFailed: false, failed: false,
  sheetInFlight: false, files: undefined,
};

/** The text of the library block over these figures. */
function blockText(props: Partial<Props>): string {
  void i18next.changeLanguage("fr");
  const html = renderToStaticMarkup(
    createElement(QueryClientProvider, { client: new QueryClient() }, createElement(MediaLibraryFacts, { ...SHOW, ...props })),
  );
  return html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
}

/** A panel cache holding this roster and nothing else. */
function cacheOf(ids: string[] | null): PanelCache {
  const roster = ids === null ? undefined : { accounts: ids.map((id) => ({ id, name: id, role: "member", rights: [] })) };
  return {
    held: <Result,>(key: readonly unknown[]) =>
      JSON.stringify(key) === JSON.stringify(accountsQuery.queryKey) ? (roster as unknown as Result) : undefined,
  };
}

describe("a show's completeness under one percent", () => {
  it("says « moins de 1 % » when episodes are held, never « 0 % » beside « Possédés 2 »", () => {
    const text = blockText({});
    expect(text).toContain(fr.screens.media.underOnePercent);
    expect(text).not.toContain("0 %");
  });

  it("keeps « 0 % » when nothing is held", () => {
    expect(blockText({ own: 0, seasons: [[1, 300, 0]], owned: {} })).toContain("0 %");
  });
});

describe("a long name with no space", () => {
  it("breaks inside the panel's line under its title", () => {
    expect(sheetMeta()).toContain("[overflow-wrap:anywhere]");
  });

  it("breaks inside a fact row's name only where the row asks it: the Maintenance journal's folder", () => {
    const journal = journalRow({ at: Date.parse("2026-12-01T10:00:00Z") / 1000, op: "delete", path: "/medias/movies/A.Very.Long.Folder.Name.2020.MULTi.1080p", title: null, actor: "disk-clean", runUid: null });
    const html = renderToStaticMarkup(createElement("ol", null, createElement(FactRows, { rows: [journal] })));
    expect(html).toMatch(/class="[^"]*\[overflow-wrap:anywhere\][^"]*" data-part="flux\/name"/);
  });

  it("leaves every other fact row's name as it was: accounts, roles, trackers, ranking", () => {
    expect(factName()).not.toContain("[overflow-wrap:anywhere]");
    const html = renderToStaticMarkup(createElement("ol", null, createElement(FactRows, { rows: [{ label: "Disk", value: "1" }] })));
    expect(html).not.toMatch(/class="[^"]*\[overflow-wrap:anywhere\][^"]*" data-part="flux\/name"/);
  });
});

describe("« Réaffecter… »", () => {
  it("is not offered when the roster holds no other account that can receive", () => {
    expect(reassignOffered(cacheOf(["a"]), "Silo")).toBe(false);
  });

  it("is offered when another account can receive", () => {
    expect(reassignOffered(cacheOf(["a", "b"]), "Silo")).toBe(true);
  });

  it("is offered while the roster is not read: the chooser reads it", () => {
    expect(reassignOffered(cacheOf(null), "Silo")).toBe(true);
  });

  it("says whose request it is with no « de » before a name", () => {
    expect(fr.panels.reassign.note).not.toMatch(/\bde \{\{name\}\}/);
  });
});
