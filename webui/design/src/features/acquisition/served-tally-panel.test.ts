// Row 801: the follow panel prints the tally the seasons read SERVES — the « Incomplets » row's figure — and its
// « À récupérer » status and the act it leads with agree with that figure.
//
// WHAT MAKES THIS NON-VACUOUS. The seasons read below serves a held-of-aired figure that differs from what the old
// client rule (« held number <= aired count ») would count from the same held numbers: 27 aired episodes scattered
// between 1 and 98 over a season held 1..41 is 13 held, not 27. The old panel drew « 27/27 » beside an « À récupérer »
// status and a « Compléter » act, a complete figure over an incomplete show.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";
import { followFacts } from "./follow-facts";
import { primaryAction } from "./follow-actions";
import type { SeasonsAnswer } from "../../lib/season-rows";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueKey: (scenario: string) => ["queue", scenario],
  queueNow: () => ({ takeable: [], blocked: [], stuck: [], moving: [], settled: [], inFlight: [] }),
}));

/** 1..n. */
const upTo = (count: number): number[] => Array.from({ length: count }, (_, index) => index + 1);

const TITLE = "Corridor Talk";

/**
 * What the panel reads of a medium nobody follows: the seasons read, and the « Incomplets » rows, as the layer serves them.
 *
 * @param answer The seasons read.
 * @param incomplete The « Incomplets » rows.
 * @returns The cache.
 */
function cacheOf(answer: SeasonsAnswer, incomplete: { title: string; owned: number; aired: number }[]): PanelCache {
  return {
    held: <Result,>(key: readonly unknown[]) => {
      const text = JSON.stringify(key);
      if (key[0] === "queue") return { takeable: [], inFlight: [], blocked: [], arrivals: [] } as Result;
      if (text.includes("membership")) return { inLibrary: true, kind: "show" } as Result;
      if (text.includes("seasons")) return answer as Result;
      if (text.includes("incomplete")) return incomplete as Result;
      return (/follows|followed/.test(text) ? [] : undefined) as Result;
    },
  } as PanelCache;
}

/** 27 aired episodes scattered between 1 and 98, 13 of them at 41 or below; the library holds 1..41. */
function scattered(): SeasonsAnswer {
  return {
    seasons: [{ number: 1, episodes: 28, airDate: null, offCatalogue: [] }],
    owned: { "1": upTo(41) },
    aired: { "1": 27 },
    tally: { aired: 27, owned: 13 },
    heldAired: { "1": 13 },
    missing: { "1": [44, 47, 50, 53, 57, 60, 64, 68, 71, 75, 80, 86, 91, 98] },
  };
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the follow panel of a show nobody follows prints the served tally", () => {
  it("reads 13/27 — the « Incomplets » row's figure — not the 27/27 « held number <= aired count » counts", () => {
    const row = { title: TITLE, owned: 13, aired: 27, ids: { tvdb: 5101 } } as { title: string; owned: number; aired: number };
    const facts = followFacts({ title: TITLE, own: () => true, identity: { ids: { tvdb: 5101 }, kind: "show" } }, cacheOf(scattered(), [row]));
    expect(facts?.fraction).toBe(`${row.owned}/${row.aired}`);
    // The season row the panel draws carries the same served count.
    expect(facts?.seasons).toEqual([[1, 27, 13]]);
  });

  it("an incomplete show reads « À récupérer » and offers « Relancer le suivi », which searches what is missing, beside an incomplete figure", () => {
    const facts = followFacts({ title: TITLE, own: () => true, identity: { ids: { tvdb: 5101 }, kind: "show" } }, cacheOf(scattered(), [{ title: TITLE, owned: 13, aired: 27, ids: { tvdb: 5101 } } as never]));
    expect(facts?.incomplete).toBe(true);
    expect(facts?.follow.status).toBe("to_grab");
    expect(primaryAction(facts!)?.text).toBe(i18next.t("panels.follow.relaunchFollow"));
    expect(facts?.fraction).not.toBe("27/27");
  });

  it("a show whose served tally misses nothing is not incomplete, and offers no « Suivre » to complete it", () => {
    const whole: SeasonsAnswer = {
      ...scattered(), owned: { "1": upTo(98) }, tally: { aired: 27, owned: 27 }, heldAired: { "1": 27 }, missing: { "1": [] },
    };
    const facts = followFacts({ title: TITLE, own: () => true, identity: { ids: { tvdb: 5101 }, kind: "show" } }, cacheOf(whole, []));
    expect(facts?.fraction).toBe("27/27");
    expect(facts?.incomplete).toBe(false);
    expect(primaryAction(facts!)?.text).not.toBe(i18next.t("panels.follow.relaunchFollow"));
  });
});
