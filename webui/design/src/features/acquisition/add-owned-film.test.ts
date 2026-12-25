// A film the library already holds offers no « Remplacer » from the « + » screen: no server operation replaces it.
//
// WHAT MAKES THIS NON-VACUOUS. The result's panel announced « l'acquisition remplacera la version en place », its
// act « Ajouter… » raised a confirmation whose « Remplacer » marked the row added, toasted « Ajouté — la version en
// place sera remplacée » and sent NOTHING: `confirmadd` called no operation. A control is absent or it acts — the
// act is withdrawn until the server serves a replacement. A show the library holds is still followed: its follow
// brings the episodes that are missing and replaces nothing.
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import { registeredVerbNames } from "../../lib/verbs";
import { addVerb } from "./add-label";
import { beginVisit, setVisitMode } from "./add-visit";
import type { SearchResult, SearchResults } from "./types";
import "./panel-add";
import "./add-verbs";

const answered = vi.hoisted(() => ({ results: [] as unknown[] }));

vi.mock("./search-queries", () => ({
  searchResults: () => ({ total: answered.results.length, shown: answered.results.length, results: answered.results } as SearchResults),
}));

const ownedFilm = { title: "Dune", kind: "movie", year: 2021, owned: true, ids: { tmdb: 438631 } } as unknown as SearchResult;
const ownedShow = { title: "Silo", kind: "show", year: 2023, owned: true, ids: { tvdb: 403245 } } as unknown as SearchResult;

const NO_CACHE: PanelCache = { held: () => undefined };

/** The targets of the acts a result's panel offers. */
function actsOf(position: number): Record<string, unknown>[] {
  const descriptor = producerFor("add")?.(String(position), NO_CACHE);
  if (!descriptor) throw new Error("the result has no panel");
  const actions = (descriptor.blocs ?? []).flatMap((bloc) => (bloc && bloc.type === "actions" ? bloc.actions : []));
  return actions.flatMap((action) => (action ? [action.target as Record<string, unknown>] : []));
}

describe("a search result the library already holds", () => {
  beforeEach(() => {
    beginVisit();
    setVisitMode("follow");
    answered.results = [ownedFilm, ownedShow];
  });

  it("offers no add act for a film: nothing replaces it", () => {
    expect(actsOf(0).some((target) => "add" in target)).toBe(false);
    expect(actsOf(0).some((target) => "mediasheet" in target)).toBe(true);
  });

  it("never announces a replacement", () => {
    expect(JSON.stringify(producerFor("add")?.("0", NO_CACHE))).not.toMatch(/remplacera/);
  });

  it("registers no confirmation verb that sends nothing", () => {
    expect(registeredVerbNames()).not.toContain("confirmadd");
  });

  it("still follows a show it holds, with no ellipsis promising a question", () => {
    expect(actsOf(1).some((target) => "add" in target)).toBe(true);
    expect(addVerb(ownedShow)).toBe("Suivre"); // french-ok: the engine's own output, asserted
  });

  it("still associates a held film in the identify mode", () => {
    setVisitMode("identify");
    expect(actsOf(0).some((target) => "add" in target)).toBe(true);
  });
});
