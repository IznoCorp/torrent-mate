// A season's ask is addressed by the follow key its act carried, and refused without one (served-state P1).
//
// WHAT MAKES THIS NON-VACUOUS. Two media of one title are two asks: the request goes to the path of the key
// given, and a null key sends nothing and says so — the verb never looks a key up from the title.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const shown: string[] = [];
const sent: string[] = [];

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  isRequestFailure: () => false,
  send: async (method: string, path: string) => {
    sent.push(`${method} ${path}`);
    return { season: 5, absorbedCount: 3, queued: false, reused: false, runUid: null };
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  panel: undefined,
  toast: { show: ({ message }: { message: string }) => shown.push(message) },
  followedTitles: undefined,
}));

const { askForSeason, grabSeason } = await import("./season-grab");
const { forgetFlights } = await import("../../lib/acts-in-flight");

describe("grabSeason addressed by key", () => {
  beforeEach(() => {
    shown.length = 0;
    sent.length = 0;
  });

  it("asks the season of the follow whose key the act carried", async () => {
    await grabSeason("Silo", 5, "tvdb:42");
    expect(sent).toEqual(["POST /api/v1/acquisition/follows/tvdb%3A42/seasons/5/grab"]);
  });

  it("sends nothing, and says the ask did not go through, when the act carried no key", async () => {
    await grabSeason("Silo", 5, null);
    expect(sent).toEqual([]);
    expect(shown).toHaveLength(1);
    expect(shown[0]).not.toBe(i18next.t("verbs.media.seasonAsked", { season: 5, count: 3, title: "Silo" }));
  });
});

describe("a double tap on a season", () => {
  const client = { getQueryData: () => undefined, refetchQueries: async () => undefined, invalidateQueries: async () => undefined, setQueryData: () => undefined } as never;

  it("asks once and says so once, its answer come between the two taps; another season is another ask", async () => {
    forgetFlights();
    shown.length = 0;
    sent.length = 0;
    await askForSeason(client, "Silo", 5, "tvdb:42");
    await askForSeason(client, "Silo", 5, "tvdb:42");
    expect(sent).toEqual(["POST /api/v1/acquisition/follows/tvdb%3A42/seasons/5/grab"]);
    expect(shown).toHaveLength(1);
    await askForSeason(client, "Silo", 6, "tvdb:42");
    expect(sent).toHaveLength(2);
  });
});
