// A take and an identification the outbox keeps are said kept ([850]).
//
// WHAT MAKES THIS NON-VACUOUS. The queue's actions are installed and called as their verbs call them;
// `send` answers the outbox's own mark. The take said « récupéré » at the tap and nothing after, and an
// identification answered « identified » to a caller that then said « identifié » — both over a write
// that had not left. The card stays out of the list: the optimistic write is the act still to happen.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "./unit-words";

const said: string[] = [];
const HELD = vi.hoisted(() => Symbol("test-held"));

vi.mock("./query-client", () => ({
  HELD,
  isRequestFailure: (failure: unknown) => typeof failure === "object" && failure !== null && "status" in failure,
  send: async () => HELD,
  read: async () => [],
}));
vi.mock("./follow-key", () => ({
  followKeyOfTitle: async () => "tvdb:1",
  followSegment: encodeURIComponent,
}));
vi.mock("./shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => said.push(message) },
}));
vi.mock("./store-access", () => ({ store: { read: () => ({ state: {} }), touch: () => undefined } }));

const { installQueueActions, queueKey, stagingKey } = await import("./queue");
const KEPT = i18next.t("verbs.acquisition.held");

describe("a queue act the outbox keeps", () => {
  let client: QueryClient;

  beforeEach(() => {
    said.length = 0;
    client = new QueryClient();
    client.setQueryData(queueKey(""), {
      takeable: [{ title: "Lucky", acquisitionId: "wanted-lucky" }],
      blocked: [{ title: "Folder", mediaId: "staged-1" }],
      inFlight: [],
      done: [],
    });
    client.setQueryData(stagingKey(""), { stuck: [], ready: [] });
    installQueueActions(client);
  });

  it("says a held take is kept", async () => {
    const actions = (await import("./queue")).queueActions;
    actions?.take({ followKey: "tvdb:1", acquisitionId: "wanted-lucky" });
    await vi.waitFor(() => expect(said).toHaveLength(1));

    expect(said).toEqual([KEPT]);
  });

  it("answers « held » to an identification, and says it is kept", async () => {
    const actions = (await import("./queue")).queueActions;
    const outcome = await actions?.resolve("Folder", "Chosen", "staged-1");

    expect(outcome).toBe("held");
    expect(said).toEqual([KEPT]);
  });
});
