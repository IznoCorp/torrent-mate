// A secret written with no answer from the network is not held: it says it was not sent, the secrets
// read is marked stale (the write may have been delivered), and nothing is left in browser storage.
// An answered refusal keeps its own words and marks nothing (product-intent § 1; the table's `updateSecrets`).
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  verbs: new Map<string, (value: string) => void>(),
  marked: [] as unknown[],
  failure: undefined as unknown,
  sent: [] as unknown[][],
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) },
  dialog: { open: () => undefined, close: () => undefined },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
  redraw: () => undefined,
}));
vi.mock("../../lib/verbs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/verbs")>()),
  registerVerb: (name: string, run: (value: string) => void) => void shown.verbs.set(name, run),
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async (...args: unknown[]) => {
    shown.sent.push(args);
    throw shown.failure;
  },
  sharedQueryClient: {
    invalidateQueries: async (filter: unknown) => void shown.marked.push(filter),
    refetchQueries: async () => undefined,
    getQueryData: () => undefined,
  },
}));

await import("./secret-verbs");
const { secretsQuery } = await import("./queries");

describe("a secret written with no answer from the network", () => {
  beforeEach(() => {
    shown.toasts.length = 0;
    shown.marked.length = 0;
    shown.sent.length = 0;
  });

  it("says the removal was not sent, and marks the secrets read stale", async () => {
    shown.failure = new TypeError("Failed to fetch");

    shown.verbs.get("confirm-remove-secret")!("TMDB_API_KEY");
    await vi.waitFor(() => expect(shown.toasts).toHaveLength(1));

    expect(shown.sent).toEqual([["PUT", "/api/v1/config/secrets", { TMDB_API_KEY: "" }]]);
    expect(shown.toasts).toEqual([i18next.t("verbs.acquisition.failed")]);
    expect(shown.marked).toEqual([{ queryKey: secretsQuery.queryKey, refetchType: "none" }]);
  });

  it("says a refusal in its own words, and marks nothing", async () => {
    shown.failure = { status: 422, title: "refused" };

    shown.verbs.get("confirm-remove-secret")!("TMDB_API_KEY");
    await vi.waitFor(() => expect(shown.toasts).toHaveLength(1));

    expect(shown.toasts[0]).not.toBe(i18next.t("verbs.acquisition.failed"));
    expect(shown.marked).toEqual([]);
  });
});
