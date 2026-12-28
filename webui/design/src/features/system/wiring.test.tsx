// Where Système's and Maintenance's words are WIRED: each helper is proven by its own test, and
// these fall when a surface stops calling it.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { reasonInWords } from "../../lib/reasons";

const LOCKS = {
  pipelineLock: { held: false, ageS: null, stale: false, pid: null, holder: null, command: null, runUid: null },
  sentinels: { pause: false, pauseAgeS: null },
  sweep: { status: "ready", orphans: [{
    path: "/medias/.ingest_tmp_Silo", prefix: ".ingest_tmp_", ageS: 90, disk: "staging", name: "Silo",
  }] },
};

const ACTIONS = [{ id: "library-clean", group: "clean", risk: "destructive", long: true, unavailable: null }];

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: (options: { queryKey: readonly unknown[] }) => {
    const address = options.queryKey[0];
    const data = address === "/api/v1/maintenance/locks" ? LOCKS
      : address === "/api/v1/maintenance/actions" ? ACTIONS : { total: 0, rows: [] };
    return { data, isError: false, isPending: false, isFetching: false, error: null, refetch: vi.fn() };
  },
}));
// The queue of the episodes the catalogue does not know is another subject's: this account does not read it.
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => false }),
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", maintTopic: "clean" }),
  useStoreContent: () => 0,
}));

/** The visible text of an element, in French. */
async function textOf(element: ReactElement): Promise<string> {
  await i18next.changeLanguage("fr");
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, element));
  return html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
}

describe("the words, where each surface draws them", () => {
  it("names a maintenance run's command at the head of its page", async () => {
    const { RunBody } = await import("./run-screen");
    const run = {
      runUid: "a", trigger: "web", dryRun: false, startedAt: "2026-08-14T05:08:22+00:00", endedAt: null,
      outcome: "success", durationS: 4, kind: "maintenance", command: "library-clean", steps: [], log: [],
    };
    expect(await textOf(createElement(RunBody, { run: run as never })))
      .toContain("Supprimer les restes des disques"); // french-ok: the rendered words
  });

  it("says what a temporary entry is left of on its row", async () => {
    const { LocksBlock } = await import("./locks");
    expect(await textOf(createElement(LocksBlock)))
      .toContain("arrivée interrompue"); // french-ok: the rendered words
  });

  it("names a temporary entry by its medium and its disk, never by its local path", async () => {
    const { LocksBlock } = await import("./locks");
    const text = await textOf(createElement(LocksBlock));
    expect(text).not.toContain("/medias");
    expect(text).toContain("Silo");
    expect(text).toContain(i18next.t("screens.system.disk.staging"));
  });

  it("agrees the pause that is off with its feminine name", async () => {
    const { LocksBlock } = await import("./locks");
    expect(await textOf(createElement(LocksBlock))).toContain(" inactive"); // french-ok: the rendered word
  });

  it("marks a long command on its row", async () => {
    const { MaintenancePage } = await import("../maintenance/page");
    expect(await textOf(createElement(MaintenancePage) as ReactElement))
      .toContain(i18next.t("screens.maintenance.mayBeLong").trim());
  });

  it("names each disk of a reason that lists several", async () => {
    await i18next.changeLanguage("fr");
    const said = reasonInWords({ code: "step.clean.rename_propagated", params: { disks: ["downloads", "disk_1"] } });
    expect(said).toContain(reasonInWords({ code: "step.clean.rename_propagated", params: { disks: ["downloads"] } }));
    expect(said).not.toContain("downloads");
  });
});
