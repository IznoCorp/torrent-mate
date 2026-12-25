// Cutting an account's access asks first; giving it back is sent on the tap.
//
// WHAT MAKES THIS NON-VACUOUS. The switch sent the cut on the tap: every session of the account was closed by a
// finger landing on a row (journeys of 2026-12-25). What was sent and what was asked are read after each tap.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import "../../i18n";

const shown = vi.hoisted(() => ({
  dialogs: [] as { actions: { run?: () => void; dismiss?: boolean }[] }[],
  verbs: new Map<string, (value: string) => void>(),
  sent: [] as unknown[][],
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: () => undefined },
  dialog: { open: (descriptor: never) => void shown.dialogs.push(descriptor), close: () => undefined },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
}));
vi.mock("../../lib/verbs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/verbs")>()),
  registerVerb: (name: string, run: (value: string) => void) => void shown.verbs.set(name, run),
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async (...args: unknown[]) => {
    shown.sent.push(args);
    return {};
  },
}));

const { installRosterVerbs, PART } = await import("./roster-panels");

describe("the switch of an account's access", () => {
  beforeEach(() => {
    shown.dialogs.length = 0;
    shown.sent.length = 0;
    const client = new QueryClient();
    vi.spyOn(client, "refetchQueries").mockResolvedValue();
    installRosterVerbs(client);
  });

  it("asks before cutting, and sends nothing on the tap", () => {
    shown.verbs.get("account-access")!(["a1", "false"].join(PART));

    expect(shown.sent).toEqual([]);
    expect(shown.dialogs).toHaveLength(1);
  });

  it("cuts once the confirmation is given", async () => {
    shown.verbs.get("account-access")!(["a1", "false"].join(PART));
    shown.dialogs[0].actions.find((action) => action.run !== undefined)!.run!();

    await vi.waitFor(() => expect(shown.sent).toHaveLength(1));
    expect(shown.sent[0]).toEqual(["PUT", "/api/v1/accounts/a1/access", { signInAllowed: false }]);
  });

  it("gives the access back on the tap, with no question", async () => {
    shown.verbs.get("account-access")!(["a1", "true"].join(PART));

    await vi.waitFor(() => expect(shown.sent).toHaveLength(1));
    expect(shown.dialogs).toEqual([]);
    expect(shown.sent[0]).toEqual(["PUT", "/api/v1/accounts/a1/access", { signInAllowed: true }]);
  });
});
