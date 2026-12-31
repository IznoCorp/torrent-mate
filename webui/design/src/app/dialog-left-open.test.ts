// A confirmation left open closes, with words, once a right the account held as it opened is gone.
//
// WHAT MAKES THIS NON-VACUOUS. The host, the live rules and the cache are the real ones, and the network alone answers
// for itself: « Supprimer » stood on the screen of an account that could delete no more, and its tap was refused
// (accounts play, 2026-12-31). A right gained, or an account that could not be read, leaves it alone.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../lib/unit-words";

const seen = vi.hoisted(() => ({ state: {} as Record<string, unknown> }));
vi.mock("react-dom", () => ({ flushSync: (run: () => void) => run() }));
vi.mock("../lib/store-access", () => ({
  store: { read: () => ({ state: seen.state }), write: (moved: object) => void Object.assign(seen.state, moved) },
}));
vi.mock("./layers", () => ({ registerLayer: () => undefined, unwindLayer: () => undefined }));

const server = { rights: ["library.read", "library.delete"], status: 200 };
vi.stubGlobal("fetch", async () => {
  const body = { id: "a", name: "Ada", email: "", role: { id: "r", kind: "ordinary", rights: server.rights }, forbiddenWrites: [] };
  const answer = { ok: server.status < 400, status: server.status, json: async () => body, clone: () => answer, headers: new Headers() };
  return answer;
});

const { createQueryClient, installSharedQueryClient } = await import("../lib/query-client");
const { announce } = await import("../lib/relay-events");
const { accountQuery } = await import("../lib/account");
const doors = await import("../lib/shell-doors");
const { installDialogHost } = await import("./dialog-host");
const { installLiveUpdates } = await import("./live-updates");

const said: string[] = [];
const client = createQueryClient();
installSharedQueryClient(client);
doors.fillBridgeDoor({ pushLayer: () => undefined } as never);
doors.fillToastDoor({ show: ({ message }: { message: string }) => void said.push(message) } as never);
installDialogHost();
installLiveUpdates(client);

/** Opens a confirmation, then says the account's rights moved. */
async function moved(rights: string[], status = 200): Promise<void> {
  doors.dialog?.open({ heading: "Delete", body: [], actions: [] });
  Object.assign(server, { rights, status });
  announce({ id: "1-1", type: "AccountRightsChanged", data: {} });
  await new Promise((done) => setTimeout(done, 30));
}

describe("a confirmation left open", () => {
  beforeEach(async () => {
    Object.assign(server, { rights: ["library.read", "library.delete"], status: 200 });
    seen.state = {};
    said.length = 0;
    client.clear();
    await client.fetchQuery(accountQuery);
  });

  it("closes, and says so, once a right is gone", async () => {
    await moved(["library.read"]);
    expect(seen.state.dialogOpen).toBe(false);
    expect(said).toEqual([i18next.t("navigation.dialogWithdrawn")]);
  });

  it.each([["a right is gained", ["library.read", "library.delete", "system.view"], 200],
    ["the account cannot be read", ["library.read"], 503]])("stays where %s", async (_case, rights, status) => {
    await moved(rights, status);
    expect([seen.state.dialogOpen, said]).toEqual([true, []]);
  });
});
