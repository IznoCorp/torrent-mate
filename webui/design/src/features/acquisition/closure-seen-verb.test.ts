// « Marquer comme vu » says a short confirmation once the server has taken the mark (row 869, ii).
//
// WHAT MAKES THIS NON-VACUOUS. The verb is RUN as the card's foot runs it, over a send that answers, one that is
// held (offline) and one that refuses: only the answered mark is confirmed; a held one is not said as done (the
// outbox says it), and a refused one says its refusal alone.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const said: string[] = [];
const sent: string[] = [];
const verbs = new Map<string, (value: string, element?: unknown) => void>();
let answer: unknown = {};
let refused = false;

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  send: async (method: string, path: string) => {
    sent.push(`${method} ${path}`);
    if (refused) throw new Error("refused");
    return answer;
  },
  sharedQueryClient: {
    getQueriesData: () => [],
    setQueryData: () => undefined,
    invalidateQueries: async () => undefined,
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => said.push(message) },
  panel: { close: () => undefined },
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string, element?: unknown) => void) => void verbs.set(name, run),
}));

await import("./closure-verb");

/** Taps « Marquer comme vu » on a closed card carrying its journey, and lets the send settle. */
async function markSeen(): Promise<void> {
  verbs.get("closure-seen")?.("An Invented Film", { dataset: { journeyId: "tunnel-1" } });
  await new Promise((settle) => setTimeout(settle, 0));
}

describe("« Marquer comme vu »", () => {
  beforeEach(() => {
    said.length = 0;
    sent.length = 0;
    answer = {};
    refused = false;
  });

  it("confirms the mark once the server has taken it", async () => {
    await markSeen();
    expect(sent).toHaveLength(1);
    expect(said).toEqual([i18next.t("verbs.acquisition.closureSeen", { title: "An Invented Film" })]);
  });

  it("says the mark is kept, never done, while it is held in the outbox", async () => {
    answer = Symbol.for("test-held");
    await markSeen();
    expect(said).toEqual([i18next.t("verbs.acquisition.held")]);
  });

  it("says the refusal alone when the server refuses", async () => {
    refused = true;
    await markSeen();
    expect(said).toEqual([i18next.t("verbs.acquisition.closureSeenRefused", { title: "An Invented Film" })]);
  });
});
