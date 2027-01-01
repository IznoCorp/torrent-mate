// A tap on the release picker crosses its title to ids ONCE, at the door, and takes by those ids.
//
// WHAT MAKES THIS NON-VACUOUS. `pick-release.test.ts` stands the crossing in with the title itself, so it cannot
// say what reaches the take. Here the follow-key crossing is the real one (only the identity it reads and the
// follows' read are stood in), and the take records the ids it is handed. A door that took the first card of the
// title, or announced « taken » for a title no read identifies, fails below.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { createQueryClient } from "../../lib/query-client";

type Target = { followKey: string; acquisitionId: string | null };
const taken: [Target, string | undefined][] = [];
const said: string[] = [];
const followed: [string, string][] = [];
let left = 0;
const verbs = new Map<string, (value: string) => void>();
let takeable: { title: string; acquisitionId: string | null; ids: Record<string, number>; kind: string }[] = [];
// What the server answers the take with.
let outcome: "taken" | "held" | "refused" = "taken";

vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => void said.push(message) },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
  bridge: { back: () => void (left += 1) },
  screens: {},
  redraw: () => undefined,
}));
vi.mock("../../lib/queue", () => ({
  queueNow: () => ({ takeable }),
  queueActions: {
    take: async (target: Target, releaseId?: string, accepted?: (runUid: string) => void) => {
      taken.push([target, releaseId]);
      if (outcome === "taken") accepted?.("run-7");
      return outcome;
    },
  },
}));
vi.mock("../../lib/pick-end", () => ({ watchPick: (uid: string, title: string) => void followed.push([uid, title]) }));
vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<typeof import("../../lib/query-client")>()),
  read: async () => [],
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

/** A takeable card of the show the picker is open on, or of another medium of its title. */
const card = (acquisitionId: string | null, tvdb = 42, title = "Silo") =>
  ({ title, acquisitionId, ids: { tvdb }, kind: "show" });

/** Puts the picker's address on screen, naming a medium by its key or naming none. */
const openAt = (search: string) => vi.stubGlobal("window",
  { location: { pathname: `/releases/${encodeURIComponent("Silo")}`, search } });

const REFUSED = i18next.t("verbs.acquisition.refused");

describe("a tap on the release picker, by the key its address carries", () => {
  beforeEach(() => {
    taken.length = 0;
    said.length = 0;
    followed.length = 0;
    left = 0;
    outcome = "taken";
    takeable = [];
    client.setQueryData(releasesKey("", "tvdb:42"),
      [{ id: "silo-1", name: "Silo 1", resolution: "1080p", source: "WEB-DL", language: "MULTi" }]);
    openAt("?key=tvdb%3A42");
  });

  afterEach(() => {
    client.clear();
    vi.unstubAllGlobals();
  });

  it("hands the take the follow's key and the one card's acquisition id", async () => {
    takeable = [card("wanted-silo"), card("wanted-other", 43, "Other")];

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toEqual([[{ followKey: "tvdb:42", acquisitionId: "wanted-silo" }, "silo-1"]]);
    // In progress at the tap, retained once the server has answered, and the picker leaves with it.
    expect(said).toEqual([
      i18next.t("message.underWay", { act: "" }),
      i18next.t("verbs.releases.taken", { quality: "1080p WEB-DL MULTi", title: "Silo" }),
    ]);
    expect(left).toBe(1);
    // Accepted is not taken yet: its run is followed, and says why where it took nothing.
    expect(followed).toEqual([["run-7", "Silo"]]);
  });

  it("never says « retained » over a refusal, and leaves the picker standing", async () => {
    outcome = "refused";
    takeable = [card("wanted-silo")];

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toHaveLength(1);
    expect(said).toEqual([i18next.t("message.underWay", { act: "" })]);
    expect(left).toBe(0);
  });

  it("takes no card out of the queue for a direct add, which serves no acquisition id", async () => {
    takeable = [card(null)];

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toEqual([[{ followKey: "tvdb:42", acquisitionId: null }, "silo-1"]]);
  });

  it("takes the card of the medium on screen, never that of another of its title", async () => {
    takeable = [card("wanted-remake", 43), card("wanted-silo")];

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toEqual([[{ followKey: "tvdb:42", acquisitionId: "wanted-silo" }, "silo-1"]]);
  });

  it("refuses where two cards of the medium answer, and takes neither", async () => {
    takeable = [card("wanted-1"), card("wanted-2")];

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toEqual([]);
    expect(said).toEqual([REFUSED]);
  });

  it("takes nothing from an address that names no medium, whatever bears its title", async () => {
    openAt("");
    takeable = [card("wanted-silo")];

    verbs.get("pick-release")?.("0");
    await settled();

    expect(taken).toEqual([]);
    expect(said).toEqual([]);
    expect(left).toBe(0);
  });
});
