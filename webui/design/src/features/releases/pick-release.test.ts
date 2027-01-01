// A tap on the release picker takes a release of the medium ON SCREEN, whichever list answered last (O-14).
//
// WHAT MAKES THIS NON-VACUOUS. The cache holds the lists of two media and the one counting every release,
// and the one on screen is the OLDEST of them: the state a settled search leaves when it reads every cached
// list again and another title's answers last. The verb is run as the tap runs it, against the lookup the
// application installs.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";
import { createQueryClient } from "../../lib/query-client";

const taken: [string, string | undefined][] = [];
const verbs = new Map<string, (value: string) => void>();

vi.mock("../../lib/shell-doors", () => ({
  toast: { show: () => undefined },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
  bridge: { back: () => undefined },
  screens: {},
  redraw: () => undefined,
}));
vi.mock("../../lib/queue", () => ({
  queueNow: () => ({ takeable: [] }),
  queueActions: { take: (target: { followKey: string }, releaseId?: string) => void taken.push([target.followKey, releaseId]) },
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string) => void) => void verbs.set(name, run),
}));

const { installReleasesLookup, releasesKey } = await import("./queries");
await import("./verbs");

const client = createQueryClient();
installReleasesLookup(client);

/** Lets the take's answer land. */
const settled = () => new Promise((done) => setTimeout(done, 0));

/** Caches the list of one medium, as answered at *updatedAt*. */
function answered(key: string, id: string, updatedAt: number): void {
  client.setQueryData(releasesKey("", key),
    [{ id, name: id, resolution: "1080p", source: "WEB-DL", language: "MULTi" }], { updatedAt });
}

describe("a tap on the release picker", () => {
  beforeEach(() => {
    taken.length = 0;
    vi.stubGlobal("window", { location: { pathname: `/releases/${encodeURIComponent("Silo (2023)")}`, search: "?key=tvdb%3A1" } });
  });

  afterEach(() => {
    client.clear();
    vi.unstubAllGlobals();
  });

  it("takes the row of the medium on screen though other lists were answered since", async () => {
    answered("tvdb:1", "silo-1", 1_000);
    answered("tvdb:2", "ted-1", 2_000);
    answered("", "any-1", 3_000);

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toEqual([["tvdb:1", "silo-1"]]);
  });

  it("takes nothing when the medium on screen has no list, whatever another holds", async () => {
    answered("tvdb:2", "ted-1", 2_000);

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toEqual([]);
  });
});
