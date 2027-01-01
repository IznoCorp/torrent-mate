// THE PANEL BESIDE ITS LIST: the same sheet, no layer of its own.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const held = vi.hoisted(() => ({ state: {} as Record<string, unknown> }));
vi.mock("../app/layers", () => ({ closeLayers: () => undefined }));
vi.mock("../app/rail", () => ({ isDesktop: () => true }));
vi.mock("../lib/store-access", () => ({ useUiState: () => held.state }));
vi.mock("./panel", () => ({ PanelContent: ({ descriptor }: { descriptor: { title: string } }) => descriptor.title }));

const { Sheet } = await import("./sheet");
const drawn = () => renderToStaticMarkup(createElement(Sheet, { close: () => undefined }));
const sheetTag = () => /<div id="sheet"[^>]*>/.exec(drawn())?.[0] ?? "";
const detail = { key: "follow:tvdb:1", descriptor: { title: "Invented Show", blocs: [] }, state: "drawn" };

beforeEach(() => {
  held.state = { panelOpen: false };
});

describe("the sheet beside its list", () => {
  it("stands as a region named by its subject, neither open nor modal, without a scrim", () => {
    held.state = { panelOpen: false, dockedPanel: detail };
    expect(sheetTag()).toContain("data-docked");
    expect(sheetTag()).toContain('role="region"');
    expect(sheetTag()).toContain('aria-label="Invented Show"');
    expect(sheetTag()).not.toMatch(/data-open|aria-modal/);
    expect(/<div id="scrim"[^>]*>/.exec(drawn())?.[0]).not.toContain("data-open");
    expect(drawn()).toContain("Invented Show");
  });

  it("offers no handle to drag it away by", () => {
    held.state = { panelOpen: false, dockedPanel: detail };
    expect(drawn()).not.toMatch(/sheetgrab|sheet\/drag-band/);
  });

  it("gives its place to a panel opened over the page, which is a layer as ever", () => {
    held.state = { panelOpen: true, panelDescriptor: { title: "Filters", blocs: [] }, dockedPanel: detail };
    expect(sheetTag()).toMatch(/data-open/);
    expect(sheetTag()).toMatch(/role="dialog"/);
    expect(sheetTag()).not.toContain("data-docked");
    expect(drawn()).toContain("Filters");
  });

  it("says so when no row is there to show", () => {
    held.state = { panelOpen: false, dockedPanel: { key: null, descriptor: null, state: "drawn" } };
    expect(drawn()).toContain('data-part="sheet/nothing"');
  });

  it("takes no act on a detail that is no longer the chosen row's", () => {
    held.state = { panelOpen: false, dockedPanel: { ...detail, state: "waiting" } };
    expect(/<div id="sheetin"[^>]*>/.exec(drawn())?.[0]).toMatch(/inert/);
    expect(sheetTag()).toContain('aria-busy="true"');
  });
});
