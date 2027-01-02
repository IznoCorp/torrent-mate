// The « RWK » tab, state by state: what it says it does, what an account may touch, and what it says of each unknown.
//
// WHAT MAKES THIS NON-VACUOUS. The tab is rendered whole over reads the test poses, then read as markup: a switch
// drawn for a reader, a button pressable with the engine stopped, « 0 » written for an unknown count, or a pass's
// refusal left in the server's code fails here. Every title is invented.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import "../../lib/unit-words";
import { sizeOf } from "../../lib/byte-size";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import PASS from "../../mocks/seeds/ratio-pass.json";
import TRACKERS from "../../mocks/seeds/trackers.json";
import type { Schemas } from "../../lib/contract-schemas";
import type { Download, Setting, Tracker } from "./queries";
import { trackerName } from "../../lib/tracker-name";
import { RatioTab } from "./ratio-tab";

const GIB = 1024 ** 3;

const world = vi.hoisted(() => ({
  keeper: undefined as unknown,
  pass: undefined as unknown,
  passFailed: false,
  downloads: [] as unknown[],
  clientAvailable: true,
  rights: new Set<string>(),
  yields: [] as unknown[],
}));

vi.mock("./ratio-reads", () => ({
  useRatioKeeper: () => ({ data: world.keeper, isError: false, refetch: () => undefined }),
  useRatioPass: () => ({ data: world.passFailed ? undefined : world.pass, isError: world.passFailed, error: null, refetch: () => undefined }),
  useYields: () => ({ data: world.yields }),
}));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useDownloads: () => ({ data: { downloads: world.downloads, clientAvailable: world.clientAvailable, clientOff: false }, isError: false }),
  useObligations: () => ({ data: { items: [] }, isError: false }),
  useTrackers: () => ({ data: (TRACKERS as unknown as Tracker[]).map((one) => (
    { ...one, crossSeed: { enabled: false, acceptsUploads: false, engineEnabled: false, active: 0, failed: 0, lastInjectedAt: null } }
  )), isError: false }),
  useSettingsCatalogue: () => ({
    settings: ["rwk.mode", "rwk.disk_ceiling_gb", "rwk.download_dir", "rwk.trackers.c411.enabled",
      "rwk.trackers.c411.batch", "rwk.trackers.v3x.enabled", "rwk.trackers.draupnirr.enabled"]
      .map((key) => ({ file: "watch_seed", key, type: "boolean", raw: true })) as Setting[],
    isError: false,
    retry: () => undefined,
  }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: (right: string) => world.rights.has(right) }),
  heldRights: () => ({ holds: (right: string) => world.rights.has(right) }),
}));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => 0,
  useUiState: () => ({}),
  store: { touch: () => undefined, read: () => ({ state: {} }) },
}));

type Keeper = Schemas["RatioKeeper"];
const KEEPER: Keeper = {
  clientAvailable: true, clientOff: false, tag: "rwk-preprod", ceilingBytes: 100 * GIB, usedBytes: 40 * GIB,
  othersBytes: 0, freeSpaceFloorBytes: 150 * GIB, freeSpaceBytes: 800 * GIB, folderSet: true, mode: "trial",
  engineRunning: true,
  trackers: [
    { name: "c411", enabled: true, batch: 10, takenToday: 2 },
    { name: "v3x", enabled: true, batch: 5, takenToday: null },
    { name: "draupnirr", enabled: false, batch: 10, takenToday: 0 },
  ],
};
const pass = (): Schemas["RatioPassState"] =>
  ({ pendingRunUid: null, pendingCandidateId: null, last: structuredClone(PASS) as Schemas["RatioPass"] });

const [first, second] = DOWNLOADS as unknown as Download[];
const kept = (name: string, over: Partial<Download>): Download =>
  ({ ...first, infoHash: name, title: name, name, provenance: "ratio", crossSeed: null, tracker: "c411",
    sizeBytes: 2 * GIB, deadlineState: "dated", ...over });

/** The tab drawn over what the world holds, its text with plain spaces. */
const drawn = (): string => renderToStaticMarkup(createElement(RatioTab)).replaceAll("\u00a0", " ");
const words = (key: string, values: Record<string, unknown> = {}): string =>
  String(i18next.t(`screens.rwk.${key}`, values)).replaceAll("\u00a0", " ").replaceAll("'", "&#x27;");

beforeAll(async () => { await i18next.changeLanguage("fr"); });
beforeEach(() => {
  world.keeper = KEEPER;
  world.pass = pass();
  world.passFailed = false;
  world.downloads = [kept("Northern.Light", {})];
  world.clientAvailable = true;
  world.rights = new Set(["trackers.view", "trackers.control", "configuration.write"]);
  world.yields = [];
});

describe("what RWK does now", () => {
  it("is one sentence per mode", () => {
    for (const mode of ["off", "trial", "on"] as const) {
      world.keeper = { ...KEEPER, mode };
      expect(drawn()).toContain(words(`sentence.${mode}`));
    }
  });

  it("offers the three modes, the one in force pressed", () => {
    const html = drawn();
    for (const mode of ["off", "trial", "on"]) expect(html).toContain(`data-rwk-mode="${mode}"`);
    expect(html).toMatch(/aria-pressed="true"[^>]*data-rwk-mode="trial"|data-rwk-mode="trial"[^>]*aria-pressed="true"/);
  });
});

describe("an account that may read but not pilot", () => {
  it("is drawn no switch and no button, and reads the rest", () => {
    world.rights = new Set(["trackers.view"]);
    const html = drawn();
    for (const verb of ["data-rwk-mode", "data-rwk-search", "data-rwk-take", "data-rwk-tracker", 'data-part="rwk/switch"']) {
      expect(html).not.toContain(verb);
    }
    expect(html).toContain(words("sentence.trial"));
    expect(html).toContain('data-candidate="c411-quiet-orchard"');
  });
});

describe("what is missing before anything can be taken", () => {
  it("names the tag and the folder, and where each is set", () => {
    world.keeper = { ...KEEPER, tag: null, folderSet: false, freeSpaceBytes: null };
    const html = drawn();
    expect(html).toContain(words("blockedTitle"));
    expect(html).toContain(words("missingTag"));
    expect(html).toContain(words("missingFolder"));
  });

  it("says nothing when both are set", () => {
    expect(drawn()).not.toContain(words("blockedTitle"));
  });
});

describe("« Chercher maintenant »", () => {
  const searchButton = (): string => /<button[^>]*data-rwk-search[^>]*>/.exec(drawn())?.[0] ?? "";

  it("is pressable when RWK can look", () => {
    expect(searchButton()).not.toContain(' disabled=""');
  });

  it.each([
    ["why.off", { mode: "off" }],
    ["why.engine", { engineRunning: false }],
    ["why.clientSilent", { clientAvailable: false }],
    ["why.clientOff", { clientAvailable: false, clientOff: true }],
    ["why.noTracker", { trackers: KEEPER.trackers.map((one) => ({ ...one, enabled: false })) }],
  ] as const)("is off with its reason: %s", (reason, over) => {
    world.keeper = { ...KEEPER, ...over };
    expect(searchButton()).toContain(' disabled=""');
    expect(drawn()).toContain(words(reason));
  });

  it("says a search is running, off meanwhile", () => {
    world.pass = { ...pass(), pendingRunUid: "run-1" };
    expect(searchButton()).toContain(' disabled=""');
    expect(drawn()).toContain(words("searchRunning"));
    expect(drawn()).toContain(words("why.busy"));
  });

  it("says the engine is stopped, or that it is not known, and never blocks on the unknown", () => {
    world.keeper = { ...KEEPER, engineRunning: false };
    expect(drawn()).toContain(words("engineStopped"));
    world.keeper = { ...KEEPER, engineRunning: null };
    expect(drawn()).toContain(words("engineUnknown"));
    expect(searchButton()).not.toContain(' disabled=""');
  });
});

describe("each tracker", () => {
  const entry = (name: string): string =>
    new RegExp(`<li[^>]*data-part="rwk/tracker"[^>]*data-tracker="${name}"[\\s\\S]*?</li>`).exec(drawn())?.[0] ?? "";

  it("says its daily batch and what it took today beside what it holds", () => {
    const row = entry("c411");
    expect(row).toContain(words("batch", { count: 10 }));
    expect(row).toContain(words("takenToday", { count: 2 }));
    expect(row).toContain(words("held", { count: 1, size: sizeOf(2 * GIB) }));
    expect(row).toContain('data-part="rwk/switch"');
  });

  it("says unknown, never 0", () => {
    expect(entry("v3x")).toContain(words("takenUnknown"));
    world.clientAvailable = false;
    expect(entry("c411")).toContain(words("keptUnknown"));
    expect(entry("c411")).not.toContain(words("noneKept"));
  });

  it("says a tracker off is off", () => {
    expect(entry("draupnirr")).toContain(words("trackerOffLine"));
  });
});

describe("the last search", () => {
  it("says there was none", () => {
    world.pass = { ...pass(), last: null };
    expect(drawn()).toContain(words("never"));
  });

  it("says it could not be read", () => {
    world.passFailed = true;
    expect(drawn()).toContain('data-part="rwk/last-error"');
  });

  it("says each tracker: read, free, left out by reason, or why it was not searched", () => {
    const html = drawn();
    expect(html).toContain(words("seen", { count: 100 }));
    expect(html).toContain(words("freeCount", { count: 6 }));
    expect(html).toContain(words("refused.not_free", { count: 94 }));
    expect(html).toContain(words("trackerSkipped", { why: i18next.t("screens.rwk.reason.tracker_off") }));
    expect(html).toContain(words("nothingTaken", { why: i18next.t("screens.rwk.reason.trial") }));
    expect(html).not.toMatch(/not_free|tracker_off/);
  });

  it("lists the candidates in order, each with its size, sharers, yield and why it is there", () => {
    const html = drawn();
    const ids = [...html.matchAll(/data-candidate="([^"]+)"/g)].map((one) => one[1]);
    expect(ids).toEqual(PASS.candidates.map((one) => one.id));
    expect(html).toContain(words("candidateMeta", { tracker: trackerName("c411"), size: sizeOf(4 * GIB), count: 2 }));
    expect(html).toContain(words("rank.points"));
    // THE FIGURE IS THE ONE IT IS PLACED BY: what the whole release earns, 6 GiB at 0.025 a GiB.
    expect(html).toContain("0,15 point de bonus par jour,"); // french-ok: the rendered words
    expect(html).toContain('data-rwk-take="c411-quiet-orchard"');
  });

  it("says the one being taken, and offers no take meanwhile", () => {
    world.pass = { ...pass(), pendingRunUid: "t", pendingCandidateId: "c411-quiet-orchard" };
    const html = drawn();
    expect(html).toContain(words("taking"));
    const takes = html.match(/<button[^>]*data-rwk-take=[^>]*>/g) ?? [];
    expect(takes).toHaveLength(3);
    for (const button of takes) expect(button).toContain(' disabled=""');
  });

  it("says taken, and why not", () => {
    const state = pass();
    state.last!.candidates[0] = { ...state.last!.candidates[0], taken: true, notTaken: null };
    state.last!.candidates[1] = { ...state.last!.candidates[1], notTaken: "ceiling_reached" };
    state.last!.stoppedReason = null;
    world.pass = state;
    const html = drawn();
    expect(html).not.toContain('data-rwk-take="c411-quiet-orchard"');
    expect(html).toContain(words("taken"));
    expect(html).toContain(words("notTakenWhy", { why: i18next.t("screens.rwk.reason.ceiling_reached") }));
  });

  // RWK TAKES FREE VERSIONS ONLY: an act that can only be refused is not shown.
  it("offers no take where no tap can overcome the reason, and keeps it where things may have changed", () => {
    const offered = (notTaken: Schemas["RwkNotTaken"]): boolean => {
      const state = pass();
      state.last!.candidates[0] = { ...state.last!.candidates[0], notTaken };
      world.pass = state;
      return drawn().includes('data-rwk-take="c411-quiet-orchard"');
    };
    for (const reason of ["freeleech_gone", "in_client", "in_library", "followed"] as const) expect(offered(reason), reason).toBe(false);
    for (const reason of ["ceiling_reached", "floor_reached", "batch_reached", "held_off", "freeleech_unconfirmed", "trial"] as const) {
      expect(offered(reason), reason).toBe(true);
    }
  });

  it("words every code the contract can send, in both languages", async () => {
    const codes = (await import("../../../../../contract/openapi.json")).default.components.schemas;
    for (const language of ["fr", "en"]) {
      for (const code of codes.RwkNotTaken.enum) expect(i18next.exists(`screens.rwk.reason.${code}`, { lng: language }), code).toBe(true);
      for (const code of codes.RwkRefusal.enum) expect(i18next.exists(`screens.rwk.refused.${code}`, { lng: language, count: 2 }), code).toBe(true);
    }
  });
});

describe("a torrent that has not finished arriving", () => {
  const between = (html: string, from: string, to: string): string =>
    html.slice(html.indexOf(`data-part="${from}"`), html.includes(`data-part="${to}"`) ? html.indexOf(`data-part="${to}"`) : undefined);

  it("is listed apart, the oldest first, and owes nothing", () => {
    world.downloads = [
      kept("Whole.Owing", { progress: 1 }),
      kept("Just.Asked", { progress: 0.9, addedAt: 2_000, state: "downloading" }),
      kept("Never.Ending", { progress: 0.3, addedAt: 1_000, state: "stalled" }),
    ];
    const html = drawn();
    const part = between(html, "rwk/unfinished", "rwk/torrents");
    expect(part.indexOf("Never.Ending")).toBeGreaterThan(-1);
    expect(part.indexOf("Never.Ending")).toBeLessThan(part.indexOf("Just.Asked"));
    expect(part).not.toContain("Whole.Owing");
    expect(html).toContain(words("owed", { count: 1 }));
  });

  it("says its percent even while it stands still, and no debt", async () => {
    const { factsOf } = await import("./panel-torrent");
    const entry = kept("Never.Ending", { progress: 0.3, addedAt: 1_000, state: "stalled", deadline: 4_000_000_000 });
    world.downloads = [entry];
    expect(drawn()).toContain(String(i18next.t("screens.torrents.progress", { percent: "30" })).replaceAll("\u00a0", " "));
    expect(drawn()).not.toContain('data-part="torrents/deadline"');
    const facts = factsOf(entry, undefined).map((line) => line.v);
    expect(facts).toContain(i18next.t("screens.torrents.panel.obligationNotYet"));
    world.downloads = [{ ...entry, progress: 1 }];
    expect(drawn()).toContain('data-part="torrents/deadline"');
  });

  it("is named as what can go when the room is full and nothing complete can", () => {
    world.keeper = { ...KEEPER, usedBytes: 100 * GIB };
    world.downloads = [kept("Whole.Owing", { progress: 1 }), kept("Never.Ending", { progress: 0.3, deadlineState: "met" })];
    const full = between(drawn(), "rwk/full", "rwk/unfinished");
    expect(full).toContain(words("fullUnfinished"));
    expect(full).not.toContain("Never.Ending");
  });

  it("draws no such list when every torrent is complete", () => {
    world.downloads = [kept("Whole.Owing", { progress: 1 })];
    expect(drawn()).not.toContain('data-part="rwk/unfinished"');
  });
});

describe("when the ceiling is reached", () => {
  it("lists apart the torrents whose obligation is met, those that sent least first", () => {
    world.keeper = { ...KEEPER, usedBytes: 100 * GIB };
    world.downloads = [
      kept("Busy.Finished", { deadlineState: "met" }),
      kept("Quiet.Finished", { deadlineState: "released" }),
      kept("Still.Owing", {}),
    ];
    world.yields = [
      { infoHash: "Busy.Finished", recent: { uploadedBytes: 9 * GIB } },
      { infoHash: "Quiet.Finished", recent: { uploadedBytes: 1 } },
    ];
    const html = drawn();
    const full = html.slice(html.indexOf('data-part="rwk/full"'), html.indexOf('data-part="rwk/torrents"'));
    expect(full.indexOf("Quiet.Finished")).toBeGreaterThan(-1);
    expect(full.indexOf("Quiet.Finished")).toBeLessThan(full.indexOf("Busy.Finished"));
    expect(full).not.toContain("Still.Owing");
  });

  it("says when none can go", () => {
    world.keeper = { ...KEEPER, usedBytes: 100 * GIB };
    expect(drawn()).toContain(words("fullNone"));
  });

  it("is not drawn under the ceiling", () => {
    expect(drawn()).not.toContain('data-part="rwk/full"');
  });
});

describe("what the replay of wave 9 found on the page", () => {
  const withLast = (over: Partial<Schemas["RatioPass"]>) => {
    const state = pass();
    state.last = { ...state.last!, ...over };
    world.pass = state;
  };

  it("concludes nothing while the pass is still taking", () => {
    withLast({ endedAt: null, stoppedReason: null });
    const html = drawn();
    expect(html).not.toContain('data-part="rwk/conclusion"');
    withLast({ endedAt: null, stoppedReason: null, candidates: [] });
    expect(drawn()).not.toContain(words("noCandidates"));
  });

  it("says a search stopped in the middle as such, never that nothing was taken", () => {
    withLast({ stoppedReason: "interrupted", candidates: [] });
    const html = drawn();
    expect(html).toContain(words("interrupted"));
    expect(html).not.toContain(words("reason.interrupted"));
  });

  it("shows the torrents it keeps before the releases it saw", () => {
    const html = drawn();
    expect(html.indexOf('data-part="rwk/torrents"')).toBeGreaterThan(-1);
    expect(html.indexOf('data-part="rwk/torrents"')).toBeLessThan(html.indexOf('data-part="rwk/candidates"'));
  });

  it("says when the list is cut, and by how many", () => {
    expect(drawn()).not.toContain('data-part="rwk/left-out"');
    withLast({ candidatesLeftOut: 12 });
    expect(drawn()).toContain(words("leftOut", { count: 12 }));
  });

  it("offers no take on a tracker whose number for 24 hours is reached, and says why", () => {
    world.keeper = { ...KEEPER, trackers: KEEPER.trackers.map((one) => ({ ...one, takenToday: one.batch })) };
    const html = drawn();
    expect(html).not.toContain("data-rwk-take");
    expect(html).toContain(words("notTakenWhy", { why: words("reason.batch_reached") }));
  });

  it("says what it is for, and that a number is counted over 24 hours", () => {
    const html = drawn();
    expect(html).toContain(words("about"));
    for (const text of [words("batch", { count: 10 }), words("takenToday", { count: 2 }), words("reason.batch_reached")]) {
      expect(text).toContain("24 h");
    }
    expect(words("candidatesTitle").toLowerCase()).not.toContain("version");
  });
});
