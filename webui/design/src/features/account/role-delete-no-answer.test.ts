// A role deleted with no answer from the network is not sent, is not held, and the roster is read
// again: a replay days later would remove the role from accounts re-assigned to it since
// (product-intent § 1; the table's `deleteRole`).
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import "../../i18n";
import fr from "../../i18n/fr.json";

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  verbs: new Map<string, (value: string) => void>(),
  sent: [] as unknown[][],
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
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async (...args: unknown[]) => {
    shown.sent.push(args);
    throw new TypeError("Failed to fetch");
  },
}));

const { installRosterVerbs } = await import("./roster-panels");
const { accountsQuery } = await import("../../lib/account");

describe("the role's deletion with no answer from the network", () => {
  beforeEach(() => {
    shown.toasts.length = 0;
    shown.sent.length = 0;
  });

  it("says it was not sent, and marks the roster stale", async () => {
    const client = new QueryClient();
    const invalidated = vi.spyOn(client, "invalidateQueries").mockResolvedValue();
    installRosterVerbs(client);

    shown.verbs.get("confirm-role-delete")!("friends");
    await vi.waitFor(() => expect(shown.toasts).toHaveLength(1));

    expect(shown.sent).toEqual([["DELETE", "/api/v1/roles/friends"]]);
    expect(shown.toasts).toEqual([i18next.t("verbs.acquisition.failed")]);
    expect(shown.toasts[0]).not.toBe(fr.screens.accounts.roleDelete.refused);
    expect(invalidated).toHaveBeenCalledWith({ queryKey: accountsQuery.queryKey, refetchType: "none" });
  });
});
