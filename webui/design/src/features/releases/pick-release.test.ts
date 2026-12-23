// A tap on the release picker takes a release of the title ON SCREEN, whichever list answered last (O-14).
//
// WHAT MAKES THIS NON-VACUOUS. The cache holds the lists of two titles and the one counting every release,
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
// THE TAKE IS BY THE IDS THE DOOR CROSSES (served-state P1): the screen's title is crossed to its follow's key,
// which this stands in for by answering the title itself, so what is read below is the title the door crossed.
vi.mock("../../lib/queue", () => ({
  queueNow: () => ({ takeable: [] }),
  queueActions: { take: (target: { followKey: string }, releaseId?: string) => void taken.push([target.followKey, releaseId]) },
}));
vi.mock("../../lib/follow-key", () => ({ followKeyOfTitle: async (title: string) => title }));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string) => void) => void verbs.set(name, run),
}));

const { installReleasesLookup } = await import("./queries");
await import("./verbs");

const client = createQueryClient();
installReleasesLookup(client);

/** Lets the door's crossing of the title to its key land. */
const settled = () => new Promise((done) => setTimeout(done, 0));

/** Caches the list of one title, as answered at *updatedAt*. */
function answered(title: string, id: string, updatedAt: number): void {
  client.setQueryData(["/api/v1/acquisition/releases", title],
    [{ id, name: `${title} ${id}`, resolution: "1080p", source: "WEB-DL", language: "MULTi" }], { updatedAt });
}

describe("a tap on the release picker", () => {
  beforeEach(() => {
    taken.length = 0;
    // The picker's address carries the title as the library wrote it, year and all.
    vi.stubGlobal("window", { location: { pathname: `/releases/${encodeURIComponent("Silo (2023)")}` } });
  });

  afterEach(() => {
    client.clear();
    vi.unstubAllGlobals();
  });

  it("takes the row of the title on screen though other lists were answered since", async () => {
    answered("Silo", "silo-1", 1_000);
    answered("Ted Lasso", "ted-1", 2_000);
    answered("", "any-1", 3_000);

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toEqual([["Silo (2023)", "silo-1"]]);
  });

  it("takes nothing when the title on screen has no list, whatever another title holds", async () => {
    answered("Ted Lasso", "ted-1", 2_000);

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toEqual([]);
  });
});
