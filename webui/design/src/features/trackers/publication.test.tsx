// « Créer et publier un torrent » as K7 draws it: the sheet before anything is
// sent, one gesture that leaves now or not at all, each refusal in its words, the
// engine off, a publication that waits and one left without an answer (K7-G1 to
// G10). And the DRAFT beside it, where the tracker keeps drafts (K7-G13 to G19).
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
import { isFailure } from "./cross-seed-state";
import { isPublished, openUploadConfirm } from "./publication-verbs";
import { ORIGIN_MARK } from "./torrent-card";
import { MediaCrossSeed } from "./media-cross-seed";
import "./panel-cross-seed";
import type { Download, Tracker } from "./queries";

const [seeded] = DOWNLOADS as unknown as Download[];
const TRACKER = "draupnirr.xyz";
const SENT_AT = 1_789_862_400;
const DRAFT_URL = "https://tracker.invalid/drafts/7";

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
  withheld: [] as string[],
}));

vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: {
    // THE OUTCOMES: the standing sentence saying an act is in progress is read by `lib/act-taken.test.ts`.
    show: ({ message, standing }: { message: string; standing?: boolean }) => void (standing || shown.toasts.push(message)),
  },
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
  useRights: () => ({ holds: (right: string) => !shown.withheld.includes(right) }),
  heldRights: () => ({ holds: (right: string) => !shown.withheld.includes(right) }),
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
    entryHash: null, adopted: false, entryShared: false, excluded: false, searching: false, uploading: false, ...fields,
  };
}

/**
 * What a pair holds of a publication, never drafted unless it is a draft.
 *
 * @param status Where it stands.
 * @returns The publication.
 */
function publicationOf(
  status: Schemas["CrossSeedPublication"]["status"],
): Schemas["CrossSeedPublication"] {
  const drafted = status === "draft" || status === "draft_missing";
  return {
    status, sentAt: status === "draft" ? null : SENT_AT,
    draftAt: drafted ? SENT_AT : null, draftUrl: drafted ? DRAFT_URL : null, discardable: status === "draft",
    correctedSince: false,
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
    publication: publicationOf("unanswered"),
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
    language: "Language-Words", quality: "Quality-Words", nfo: "Release notes by TEAM", description: "A synopsis.",
    mediainfo: "Complete name : Release.mkv",
    files: [{ name: "Release.2026.MULTi.1080p.WEB.H264-TEAM.mkv", size: 4_300_000_000 }], totalSize: 4_300_000_000,
    issues: [], drafts: false, draftIssues: [], ...fields,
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
  shown.withheld = [];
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
      sent.mediainfo!,
    ]) expect(drawn).toContain(part);
    expect(shown.sent).toEqual([]);
  });

  it("draws the MediaInfo report beside the NFO, word for word in the fixed-width face", async () => {
    const descriptor = await openUpload();
    const excerpts = descriptor.body.flatMap((one) => one.type === "excerpt" ? [[one.label, one.text, one.columns]] : []);
    const words = fr.verbs.crossSeed.sheet;

    expect(excerpts).toEqual([
      [words.nfo, "Release notes by TEAM", true],
      [words.mediainfo, "Complete name : Release.mkv", true],
      [words.description, "A synopsis.", false],
    ]);
  });

  it("says a report the video could not give unknown, never an empty block", async () => {
    shown.sheet = sheet({ mediainfo: null });
    const descriptor = await openUpload();
    const said = descriptor.body.flatMap((one) => one.type === "excerpt" ? [[one.label, one.text]] : []);

    expect(said).toContainEqual([fr.verbs.crossSeed.sheet.mediainfo, fr.verbs.crossSeed.sheet.unknown]);
  });

  it("sends the digest of the sheet drawn, and leaves now or not at all", async () => {
    const descriptor = await openUpload();
    // The server's sheet moves after the reading: the one DRAWN is what is sent.
    shown.sheet = sheet({ digest: "digest-later" });

    await take(descriptor);

    expect(shown.sent).toEqual([[
      "POST", `/api/v1/torrents/${seeded.infoHash}/cross-seed/${TRACKER}/upload`,
      { sheet: "digest-drawn", act: "publication" },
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
      state: "active", via: "upload", at: SENT_AT, publication: publicationOf(status),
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
    const html = block(origin([pair({ state: "noMatch", publication: publicationOf("pending") })]));

    expect(html).not.toContain('data-part="torrents/cross-seed-upload"');
  });

  it("records « Elle y est » at once", async () => {
    shown.verbs.get("cross-seed-there")!(`${seeded.infoHash}:${TRACKER}`);
    await landed();

    expect(shown.sent).toEqual([[
      "PUT", `/api/v1/torrents/${seeded.infoHash}/cross-seed/${TRACKER}/upload/outcome`, { published: true },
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
    state: "active", via: "upload", entryHash: "a".repeat(40), publication: publicationOf("listed"),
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

/** The words with the tracker's name in them. */
const named = (words: string) => words.replaceAll("{{tracker}}", TRACKER);
const UPLOAD_PATH = `/api/v1/torrents/${seeded.infoHash}/cross-seed/${TRACKER}/upload`;

/** The acts of a confirmation, in the order drawn: the words of each button. */
const buttons = (descriptor: DialogDescriptor) => descriptor.actions.map((action) => action.text);

/** Presses one button of a confirmation by its words. */
async function press(descriptor: DialogDescriptor, words: string): Promise<void> {
  descriptor.actions.find((action) => action.text === words)!.run!();
  await landed();
}

describe("the window offers a draft beside the publication (K7-G13, G14)", () => {
  const draftWords = fr.verbs.crossSeed.draftConfirm;
  const publishWords = fr.verbs.crossSeed.uploadConfirm;

  it("is unchanged on a tracker without drafts: no second button, no sentence on a draft", async () => {
    const descriptor = await openUpload();

    expect(buttons(descriptor)).toEqual([publishWords, fr.verbs.crossSeed.cancel]);
    expect(descriptor.footer).toEqual([]);
  });

  it("offers both on a tracker with drafts, the publication first and main, a sentence above them", async () => {
    shown.sheet = sheet({ drafts: true });

    const descriptor = await openUpload();

    expect(buttons(descriptor)).toEqual([publishWords, draftWords, fr.verbs.crossSeed.cancel]);
    expect(descriptor.actions.map((action) => action.tone ?? "neutral")).toEqual(["primary", "neutral", "ghost"]);
    expect(JSON.stringify(descriptor.footer)).toContain(named(fr.verbs.crossSeed.draftSentence));
  });

  it.each([
    [publishWords, "publication", fr.verbs.crossSeed.uploadQueued],
    [draftWords, "draft", fr.verbs.crossSeed.draftQueued],
  ])("« %s » sends its own act, never held, and says it is queued", async (words, act, queued) => {
    shown.sheet = sheet({ drafts: true });

    await press(await openUpload(), words);

    expect(shown.sent).toEqual([["POST", UPLOAD_PATH, { sheet: "digest-drawn", act }]]);
    expect(shown.toasts).toEqual([named(queued)]);
  });

  it("offers the draft alone, as the main button, when only a language is missing", async () => {
    shown.sheet = sheet({ drafts: true, issues: ["language_unknown"], language: null });

    const descriptor = await openUpload();

    expect(buttons(descriptor)).toEqual([draftWords, fr.verbs.crossSeed.close]);
    expect(descriptor.actions[0].tone).toBe("primary");
    const said = JSON.stringify(descriptor.footer);
    expect(said).toContain(fr.verbs.crossSeed.draftOnlyBlocked);
    expect(said).toContain(fr.screens.crossSeed.issues.language_unknown);
  });

  it("offers nothing with an archive, a draft tracker or not", async () => {
    shown.sheet = sheet({ drafts: true, issues: ["archive_files"], draftIssues: ["archive_files"] });

    expect(buttons(await openUpload())).toEqual([fr.verbs.crossSeed.close]);
  });

  it("offers nothing when a field is missing on a tracker without drafts", async () => {
    shown.sheet = sheet({ issues: ["language_unknown"], language: null });

    expect(buttons(await openUpload())).toEqual([fr.verbs.crossSeed.close]);
  });
});

/** A pair whose torrent is a draft on the tracker, or no longer found there. */
function drafted(status: "draft" | "draft_missing"): Schemas["CrossSeedPair"] {
  return pair({ at: SENT_AT, publication: publicationOf(status) });
}

describe("what a row says of a draft (K7-G15)", () => {
  const panel = fr.screens.crossSeed.panel;
  const published = panel.published.split(" ")[0];
  const waiting = panel.publishedPending.split("{{date}}")[1];

  it.each(["draft", "draft_missing"] as const)("never reads « publié » of a %s, nor « en attente »", (status) => {
    const html = read(block(origin([drafted(status)])));
    const line = html.slice(html.indexOf('data-part="torrents/cross-seed-date"'));

    expect(line).not.toContain(waiting);
    expect(line.slice(0, line.indexOf("</span>"))).not.toContain(published);
    expect(html).toContain(fr.screens.crossSeed.states.noMatch);
  });

  it.each(["draft", "draft_missing"] as const)("offers no search and no upload on a %s", (status) => {
    const html = block(origin([drafted(status)]));

    expect(html).not.toContain('data-part="torrents/cross-seed-search"');
    expect(html).not.toContain('data-part="torrents/cross-seed-upload"');
  });

  it.each(["draft", "draft_missing"] as const)("counts a %s in no failure", (status) => {
    expect(isFailure(drafted(status))).toBe(false);
    expect(isPublished(drafted(status))).toBe(false);
  });

  it("says a draft is on the tracker, links to it in a new tab, and offers its two acts", () => {
    const html = read(block(origin([drafted("draft")])));

    expect(html).toContain(named(panel.draftSince.split("{{date}}")[0]));
    expect(html).toContain(panel.draftDetail);
    expect(html).toMatch(new RegExp(`<a[^>]*href="${DRAFT_URL}"[^>]*target="_blank"[^>]*rel="noopener noreferrer"`));
    expect(html).toContain(named(panel.draftSee));
    expect(html).toContain('data-part="torrents/cross-seed-draft-published"');
    expect(html).toContain('data-part="torrents/cross-seed-draft-discard"');
    expect(html).not.toContain('data-part="torrents/cross-seed-draft-gone"');
  });

  it("offers no deletion of a draft whose id TorrentMate never recorded (K7 P14 F1)", () => {
    const found = { ...drafted("draft"), publication: { ...publicationOf("draft"), discardable: false } };

    const html = read(block(origin([found])));

    expect(html).toContain('data-part="torrents/cross-seed-draft-published"');
    expect(html).not.toContain('data-part="torrents/cross-seed-draft-discard"');
  });

  it.each(["draft", "draft_missing"] as const)(
    "says a %s written before a correction is not to be published", (status) => {
      const stale = { ...drafted(status), publication: { ...publicationOf(status), correctedSince: true } };

      const html = read(block(origin([stale])));

      expect(html).toContain(panel.draftCorrected);
      // « VOUS POUVEZ LE PUBLIER DEPUIS LE SITE » would send the former film's presentation.
      expect(html).not.toContain(panel.draftDetail);
      expect(html.includes(panel.draftQuestion)).toBe(status === "draft_missing");
      expect(read(block(origin([drafted(status)])))).not.toContain(panel.draftCorrected);
    });

  it.each(["pending", "listed", "unanswered"] as const)(
    "says a %s publication written before a correction describes the former title", (status) => {
      const online = { ...publicationOf(status), draftAt: null, draftUrl: null, discardable: false };
      const stale = { ...drafted("draft"), publication: { ...online, correctedSince: true } };

      const html = read(block(origin([stale])));

      expect(html).toContain('data-part="torrents/cross-seed-publication-corrected"');
      expect(html).toContain(named(panel.publicationCorrected));
      expect(html).not.toContain(panel.draftCorrected);
      const right = { ...stale, publication: { ...online, correctedSince: false } };
      expect(read(block(origin([right])))).not.toContain("cross-seed-publication-corrected");
    });

  it("asks what became of a draft no longer found, with both answers", () => {
    const html = read(block(origin([drafted("draft_missing")])));

    expect(html).toContain(named(panel.draftMissing.split("{{date}}")[1]));
    expect(html).toContain(panel.draftQuestion);
    expect(html).toContain('data-part="torrents/cross-seed-draft-published"');
    expect(html).toContain('data-part="torrents/cross-seed-draft-gone"');
    expect(html).not.toContain('data-part="torrents/cross-seed-draft-discard"');
  });

  it.each(["draft", "draft_missing"] as const)(
    "draws the line of a %s and none of its acts without the right to upload", (status) => {
      shown.withheld = ["trackers.upload"];
      const html = read(block(origin([drafted(status)])));

      expect(html).toContain(status === "draft" ? panel.draftDetail : panel.draftQuestion);
      for (const part of ["see", "published", "discard", "gone"]) {
        expect(html).not.toContain(`data-part="torrents/cross-seed-draft-${part}"`);
      }
    });

  it("keeps the draft's line and acts on an excluded title", () => {
    const html = block(origin([{ ...drafted("draft"), excluded: true }]));

    expect(html).toContain('data-part="torrents/cross-seed-draft-discard"');
  });
});

describe("what a finger does on a draft (K7-G16, G17)", () => {
  const subject = `${seeded.infoHash}:${TRACKER}`;
  const tap = async (verb: string) => {
    shown.verbs.get(verb)!(subject);
    await landed();
  };

  it("records « Je l'ai publié » at once", async () => {
    await tap("cross-seed-draft-published");

    expect(shown.sent).toEqual([["PUT", `${UPLOAD_PATH}/outcome`, { published: true }]]);
  });

  it("asks before « Je l'ai supprimé », which removes the torrent", async () => {
    await tap("cross-seed-draft-gone");
    expect(shown.sent).toEqual([]);

    await take(lastDialog());

    expect(shown.sent).toEqual([["PUT", `${UPLOAD_PATH}/outcome`, { published: false }]]);
  });

  it("asks before « Supprimer le brouillon », and says the files stay", async () => {
    await tap("cross-seed-draft-discard");
    expect(shown.sent).toEqual([]);
    expect(JSON.stringify(lastDialog().body)).toContain(named(fr.verbs.crossSeed.discardBody));

    await take(lastDialog());

    expect(shown.sent).toEqual([["DELETE", `${UPLOAD_PATH}/draft`, undefined]]);
    expect(shown.toasts).toEqual([named(fr.verbs.crossSeed.discardDone)]);
  });

  it.each([
    [409, "cross_seed.no_draft", fr.refusals.cross_seed.no_draft],
    [409, "cross_seed.draft_missing", fr.refusals.cross_seed.draft_missing],
    [409, "cross_seed.duplicate", fr.verbs.crossSeed.refusedDiscard.cross_seed.duplicate],
    [503, "cross_seed.tracker_unavailable", fr.refusals.cross_seed.tracker_unavailable],
  ])("words a refused deletion: %i %s", async (status, code, words) => {
    await tap("cross-seed-draft-discard");
    shown.refusal = { status, title: "t", detail: "d", code };

    await take(lastDialog());

    expect(words).toBeTruthy();
    expect(shown.toasts).toEqual([words]);
  });
});

describe("a draft's own entry (K7-G18)", () => {
  it("wears its own mark, « Brouillon », never « publié par vous »", () => {
    expect(ORIGIN_MARK.draft.word).toBe("draft");
    expect(fr.screens.torrents.draft).not.toBe(fr.screens.torrents.published);
    // RWK'S MARK IS LEFT OUT: its torrents have a tab of their own, so its colour never stands beside another's.
    const together = Object.entries(ORIGIN_MARK).filter(([origin]) => origin !== "ratio").map(([, mark]) => mark.tone);
    expect(new Set(together).size).toBe(together.length);
  });
});
