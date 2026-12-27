// A rescrape the server refuses for a reason of its own is said with that reason (row 718).
//
// WHAT MAKES THIS NON-VACUOUS. The verb is the one the tap registry holds; the layer is made to refuse as the
// server does — a problem carrying the code `media.outside_sandbox` — and what the toast is handed is read. Before
// row 718 every refusal read the verb's generic « n'a pas abouti »: the first case goes red on it. A refusal with
// no code the interface words keeps the verb's own sentence (the second case).
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const world = vi.hoisted(() => ({
  verbs: new Map<string, (subject: string, cell?: HTMLElement) => void>(),
  said: [] as string[],
  refusal: null as unknown,
}));

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (subject: string, cell?: HTMLElement) => void) => world.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: {
    // THE OUTCOMES: the standing sentence saying an act is in progress is read by `lib/act-taken.test.ts`.
    show: ({ message, standing }: { message: string; standing?: boolean }) => void (standing || world.said.push(message)),
  },
  panel: { redraw: () => undefined }, screens: undefined,
}));
vi.mock("../../app/popover-host", () => ({ popover: undefined }));
vi.mock("./popover-episode", () => ({ episodeSaying: () => null }));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  send: async () => {
    throw world.refusal;
  },
}));

const TITLE = "Invented Film (2031)";
const { installMediaVerbs } = await import("./media-verbs");
installMediaVerbs({ refetchQueries: async () => undefined } as never);

/** The act's button, carrying its medium's identity beside the verb. */
const BUTTON = {
  getAttribute: (name: string) =>
    ({ "data-provider": "tmdb", "data-provider-id": "9101", "data-kind": "movie" })[name] ?? null,
  setAttribute: () => undefined, removeAttribute: () => undefined,
} as unknown as HTMLElement;

/** Taps « Re-scraper les métadonnées » and lets the refused ask settle. */
async function rescrape(): Promise<void> {
  world.verbs.get("rescrape")?.(TITLE, BUTTON);
  await new Promise((settled) => setTimeout(settled, 0));
}

beforeEach(async () => {
  world.said.length = 0;
  await i18next.changeLanguage("fr");
});

describe("a refused rescrape", () => {
  it("says a medium outside this environment's folders in its own words", async () => {
    world.refusal = {
      status: 403, title: "Forbidden", detail: "outside", code: "media.outside_sandbox",
      params: { provider: "tmdb", providerId: "9101" },
    };
    await rescrape();
    expect(world.said).toEqual([i18next.t("refusals.media.outside_sandbox")]);
  });

  it("keeps the verb's own sentence for a refusal that carries no code", async () => {
    world.refusal = new Error("network down");
    await rescrape();
    expect(world.said).toEqual([i18next.t("verbs.media.rescrapeRefused", { title: TITLE })]);
  });

  it("keeps the verb's own sentence for a coded refusal the interface has no words for", async () => {
    world.refusal = { status: 403, title: "Forbidden", detail: "unworded", code: "media.invented_refusal", params: {} };
    await rescrape();
    expect(world.said).toEqual([i18next.t("verbs.media.rescrapeRefused", { title: TITLE })]);
  });
});
