// « Ajouter avec ce profil » sends one create carrying what was chosen, and the door to the page is offered to who may.
//
// WHAT MAKES THIS NON-VACUOUS. The verb is run on the element the page draws; a create that lost the choices would add
// the title under the profile it was meant to change, and nothing on screen would say so.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Replayed } from "../../lib/query-client";
import type { Right, Rights } from "../../lib/rights";
import { keepDraft, useScreenDraft } from "../../lib/screen-draft";

const verbs = new Map<string, (value: string, element: HTMLElement) => unknown>();
const created: unknown[][] = [];
const said: string[] = [];
let served: unknown = { came: "added", follow: {} };
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string, element: HTMLElement) => unknown) => void verbs.set(name, run),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => void said.push(message) }, panel: { close: () => undefined }, bridge: {}, icons: {}, dialog: undefined,
}));
vi.mock("../../lib/store-access", () => ({ store: { touch: () => undefined } }));
vi.mock("./queries", () => ({
  suggestions: undefined,
  followActions: { all: () => [], add: async (...sent: unknown[]) => { created.push(sent); return served; } },
}));

const heard: ((replayed: Replayed) => unknown)[] = [];
vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<typeof import("../../lib/query-client")>()),
  onReplayed: (listener: (replayed: Replayed) => unknown) => void heard.push(listener),
}));

await import("./follow-verbs");
const { profileDoor } = await import("./act-rights");

const act = (dataset: Record<string, string>) => ({ closest: () => null, dataset }) as unknown as HTMLElement;
const IDENTITY = { fkind: "movie", followIds: '{"tmdb":"438631"}' };

beforeEach(async () => {
  created.length = 0;
  said.length = 0;
  served = { came: "added", follow: {} };
  await i18next.changeLanguage("fr");
});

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

describe("a title others already asked for", () => {
  const add = () => verbs.get("follow")!("Dune", act({ ...IDENTITY, followProfile: '{"override":{"codecs":["x265"]}}' }));

  it("says which profile applies when the one chosen does not", async () => {
    served = { came: "added", follow: { profileOverride: { sources: ["BluRay"] }, subtitlesAccepted: true } };
    await add();
    expect(said).toHaveLength(1);
    expect(said[0]).toContain("était déjà demandé"); // french-ok: verbs.follows.profileKept
    expect(said[0]).toContain("VOSTFR acceptée · BluRay seulement"); // french-ok: what is in force

    served = { came: "added", follow: {} };
    await add();
    expect(said[1]).toBe(i18next.t("verbs.follows.profileKeptPlain", { title: "Dune" }));
  });

  it("names the floor in force, never « par défaut » beside one", async () => {
    served = { came: "added", follow: { quality: "1080p" } };
    await add();
    expect(said[0]).toBe(i18next.t("verbs.follows.profileKept", { title: "Dune", changes: `1080p ${i18next.t("screens.profile.orBetter")}` }));
  });

  it("says it too of an add made offline, once it has left", async () => {
    const left = (answer: object | undefined, profile?: object) => heard.forEach((listener) => void listener({
      key: "k", path: "/api/v1/acquisition/followed", body: { title: "Dune", ...(profile === undefined ? {} : { profile }) }, answer,
    }));
    const chosen = { override: { codecs: ["x265"] }, subtitlesAccepted: true };
    left({ profileOverride: { sources: ["BluRay"] } }, chosen);
    expect(said).toEqual([i18next.t("verbs.follows.profileKept", { title: "Dune", changes: "BluRay seulement" })]); // french-ok: what is in force

    // TAKEN, NOT CHOSEN, OR REFUSED: nothing of the profile to say.
    left({ profileOverride: { codecs: ["x265"] }, subtitlesAccepted: true }, chosen);
    left({ profileOverride: { sources: ["BluRay"] } });
    left(undefined, chosen);
    expect(said).toHaveLength(1);
  });

  it("says the add alone when the choices were taken", async () => {
    served = { came: "added", follow: { profileOverride: { codecs: ["x265"] } } };
    await add();
    expect(said).toEqual([i18next.t("verbs.follows.added", { title: "Dune" })]);
  });
});

describe("what was ticked before the add", () => {
  const PAGE = "/quality/tmdb:438631";
  const NOTHING = {};
  /** What a page at the title's address finds ticked. */
  const ticked = (page = PAGE) => renderToStaticMarkup(createElement(() => createElement("i", null, JSON.stringify(useScreenDraft(page, NOTHING)[0]))));

  // LEFT THERE, the page of the title now followed offered them as changes to save on a profile others share.
  it.each(["added", "held"])("is dropped once the add is %s", async (came) => {
    served = { came, follow: {} };
    keepDraft(PAGE, { floor: 720 });
    expect(ticked()).toContain("720");
    await verbs.get("follow")!("Dune", act({ fkind: "movie", followIds: '{"tmdb":"438631"}', followProfile: '{"floor":"720p"}' }));
    expect(ticked()).toBe("<i>{}</i>");
  });

  it("stays ticked when the add is refused, for the next try", async () => {
    // ANOTHER TITLE than the one the device keeps an add of: that one is not sent a second time.
    served = { came: "refused", follow: {} };
    keepDraft("/quality/tmdb:329865", { floor: 720 });
    await verbs.get("follow")!("Arrival", act({ fkind: "movie", followIds: '{"tmdb":"329865"}', followProfile: '{"floor":"720p"}' }));
    expect(created).toHaveLength(1);
    expect(ticked("/quality/tmdb:329865")).toContain("720");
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
