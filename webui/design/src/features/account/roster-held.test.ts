// A change of « Comptes » the outbox keeps is said kept, never « Enregistré. » ([850]).
//
// WHAT MAKES THIS NON-VACUOUS. The verbs are the installed ones, called as a tap calls them; `send`
// answers the outbox's own `HELD`. A role's change, a right's and a rename went on to « Enregistré. »
// over a write that had not left, and an access given back said nothing at all.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import "../../i18n";

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  verbs: new Map<string, (value: string) => void>(),
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) },
  dialog: { open: () => undefined, close: () => undefined },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
}));
vi.mock("../../lib/verbs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/verbs")>()),
  registerVerb: (name: string, run: (value: string) => void) => void shown.verbs.set(name, run),
}));
vi.mock("../../lib/query-client", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../lib/query-client")>();
  return { ...original, send: async () => original.HELD };
});

const { installRosterVerbs, PART } = await import("./roster-panels");

describe("a change of the roster the outbox keeps", () => {
  let client: QueryClient;

  beforeEach(() => {
    shown.toasts.length = 0;
    client = new QueryClient();
    vi.spyOn(client, "refetchQueries").mockResolvedValue();
    installRosterVerbs(client);
  });

  it.each([
    ["account-role", ["7", "admin"]],
    ["role-right", ["friends", "library.read", "true"]],
    ["account-access", ["7", "true"]],
  ])("%s says it is kept, and nothing is read again", async (verb, parts) => {
    shown.verbs.get(verb)!(parts.join(PART));
    await vi.waitFor(() => expect(shown.toasts).toHaveLength(1));

    expect(shown.toasts).toEqual([i18next.t("verbs.acquisition.held")]);
    expect(client.refetchQueries).not.toHaveBeenCalled();
  });
});
