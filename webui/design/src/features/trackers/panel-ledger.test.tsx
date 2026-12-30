// A tracker's ledger on its panel: what is measured, what is a minimum, what is unknown.
//
// Every figure is invented. The arithmetic is the server's and is tested there; what is held here is the
// words, for a figure that reads as something it is not is the fault this block can commit.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import "../../i18n";
import TRACKERS from "../../mocks/seeds/trackers.json";
import { routes } from "../../mocks/handlers";
import type { Schemas } from "../../lib/contract-schemas";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import { barHeight, daySentence, LedgerView, outlookWords, roomWords } from "./panel-ledger";
import "./panel-tracker";
import type { Tracker } from "./queries";

type Ledger = Schemas["TrackerLedger"];
type Threshold = Schemas["TrackerLedgerThreshold"];

const GIB = 1024 ** 3;

const above: Threshold = {
  kind: "alert", ratio: 1.2, below: false, downloadRoomBytes: 350 * GIB, uploadMissingBytes: null,
  outlook: "dated", crossesAt: Date.UTC(2026, 10, 3, 12) / 1000,
};
const unknown: Threshold = {
  kind: "floor", ratio: 1, below: null, downloadRoomBytes: null, uploadMissingBytes: null,
  outlook: "unknown", crossesAt: null,
};

/** A ledger of two days, over the fields a test sets. */
function ledger(fields: Partial<Ledger>): Ledger {
  return {
    tracker: "c411", observedAt: 1, trend: null, thresholds: [], roomUnknownReason: null,
    days: [
      { day: "2026-10-01", uploadedBytes: null, downloadedBytes: null, state: "unread" },
      { day: "2026-10-02", uploadedBytes: 0, downloadedBytes: 3 * GIB, state: "running" },
    ],
    ...fields,
  };
}

/** The view, drawn. */
function drawn(fields: Partial<Ledger> = {}): string {
  return renderToStaticMarkup(createElement(LedgerView, { ledger: ledger(fields) }));
}

describe("a day of the ledger", () => {
  it("says a measured zero and an unknown apart, and a part of a day by its readings", () => {
    const day = { day: "2026-10-01", uploadedBytes: 0, downloadedBytes: 12 * GIB };
    expect(daySentence({ ...day, state: "whole" })).toBe("1er octobre : 0 o envoyés, 12 Gio téléchargés."); // french-ok: the rendered line
    expect(daySentence({ ...day, state: "running" })).toContain("jusqu'ici"); // french-ok: the rendered line
    expect(daySentence({ ...day, state: "partial" })).toContain("relevés incomplets"); // french-ok: the rendered line
    const unread = daySentence({ day: "2026-10-01", uploadedBytes: null, downloadedBytes: null, state: "unread" });
    expect(unread).toContain("pas de relevé, volumes inconnus"); // french-ok: the rendered line
    expect(unread).not.toContain("0");
  });

  it("does not say a day was not read when it was, with nothing to compare its reading to", () => {
    const read = daySentence({ day: "2026-10-01", uploadedBytes: null, downloadedBytes: null, state: "unmeasured" });
    expect(read).toBe("1er octobre : pas assez de relevés, volumes inconnus."); // french-ok: the rendered line
    expect(drawn()).toContain("Volumes inconnus"); // french-ok: the legend covers both reasons
  });

  it("draws a small volume, and draws nothing for none", () => {
    expect(barHeight(1, 1_000_000)).toBeGreaterThan(0);
    expect(barHeight(0, 1_000_000)).toBe(0);
    expect(barHeight(0, 0)).toBe(0);
    expect(barHeight(50, 100)).toBe(50);
  });
});

describe("a threshold of the ledger", () => {
  it("says what can still be downloaded and the date it is crossed", () => {
    expect(roomWords(above)).toBe("encore 350 Gio"); // french-ok: the rendered value
    expect(outlookWords(above)).toContain("franchi le 3 novembre"); // french-ok: the rendered line
    expect(outlookWords({ ...above, outlook: "never", crossesAt: null })).toContain("Pas franchi"); // french-ok: the rendered line
    expect(outlookWords({ ...above, outlook: "beyondYear", crossesAt: null })).toContain("un an"); // french-ok: the rendered line
  });

  it("says the upload missing once it is crossed", () => {
    const below: Threshold = { ...above, below: true, downloadRoomBytes: null, uploadMissingBytes: 12 * GIB };
    expect(roomWords(below)).toBe("il manque 12 Gio"); // french-ok: the rendered value
    expect(outlookWords(below)).toContain("retrouvé le 3 novembre"); // french-ok: the rendered line
  });

  it("is unknown, never zero, when nothing can compute it", () => {
    expect(roomWords(unknown)).toBe("inconnu"); // french-ok: the rendered value
    expect(outlookWords(unknown)).toBe("Date inconnue."); // french-ok: the rendered line
  });
});

describe("the ledger, drawn", () => {
  it("names every day, and today's figures before any is chosen", () => {
    const html = drawn();
    expect(html.match(/data-part="trackers\/ledger-day"/g)).toHaveLength(2);
    expect(html).toMatch(/data-part="trackers\/ledger-reading"[^>]*>2 octobre, jusqu/); // french-ok: the rendered line
    expect(html).toContain('data-state="unread"');
  });

  it("says the period its rate rests on, and that it has none when it has none", () => {
    expect(drawn()).toContain("Pas assez de relevés récents"); // french-ok: the rendered line
    const html = drawn({
      trend: {
        since: Date.UTC(2026, 8, 20, 12) / 1000, until: Date.UTC(2026, 9, 2, 12) / 1000,
        uploadedPerDay: 5 * GIB, downloadedPerDay: 0,
      },
    });
    expect(html).toContain("du 20 septembre au 2 octobre"); // french-ok: the rendered line
  });

  it("says why no room is computed", () => {
    expect(drawn()).not.toContain("trackers/ledger-room-reason");
    expect(drawn({ thresholds: [unknown], roomUnknownReason: "ratioNotPublished" }))
      .toContain("ne publie pas le ratio"); // french-ok: the rendered line
  });
});

describe("the tracker's panel", () => {
  /** The kinds of the blocks of a tracker's panel. */
  function blocksOf(tracker: Tracker): string[] {
    const cache = { held: (key: unknown) => (String(key).includes("config") ? [] : [tracker]) } as PanelCache;
    return (producerFor("tracker")!(tracker.name, cache)?.blocs ?? []).flatMap((block) => (block ? [block.type] : []));
  }

  it("holds the ledger of an account that was read, and of no other", () => {
    const seeded = {
      ...TRACKERS[0], ratioUnknownReason: null,
      crossSeed: { enabled: false, acceptsUploads: false, engineEnabled: false, active: 0, failed: 0, lastInjectedAt: null },
    } as unknown as Tracker;
    expect(blocksOf(seeded)).toContain("trackerLedger");
    expect(blocksOf({ ...seeded, figures: null, ratioUnknownReason: "notReadYet" })).not.toContain("trackerLedger");
  });
});

describe("the layer's ledger", () => {
  it("answers a tracker it holds, and refuses the others", () => {
    const route = routes().find((one) => one.operationId === "readTrackerLedger")!;
    const ask = (tracker: string) => route.handle({
      path: "", parameters: { tracker }, query: new URLSearchParams(), body: undefined,
    } as never) as Ledger;
    expect(ask("c411").days).toHaveLength(14);
    expect(ask("c411").thresholds.length).toBeGreaterThan(0);
    expect(ask("elsewhere")).not.toHaveProperty("days");
  });
});
