// Row 535: a tracker whose ratio reads « Ratio inconnu » says WHY, in the operator's words, from the reason
// code the server sends (DOIT-2, « chaque rien a sa raison affichée »). c411's key without the profile scope
// and digitalcore's missing statistics endpoint read the same bare « Ratio inconnu » for a week.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";
import i18next from "i18next";
import TRACKERS from "../../mocks/seeds/trackers.json";
import { producerFor, type PanelDescriptor } from "../../ui/panel/contract";
import "./panel-tracker";
import { ratioReasonWords, TrackersTab } from "./trackers-tab";
import type { Tracker } from "./queries";
import { TRACKERS_KEY } from "../../lib/query-keys";

type Reason = NonNullable<Tracker["ratioUnknownReason"]>;

const REASONS: Reason[] = [
  "notPublished", "keyLacksScope", "keyRefused", "unreachable", "error", "switchedOff", "notReadYet",
];

const seeded = TRACKERS[0] as unknown as Tracker;
const known: Tracker = {
  ...seeded,
  ratioUnknownReason: null,
  crossSeed: { enabled: false, acceptsUploads: false, engineEnabled: false, active: 0, failed: 0, lastInjectedAt: null },
};
/** An account the engine holds no reading of, for the given reason. */
function unknown(reason: Reason): Tracker {
  return { ...known, figures: null, trend: null, ratioUnknownReason: reason };
}

const reads = vi.hoisted(() => ({ trackers: [] as unknown[] }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTrackers: () => ({ data: reads.trackers, isError: false }),
  useDownloads: () => ({ data: { downloads: [] } }),
  useObligations: () => ({ data: { items: [] } }),
  // THE CATALOGUE AS THE HOOK ANSWERS IT: the row reads its settings to know whether a save writes the switch.
  useSettingsCatalogue: () => ({ settings: [], isError: false, retry: () => undefined }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => true }),
}));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => 0,
  store: { touch: () => undefined },
}));

/** The tab, drawn over one tracker. */
function row(tracker: Tracker): string {
  reads.trackers = [tracker];
  return renderToStaticMarkup(createElement(TrackersTab));
}

describe("the words of a ratio's unknown reason", () => {
  it("has the operator's words for every code the server sends, in both languages", () => {
    for (const reason of REASONS) {
      for (const lng of ["fr", "en"]) {
        const words = i18next.t(`screens.trackers.ratioUnknownReasons.${reason}`, { lng });
        expect(words, `${lng} ${reason}`).not.toContain("ratioUnknownReasons");
        expect(words.length, `${lng} ${reason}`).toBeGreaterThan(10);
      }
    }
  });

  it("tells c411's key without the profile scope what to do on the tracker", () => {
    const words = ratioReasonWords(unknown("keyLacksScope"));
    expect(words).toContain("profile:read");
    expect(words).toBe(i18next.t("screens.trackers.ratioUnknownReasons.keyLacksScope"));
  });

  it("is nothing for a known ratio", () => {
    expect(ratioReasonWords(known)).toBeNull();
  });
});

describe("a tracker whose ratio is unknown", () => {
  it("says why under « Ratio inconnu », and a known ratio says nothing", () => {
    const html = row(unknown("keyLacksScope"));
    expect(html).toContain("Ratio inconnu");
    expect(html).toContain('data-part="trackers/ratio-reason"');
    expect(html).toContain('data-reason="keyLacksScope"');
    expect(html).toContain("profile:read");
    expect(row(known)).not.toContain('data-part="trackers/ratio-reason"');
  });
});

/** The tracker's panel, built over one tracker the cache holds. */
function panelOf(tracker: Tracker): PanelDescriptor {
  const cache = { held: (key: readonly unknown[]) => (key === TRACKERS_KEY ? ([tracker] as never) : undefined) };
  const descriptor = producerFor("tracker")!(tracker.name, cache);
  expect(descriptor).not.toBeNull();
  return descriptor!;
}

describe("the panel of a tracker whose ratio is unknown", () => {
  it("says the reason in a note under the facts, never as a fact's value", () => {
    const panel = panelOf(unknown("keyLacksScope"));
    const [facts, note] = panel.blocs ?? [];

    expect(facts).toMatchObject({ type: "faits" });
    // A sentence has no place in the facts' table: its values are short and flush right.
    for (const line of (facts as { lignes: { v: string }[] }).lignes) {
      expect(line.v).not.toContain("profile:read");
    }
    expect(note).toEqual({ type: "note", text: ratioReasonWords(unknown("keyLacksScope")) });
  });

  it("draws no note for a known ratio", () => {
    const [, note] = panelOf(known).blocs ?? [];

    expect((note as { type: string } | null)?.type).not.toBe("note");
  });
});
