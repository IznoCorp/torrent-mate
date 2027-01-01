// The block's wiring (row 536 D19, correction round 1): a failed read of the launched run is said.
//
// WHAT MAKES THIS NON-VACUOUS. The registered renderer is drawn over a query that answers the ask's uid and
// then FAILS the run's read; the block must say so, never « asked » (which it said forever before).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const held = vi.hoisted(() => ({
  run: { isError: true, error: undefined as unknown, data: undefined as unknown }, locks: undefined as unknown, asking: false,
}));

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: (options: { queryKey: readonly unknown[] }) =>
    options.queryKey[0] === "maintenance/asking-real" ? { data: held.asking }
      : options.queryKey[0] === "maintenance/launched"
      ? { data: { uid: "run-42", dry: false } }
      : options.queryKey[0] === "/api/v1/maintenance/locks" ? { data: held.locks }
      : { data: held.run.data, isError: held.run.isError, error: held.run.error },
  useQueryClient: () => ({ getQueryData: () => undefined, setQueryData: () => undefined }),
}));

import { rendererFor } from "../../ui/panel/contract";
import "./panel-outcome";

await i18next.changeLanguage("fr");

const drawn = (writes = false) =>
  renderToStaticMarkup(rendererFor("commandOutcome")!({ type: "commandOutcome", action: "library-status", writes } as never))
    .replaceAll("&#x27;", "'");

describe("the registered block over a failed read of the launched run", () => {
  it("says the command could not start when the server answers 404", () => {
    held.run = { isError: true, error: { status: 404, title: "Not Found", detail: "", code: "run.not_found" }, data: undefined };
    const html = drawn();
    // french-ok: the rendered words
    expect(html).toContain("n'a pas pu démarrer");
    expect(html).not.toContain("Demande envoyée"); // french-ok: the rendered words
  });

  it("says the read failed on any other failure", () => {
    held.run = { isError: true, error: { status: 503, title: "x", detail: "", code: "library.unavailable" }, data: undefined };
    const html = drawn();
    // french-ok: the rendered words
    expect(html).toContain("n'a pas pu être lu");
    expect(html).not.toContain("Demande envoyée"); // french-ok: the rendered words
  });

  it("still says asked while the read is not failed, and the run once it is read", () => {
    held.run = { isError: false, error: undefined, data: undefined };
    expect(drawn()).toContain("Demande envoyée"); // french-ok: the rendered words
    held.run = { isError: false, error: undefined, data: { outcome: "success", dryRun: false, outputTail: "ok" } };
    expect(drawn()).toContain("Terminée"); // french-ok: the rendered words
  });

  it("says a run that only deferred ended without handling everything, never « Échouée » (row 824)", () => {
    held.run = { isError: false, error: undefined, data: { outcome: "incomplete", dryRun: false, outputTail: "2 deferred", error: null } };
    const html = drawn();
    expect(html).toContain("Terminée sans tout traiter"); // french-ok: the rendered words
    expect(html).not.toContain("Échouée"); // french-ok: the rendered words
    expect(html).not.toContain("maintenance/outcome-error");
  });
});

describe("a real run asked, not answered yet", () => {
  it("is said so, never as the blank run before it", () => {
    held.run = { isError: false, error: undefined, data: { outcome: "success", dryRun: true, outputTail: "ok" } };
    held.asking = true;
    const html = drawn();
    held.asking = false;
    expect(html).toContain(i18next.t("panels.maintenance.outcome.askingReal"));
    expect(html).not.toContain(i18next.t("panels.maintenance.outcome.successDry"));
  });
});

// Dev, 2026-12-26: « une autre commande tient le pipeline » was said over a free pipeline.
describe("a run that waits", () => {
  it("says what holds it, read from the locks", () => {
    held.run = { isError: false, error: undefined, data: { runUid: "run-42", outcome: "queued", dryRun: false, outputTail: null } };
    held.locks = {
      pipelineLock: { held: true, stale: false, runUid: "other", holder: "maintenance", command: "library-gc" },
      sentinels: { pause: false },
    };
    expect(drawn(true)).toContain(i18next.t("screens.maintenance.actions.library-gc.title"));
    held.locks = { pipelineLock: { held: false, stale: false, runUid: null, holder: null, command: null }, sentinels: { pause: false } };
    expect(drawn(true)).toContain(i18next.t("panels.maintenance.waiting.turn"));
  });
});
