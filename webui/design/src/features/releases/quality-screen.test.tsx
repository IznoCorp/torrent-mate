// The quality screen's header over the GLOBAL profile: it names the profile in the operator's words, never its raw id.
//
// WHAT THIS HOLDS: Réglages' ranking screen and the global filter share this screen; the filter is opened under the id
// `global` and the header printed it (dev audit D21), and the « this follow only » line beside it was wrong too — the
// global profile applies to every follow. The sentences are written out here, not read back from the catalogue.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const route = vi.hoisted(() => ({ name: "global" }));
// What the releases read answers: the candidates on record for the title, or nothing while it is out.
const releases = vi.hoisted(() => ({ data: [] as unknown[] | undefined }));
vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ name: route.name }) }));
vi.mock("./queries", () => ({ useReleases: () => ({ data: releases.data }) }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../ui/icon", () => ({ Icon: () => null }));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({
    scen: "",
    profile: { min_resolution: null, required_audio: [], exclude_3d: false, require_known_resolution: false },
  }),
  writeUiState: vi.fn(),
}));
vi.mock("../../lib/shell-doors", () => ({ bridge: { back: vi.fn() } }));
vi.mock("../../lib/own-quality", () => ({ useFollowOf: () => undefined, setOwnQuality: vi.fn() }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ forbidden: [], holds: () => true }) }));
vi.mock("../../lib/query-client", () => ({ sharedQueryClient: undefined }));

/** The screen's bar note and its scope line, as the reader sees them. */
async function readQualityScreen(): Promise<{ note: string; text: string }> {
  await i18next.changeLanguage("fr");
  const { QualityScreen } = await import("./quality-screen");
  const html = renderToStaticMarkup(createElement(QualityScreen));
  const note = html.match(/<span class="[^"]*">([^<]*)<\/span><\/div><div[^>]*data-part="viewport"/)?.[1] ?? "";
  return { note, text: html.replace(/<[^>]*>/g, "").replace(/\s+/g, " ") };
}

describe("the quality screen opened on the global profile", () => {
  it("names the profile « profil par défaut », not its id", async () => {
    route.name = "global";
    const { note, text } = await readQualityScreen();
    expect(note).toBe("profil par défaut"); // french-ok: the header's name for the global profile
    expect(text).toContain("tous les suivis"); // french-ok: the global profile's scope line
    expect(text).not.toContain("ce suivi seulement"); // french-ok: the per-follow scope line it must not show
  });

  it("still names a follow's own profile by its title", async () => {
    route.name = "Dune";
    const { note, text } = await readQualityScreen();
    expect(note).toBe("Dune");
    expect(text).toContain("ce suivi seulement"); // french-ok: the per-follow scope line
  });
});

// « Candidats retenus » prints no fraction over an empty list (row 786, item g).
//
// WHAT MAKES THIS NON-VACUOUS. A card said « des releases existent, aucune ne passe le profil » and its quality page
// « Candidats retenus par ce profil 0 sur 0 »: the list is the candidates on record, empty here, and « 0 sur 0 » read
// as a search that found nothing.
describe("the quality screen's count of kept candidates", () => {
  const LABEL = "Candidats retenus par ce profil"; // french-ok: the row's label
  const NONE = "aucun candidat listé"; // french-ok: the words for an empty list

  it("says no candidate is listed, never « 0 sur 0 »", async () => {
    route.name = "Dune";
    releases.data = [];
    const { text } = await readQualityScreen();
    expect(text).toContain(`${LABEL}${NONE}`);
    expect(text).not.toContain("0 sur 0"); // french-ok: the fraction it must not print
  });

  it("keeps the fraction over a list that holds candidates", async () => {
    route.name = "Dune";
    releases.data = [{ resolution: "1080p", language: "VF" }, { resolution: "720p", language: "VO" }];
    const { text } = await readQualityScreen();
    expect(text).toContain(`${LABEL}2 sur 2`); // french-ok: the rendered fraction
    expect(text).not.toContain(NONE);
    releases.data = [];
  });

  it("prints no figure while the read is out", async () => {
    route.name = "Dune";
    releases.data = undefined;
    const { text } = await readQualityScreen();
    expect(text).not.toContain(NONE);
    expect(text).not.toMatch(/\d sur \d/); // french-ok: the fraction's shape
    releases.data = [];
  });
});
