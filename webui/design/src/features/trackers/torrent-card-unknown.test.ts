// A torrent's card says nothing of a figure that is not known: three lines of « inconnu » filled it on a phone. The
// panel says each of them.
import { describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import "../../lib/unit-words";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import { factsOf } from "./panel-torrent";
import type { Download } from "./queries";
import { torrentItemMarkup } from "./torrent-card";

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ holds: () => true }),
}));

const [seeded] = DOWNLOADS as unknown as Download[];
const KNOWN: Download = {
  ...seeded, crossSeed: null, state: "seeding", uploadRate: 0, downloadedBytes: 1000, uploadedBytes: 2000, swarmSeeds: 4, addedAt: 1_790_812_800,
};
const card = (entry: Download) => torrentItemMarkup(entry, undefined, false, () => undefined);
const say = (key: string) => i18next.t(`screens.torrents.${key}`);

describe("a figure a torrent's card does not know", () => {
  it.each([
    ["what it received and sent", { downloadedBytes: null }, "transfer", "volumesUnknown"],
    ["its rate", { state: "downloading", downloadRate: null }, "transfer", "rateUnknown"],
    ["its sources", { swarmSeeds: null }, "sources", "sourcesUnknown"],
  ] as [string, Partial<Download>, string, string][])("is not on the card, and is in the panel: %s", (_, over, part, words) => {
    expect(card(KNOWN)).toContain(`data-part="torrents/${part}"`);
    expect(card({ ...KNOWN, ...over })).not.toContain(`data-part="torrents/${part}"`);
    expect(factsOf({ ...KNOWN, ...over }, undefined).map((line) => line.v)).toContain(say(words));
  });

  it("is not on the card, and is in the panel: the day it was added", () => {
    expect(card(KNOWN)).toContain('data-part="torrents/added"');
    expect(card({ ...KNOWN, addedAt: null })).not.toContain('data-part="torrents/added"');
    expect(factsOf({ ...KNOWN, addedAt: null }, undefined).map((line) => line.v)).toContain(say("panel.unknown"));
  });
});
