// « Re-scraper » is said taken at the tap: its button busy, the ask in progress, one ask for two taps.
//
// WHAT MAKES THIS NON-VACUOUS. The ask is a promise the test holds open. While it is out the toast is read — it
// said nothing until the answer, « on ne sait pas si ça valide » (the operator, preprod, 2026-12-26) — and the
// button is read: it stayed as it was.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

type Said = { message: string; standing?: boolean };

const world = vi.hoisted(() => ({
  verbs: new Map<string, (subject: string, cell: never) => void>(),
  said: [] as { message: string; standing?: boolean }[],
  sent: 0,
  answer: null as null | ((value: unknown) => void),
}));

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (subject: string, cell: never) => void) => world.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: {
    show: (said: Said) => void world.said.push(said),
    hide: () => undefined,
    read: () => ({ message: world.said.at(-1) ?? null, shown: true, edge: "bottom" }),
  },
  panel: { redraw: () => undefined }, screens: undefined,
}));
vi.mock("../../app/popover-host", () => ({ popover: undefined }));
vi.mock("./popover-episode", () => ({ episodeSaying: () => null }));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  send: () => {
    world.sent += 1;
    return new Promise((resolve) => (world.answer = resolve));
  },
}));
vi.mock("../../lib/held-identity", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/held-identity")>()),
  heldIdentity: () => ({ title: TITLE, ids: { tmdb: "9101" }, kind: "movie" }),
}));

const TITLE = "Invented Film (2031)";
const { installMediaVerbs } = await import("./media-verbs");
installMediaVerbs({ refetchQueries: async () => undefined } as never);

/** Lets the promises already resolved run. */
async function settle(): Promise<void> {
  await new Promise((done) => setTimeout(done, 0));
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  world.said.length = 0;
  world.sent = 0;
});

describe("« Re-scraper », from the tap to the answer", () => {
  it("turns the button busy and says the ask in progress, asks once for two taps, then says what came", async () => {
    const attributes = new Set<string>();
    const button = {
      disabled: false,
      getAttribute: () => null,
      setAttribute: (name: string) => void attributes.add(name),
      removeAttribute: (name: string) => void attributes.delete(name),
    };
    const rescrape = world.verbs.get("rescrape")!;

    rescrape(TITLE, button as never);
    rescrape(TITLE, button as never);
    await settle();

    expect(world.said).toEqual([{ message: i18next.t("verbs.media.rescrapeTaken", { title: TITLE }), standing: true }]);
    expect(button.disabled).toBe(true);
    expect(attributes.has("aria-busy")).toBe(true);
    expect(world.sent).toBe(1);

    world.answer?.({ provider: "tmdb", providerId: "9101", queued: false, runUid: "run" });
    await settle();

    expect(world.said.at(-1)).toEqual({ message: i18next.t("verbs.media.rescrapeAsked", { title: TITLE }) });
    expect(button.disabled).toBe(false);
    expect(attributes.size).toBe(0);
  });
});
