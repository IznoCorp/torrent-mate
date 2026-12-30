// A staged folder several journeys share, as the choice reads it: every journey of it, or, where it holds files of
// accounts this one does not see, those of this account's own cards alone.
import { describe, expect, it, vi } from "vitest";

const MINE = { mediaId: "m1", journeyId: "j4" };
const OTHER_FOLDER = { mediaId: "m2", journeyId: "j9" };
const own = { label: "Owl · S04E01", videos: [{ name: "a.mkv", sizeBytes: 1 }], staying: [], holdsOthers: false };
let whole: unknown;

vi.mock("./query-client", async (original) => ({
  ...(await original<object>()),
  read: async (address: string) => (address.includes("journeyId=") ? own : whole),
  sharedQueryClient: {
    getQueryData: (key: string[]) => (key[0].includes("staging") ? undefined
      : { arrivals: [MINE, OTHER_FOLDER], inFlight: [MINE], blocked: [], takeable: [] }),
  },
}));

const { sharedFolderQuery } = await import("./staged-removal");

describe("a staged folder several journeys share", () => {
  it.each([
    ["every journey the server names", { label: "Owl", journeys: ["j4", "j5"], holdsOthers: false }, ["j4", "j5"], ["j4", "j5"], false],
    ["its own cards' alone, others' files being there", { label: "Owl", journeys: null, holdsOthers: true }, [], ["j4"], true],
    ["none, for a folder of one", { label: "Owl", journeys: ["j4"], holdsOthers: false }, [], [], false],
  ])("offers %s", async (_what, served, journeys, parts, others) => {
    whole = served;
    const read = await sharedFolderQuery("m1").queryFn();
    expect([read.journeys, read.parts.map((one) => one.journeyId), read.others]).toEqual([journeys, parts, others]);
  });
});
