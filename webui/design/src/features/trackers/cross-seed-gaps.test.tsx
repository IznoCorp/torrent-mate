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
import { openCutConfirm, openTitleConfirm } from "./cross-seed-verbs";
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
  trackers: [] as unknown[],
  quota: { used: 3, perDay: 20, delaySeconds: 30 },
}));

vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) },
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
        queryKey[0].endsWith("downloads") ? { downloads: shown.downloads } : { items: [] },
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
    waitReason: null, at: null, stoppedAt: null, stopCause: null, entryHash: null, excluded: false, searching: false,
    uploading: false, ...fields,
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
  shown.trackers = [tracker(true)];
  shown.quota = { used: 3, perDay: 20, delaySeconds: 30 };
  shown.downloads = [origin([pair({ state: "active", entryHash: "a".repeat(40) })])];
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
