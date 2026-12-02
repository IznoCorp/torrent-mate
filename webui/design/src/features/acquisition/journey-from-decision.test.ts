// The journey sheet opened on a medium no card serves reads its ladder by the journey its decision
// names (row 101, row 141).
//
// WHAT MAKES THIS NON-VACUOUS. Every read goes to the mock layer's own routes — the queue, the staging,
// the decisions and `readJourney` — over the seeded world, never a cache filled by hand; the sheet's
// stages are read by the journey panel's own registered need. The subjects are decisions' folders no
// card is titled or keyed by, so before a decision carried its `journeyId` the sheet drew no rung.
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { routes } from "../../mocks/handlers";
import { resolve, settled } from "../../mocks/router";
import { resetMockState } from "../../mocks/state";

/**
 * Answers one read from the mock layer's routes, as the interface's fetch would.
 *
 * @param path The address, under `/api/v1`.
 * @param query The query, if any.
 * @returns The answer's body.
 * @throws The refusal's body when the layer refuses.
 */
function answered(path: string, query?: URLSearchParams): unknown {
  const local = path.replace(/^\/api\/v1/, "");
  const found = resolve(routes(), "GET", local);
  if (found === null) throw new Error(`no route GET ${local}`);
  const answer = found.route.handle({ path: local, parameters: found.parameters, query: query ?? new URLSearchParams(), body: undefined });
  const { status, payload } = settled(200, answer as never);
  if (status >= 400) throw payload;
  return payload;
}

vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<typeof import("../../lib/query-client")>()),
  read: async (path: string, query?: URLSearchParams) => answered(path, query),
}));
vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: { show: () => undefined }, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }), touch: () => undefined },
}));

const { installQueueActions } = await import("../../lib/queue");
const { needsFor } = await import("../../ui/panel/contract");
await import("./panel-journey");

type Decision = { folder: string; journeyId: string | null };

const FURIOUS_FOLDER = "Furious.S01E01.MULTi.1080p.WEB-DL";
const ALABAMA_FOLDER = "The.Alabama.Solution.2025.1080p";
const UNCARRIED = "Obsession (2026)";

/**
 * The stages the journey sheet reads for a subject, by its own registered need.
 *
 * @param subject What the sheet was opened on.
 * @returns The stages.
 */
async function sheetStages(subject: string): Promise<unknown[]> {
  const need = needsFor("journey", subject).find((one) => one.queryKey[0] === "/api/v1/acquisition/journeys");
  if (need === undefined) throw new Error("the journey sheet declares no stages read");
  return (await need.queryFn()) as unknown[];
}

/** The decision the layer serves on a folder, in either list. */
function decisionOn(folder: string): Decision {
  const { pending, settled: done } = answered("/api/v1/decisions/") as { pending: Decision[]; settled: Decision[] };
  const found = [...pending, ...done].find((one) => one.folder === folder);
  if (found === undefined) throw new Error(`no decision on ${folder}`);
  return found;
}

beforeEach(() => {
  resetMockState();
  installQueueActions(new QueryClient());
});

describe("the journey sheet opened from a decision", () => {
  it.each([FURIOUS_FOLDER, ALABAMA_FOLDER])("draws the ladder of the journey the decision on %s names", async (folder) => {
    const { journeyId } = decisionOn(folder);
    expect(journeyId).toEqual(expect.any(String));
    const expected = answered(`/api/v1/acquisition/journeys/${encodeURIComponent(journeyId!)}`) as unknown[];

    const stages = await sheetStages(folder);

    expect(stages.length).toBeGreaterThan(0);
    expect(stages).toEqual(expected);
  });

  it("draws no rung where no tunnel carries the decision's folder", async () => {
    expect(decisionOn(UNCARRIED).journeyId).toBeNull();
    expect(await sheetStages(UNCARRIED)).toEqual([]);
  });
});
