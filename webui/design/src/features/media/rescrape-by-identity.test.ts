// A rescrape asked from a follow's panel is addressed by the identity the act carries, never by its title.
//
// WHAT MAKES THIS NON-VACUOUS. Two media share one title; the cache answers the title with the FIRST of them
// (`heldIdentity`), and the panel was opened on the second. The verb read the title alone and asked the first
// medium's rescrape. The address asked is read off the wire. An act that carries no identity asks nothing: it
// asked the first medium held under its title.
import { beforeEach, describe, expect, it, vi } from "vitest";

const world = vi.hoisted(() => ({
  verbs: new Map<string, (subject: string, cell?: HTMLElement) => void>(),
  asked: [] as string[],
  sheets: [] as unknown[][],
}));

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (subject: string, cell?: HTMLElement) => void) => world.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: () => undefined }, panel: { redraw: () => undefined }, screens: { mediaSheet: (...opened: unknown[]) => void world.sheets.push(opened) },
}));
vi.mock("../../app/popover-host", () => ({ popover: undefined }));
vi.mock("./popover-episode", () => ({ episodeSaying: () => null }));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  // WHAT THE LISTS HOLD: the first of two media of one title.
  // No account is read here: nothing is withdrawn.
  sharedQueryClient: { getQueryData: () => undefined, getQueryCache: () => ({ getAll: () => [{ state: { data: {
    items: [{ title: "Invented Twin", poster: "first.jpg", ids: { tmdb: 1001 }, kind: "movie" }] } } }] }) },
  send: async (_method: string, path: string) => {
    world.asked.push(path);
    return { queued: true };
  },
}));

const TITLE = "Invented Twin";
const { installMediaVerbs } = await import("./media-verbs");
installMediaVerbs({ refetchQueries: async () => undefined } as never);

/** A panel button carrying its medium's identity beside the verb. */
function button(attributes: Record<string, string>): HTMLElement {
  return { getAttribute: (name: string) => attributes[name] ?? null } as unknown as HTMLElement;
}

/** Taps the rescrape and lets the ask settle. */
async function rescrape(cell?: HTMLElement): Promise<void> {
  world.verbs.get("rescrape")?.(TITLE, cell);
  await new Promise((settled) => setTimeout(settled, 0));
}

beforeEach(() => {
  world.asked.length = 0;
  world.sheets.length = 0;
});

describe("the follow panel's rescrape", () => {
  it("asks the medium the act names, not the first one of its title", async () => {
    await rescrape(button({ "data-provider": "tvdb", "data-provider-id": "2002", "data-kind": "show" }));
    expect(world.asked).toEqual(["/api/v1/media/tvdb/2002/rescrape?kind=show"]);
  });

  it("asks nothing for an act that carries none: a title names no medium", async () => {
    await rescrape(button({}));
    expect(world.asked).toEqual([]);
  });
});

describe("a sheet opened by the identity its act carries", () => {
  const open = (id: string, kind: string) => {
    world.verbs.get("mediasheet")?.(TITLE, button({ "data-provider": "tmdb", "data-provider-id": id, "data-kind": kind }));
    return world.sheets.at(-1);
  };

  it("draws the poster the cache holds of that very medium on its first frame", () => {
    expect(open("1001", "movie")).toEqual([TITLE, { title: TITLE, poster: "first.jpg", ids: { tmdb: "1001" }, kind: "movie" }]);
  });

  it.each([["2002", "movie"], ["1001", "show"]])("never lends it another's (%s, %s)", (id, kind) => {
    expect(open(id, kind)).toEqual([TITLE, { title: TITLE, poster: null, ids: { tmdb: id }, kind }]);
  });

  it("carries nothing for an act that names no identity, so that no sheet is guessed", () => {
    world.verbs.get("mediasheet")?.(TITLE, button({}));
    expect(world.sheets.at(-1)).toEqual([TITLE]);
  });
});
