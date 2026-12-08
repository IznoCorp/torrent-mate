// « Créer et publier un torrent » as K7 draws it: the sheet before anything is
// sent, one gesture that leaves now or not at all, each refusal in its words, the
// engine off, a publication that waits and one left without an answer (K7-G1 to
// G10).
import { createElement } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../i18n";
import "../../lib/unit-words";
import en from "../../i18n/en.json";
import fr from "../../i18n/fr.json";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import TRACKERS from "../../mocks/seeds/trackers.json";
import type { Schemas } from "../../lib/contract-schemas";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import { rendererFor } from "../../ui/panel/contract";
import { openCutConfirm, openTitleConfirm } from "./cross-seed-verbs";
import { openUploadConfirm } from "./publication-verbs";
import { MediaCrossSeed } from "./media-cross-seed";
import "./panel-cross-seed";
import type { Download, Tracker } from "./queries";

const [seeded] = DOWNLOADS as unknown as Download[];
const TRACKER = "draupnirr.xyz";
const SENT_AT = 1_789_862_400;

// WHAT AN UNANSWERED PUBLICATION MUST NEVER READ: the refusal's own sentence.
const REFUSED_WORDS = fr.screens.crossSeed.reasons.publish_failed;

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  dialogs: [] as unknown[],
  sent: [] as unknown[][],
  verbs: new Map<string, (value: string) => void>(),
  sheet: undefined as unknown,
  readFailure: undefined as unknown,
  refusal: undefined as unknown,
  during: undefined as (() => void) | undefined,
  redraws: 0,
  downloads: [] as unknown[],
  trackers: [] as unknown[],
}));

vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) },
  dialog: { open: (descriptor: unknown) => shown.dialogs.push(descriptor), isOpen: () => false },
  panel: { redraw: () => shown.redraws++ },
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string) => void) => shown.verbs.set(name, act),
}));
vi.mock("../../lib/query-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../lib/query-client")>();
  return {
    ...actual,
    send: async (...sent: unknown[]) => {
      shown.sent.push(sent);
      shown.during?.();
      if (shown.refusal !== undefined) throw shown.refusal;
      return {};
    },
    read: async () => {
      if (shown.readFailure !== undefined) throw shown.readFailure;
      return shown.sheet;
    },
    sharedQueryClient: {
      invalidateQueries: () => undefined,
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
  useDownloads: () => ({ data: { downloads: shown.downloads, crossSeedQuota: { used: 0, perDay: 20, delaySeconds: 30 } } }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => true }),
  heldRights: () => ({ holds: () => true }),
}));

/**
 * One pair, uploadable unless said otherwise.
 *
 * @param fields What differs.
 * @returns The pair.
 */
function pair(fields: Partial<Schemas["CrossSeedPair"]> = {}): Schemas["CrossSeedPair"] {
  return {
    tracker: TRACKER, state: "noMatch", reason: null, candidate: null, via: null, trackerReason: null,
    uploadIssue: null, publication: null, waitReason: null, at: null, stoppedAt: null, stopCause: null,
    entryHash: null, excluded: false, searching: false, uploading: false, ...fields,
  };
}

/**
 * A pair a publication left without an answer.
 *
 * @returns The pair.
 */
function unanswered(): Schemas["CrossSeedPair"] {
  return pair({
    state: "error", reason: "publish_failed", via: "upload", at: SENT_AT,
    publication: { status: "unanswered", sentAt: SENT_AT },
  });
}

/**
 * The seeded origin, seeding, holding the pairs given.
 *
 * @param pairs Its pairs.
 * @returns The entry.
 */
function origin(pairs: Schemas["CrossSeedPair"][]): Download {
  return { ...seeded, tracker: "c411", state: "seeding", progress: 1, crossSeed: { pairs, titleExcluded: false } };
}

/**
 * The pair's tracker, every switch on, the engine on or off.
 *
 * @param engineEnabled The engine's own switch.
 * @returns The tracker.
 */
function tracker(engineEnabled: boolean): Tracker {
  return {
    ...(TRACKERS[0] as unknown as Tracker), name: TRACKER, enabled: true, disabled: null,
    crossSeed: { enabled: true, acceptsUploads: true, engineEnabled, active: 0, failed: 0, lastInjectedAt: null },
  };
}

/**
 * A sheet that may be sent unless said otherwise.
 *
 * @param fields What differs.
 * @returns The sheet.
 */
function sheet(fields: Partial<Schemas["PublicationSheet"]> = {}): Schemas["PublicationSheet"] {
  return {
    tracker: TRACKER, digest: "digest-drawn", title: "Release.2026.MULTi.1080p.WEB.H264-TEAM", category: "Category-Words",
    language: "Language-Words", quality: "Quality-Words", nfo: "Complete name : Release.mkv", description: "A synopsis.",
    files: [{ name: "Release.2026.MULTi.1080p.WEB.H264-TEAM.mkv", size: 4_300_000_000 }], totalSize: 4_300_000_000,
    issues: [], ...fields,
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

/**
 * Markup as a reader reads it: React writes an apostrophe as an entity.
 *
 * @param html The markup.
 * @returns The same, its apostrophes written.
 */
const read = (html: string) => html.replaceAll("&#x27;", "'");

/** Lets the answers land. */
const landed = () => new Promise((done) => setTimeout(done, 0));

/** The last confirmation opened. */
const lastDialog = () => shown.dialogs.at(-1) as DialogDescriptor;

/** Opens the upload's confirmation over the held sheet. */
async function openUpload(): Promise<DialogDescriptor> {
  openUploadConfirm(seeded.infoHash, TRACKER);
  await landed();
  return lastDialog();
}

/** Presses the act of a confirmation: its first button that does something. */
async function take(descriptor: DialogDescriptor): Promise<void> {
  descriptor.actions.find((action) => action.run !== undefined)!.run!();
  await landed();
}

beforeEach(() => {
  shown.toasts = [];
  shown.dialogs = [];
  shown.sent = [];
  shown.refusal = undefined;
  shown.during = undefined;
  shown.redraws = 0;
  shown.readFailure = undefined;
  shown.sheet = sheet();
  shown.trackers = [tracker(true)];
  shown.downloads = [origin([pair()])];
  vi.unstubAllGlobals();
});

describe("the confirmation draws the sheet (K7-G2, G3)", () => {
  it("shows everything that would be sent, in full height", async () => {
    const descriptor = await openUpload();
    const drawn = JSON.stringify(descriptor.body);
    const sent = sheet();

    expect(descriptor.size).toBe("full");
    for (const part of [
      sent.title, sent.category!, sent.language!, sent.quality!, sent.nfo!, sent.description!, sent.files[0].name,
    ]) expect(drawn).toContain(part);
    expect(shown.sent).toEqual([]);
  });

  it("sends the digest of the sheet drawn, and leaves now or not at all", async () => {
    const descriptor = await openUpload();
    // The server's sheet moves after the reading: the one DRAWN is what is sent.
    shown.sheet = sheet({ digest: "digest-later" });

    await take(descriptor);

    expect(shown.sent).toEqual([[
      "POST", `/api/v1/torrents/${seeded.infoHash}/cross-seed/${TRACKER}/upload`, { sheet: "digest-drawn" },
      { neverHeld: true },
    ]]);
    expect(shown.toasts).toEqual([fr.verbs.crossSeed.uploadQueued.replace("{{tracker}}", TRACKER)]);
  });

  it("offers no confirm button when the sheet has an issue, and says it", async () => {
    shown.sheet = sheet({ issues: ["language_unknown", "upload_key_missing"], language: null });

    const descriptor = await openUpload();

    expect(descriptor.actions.filter((action) => action.run !== undefined)).toEqual([]);
    expect(descriptor.actions.some((action) => action.dismiss)).toBe(true);
    const said = JSON.stringify(descriptor.footer);
    expect(said).toContain(fr.screens.crossSeed.issues.language_unknown);
    expect(said).toContain(fr.screens.crossSeed.issues.upload_key_missing);
  });

  it("opens nothing, and says why, when the sheet cannot be read", async () => {
    shown.readFailure = { status: 503, title: "t", detail: "d", code: "download.client_unavailable" };

    openUploadConfirm(seeded.infoHash, TRACKER);
    await landed();

    expect(shown.dialogs).toEqual([]);
    expect(shown.toasts).toEqual([fr.verbs.crossSeed.refused.download.client_unavailable]);
  });
});

describe("offline, nothing is queued and nothing leaves later (K7-G7)", () => {
  it("sends nothing while offline, and says so", async () => {
    const descriptor = await openUpload();
    vi.stubGlobal("navigator", { onLine: false });

    await take(descriptor);

    expect(shown.sent).toEqual([]);
    expect(shown.toasts).toEqual([fr.verbs.crossSeed.uploadOffline]);
  });

  it.each([
    ["the connection still up", true],
    ["the connection lost after it left", false],
  ])("says the outcome is unknown, and reads the row again — %s", async (_, onLineAfter) => {
    const descriptor = await openUpload();
    vi.stubGlobal("navigator", { onLine: true });
    shown.refusal = new TypeError("fetch failed");
    shown.during = () => vi.stubGlobal("navigator", { onLine: onLineAfter });

    await take(descriptor);

    expect(shown.sent).toHaveLength(1);
    expect(shown.sent[0][3]).toEqual({ neverHeld: true });
    expect(shown.toasts).toEqual([fr.verbs.crossSeed.uploadNoAnswer]);
    expect(shown.redraws).toBe(1);
  });

  it("promises nothing of a request that may have arrived, in either language", () => {
    expect(fr.verbs.crossSeed.uploadNoAnswer).toContain("la demande est peut-être arrivée"); // french-ok: rendered words
    expect(en.verbs.crossSeed.uploadNoAnswer).toContain("may have arrived");
  });
});

describe("each refusal of an upload in its own words (K7-G1, G9)", () => {
  const refusals = fr.refusals.cross_seed as Record<string, string>;
  const WORDS: [number, string, string][] = [
    [404, "download.not_found", fr.verbs.crossSeed.refused.download.not_found],
    [409, "cross_seed.duplicate", fr.verbs.crossSeed.refusedUpload.cross_seed.duplicate],
    [409, "cross_seed.engine_off", fr.verbs.crossSeed.refusedUpload.cross_seed.engine_off],
    [409, "cross_seed.not_uploadable", refusals.not_uploadable],
    [409, "cross_seed.already_published", refusals.already_published],
    [409, "cross_seed.unanswered", refusals.unanswered],
    [409, "cross_seed.sheet_changed", refusals.sheet_changed],
    [503, "download.client_unavailable", fr.verbs.crossSeed.refused.download.client_unavailable],
  ];

  it.each(WORDS)("%i %s", async (status, code, words) => {
    const descriptor = await openUpload();
    shown.refusal = { status, title: "t", detail: "d", code };

    await take(descriptor);

    expect(words).toBeTruthy();
    expect(shown.toasts).toEqual([words]);
  });

  it("are eight different sentences", () => {
    expect(new Set(WORDS.map(([, , words]) => words)).size).toBe(WORDS.length);
  });
});

describe("the engine off (K7-G8)", () => {
  it("offers no « Créer et publier », and says why", () => {
    shown.trackers = [tracker(false)];

    const html = block(origin([pair()]));

    expect(html).not.toContain('data-part="torrents/cross-seed-upload"');
    expect(read(html)).toContain(fr.screens.crossSeed.panel.uploadEngineOff);
  });

  it("offers it, and says nothing of the engine, while it is on", () => {
    const html = block(origin([pair()]));

    expect(html).toContain('data-part="torrents/cross-seed-upload"');
    expect(read(html)).not.toContain(fr.screens.crossSeed.panel.uploadEngineOff);
  });
});

describe("what a row says of a publication (K7-G4, G5, G6)", () => {
  it("says why TorrentMate sent nothing", () => {
    const html = read(block(origin([pair({
      state: "error", reason: "creation_failed", via: "upload", at: SENT_AT, uploadIssue: "already_there",
    })])));

    expect(html).toContain(fr.screens.crossSeed.issues.already_there);
    expect(html).not.toContain(fr.screens.crossSeed.reasons.creation_failed);
    expect(html).not.toContain("already_there<");
  });

  it("says a publication waits for the tracker's moderators, and not once listed", () => {
    const published = (status: "pending" | "listed") => read(block(origin([pair({
      state: "active", via: "upload", at: SENT_AT, publication: { status, sentAt: SENT_AT },
    })])));
    const waiting = fr.screens.crossSeed.panel.publishedPending.split("{{date}}")[1];

    expect(published("pending")).toContain(waiting);
    expect(published("listed")).not.toContain(waiting);
  });

  it("never says an unanswered publication was not accepted, on the panel nor on the sheet", () => {
    const entry = origin([unanswered()]);
    const html = read(block(entry));

    const client = new QueryClient();
    client.setQueryData(["/api/v1/media/cross-seed", "tmdb", "1"], {
      torrents: [{ infoHash: entry.infoHash, name: entry.name, tracker: "c411", pairs: [unanswered()], titleExcluded: false }],
    });
    const media = read(renderToStaticMarkup(createElement(QueryClientProvider, { client },
      createElement(MediaCrossSeed, { provider: "tmdb", identifier: "1" }))));

    for (const drawn of [html, media]) {
      expect(drawn).not.toContain(REFUSED_WORDS);
      expect(drawn).toContain(fr.screens.crossSeed.panel.unanswered.replace("{{tracker}}", TRACKER));
    }
  });

  it("offers the two answers on an unanswered one, and no second publication", () => {
    const html = block(origin([unanswered()]));

    expect(html).toContain('data-part="torrents/cross-seed-there"');
    expect(html).toContain('data-part="torrents/cross-seed-not-there"');
    expect(html).not.toContain('data-part="torrents/cross-seed-upload"');
  });

  it("keeps the two answers on an unanswered one that reads running, beside its cut", () => {
    const html = block(origin([{ ...unanswered(), state: "active", reason: null, entryHash: "a".repeat(40) }]));

    expect(html).toContain('data-part="torrents/cross-seed-cut"');
    expect(html).toContain('data-part="torrents/cross-seed-there"');
    expect(html).toContain('data-part="torrents/cross-seed-not-there"');
  });

  it("offers no second publication while the first one waits", () => {
    const html = block(origin([pair({ state: "noMatch", publication: { status: "pending", sentAt: SENT_AT } })]));

    expect(html).not.toContain('data-part="torrents/cross-seed-upload"');
  });

  it("records « Elle y est » at once", async () => {
    shown.verbs.get("cross-seed-there")!(`${seeded.infoHash}:${TRACKER}`);
    await landed();

    expect(shown.sent).toEqual([[
      "PUT", `/api/v1/torrents/${seeded.infoHash}/cross-seed/${TRACKER}/upload/outcome`, { published: true },
      { neverHeld: true },
    ]]);
  });

  it("asks before recording « Elle n'y est pas », which removes the torrent", async () => {
    shown.verbs.get("cross-seed-not-there")!(`${seeded.infoHash}:${TRACKER}`);
    await landed();
    expect(shown.sent).toEqual([]);

    await take(lastDialog());

    expect(shown.sent[0].slice(0, 3)).toEqual([
      "PUT", `/api/v1/torrents/${seeded.infoHash}/cross-seed/${TRACKER}/upload/outcome`, { published: false },
    ]);
  });
});

describe("cutting a published cross-seed says what stays (K7-G10)", () => {
  const published = () => origin([pair({
    state: "active", via: "upload", entryHash: "a".repeat(40), publication: { status: "listed", sentAt: SENT_AT },
  })]);
  const stays = fr.verbs.crossSeed.cutPublished.replace("{{tracker}}", TRACKER);

  it("on the pair's cut", async () => {
    shown.downloads = [published()];
    openCutConfirm(seeded.infoHash, TRACKER);
    await landed();

    expect(JSON.stringify(lastDialog().body)).toContain(stays);
  });

  it("on the title's", async () => {
    shown.downloads = [published()];
    openTitleConfirm(seeded.infoHash);
    await landed();

    expect(JSON.stringify(lastDialog().body)).toContain(stays);
  });

  it("and not of a cross-seed found by a search", async () => {
    shown.downloads = [origin([pair({ state: "active", via: "search", entryHash: "a".repeat(40) })])];
    openCutConfirm(seeded.infoHash, TRACKER);
    await landed();

    expect(JSON.stringify(lastDialog().body)).not.toContain(stays);
  });
});
