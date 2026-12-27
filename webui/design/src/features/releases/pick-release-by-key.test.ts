// The release picker is addressed by the medium's KEY (rows 736, 643): its address carries the follow's key, and
// the take reads it there, never crossing the title again.
//
// WHAT MAKES THIS NON-VACUOUS. The identity the title would cross to is ANOTHER medium's (two media of one
// title), and two cards of the title are takeable: by the title alone the take went to the wrong follow, or was
// refused for a title two cards answer to. By the key it reaches the one card of that medium.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { createQueryClient } from "../../lib/query-client";

type Target = { followKey: string; acquisitionId: string | null };
type Card = {
  title: string; acquisitionId: string | null; ids?: Record<string, number>; kind?: string;
  season?: number | null; episode?: number | null;
};
const taken: [Target, string | undefined][] = [];
const said: string[] = [];
const opened: [string, string | undefined][] = [];
const verbs = new Map<string, (value: string, element?: HTMLElement) => void>();
let takeable: Card[] = [];

vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => void said.push(message) },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
  bridge: { back: () => undefined },
  screens: { releases: (title: string, key?: string) => void opened.push([title, key]) },
  redraw: () => undefined,
}));
vi.mock("../../lib/queue", () => ({
  queueNow: () => ({ takeable }),
  queueActions: {
    take: async (target: Target, releaseId?: string) => {
      taken.push([target, releaseId]);
      return "taken" as const;
    },
  },
}));
// The title crosses to ANOTHER medium of the same name: what the door must not read once it holds a key.
vi.mock("../../lib/held-identity", () => ({ heldIdentity: () => ({ ids: { tmdb: 999 }, kind: "movie" }) }));
vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<typeof import("../../lib/query-client")>()),
  read: async () => [],
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string, element?: HTMLElement) => void) => void verbs.set(name, run),
}));

const { installReleasesLookup, releasesKey } = await import("./queries");
await import("./verbs");

const client = createQueryClient();
installReleasesLookup(client);

/** Lets the door's take land. */
const settled = () => new Promise((done) => setTimeout(done, 0));

/**
 * Stands the picker's address in.
 *
 * @param key The follow key the address carries, or none.
 */
function at(key: string | null): void {
  vi.stubGlobal("window", {
    location: {
      pathname: `/releases/${encodeURIComponent("Dune")}`,
      search: key === null ? "" : `?key=${encodeURIComponent(key)}`,
    },
  });
}

describe("the release picker, addressed by the medium's key", () => {
  beforeEach(() => {
    taken.length = 0;
    said.length = 0;
    opened.length = 0;
    takeable = [
      { title: "Dune", acquisitionId: "wanted-1984", ids: { tmdb: 841 }, kind: "movie" },
      { title: "Dune", acquisitionId: "wanted-2021", ids: { tmdb: 438631 }, kind: "movie" },
    ];
    client.setQueryData(releasesKey("Dune", "", "tmdb:438631"),
      [{ id: "dune-1", name: "Dune 1", resolution: "1080p", source: "WEB-DL", language: "MULTi", season: null, episode: null }]);
  });

  afterEach(() => {
    client.clear();
    vi.unstubAllGlobals();
  });

  it("takes for the follow its address names, and the one card of that medium", async () => {
    at("tmdb:438631");

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toEqual([[{ followKey: "tmdb:438631", acquisitionId: "wanted-2021" }, "dune-1"]]);
    expect(said).toEqual([i18next.t("message.underWay", { act: "" }), i18next.t("verbs.releases.taken", { quality: "1080p WEB-DL MULTi", title: "Dune" })]);
  });

  it("names the episode's own card when two cards of one show are takeable", async () => {
    at("tvdb:42");
    takeable = [
      { title: "Dune", acquisitionId: "wanted-e1", ids: { tvdb: 42 }, kind: "show", season: 1, episode: 1 },
      { title: "Dune", acquisitionId: "wanted-e2", ids: { tvdb: 42 }, kind: "show", season: 1, episode: 2 },
    ];
    client.setQueryData(releasesKey("Dune", "", "tvdb:42"),
      [{ id: "e2", name: "Dune S01E02", resolution: "1080p", source: "WEB-DL", language: "MULTi", season: 1, episode: 2 }]);

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toEqual([[{ followKey: "tvdb:42", acquisitionId: "wanted-e2" }, "e2"]]);
  });

  it("opens the picker with the key its act carries beside the verb", () => {
    const element = { dataset: { followKey: "tmdb:438631" } } as unknown as HTMLElement;

    verbs.get("releases")?.("Dune", element);

    expect(opened).toEqual([["Dune", "tmdb:438631"]]);
  });
});
