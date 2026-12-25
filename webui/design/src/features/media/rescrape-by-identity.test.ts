// A rescrape asked from a follow's panel is addressed by the identity the act carries, never by its title.
//
// WHAT MAKES THIS NON-VACUOUS. Two media share one title; the cache answers the title with the FIRST of them
// (`heldIdentity`), and the panel was opened on the second. The verb read the title alone and asked the first
// medium's rescrape. The address asked is read off the wire.
import { beforeEach, describe, expect, it, vi } from "vitest";

const world = vi.hoisted(() => ({
  verbs: new Map<string, (subject: string, cell?: HTMLElement) => void>(),
  asked: [] as string[],
}));

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (subject: string, cell?: HTMLElement) => void) => world.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: () => undefined }, panel: { redraw: () => undefined }, screens: undefined,
}));
vi.mock("../../app/popover-host", () => ({ popover: undefined }));
vi.mock("./popover-episode", () => ({ episodeSaying: () => null }));
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  send: async (_method: string, path: string) => {
    world.asked.push(path);
    return { queued: true };
  },
}));
// THE FIRST MEDIUM OF THE TITLE is what the cache answers a title with.
vi.mock("../../lib/held-identity", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/held-identity")>()),
  heldIdentity: () => ({ title: TITLE, ids: { tmdb: "1001" }, kind: "movie" }),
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
});

describe("the follow panel's rescrape", () => {
  it("asks the medium the act names, not the first one of its title", async () => {
    await rescrape(button({ "data-provider": "tvdb", "data-provider-id": "2002", "data-kind": "show" }));
    expect(world.asked).toEqual(["/api/v1/media/tvdb/2002/rescrape?kind=show"]);
  });

  it("still asks by the title's held identity for an act that carries none", async () => {
    await rescrape(button({}));
    expect(world.asked).toEqual(["/api/v1/media/tmdb/1001/rescrape?kind=movie"]);
  });
});
