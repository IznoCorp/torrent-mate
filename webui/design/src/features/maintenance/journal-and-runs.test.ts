// Maintenance's journal, a command's ask and a run's trigger, as the server answers them.
//
// The journal holds overwrites and moves as well as deletions and is answered fifty
// rows at a time; an ask is answered « queued », dry or real.
import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import i18next from "../../lib/unit-words";
import { maintenanceRoutes } from "../../mocks/handlers/maintenance";
import { resolve } from "../../mocks/router";
import { installMaintenanceVerbs } from "./action-verbs";
import { deletionJournalQuery } from "./queries";

const shell = vi.hoisted(() => ({
  said: [] as string[],
  answered: [] as unknown[],
  run: (_identifier: string, _element: { dataset: Record<string, string> }) => {},
}));

/**
 * The mock layer's answer to one request.
 *
 * @param method The method.
 * @param address The address as the interface spells it.
 * @param body The request body, if any.
 * @returns What the handler answers.
 */
function answer(method: string, address: string, body?: unknown): unknown {
  const url = new URL(address, "http://mock");
  const path = url.pathname.replace("/api/v1", "");
  const found = resolve(maintenanceRoutes(), method, path);
  if (found === null) throw new Error(`no route ${method} ${path}`);
  return found.route.handle({ path, parameters: found.parameters, query: url.searchParams, body });
}

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, handler: typeof shell.run) => {
    if (name === "maintenance-run") shell.run = handler;
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => shell.said.push(message) },
  panel: { redraw: () => {}, produce: () => {} },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  read: async (path: string, query?: URLSearchParams) => answer("GET", `${path}?${query ?? ""}`),
  send: async (method: string, path: string, body?: unknown) => {
    const answered = answer(method, path, body);
    shell.answered.push(answered);
    return answered;
  },
}));

/**
 * A key's words in one language.
 *
 * @param language The language.
 * @param key The key.
 * @param values What the sentence interpolates.
 * @returns The sentence.
 */
const words = (language: string, key: string, values: Record<string, unknown> = {}) =>
  i18next.getFixedT(language)(key, values);

describe("the journal", () => {
  it("is titled for everything it holds, in both languages", () => {
    expect(words("fr", "screens.maintenance.journal")).toBe("Journal des modifications"); // french-ok: the rendered words
    expect(words("fr", "screens.maintenance.journalNote", { total: 3 }))
      .toContain("suppressions, remplacements, réécritures et déplacements"); // french-ok: the rendered words
    expect(words("en", "screens.maintenance.journal")).toBe("Library change log");
    expect(words("en", "screens.maintenance.journalNote", { total: 3 }))
      .toContain("deletions, overwrites, rewrites and moves");
  });

  it("is asked fifty rows at a time, until every row of its total is held", async () => {
    const { pages } = await new QueryClient().fetchInfiniteQuery({ ...deletionJournalQuery, pages: 10 });
    const rows = pages.flatMap((page) => page.rows);
    expect(pages[0].rows).toHaveLength(50);
    expect(rows).toHaveLength(pages[0].total);
    expect(rows.length).toBeGreaterThan(50);
    expect((answer("GET", "/api/v1/maintenance/destructive-log") as { rows: unknown[] }).rows).toHaveLength(50);
  });
});

describe("a command's ask", () => {
  it("is answered queued and said queued, dry or real", async () => {
    installMaintenanceVerbs(new QueryClient());
    shell.run("library-clean", { dataset: { dryRun: "true" } });
    shell.run("library-status", { dataset: { dryRun: "false" } });
    await vi.waitFor(() => expect(shell.said).toHaveLength(2));
    expect(shell.answered).toEqual([{ state: "queued", uid: null }, { state: "queued", uid: null }]);
    expect(shell.said).toEqual([
      "Essai à blanc en file — il ne modifiera rien. Suivez-le dans « Système ».", // french-ok: the rendered toast
      "Commande en file — suivez-la dans « Système ».", // french-ok: the rendered toast
    ]);
  });
});

describe("a run's trigger", () => {
  it("reads after its introduction, whatever the trigger", () => {
    const said = (language: string) => words(language, "screens.run.triggeredBy", {
      trigger: words(language, "screens.system.trigger.cli"),
    });
    expect(said("fr")).toBe("déclenchement : en ligne de commande"); // french-ok: the rendered line
    expect(said("en")).toBe("trigger: on the command line");
  });
});
