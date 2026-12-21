// A release name given as a panel's title wraps at its separators, as a card's title does (row 529, D7).
//
// WHAT MAKES THIS NON-VACUOUS. A release name holds no space: the sheet's title overflowed the panel's right
// edge (« …1080p.WEB.x2 » on a desktop, « …1080p.\ » on a phone) because the heading broke nowhere. The
// assertion reads the `<wbr>` the title is written with, and the class that lets a token longer than the line
// break inside, so it fails on the markup the sheet drew before.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { PanelContent } from ".";
import type { PanelDescriptor } from "./contract";

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: {} }) }, useUiState: () => ({}) }));
vi.mock("../../lib/engine-drawing", () => ({ posterArtwork: () => ({ source: undefined, icon: "", label: "?" }), useEngineDrawing: () => ({ icons: {} }) }));

const RELEASE = "Env100.Proof.S04.MULTi.VFF.1080p.WEB.x264-FW";
const BROKEN = "Env100.<wbr/>Proof.<wbr/>S04.<wbr/>MULTi.<wbr/>VFF.<wbr/>1080p.<wbr/>WEB.<wbr/>x264-<wbr/>FW";

/** The markup of a sheet with a title, a poster beside it or not. */
function sheet(title: string, poster: boolean): string {
  const descriptor = { address: "follow:x", title, poster: poster ? { t: title, k: "show" } : undefined } as PanelDescriptor;
  return renderToStaticMarkup(createElement(PanelContent, { descriptor }));
}

describe("a sheet titled with a release name", () => {
  it.each([true, false])("breaks the title after each separator (poster: %s)", (poster) => {
    expect(sheet(RELEASE, poster)).toContain(`data-part="sheet/title">${BROKEN}</h2>`);
  });

  it("lets a token longer than the line break inside it", () => {
    expect(sheet(RELEASE, true)).toMatch(/class="[^"]*\[overflow-wrap:anywhere\][^"]*"[^>]*data-part="sheet\/title"|data-part="sheet\/title"[^>]*class="[^"]*overflow-wrap/);
  });

  it("leaves an ordinary title as it reads", () => {
    expect(sheet("Pluto", true)).toContain('data-part="sheet/title">Pluto</h2>');
  });
});
