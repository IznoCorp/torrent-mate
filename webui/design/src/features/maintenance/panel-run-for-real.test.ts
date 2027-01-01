// « Lancer pour de vrai » as the panel draws it: closed with its reason where the button is,
// open under what the trial named, in both languages (O-3 = A).
//
// WHAT MAKES THIS NON-VACUOUS. One view is drawn over each state; only the open one has a
// button that can be pressed, and each closed one says its own sentence and no other's.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { producerFor } from "../../ui/panel/contract";
import "./panel-action";
import { RealRunView } from "./panel-run-for-real";
import type { RealRun } from "./trial";

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: {} }) }, useUiState: () => ({}) }));
vi.mock("../../lib/engine-drawing", () => ({ posterArtwork: () => null, useEngineDrawing: () => ({ icons: {} }) }));

const TRIAL = { runUid: "trial", endedAt: Date.parse("2026-12-08T13:00:00Z"), output: "would delete: Old Movie (1999)" };
const OPEN: RealRun = { kind: "open", trial: TRIAL, closesAt: TRIAL.endedAt + 30 * 60 * 1000 };

/** The block as markup, over one state. */
function drawn(state: RealRun, refusal: string | null = null): string {
  const html = renderToStaticMarkup(createElement(RealRunView, { state, refusal, asking: false, onRun: () => {} }));
  return html.replaceAll("&#x27;", "'").replaceAll("&quot;", "\"");
}

// The attribute, not the `disabled:` utility every action button carries in its class.
const pressable = (html: string) => !html.includes(" disabled=\"\"");

describe.each(["fr", "en"])("in %s", (language) => {
  const words = (key: string) => i18next.t(`panels.maintenance.real.${key}`);
  const mention = () => i18next.t("panels.maintenance.runForRealMention");

  it.each(["noTrial", "instance", "reading", "unreadable"] as const)("%s: closed, and says why", async (kind) => {
    await i18next.changeLanguage(language);
    const html = drawn({ kind });
    expect(pressable(html)).toBe(false);
    expect(words(kind)).not.toContain("panels.");
    expect(html).toContain(words(kind));
    // AND ON THE BUTTON ITSELF, where a pointer asks why.
    expect(html).toContain(`title="${words(kind)}"`);
    expect(html).not.toContain("maintenance/trial-output");
  });

  it("a trial too old: closed, and says it is older than 30 minutes", async () => {
    await i18next.changeLanguage(language);
    const html = drawn({ kind: "expired", trial: TRIAL });
    expect(pressable(html)).toBe(false);
    expect(html).toContain("30 minutes");
    expect(html).toContain(mention());
    expect(html).not.toContain(TRIAL.output);
  });

  it("a trial: open, under what the trial named", async () => {
    await i18next.changeLanguage(language);
    const html = drawn(OPEN);
    expect(pressable(html)).toBe(true);
    expect(html.indexOf(TRIAL.output)).toBeGreaterThan(-1);
    expect(html.indexOf(TRIAL.output)).toBeLessThan(html.indexOf("data-run-for-real"));
    expect(html).not.toContain(mention());
  });

  it("a trial that logged an error: said in the open, before the button", async () => {
    await i18next.changeLanguage(language);
    const output = "2026-12-27T09:45:08.607815 [error    ] library_clean.journal_store_unavailable error='disk I/O error'";
    const html = drawn({ ...OPEN, trial: { ...TRIAL, output } });
    expect(html).not.toContain("maintenance/raw-log");
    expect(html).toContain(i18next.t("panels.maintenance.outcome.loggedErrors", { count: 1 }));
    expect(html.indexOf("disk I/O error")).toBeGreaterThan(-1);
    expect(html.indexOf("disk I/O error")).toBeLessThan(html.indexOf("data-run-for-real"));
    expect(html).not.toContain(words("namedNothing"));
  });

  it("a trial that wrote nothing: open, and says so", async () => {
    await i18next.changeLanguage(language);
    const html = drawn({ ...OPEN, trial: { ...TRIAL, output: null } });
    expect(pressable(html)).toBe(true);
    expect(html).toContain(words("namedNothing"));
  });

  it.each([
    "maintenance.dry_run_first", "maintenance.duplicate", "maintenance.journal_unavailable",
    "maintenance.action_unknown", "right.missing", "instance.forbidden_write", "library.unavailable",
  ])("the server's refusal %s has its words, said under the button", async (code) => {
    await i18next.changeLanguage(language);
    expect(i18next.exists(`refusals.${code}`)).toBe(true);
    const said = i18next.t(`refusals.${code}`);
    const html = drawn(OPEN, said);
    expect(html).toContain("maintenance/real-refusal");
    expect(html.indexOf(said)).toBeGreaterThan(html.indexOf("data-run-for-real"));
  });
});

describe("the panel of a command", () => {
  const kindsOf = (risk: string) => {
    const action = { id: "library-clean", group: "clean", risk, long: true, dryRun: true, unavailable: null };
    const panel = producerFor("action")!("library-clean", { held: () => [action] } as never)!;
    return panel.blocs!.filter(Boolean).map((block) => block!.type);
  };

  it("offers the real run of a command that deletes, and of no other", () => {
    expect(kindsOf("destructive")).toContain("runForReal");
    expect(kindsOf("write")).not.toContain("runForReal");
  });
});

describe("the real run asked, not answered yet", () => {
  it("says so on the button that asked it", async () => {
    await i18next.changeLanguage("fr");
    const html = renderToStaticMarkup(createElement(RealRunView, { state: OPEN, refusal: null, asking: true, onRun: () => {} }));
    expect(html).toContain(i18next.t("panels.maintenance.asked"));
    expect(drawn(OPEN)).not.toContain(i18next.t("panels.maintenance.asked"));
  });
});
