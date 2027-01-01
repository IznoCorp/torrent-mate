// « Laisser tel quel » says what the server answered, never before it: a refusal is said, and the card comes back.
//
// WHAT MAKES THIS NON-VACUOUS. The act answered at the tap, before the server: a refusal nobody said left
// « mis de côté » on screen over a folder still asking for its answer. Its answer is read here as the caller reads it.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "./unit-words";

const net = vi.hoisted(() => ({ refusal: null as unknown, bodies: [] as unknown[], said: [] as string[] }));

vi.mock("./query-client", () => ({
  HELD: Symbol.for("test-held"),
  isRequestFailure: (failure: unknown) => typeof failure === "object" && failure !== null && "status" in failure,
  send: async (_method: string, _address: string, body: unknown) => {
    net.bodies.push(body);
    if (net.refusal !== null) throw net.refusal;
    return { ok: true };
  },
  read: async () => [],
}));
vi.mock("./shell-doors", () => ({ toast: { show: ({ message }: { message: string }) => net.said.push(message) } }));
vi.mock("./store-access", () => ({ store: { read: () => ({ state: {} }), touch: () => undefined } }));

const { installQueueActions, queueKey, stagingKey } = await import("./queue");

const FOLDER = { title: "Dune (2021)", mediaId: "0123456789abcdef" };
/** Lets the write and what follows it settle. */
const settled = () => new Promise((resume) => setTimeout(resume, 20));

describe("« Laisser tel quel »", () => {
  let client: QueryClient;

  beforeEach(async () => {
    net.refusal = null;
    net.bodies.length = 0;
    net.said.length = 0;
    client = new QueryClient();
    client.setQueryData(queueKey(""), { arrivals: [], inFlight: [], blocked: [FOLDER], takeable: [] });
    client.setQueryData(stagingKey(""), { stuck: [FOLDER], moving: [], settled: [] });
    installQueueActions(client);
  });

  it("sends the outcome « left » and says nothing more when the server takes it", async () => {
    expect(await (await import("./queue")).queueActions?.leave(FOLDER.title, FOLDER.mediaId)).toBe("left");
    await settled();
    expect(net.bodies).toEqual([{ outcome: "left" }]);
    expect(net.said).toEqual([]);
  });

  it("answers nothing for a folder no list holds, and sends nothing", async () => {
    expect((await import("./queue")).queueActions?.leave("Elsewhere", "ffffffffffffffff")).toBe(null);
    await settled();
    expect(net.bodies).toEqual([]);
  });

  it("is sent for the decision the arbitration draws while no list has been read yet", async () => {
    client.clear();
    client.setQueryData(["/api/v1/decisions/"], { pending: [{ id: "1", mediaId: FOLDER.mediaId }], settled: [] });
    expect(await (await import("./queue")).queueActions?.leave(FOLDER.title, FOLDER.mediaId)).toBe("left");
    expect(net.bodies).toEqual([{ outcome: "left" }]);
  });

  it("says a folder someone else dealt with already was, never that a medium is unknown", async () => {
    net.refusal = { status: 404, code: "media.not_found" };
    expect(await (await import("./queue")).queueActions?.leave(FOLDER.title, FOLDER.mediaId)).toBe("refused");
    await settled();
    expect(net.said).toEqual([i18next.t("acts.alreadyDone.sorted")]);
  });

  it("says the refusal", async () => {
    net.refusal = { status: 409, body: {} };
    expect(await (await import("./queue")).queueActions?.leave(FOLDER.title, FOLDER.mediaId)).toBe("refused");
    await settled();
    expect(net.said).toEqual([i18next.t("verbs.acquisition.refused")]);
  });
});
