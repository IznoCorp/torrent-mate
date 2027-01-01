// What only the holder of the advanced information reads: how a medium was identified.
//
// Everybody read « Identification », which the household does not need (operator, 2027-01-01). THE ACT IS NOT THE
// INFORMATION: « Corriger » keeps its own right, and its holder keeps the button without the facts.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../i18n";
import ACCOUNTS from "../../mocks/seeds/accounts.json";

const held = vi.hoisted(() => ({ rights: [] as string[], decisions: undefined as unknown }));

vi.mock("../../lib/account", () => ({
  useRights: () => ({
    known: true, id: "a", forbidden: [], holds: (right: string) => held.rights.includes(right),
    holdsAny: (rights: readonly string[]) => rights.some((right) => held.rights.includes(right)),
  }),
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }) }));
vi.mock("./decision-queries", async (original) => ({
  ...(await original<typeof import("./decision-queries")>()),
  useDecisions: () => ({ data: held.decisions, isPending: held.decisions === undefined, failureCount: 0, error: null, dataUpdatedAt: 1 }),
  useDecisionsAwaited: () => held.decisions === undefined,
}));

const { DecisionBlock } = await import("./decision-block");

const DECISION = {
  id: "d1", mediaId: null, folder: "An Invented Show", state: "resolved", kind: "show", settledBy: "engine", at: 1786317120, candidates: [{}, {}],
  choice: { provider: "tvdb", id: "9001", title: "An Invented Show", kind: "show", via: "pick" },
};
const drawn = (rights: readonly string[], decisions: unknown = { pending: [], settled: [DECISION] }): string => {
  held.rights = [...rights];
  held.decisions = decisions;
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(DecisionBlock, {
    subject: { title: "An Invented Show", ids: { tvdb: "9001" }, kind: "show", owned: true },
  })));
};
const READS = "acquisition.request";

describe("how a medium was identified", () => {
  beforeEach(() => vi.clearAllMocks());

  it("is told to who holds the advanced information", () => {
    expect(drawn([READS, "library.details"])).toContain('data-decision-part="count"');
  });

  it.each(ACCOUNTS.roles.filter((role) => role.id !== "admin").map((role) => [role.id, role.rights] as const))(
    "draws nothing for the role %s, read or still to come", (_role, rights) => {
      expect(drawn(rights)).toBe("");
      expect(drawn(rights, undefined)).toBe("");
    });

  it("leaves « Corriger » to who may correct, without the facts", () => {
    const html = drawn([READS, "pipeline.control"]);
    expect(html).toContain('data-part="decision/correct"');
    expect(html).not.toContain("data-decision-part");
    expect(drawn([READS, "pipeline.control"], undefined)).not.toContain('data-part="key-value"');
  });
});
