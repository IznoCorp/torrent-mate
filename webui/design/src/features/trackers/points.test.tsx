// An account's seeding points, on its row and in its panel.
//
// WHAT MAKES THIS NON-VACUOUS. A balance the tracker did not give and a balance of zero are posed side by side:
// a reader that falls back on 0 draws the same line for both, and fails here. Two trackers are drawn in two
// units, so a line that words every tracker's points alike fails too. Every figure is invented.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../i18n";
import TRACKERS from "../../mocks/seeds/trackers.json";
import { producerFor, type FactLine, type PanelCache } from "../../ui/panel/contract";
import { TrackersTab } from "./trackers-tab";
import "./panel-tracker";
import type { Tracker } from "./queries";

type Points = NonNullable<NonNullable<Tracker["figures"]>["points"]>;

const seeded = TRACKERS[0] as unknown as Tracker;
const SINCE = Date.UTC(2026, 7, 3, 12) / 1000;
const ZEN: Points = { unit: "zen", balance: 1840, perHour: null, earned: { amount: 21, since: SINCE } };
const TOKENS: Points = { unit: "tokens", balance: 640, perHour: 4.25, earned: null };
let roster: Tracker[] = [];

/**
 * A tracker whose account reads the points given.
 *
 * @param points The points.
 * @returns The tracker.
 */
function having(points: Points | null): Tracker {
  return {
    ...seeded,
    crossSeed: { enabled: false, acceptsUploads: false, engineEnabled: false, active: 0, failed: 0, lastInjectedAt: null },
    ratioUnknownReason: null,
    figures: { ...seeded.figures!, points },
  };
}

/**
 * The facts of the panel of the one tracker held.
 *
 * @param points Its points.
 * @returns Each fact's name and value, joined.
 */
function facts(points: Points | null): string[] {
  const tracker = having(points);
  const cache = { held: (key: unknown) => (String(key).includes("config") ? [] : [tracker]) } as PanelCache;
  const factsBlock = producerFor("tracker")?.(tracker.name, cache)?.blocs?.find((one) => one?.type === "faits");
  const lines = (factsBlock as unknown as { lignes: FactLine[] }).lignes;
  return lines.map((line) => `${String(line.c)} | ${String(line.v)}`.replace(/[\u00a0\u202f]/g, " "));
}

/**
 * The points' line of the one row drawn.
 *
 * @param points The tracker's points.
 * @returns Its text, or null when the row draws none.
 */
function row(points: Points | null): string | null {
  roster = [having(points)];
  const line = /data-part="trackers\/points"[^>]*>([^<]*)</.exec(renderToStaticMarkup(createElement(TrackersTab)));
  return line === null ? null : (line[1] ?? "").replace(/[\u00a0\u202f]/g, " ");
}

vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTrackers: () => ({ data: roster, isError: false }),
  useDownloads: () => ({ data: { downloads: [] } }),
  useObligations: () => ({ data: { items: [] } }),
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

beforeEach(() => {
  roster = [];
});

describe("an account's points", () => {
  it("are said on the row in the tracker's own unit", () => {
    expect(row(ZEN)).toBe("Zen : 1 840");
    expect(row(TOKENS)).toBe("Jetons : 640"); // french-ok: the rendered line
  });

  it("are said on the panel with what the tracker publishes of the gain", () => {
    expect(facts(ZEN)).toEqual(expect.arrayContaining([
      "Zen | 1 840",
      "Zen gagnés depuis le 3 août | 21", // french-ok: the rendered line
    ]));
    expect(facts(TOKENS)).toEqual(expect.arrayContaining([
      "Jetons | 640", // french-ok: the rendered line
      "Jetons gagnés par heure | 4,25", // french-ok: the rendered line
    ]));
  });

  it("say a balance the tracker did not give, never a zero", () => {
    expect(row({ ...ZEN, balance: null })).toBe("Zen : non communiqué"); // french-ok: the rendered line
    expect(row({ ...ZEN, balance: 0 })).toBe("Zen : 0");
  });

  it("draw a gain of zero, and no line for a gain nobody measured", () => {
    expect(facts({ ...ZEN, earned: { amount: 0, since: SINCE } })).toContain("Zen gagnés depuis le 3 août | 0"); // french-ok: the rendered line
    expect(facts({ ...ZEN, earned: null }).filter((line) => line.startsWith("Zen"))).toEqual(["Zen | 1 840"]);
  });

  it("are not drawn for a tracker whose points are not shown", () => {
    expect(row(null)).toBeNull();
    expect(facts(null).some((line) => /^(Zen|Jetons)/.test(line))).toBe(false); // french-ok: the rendered line
  });

  it("are dated by the account's reading", () => {
    expect(facts(ZEN).some((line) => line.startsWith("Compte lu | "))).toBe(true); // french-ok: the rendered line
  });
});
