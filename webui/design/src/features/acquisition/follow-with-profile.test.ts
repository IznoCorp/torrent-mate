// « Ajouter avec ce profil » sends one create carrying what was chosen, and the door to the page is offered to who may.
//
// WHAT MAKES THIS NON-VACUOUS. The verb is run on the element the page draws; a create that lost the choices would add
// the title under the profile it was meant to change, and nothing on screen would say so.
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Right, Rights } from "../../lib/rights";

const verbs = new Map<string, (value: string, element: HTMLElement) => unknown>();
const created: unknown[][] = [];
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string, element: HTMLElement) => unknown) => void verbs.set(name, run),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: () => undefined }, panel: { close: () => undefined }, bridge: {}, icons: {}, dialog: undefined,
}));
vi.mock("../../lib/store-access", () => ({ store: { touch: () => undefined } }));
vi.mock("./queries", () => ({
  suggestions: undefined,
  followActions: { all: () => [], add: async (...sent: unknown[]) => { created.push(sent); return "added"; } },
}));

await import("./follow-verbs");
const { profileDoor } = await import("./act-rights");

const act = (dataset: Record<string, string>) => ({ closest: () => null, dataset }) as unknown as HTMLElement;
const IDENTITY = { fkind: "movie", followIds: '{"tmdb":"438631"}' };

beforeEach(() => void (created.length = 0));

describe("a title added with a profile of its own", () => {
  it("sends the choices with the create", async () => {
    await verbs.get("follow")!("Dune", act({ ...IDENTITY, followProfile: '{"override":{"codecs":["x265"]}}' }));
    expect(created).toHaveLength(1);
    expect(created[0]).toMatchObject([{ title: "Dune", kind: "movie", ids: { tmdb: "438631" } }, { override: { codecs: ["x265"] } }]);
  });

  it("sends none for an add that chose nothing", async () => {
    await verbs.get("follow")!("Dune", act(IDENTITY));
    expect(created[0][1]).toBeUndefined();
  });
});

describe("the door to the profile a title is added with", () => {
  const rights = (...held: Right[]): Rights => ({ holds: (one: Right) => held.includes(one) }) as unknown as Rights;
  const film = { title: "Dune", kind: "movie", ids: { tmdb: 438631, tvdb: 7 } };

  it("names the film by the key its follow will carry", () => {
    expect(profileDoor(film, rights("acquisition.request", "acquisition.quality.own"))?.target)
      .toEqual({ profile: "Dune", "follow-key": "tmdb:438631", kind: "movie" });
  });

  it("is offered to no one who could not use it, nor for a title nothing identifies", () => {
    expect(profileDoor(film, rights("acquisition.request"))).toBeNull();
    expect(profileDoor(film, rights("acquisition.quality.own"))).toBeNull();
    expect(profileDoor({ ...film, ids: null }, rights("acquisition.request", "acquisition.quality.own"))).toBeNull();
  });
});
