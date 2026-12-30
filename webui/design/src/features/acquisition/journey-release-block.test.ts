// The journey sheet names the release its card carries and words every block reason (row 836, L2 and L3).
//
// WHAT MAKES THIS NON-VACUOUS. L3: the card of a filed film serves no release, while the decision of its own
// journey serves its staging folder — a PATH. The sheet printed that path as « release ». L2: a block of the
// reason `plex_match`, which the catalogue did not word, printed the raw key in the « bloqué — » line.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: { show: () => undefined }, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }), touch: () => undefined },
}));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-journey");

const ID = "acquisition-77";
const JOURNEY = "tunnel-77";
// The staging folder a decision serves: a path, the medium's name at its end.
const FOLDER = "/Volumes/Invented Disk/staging/001-MOVIES/An Invented Film (2020)";
// The release a card serves: the name its torrent carries.
const RELEASE = "An.Invented.Film.2020.1080p.WEB.H264-NOGRP";
// An instant, epoch seconds.
const AT = 1_790_000_000;

/**
 * A cache holding one filed film's card, its journey's stages and its decision.
 *
 * @param release The release the card serves.
 * @param stages The stages its journey answers.
 * @returns The cache.
 */
function cacheWith(release: string | null, stages: unknown[]): PanelCache {
  const card = { title: "An Invented Film", acquisitionId: ID, journeyId: JOURNEY, ids: { tmdb: 77 }, kind: "movie", release };
  const decision = { id: "d-77", title: "An Invented Film", folder: FOLDER, journeyId: JOURNEY, state: "resolved" };
  return {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/journeys") return stages as Result;
      if (address === "/api/v1/decisions/") return { pending: [], settled: [decision] } as Result;
      if (address === "/api/v1/acquisition/to-handle")
        return { arrivals: [card], inFlight: [], blocked: [], takeable: [] } as Result;
      return undefined;
    },
  };
}

/** The descriptor the sheet produces over the cache. */
function sheet(cache: PanelCache) {
  const descriptor = producerFor("ladder")!(ID, cache);
  if (descriptor === null) throw new Error("the journey sheet did not open");
  return descriptor;
}

describe("the journey sheet's release", () => {
  it("names no release where the card serves none, never the decision's folder path", async () => {
    await i18next.changeLanguage("fr");
    const meta = JSON.stringify(sheet(cacheWith(null, [])).meta);
    expect(meta).not.toContain(FOLDER);
    expect(sheet(cacheWith(null, [])).meta).toEqual([i18next.t("panels.journey.metaAlone")]);
  });

  it("names the release the card serves", () => {
    expect(JSON.stringify(sheet(cacheWith(RELEASE, [])).meta)).toContain(RELEASE);
  });
});

describe("the journey sheet's block line", () => {
  it("words a block waiting on a Plex match, never its raw key", async () => {
    await i18next.changeLanguage("fr");
    const stages = [{ rung: "verified", state: "current", at: AT, blocks: [{ reason: "plex_match", since: AT, resumedAt: null }] }];
    const facts = (sheet(cacheWith(RELEASE, stages)).blocs ?? []).find((block) => block?.type === "faits") as
      { lignes: { c: string }[] } | undefined;
    const line = facts?.lignes.find((one) => one.c.startsWith(i18next.t("surfaces.ladder.blockedLine", { cause: "" })));
    expect(line?.c).toBe(i18next.t("surfaces.ladder.blockedLine", { cause: i18next.t("surfaces.ladder.causeShort.plex_match") }));
    expect(line?.c).not.toContain("surfaces.");
  });

  it("says of a disk what was wrong with it", async () => {
    await i18next.changeLanguage("fr");
    const blocks = [{ reason: "content_missing", since: AT, resumedAt: AT, diskState: "read_only" }];
    const facts = JSON.stringify(sheet(cacheWith(RELEASE, [{ rung: "shelved", state: "done", at: AT, blocks }])).blocs);
    expect(facts).toContain(i18next.t("surfaces.ladder.blockedLine", { cause: i18next.t("surfaces.ladder.diskShort.read_only") }));
    expect(facts).not.toContain(i18next.t("surfaces.ladder.causeShort.content_missing"));
  });
});
