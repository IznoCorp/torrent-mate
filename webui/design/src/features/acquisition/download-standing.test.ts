// A download under way says where it stands on its card and on its journey sheet, under « téléchargement » alone.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { momentOf } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { downloadCardLine, downloadSentences, rungStanding } from "../../lib/download-standing";
import type { PanelCache } from "../../ui/panel/contract";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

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
const { askedSeasons } = await import("../media/asked-seasons");

type Download = Schemas["DownloadStanding"];

const ID = "acquisition-41";
const SINCE = 1790000000;
const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];
const HALTED = new Set(["paused", "broken", "removed"]);
const WITHHELD = { reason: "all_stalled", since: SINCE, readAt: SINCE };

/** A ladder standing on its download. */
function ladder(download: Partial<Download>, withheld = false) {
  const whole = { state: "running", progress: 0.426, ...download };
  return RUNGS.map((rung, index) => ({
    rung, at: index < 3 ? SINCE + index : null,
    state: index < 3 ? "done" : index > 3 ? "pending" : HALTED.has(whole.state) ? "waiting" : "now",
    ...(index === 3 ? { download: whole, ...(withheld ? { replacementWithheld: WITHHELD } : {}) } : {}),
  }));
}

/** The lines of the journey sheet over a ladder, each with what it says beside its name. */
function linesOver(stages: unknown[]): { c: string; v: string }[] {
  const card = { title: "An Invented Title", acquisitionId: ID, journeyId: null, ids: { tmdb: 41 }, kind: "movie" };
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/journeys") return stages as Result;
      if (address === "/api/v1/acquisition/to-handle") return { arrivals: [], inFlight: [card], blocked: [], takeable: [] } as Result;
      return undefined;
    },
  };
  const blocks = producerFor("ladder")!(ID, cache)?.blocs ?? [];
  return (blocks.find((block) => block?.type === "faits") as { lignes: { c: string; v: string }[] }).lignes;
}

const card = (download: Partial<Download>, withheld = false) => mediumCardMarkup({
  title: "An Invented Title", ladder: ladder(download, withheld) as unknown as MediumCard["ladder"],
});
const text = (markup: string) => markup.replace(/<[^>]+>/g, " ").replace(/&#39;/g, "'").replace(/\s+/g, " ");
const next = (state: string) => i18next.t(`surfaces.download.next.${state}`).replace(/\s+/g, " ");

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the card of a download under way", () => {
  it("gives its percentage and its bar, and says nothing more while it runs", () => {
    expect(text(card({}))).toMatch(/42 %/);
    expect(text(card({ progress: 0.57 }))).toMatch(/57 %/);
    expect(card({})).toMatch(/<progress[^>]*data-part="card\/progress"[^>]*value="0.426"/);
    expect(card({})).not.toContain("card/reason");
  });

  it("says it was paused in qBittorrent, in place of the step, and keeps its figure", () => {
    const said = text(card({ state: "paused" }));
    expect(said).toContain("en pause dans qBittorrent");
    expect(said).toContain("42 %");
  });

  it("says it stands still, since when, and what will happen", () => {
    const said = text(card({ state: "still", since: SINCE }));
    expect(said).toMatch(/À l'arrêt depuis .*personne ne partage ce torrent/);
    expect(said).toContain(next("still"));
  });

  it("says from when another may replace a download that received nothing, until that hour has passed", () => {
    const download = { state: "still", progress: 0, since: SINCE } as Download;
    const from = momentOf(SINCE + 7200, new Date((SINCE + 60) * 1000));
    const before = downloadSentences(download, false, (SINCE + 60) * 1000);
    expect(before).toContain(i18next.t("surfaces.download.next.stillEmpty", { moment: from }));
    const after = downloadSentences(download, false, (SINCE + 7200) * 1000);
    expect(after).toContain(i18next.t("surfaces.download.next.still"));
    expect(downloadSentences({ ...download, progress: 0.4 }, false, (SINCE + 60) * 1000))
      .toContain(i18next.t("surfaces.download.next.still"));
  });

  it("lets the held-back replacement say what will happen, never two answers", () => {
    const said = text(card({ state: "still", since: SINCE }, true));
    expect(said).toContain("Remplacement suspendu");
    expect(said).not.toContain(next("still"));
  });

  it("says it was removed from qBittorrent, with no figure left, and what follows", () => {
    const markup = card({ state: "removed", since: SINCE });
    expect(text(markup)).toContain("retiré de qBittorrent");
    expect(text(markup)).toContain(next("removed"));
    expect(markup).not.toContain("card/progress");
  });

  it("dates the last state given while qBittorrent does not answer, whatever that state was", () => {
    expect(text(card({ knownAt: SINCE }))).toMatch(/42 %.*qBittorrent ne répond pas|qBittorrent ne répond pas.*42 %/);
    expect(text(card({ state: "paused", knownAt: SINCE }))).toContain("qBittorrent ne répond pas");
  });
});

describe("the journey sheet over a download under way", () => {
  it("says the percentage, the pause or the removal on the download's own line", () => {
    const line = (download: Partial<Download>) => linesOver(ladder(download))[3].v;
    expect(line({})).toMatch(/^42/);
    expect(line({ state: "still" })).toBe("à l'arrêt"); // french-ok: the rendered words
    expect(line({ state: "paused" })).toBe("en pause dans qBittorrent");
    expect(line({ state: "removed" })).toBe("retiré de qBittorrent");
  });

  it("says under it why it does not move", () => {
    const download = { state: "still", progress: 0.426, since: SINCE } as Download;
    expect(linesOver(ladder(download)).slice(4, 6).map((line) => line.c)).toEqual(downloadSentences(download));
  });
});

describe("the season's row on the sheet, over the same card", () => {
  it("says the card's own words, in every state", () => {
    for (const state of ["running", "paused", "still"] as const) {
      const stages = ladder({ state });
      const queue = { arrivals: [], inFlight: [{ title: "An Invented Title", kind: "show", ids: { tmdb: 41 }, season: 1, ladder: stages }], blocked: [], takeable: [] };
      const recovery = askedSeasons(queue as never, { title: "An Invented Title", kind: "show", ids: { tmdb: 41 } }).get(1)!;
      const words = rungStanding({ rung: recovery.rung!, state: recovery.state, download: recovery.download });
      expect(text(card({ state }))).toContain(words.replace(/\s+/g, " "));
      expect(words).toMatch(/42/);
    }
  });
});

describe("the one line of a card whose list is read while it moves", () => {
  const line = (download: Partial<Download>) => downloadCardLine({ state: "running", progress: 0.4, ...download } as Download, SINCE * 1000);

  it("says each state in its own words, and a silent client before any of them", () => {
    expect(line({})).toBeUndefined();
    expect(line({ state: "paused" })).toBe("Relancez-le dans qBittorrent");
    expect(line({ state: "still", since: SINCE })).toMatch(/^À l'arrêt depuis \d/);
    expect(line({ state: "broken", since: SINCE })).toMatch(/^En erreur depuis \d/);
    expect(line({ state: "removed", since: SINCE })).toBe("Cherché de nouveau dès que confirmé");
    expect(line({ state: "paused", knownAt: SINCE })).toMatch(/^qBittorrent muet depuis \d/);
    expect(line({ state: "paused", knownAt: SINCE - 3 * 86_400 })).toMatch(/^qBittorrent muet depuis le \d/);
  });
});
