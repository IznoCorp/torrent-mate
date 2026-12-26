// The journey sheet never keeps an EMPTY answer ([765]).
//
// WHAT MAKES THIS NON-VACUOUS. The stages are read once and kept for ever (`staleTime: Infinity`), and
// the read answers an empty list when no card and no decision serves the id yet — a sheet opened the
// instant its acquisition was asked, before the queue's own read had it. That « nothing » was kept: the
// sheet opened again drew « aucune étape » under a card that had its ladder by then, until one of the
// four events that name a journey happened to arrive. An empty answer is a « not yet », read again at
// the next opening; a ladder that has rungs stands as every other read does.
import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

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

const { needsFor } = await import("../../ui/panel/contract");
await import("./panel-journey");

const SUBJECT = "4242";
const LADDER = [{ rung: "requested", state: "now", at: null }];

/**
 * The stages read the journey sheet declares for a subject.
 *
 * @returns The need.
 */
function stagesNeed() {
  const need = needsFor("ladder", SUBJECT).find((one) => one.queryKey[0] === "/api/v1/acquisition/journeys");
  if (need === undefined) throw new Error("the journey sheet declares no stages read");
  return need;
}

describe("the journey sheet's stages", () => {
  it("are read again at the next opening when the first answer was empty", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
    const answers: unknown[][] = [[], LADDER];
    const queryFn = vi.fn(async () => answers.shift() ?? LADDER);
    const need = { ...stagesNeed(), queryFn };

    await client.prefetchQuery(need);
    expect(client.getQueryData(need.queryKey)).toEqual([]);

    await client.prefetchQuery(need);
    expect(queryFn).toHaveBeenCalledTimes(2);
    expect(client.getQueryData(need.queryKey)).toEqual(LADDER);
  });

  it("stand once they hold a rung, as every other read does", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
    const queryFn = vi.fn(async () => LADDER);
    const need = { ...stagesNeed(), queryFn };

    await client.prefetchQuery(need);
    await client.prefetchQuery(need);
    expect(queryFn).toHaveBeenCalledTimes(1);
  });
});
