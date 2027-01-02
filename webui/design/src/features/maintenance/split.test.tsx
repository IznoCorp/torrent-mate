// MAINTENANCE ON A DESKTOP (choice 5A of 2027-01-01): the rubrics stay beside the one chosen; what waited under
// them — the owed, the quarantine, the journal — is the row shown by default.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const held = vi.hoisted(() => ({
  beside: true, topic: "" as string | null, verbs: new Map<string, (value: string) => void>(),
  write: vi.fn(), replace: vi.fn(), record: vi.fn(),
}));
vi.mock("../../lib/beside", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/beside")>()),
  useBeside: () => held.beside, isBeside: () => held.beside,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", maintTopic: held.topic }), useStoreContent: () => 0,
  store: { read: () => ({ state: { page: "maint" } }), write: held.write },
}));
vi.mock("../../lib/account", () => ({ useRights: () => ({}) }));
vi.mock("./queries", () => ({
  useMaintenanceActions: () => ({ data: [{ id: "a", group: "clean", risk: "safe", duration: "s" }] }),
  useDeletionJournal: () => ({ data: [] }),
}));
vi.mock("./compose", () => ({ actionLine: () => "line", actionWords: () => ({ title: "title" }) }));
vi.mock("./risks", () => ({ riskLabel: () => "risk" }));
vi.mock("./journal-list", () => ({ JournalList: () => "JOURNAL" }));
vi.mock("./owed", () => ({ OwedSection: () => "OWED" }));
vi.mock("./quarantine", () => ({ QuarantineSection: () => "QUARANTINE" }));
vi.mock("./checks", () => ({ CHECKS: "checks", Checks: () => "CHECKS", ChecksRow: () => null }));
vi.mock("./off-catalogue-acts", () => ({ mayAnswer: () => false, say: () => "" }));
vi.mock("./off-catalogue", () => ({ OFF_CATALOGUE: "off-catalogue", OffCatalogue: () => null, OffCatalogueRow: () => null }));
vi.mock("../../ui/fact-rows", () => ({ FactRows: () => null }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string) => void) => void held.verbs.set(name, run),
}));
vi.mock("../../lib/stacked-surface", () => ({ giveTheEntryBackFirst: () => () => undefined }));
vi.mock("../../lib/shell-doors", () => ({
  replaceAddress: held.replace, redraw: () => undefined, bridge: { record: held.record, back: vi.fn() },
}));

const { MaintenancePage } = await import("./page");
await import("./topic-verb");

const drawn = (): string => renderToStaticMarkup(createElement(MaintenancePage));
const row = (html: string, topic: string): string =>
  (html.match(/<button[^>]*data-part="topic"[^>]*>/g) ?? []).find((one) => one.includes(`data-maintopic="${topic}"`)) ?? "";

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  held.beside = true;
  held.topic = "overview";
  vi.clearAllMocks();
  vi.stubGlobal("history", { state: { tm: "nav" } });
  vi.stubGlobal("location", { pathname: "/maintenance" });
  vi.stubGlobal("document", { getElementById: () => null });
});

describe("the rubrics beside the one shown", () => {
  it("shows the journal and the quarantine by default, under a marked row of their own", () => {
    const html = drawn();
    expect(row(html, "overview")).toContain('aria-current="true"');
    expect(html).toContain("JOURNAL");
    expect(html).toContain("QUARANTINE");
  });

  it("shows the rubric chosen in their place, marked, the rubrics kept and no way back", () => {
    held.topic = "clean";
    const html = drawn();
    expect(row(html, "clean")).toContain('aria-current="true"');
    expect(row(html, "query")).not.toBe("");
    expect(html).not.toContain("JOURNAL");
    expect(html).not.toContain('data-part="screen/back"');
  });

  it("draws the narrow page as before: no row for the journal, which stands under the rubrics", () => {
    held.beside = false;
    held.topic = null;
    const html = drawn();
    expect(row(html, "overview")).toBe("");
    expect(html).toContain("JOURNAL");
    expect(html).not.toContain("aria-current");
  });

  it("stacks an arrival where the two do not stand side by side, the rubric read from its top", () => {
    held.beside = false;
    const port = { scrollTop: 480 };
    held.record.mockImplementationOnce(() => expect(port.scrollTop).toBe(480));
    vi.stubGlobal("document", { getElementById: () => port });
    held.verbs.get("maintopic")?.("scan");
    expect(held.record).toHaveBeenCalled();
    expect(port.scrollTop).toBe(0);
  });

  it("replaces the address when another rubric is chosen", () => {
    held.verbs.get("maintopic")?.("scan");
    expect(held.write).toHaveBeenCalledWith({ maintTopic: "scan" });
    expect(held.replace).toHaveBeenCalled();
    expect(held.record).not.toHaveBeenCalled();
  });
});
