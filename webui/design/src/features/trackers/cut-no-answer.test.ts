// A cross-seed cut and a whole title's exclusion remove a torrent, so with no answer from the network
// they are not held: the gesture says the outcome is unknown and reads the pair again, as the
// publication's gestures do. An exclusion of ONE tracker removes nothing and is held as before.
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../i18n";
import fr from "../../i18n/fr.json";

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  invalidated: [] as unknown[],
  held: false,
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: {
    // THE OUTCOMES: the standing sentence saying an act is in progress is read by `lib/act-taken.test.ts`.
    show: ({ message, standing }: { message: string; standing?: boolean }) => void (standing || shown.toasts.push(message)),
  },
  panel: { redraw: () => undefined },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  HELD: Symbol.for("test-held"),
  send: async () => {
    if (shown.held) return Symbol.for("test-held");
    throw new TypeError("Failed to fetch");
  },
  sharedQueryClient: { invalidateQueries: (filter: unknown) => shown.invalidated.push(filter) },
}));

const { gesture } = await import("./cross-seed-gesture");
const ORIGIN = "/api/v1/torrents/abc/cross-seed";

describe("a cross-seed gesture with no answer from the network", () => {
  beforeEach(() => {
    shown.toasts.length = 0;
    shown.invalidated.length = 0;
    shown.held = false;
    vi.stubGlobal("navigator", { onLine: true });
  });

  it.each([
    ["the cut of a pair", "POST", `${ORIGIN}/draupnirr.xyz/cut`, undefined],
    ["the exclusion of a whole title", "PUT", `${ORIGIN}/exclusions`, { tracker: null }],
  ] as const)("says the outcome of %s is unknown, and reads the pair again", async (_, method, path, body) => {
    await gesture(method, path, body, () => "done");

    expect(shown.toasts).toEqual([fr.verbs.crossSeed.uploadNoAnswer]);
    expect(shown.invalidated.length).toBeGreaterThan(0);
  });

  it("says nothing was sent, offline, for the cut", async () => {
    vi.stubGlobal("navigator", { onLine: false });
    await gesture("POST", `${ORIGIN}/draupnirr.xyz/cut`, undefined, () => "done");
    expect(shown.toasts).toEqual([fr.verbs.crossSeed.uploadOffline]);
  });

  it("still holds the exclusion of one tracker, and says it is held", async () => {
    shown.held = true;
    await gesture("PUT", `${ORIGIN}/exclusions`, { tracker: "draupnirr.xyz" }, () => "done");
    expect(shown.toasts).toEqual([fr.verbs.crossSeed.held]);
  });
});
