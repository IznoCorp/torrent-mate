// An entry of the download client on none of the configured trackers, as the server
// answers it (`tracker: null`): no tracker named, no tracker filter, its panel and
// « Retirer » still its own.
import { describe, expect, it, vi } from "vitest";
import "../../i18n";
import "../../lib/unit-words";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import { factsOf } from "./panel-torrent";
import { alertOf, bindsEntry, type Download, type Obligation } from "./queries";
import { openRemoveConfirm } from "./remove-verb";
import { owedBy, torrentItemMarkup, torrentPanelAddress } from "./torrent-card";

const [seeded] = DOWNLOADS as unknown as Download[];
const untracked: Download = { ...seeded, tracker: null, crossSeed: null };

// OWED ON THE SAME HASH, to a tracker the entry's own announce does not name.
const owed: Obligation = {
  infoHash: untracked.infoHash, sourceTracker: "c411", title: null, dispatchedPath: null, minimumRatio: 1,
  requiredRatio: 1.1, seedRule: "time_or_ratio", minimumSeedTimeSeconds: 259200, observedRatio: null, accumulatedSeedTimeSeconds: null,
  ruleShown: "same", writtenRule: { seedRule: "time_or_ratio", minimumRatio: 1, minimumSeedTimeSeconds: 259200 },
  todayRule: { seedRule: "time_or_ratio", minimumRatio: 1, minimumSeedTimeSeconds: 259200 }, metEarlierAt: null,
  hitAndRunCount: null, addedAt: 1790601605, satisfiedAt: null, satisfiedBy: null, breachedAt: null,
  releasedAt: null, releasedBy: null, crossSeedOf: null,
};

const shown = vi.hoisted(() => ({ dialogs: [] as unknown[], downloads: [] as unknown[], obligations: [] as unknown[] }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ holds: () => true }),
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  dialog: { open: (descriptor: unknown) => shown.dialogs.push(descriptor) },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  sharedQueryClient: {
    ensureQueryData: ({ queryKey }: { queryKey: string[] }) => Promise.resolve(
      queryKey[0].endsWith("downloads") ? { downloads: shown.downloads } : { items: shown.obligations },
    ),
  },
}));

describe("an entry on no configured tracker", () => {
  it("is addressed by its hash with an empty tracker", () => {
    expect(torrentPanelAddress(untracked)).toBe(`torrent:${untracked.infoHash}:`);
  });

  it("is drawn with no tracker mark, and its swipe removes that entry", () => {
    const markup = torrentItemMarkup(untracked, undefined, false, () => undefined);

    expect(markup).not.toContain("torrents/tracker");
    expect(markup).not.toContain("null");
    expect(markup).toContain(`data-tracker=""`);
    expect(markup).toContain(`data-torrent-remove="${untracked.infoHash}:"`);
  });

  it("says no tracker among its facts", () => {
    const labels = factsOf(untracked, undefined).map((line) => line.c);

    expect(factsOf(seeded, undefined).map((line) => line.c).length).toBe(labels.length + 1);
    expect(labels.join(" · ").toLowerCase()).not.toContain("tracker");
  });

  it("owes what is owed on its hash, and a broken one is in alert", () => {
    expect(owedBy(untracked, [owed])).toBe(owed);
    const broken = { ...owed, breachedAt: 1790900000 };
    expect(alertOf([], [untracked], [broken]).breached.size).toBe(1);
  });

  it("is confirmed before removal without a tracker's name, its running obligation named", async () => {
    shown.downloads = [untracked];
    shown.obligations = [owed];

    openRemoveConfirm(untracked.infoHash, "");
    await new Promise((done) => setTimeout(done, 0));

    expect(shown.dialogs).toHaveLength(1);
    const words = JSON.stringify(shown.dialogs[0]);
    expect(words).not.toContain("null");
    expect(words).toContain("c411");
  });
});

describe("one hash on two trackers", () => {
  // REVIEW 1042 R1 FINDING 13: an entry binds its own tracker's obligation, never its twin's.
  const onC411: Download = { ...seeded, tracker: "c411", crossSeed: null };
  const onDraupnirr: Download = { ...seeded, tracker: "draupnirr.xyz", crossSeed: null };

  it("binds the obligation to the entry on its tracker alone", () => {
    expect(bindsEntry(owed, onC411)).toBe(true);
    expect(bindsEntry(owed, onDraupnirr)).toBe(false);
    expect(owedBy(onDraupnirr, [owed])).toBeUndefined();
  });

  it("marks the breach on the entry on its tracker alone", () => {
    const broken = { ...owed, breachedAt: 1790900000 };

    expect([...alertOf([], [onDraupnirr], [broken]).breached]).toEqual([]);
    expect([...alertOf([], [onC411, onDraupnirr], [broken]).breached]).toEqual([`${owed.infoHash}:c411`]);
  });
});
