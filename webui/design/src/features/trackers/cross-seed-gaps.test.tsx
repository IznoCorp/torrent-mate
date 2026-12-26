// The cross-seed's interface against a server that refuses, an engine switched off,
// a delay under a minute and an origin on no tracker (K6-G3 to K6-G9).
import { createElement } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../i18n";
import "../../lib/unit-words";
import fr from "../../i18n/fr.json";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import TRACKERS from "../../mocks/seeds/trackers.json";
import type { Schemas } from "../../lib/contract-schemas";
import { producerFor, rendererFor } from "../../ui/panel/contract";
import { openCutConfirm, openSwitchConfirm, openTitleConfirm } from "./cross-seed-verbs";
import { MediaCrossSeed } from "./media-cross-seed";
import "./panel-cross-seed";
import "./panel-torrent";
import { torrentItemMarkup } from "./torrent-card";
import type { Download, Tracker } from "./queries";

const [seeded] = DOWNLOADS as unknown as Download[];

// THE SENTENCES, WRITTEN OUT where the wording is the point.
const ALREADY_QUEUED = "déjà en file"; // french-ok: what a refusal that is no duplicate must not say
const THIRTY_SECONDS = "toutes les 30 s"; // french-ok: the delay's rendered line
const FIVE_MINUTES = "toutes les 5 min"; // french-ok: the delay's rendered line
const OUTSIDE = "retiré hors de TorrentMate"; // french-ok: the stop cause's rendered line
const BY_CUT = "coupé depuis ce torrent"; // french-ok: the sentence a removal outside must not say
const REMOVAL = "retrait"; // french-ok: the removal's own word, which no cross-seed refusal says
const LEAVES = "quitte qBittorrent"; // french-ok: what a cut keeping the torrent must not say
const LEAVE = "quittent qBittorrent"; // french-ok: the same, of several
// « on » with no tracker after it, or the word « null » for one.
const DANGLING = /null| sur (?=[<."]|$)| sur ,/; // french-ok: the preposition a missing tracker leaves behind

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  dialogs: [] as { actions: { run?: () => void }[]; body: unknown[] }[],
  invalidated: [] as unknown[],
  verbs: new Map<string, (value: string) => void>(),
  answer: undefined as unknown,
  refusal: undefined as unknown,
  held: false,
  downloads: [] as unknown[],
  obligations: [] as unknown[],
  trackers: [] as unknown[],
  quota: { used: 3, perDay: 20, delaySeconds: 30 },
}));

vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: {
    // THE OUTCOMES: the standing sentence saying an act is in progress is read by `lib/act-taken.test.ts`.
    show: ({ message, standing }: { message: string; standing?: boolean }) => void (standing || shown.toasts.push(message)),
  },
  dialog: { open: (descriptor: (typeof shown.dialogs)[number]) => shown.dialogs.push(descriptor) },
  panel: { redraw: () => undefined },
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string) => void) => shown.verbs.set(name, act),
}));
vi.mock("../../lib/query-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../lib/query-client")>();
  return {
    ...actual,
    send: async () => {
      if (shown.refusal !== undefined) throw shown.refusal;
      return shown.held ? actual.HELD : shown.answer;
    },
    sharedQueryClient: {
      invalidateQueries: ({ queryKey }: { queryKey: unknown }) => shown.invalidated.push(queryKey),
      ensureQueryData: ({ queryKey }: { queryKey: string[] }) => Promise.resolve(
        queryKey[0].endsWith("downloads") ? { downloads: shown.downloads } : { items: shown.obligations },
      ),
      getQueryData: () => ({ downloads: shown.downloads }),
    },
  };
});
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTrackers: () => ({ data: shown.trackers }),
  useDownloads: () => ({ data: { downloads: shown.downloads, crossSeedQuota: shown.quota } }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => true }),
  heldRights: () => ({ holds: () => true }),
}));

/**
 * One pair, searchable unless said otherwise.
 *
 * @param fields What differs.
 * @returns The pair.
 */
function pair(fields: Partial<Schemas["CrossSeedPair"]> = {}): Schemas["CrossSeedPair"] {
  return {
    tracker: "draupnirr.xyz", state: "noMatch", reason: null, candidate: null, via: null, trackerReason: null,
    uploadIssue: null, publication: null,
    waitReason: null, at: null, stoppedAt: null, stopCause: null, entryHash: null, adopted: false, entryShared: false,
    excluded: false, searching: false, uploading: false, ...fields,
  };
}

/**
 * The seeded origin, holding the pairs given.
 *
 * @param pairs Its pairs.
 * @param fields What else differs.
 * @returns The entry.
 */
function origin(pairs: Schemas["CrossSeedPair"][], fields: Partial<Download> = {}): Download {
  return { ...seeded, tracker: "c411", crossSeed: { pairs, titleExcluded: false }, ...fields };
}

/**
 * The tracker a pair names, its switch on, the engine on or off.
 *
 * @param engineEnabled The engine's own switch.
 * @returns The tracker.
 */
function tracker(engineEnabled: boolean): Tracker {
  return {
    ...(TRACKERS[0] as unknown as Tracker), name: "draupnirr.xyz", enabled: true, disabled: null,
    crossSeed: { enabled: true, acceptsUploads: false, engineEnabled, active: 0, failed: 0, lastInjectedAt: null },
  };
}

/**
 * The block of a torrent's panel, drawn over the entry held.
 *
 * @param entry The origin.
 * @returns Its markup.
 */
function block(entry: Download): string {
  shown.downloads = [entry];
  const render = rendererFor("crossSeed")!;
  return renderToStaticMarkup(createElement(() => render({
    type: "crossSeed",
    origin: { infoHash: entry.infoHash, name: entry.name, tracker: entry.tracker, progress: 1, seeding: true },
    pairs: entry.crossSeed!.pairs,
    titleExcluded: false,
  } as never)));
}

/** Lets the gesture's answer land. */
const landed = () => new Promise((done) => setTimeout(done, 0));

/** Opens a confirmation and takes it. */
async function confirm(open: () => void): Promise<void> {
  open();
  await landed();
  shown.dialogs.at(-1)!.actions[0].run!();
  await landed();
}

beforeEach(() => {
  shown.toasts = [];
  shown.dialogs = [];
  shown.invalidated = [];
  shown.answer = undefined;
  shown.refusal = undefined;
  shown.held = false;
  shown.obligations = [];
  shown.trackers = [tracker(true)];
  shown.quota = { used: 3, perDay: 20, delaySeconds: 30 };
  shown.downloads = [origin([pair({ state: "active", entryHash: "a".repeat(40) })])];
});

// ROW 1005: a confirmation names an obligation it ends only when the server judges it unmet — met by the
// seed time with no `satisfiedAt` (met since a stricter rule bound it) is met, never « en cours »; met
// earlier under a looser rule is owed again, and is named.
describe("a cross-seed confirmation names the obligations the server judges unmet", () => {
  const CASES: [string, Partial<Schemas["Obligation"]>, boolean][] = [
    ["running", {}, true],
    ["met by the seed time, with no satisfiedAt", { satisfiedBy: "seedTime" }, false],
    ["met earlier, owed again under today's rule", { metEarlierAt: 1790700000 }, true],
    ["met, then stamped by a breach", { satisfiedAt: 1790900000, satisfiedBy: "ratio", breachedAt: 1790950000 }, false],
    // REVIEW a1, finding 2: a broken, a released and a met-by-ratio obligation is not running either.
    ["broken", { breachedAt: 1790950000 }, false],
    ["released", { releasedAt: 1790960000, releasedBy: "removedHere" }, false],
    ["met by the ratio, with no satisfiedAt", { satisfiedBy: "ratio" }, false],
    ["met by the ratio, dated", { satisfiedAt: 1790900000, satisfiedBy: "ratio" }, false],
  ];

  it.each(CASES)("an obligation %s", async (_name, fields, named) => {
    shown.downloads = [origin([pair({ state: "active", entryHash: "a".repeat(40) })])];
    shown.obligations = [{
      infoHash: "a".repeat(40), sourceTracker: "draupnirr.xyz", title: "Owed",
      satisfiedAt: null, satisfiedBy: null, metEarlierAt: null, breachedAt: null, releasedAt: null, ...fields,
    }];

    openCutConfirm(seeded.infoHash, "draupnirr.xyz");
    openTitleConfirm(seeded.infoHash);
    openSwitchConfirm("draupnirr.xyz");
    await landed();

    expect(shown.dialogs.map((dialog) => JSON.stringify(dialog.body).includes("Owed"))).toEqual([named, named, named]);
  });
});

// ROW 1019: an obligation whose rules are not written is still named by the three gestures that would end it,
// in the Trackers' words — never « en cours », nor a duration it does not owe.
describe("a cross-seed confirmation says the rules unwritten of an obligation it ends", () => {
  it("names it in the three dialogs, with the sentence of the unknown rule", async () => {
    shown.downloads = [origin([pair({ state: "active", entryHash: "a".repeat(40) })])];
    shown.obligations = [{
      infoHash: "a".repeat(40), sourceTracker: "draupnirr.xyz", title: "Owed", seedRule: "unknown",
      satisfiedAt: null, satisfiedBy: null, metEarlierAt: null, breachedAt: null, releasedAt: null,
    }];

    openCutConfirm(seeded.infoHash, "draupnirr.xyz");
    openTitleConfirm(seeded.infoHash);
    openSwitchConfirm("draupnirr.xyz");
    await landed();

    const unwritten = fr.verbs.crossSeed.obligationUnwritten.replace("{{tracker}}", "draupnirr.xyz").replace("{{title}}", "Owed");
    expect(shown.dialogs.map((dialog) => JSON.stringify(dialog.body).includes(unwritten))).toEqual([true, true, true]);
    expect(shown.dialogs.map((dialog) => JSON.stringify(dialog.body).includes(fr.verbs.crossSeed.obligationBody)))
      .toEqual([false, false, false]);
  });
});

describe("a cut says the torrent stays when it does", () => {
  it.each(["adopted", "entryShared"] as const)("says an entry that is %s stays in qBittorrent", async (kept) => {
    shown.downloads = [origin([pair({ state: "active", entryHash: "a".repeat(40), [kept]: true })])];

    openCutConfirm(seeded.infoHash, "draupnirr.xyz");
    openTitleConfirm(seeded.infoHash);
    await landed();

    const [cut, title] = shown.dialogs.map((dialog) => JSON.stringify(dialog.body));
    const stays = (key: "cutBodyKept" | "titleKept") => fr.verbs.crossSeed[key].split("{{tracker}}").at(-1)!
      .split("{{trackers}}").at(-1)!.split(":")[0];
    expect(cut).toContain(stays("cutBodyKept"));
    expect(cut).not.toContain(LEAVES);
    expect(title).toContain(stays("titleKept"));
    expect(title).not.toContain(LEAVE);
  });

  it.each(["adopted", "entryShared"] as const)("announces no obligation ended that an %s entry keeps", async (kept) => {
    shown.downloads = [origin([pair({ state: "active", entryHash: "a".repeat(40), [kept]: true })])];
    shown.obligations = [{
      infoHash: "a".repeat(40), sourceTracker: "draupnirr.xyz", title: "Owed",
      satisfiedAt: null, satisfiedBy: null, metEarlierAt: null, breachedAt: null, releasedAt: null,
    }];

    openCutConfirm(seeded.infoHash, "draupnirr.xyz");
    openTitleConfirm(seeded.infoHash);
    openSwitchConfirm("draupnirr.xyz");
    await landed();

    // A switch stops every pair of its tracker: a shared entry leaves with the last, an adopted one never.
    expect(shown.dialogs.map((dialog) => JSON.stringify(dialog.body).includes("Owed")))
      .toEqual([false, false, kept === "entryShared"]);
  });
});

describe("a refused gesture says why, and no success (K6-G4)", () => {
  it("says a refused cut in its code's words", async () => {
    shown.refusal = { status: 409, code: "cross_seed.not_running" };

    await confirm(() => openCutConfirm(seeded.infoHash, "draupnirr.xyz"));

    expect(shown.toasts).toEqual([(fr.refusals as never as Record<string, Record<string, string>>).cross_seed.not_running]);
  });

  it("says a client away in the cross-seed's own words, never a removal's", async () => {
    shown.refusal = { status: 503, code: "download.client_unavailable" };

    await confirm(() => openTitleConfirm(seeded.infoHash));

    expect(shown.toasts).toHaveLength(1);
    expect(shown.toasts[0]).toContain("qBittorrent");
    expect(shown.toasts[0].toLowerCase()).not.toContain(REMOVAL);
  });

  it("says a refused undo, and no lift", async () => {
    shown.refusal = { status: 404, code: "download.not_found" };

    shown.verbs.get("cross-seed-include")!(`${seeded.infoHash}:draupnirr.xyz`);
    await landed();

    expect(shown.toasts).toHaveLength(1);
    expect(shown.toasts[0]).toContain("qBittorrent");
    expect(shown.toasts[0].toLowerCase()).not.toContain(REMOVAL);
  });

  it.each(["cross_seed.engine_off", "cross_seed.not_searchable"])(
    "never says « déjà en file » of a search refused %s", async (code) => {
      shown.refusal = { status: 409, code };

      shown.verbs.get("cross-seed-search")!(`${seeded.infoHash}:draupnirr.xyz`);
      await landed();

      expect(shown.toasts).toHaveLength(1);
      expect(shown.toasts[0]).not.toContain(ALREADY_QUEUED);
      expect(shown.toasts[0]).not.toContain(code);
    },
  );

  it("says « déjà en file » of a duplicate", async () => {
    shown.refusal = { status: 409, code: "cross_seed.duplicate" };

    shown.verbs.get("cross-seed-search-all")!(seeded.infoHash);
    await landed();

    expect(shown.toasts[0]).toContain(ALREADY_QUEUED);
  });

  it("claims nothing done while the write is held offline", async () => {
    shown.held = true;

    await confirm(() => openCutConfirm(seeded.infoHash, "draupnirr.xyz"));

    expect(shown.toasts).toEqual([fr.verbs.crossSeed.held]);
    expect(shown.invalidated).toEqual([]);
  });
});

describe("a gesture refreshes the sheet's block (K6-G9)", () => {
  it("asks the medium's cross-seed again after a cut", async () => {
    await confirm(() => openCutConfirm(seeded.infoHash, "draupnirr.xyz"));

    expect(shown.invalidated).toContainEqual(["/api/v1/media/cross-seed"]);
  });
});

describe("the engine off (K6-G3)", () => {
  it("offers no search on the panel, and says why", () => {
    shown.trackers = [tracker(false)];

    const html = block(origin([pair()]));

    expect(html).not.toContain("torrents/cross-seed-search");
    expect(html).toContain('data-part="torrents/cross-seed-engine-off"');
  });

  it("offers it, and says nothing of the engine, while it is on", () => {
    const html = block(origin([pair()]));

    expect(html).toContain("torrents/cross-seed-search");
    expect(html).not.toContain("torrents/cross-seed-engine-off");
  });

  it("draws no search drawer on the card", () => {
    expect(torrentItemMarkup(origin([pair()]), undefined, false, () => tracker(true)))
      .toContain("data-cross-seed-search-all");
    expect(torrentItemMarkup(origin([pair()]), undefined, false, () => tracker(false)))
      .not.toContain("data-cross-seed-search-all");
  });
});

describe("the delay between two searches (K6-G8)", () => {
  it("reads in seconds under two minutes, in minutes above", () => {
    expect(block(origin([pair()]))).toContain(THIRTY_SECONDS);
    shown.quota = { used: 3, perDay: 20, delaySeconds: 300 };
    expect(block(origin([pair()]))).toContain(FIVE_MINUTES);
  });
});

describe("an entry removed outside the application (K6-G5)", () => {
  it("is said so, never a cut from this torrent", () => {
    const html = block(origin([pair({ state: "stopped", stoppedAt: 1_789_862_400, stopCause: "gone" as never })]));

    expect(html).toContain(OUTSIDE);
    expect(html).not.toContain(BY_CUT);
  });
});

describe("an origin from none of the configured trackers (K6-G7)", () => {
  const untracked = () => origin([pair({ tracker: "draupnirr.xyz", state: "error", reason: "fetch_failed" })],
    { tracker: null });

  it("has its block on its panel", () => {
    const entry = untracked();
    const cache = {
      held: (key: string[]) => (key[0].endsWith("downloads") ? { downloads: [entry] } : { items: [] }),
    };

    const descriptor = producerFor("torrent")!(`${entry.infoHash}:`, cache as never)!;

    expect(descriptor.blocs!.map((one) => one?.type)).toContain("crossSeed");
  });

  it("names no tracker for the original, on its panel or on the sheet", () => {
    const entry = untracked();
    expect(block(entry)).toContain("Source : "); // french-ok: the refusal's rendered source line
    expect(block(entry)).not.toMatch(DANGLING);

    const client = new QueryClient();
    client.setQueryData(["/api/v1/media/cross-seed", "tmdb", "1"], {
      torrents: [{ infoHash: entry.infoHash, name: entry.name, tracker: null, pairs: [], titleExcluded: false }],
    });
    const sheet = renderToStaticMarkup(createElement(QueryClientProvider, { client },
      createElement(MediaCrossSeed, { provider: "tmdb", identifier: "1" })));
    expect(sheet).toContain('data-part="media/cross-seed-origin-name"');
    expect(sheet).not.toMatch(DANGLING);
  });

  it("confirms a cut and a title without naming one", async () => {
    shown.downloads = [origin([pair({ state: "active" })], { tracker: null })];

    openCutConfirm(seeded.infoHash, "draupnirr.xyz");
    openTitleConfirm(seeded.infoHash);
    await landed();

    expect(shown.dialogs).toHaveLength(2);
    expect(JSON.stringify(shown.dialogs.map((one) => one.body))).not.toMatch(DANGLING);
  });
});
