// The journey panel of an acquisition the pipeline's pause holds says so, in its card's own words.
//
// WHAT MAKES THIS NON-VACUOUS. Paused, a journey stood on its arrival rung « waiting », with no word of the pause,
// on its card as in its panel (play of 2026-12-27).
import { beforeEach, expect, it, vi } from "vitest";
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
const { mediumCardMarkup } = await import("./card-markup");
await import("./panel-journey");

const ID = "acquisition-88";

/** The card of a journey standing on its arrival, for a reason or for none. */
const cardHeldBy = (reason?: string) => ({
  title: "An Invented Film", acquisitionId: ID, journeyId: "tunnel-88", ids: { tmdb: 88 }, kind: "movie",
  ladder: [{ rung: "downloading", state: "done" }, { rung: "arrived", state: "waiting", ...(reason ? { reason } : {}) }],
});

/** The notes of the sheet drawn over that card. */
function notesOf(card: ReturnType<typeof cardHeldBy>): string[] {
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      if (key[0] === "/api/v1/acquisition/journeys") return card.ladder as Result;
      if (key[0] === "/api/v1/decisions/") return { pending: [], settled: [] } as Result;
      if (key[0] === "/api/v1/acquisition/to-handle")
        return { arrivals: [], inFlight: [card], blocked: [], takeable: [] } as Result;
      return undefined;
    },
  };
  const blocks = producerFor("ladder")!(ID, cache)?.blocs ?? [];
  return blocks.flatMap((block) => (block?.type === "note" ? [(block as { text: string }).text] : []));
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

it.each(["pipeline_paused", "medium_held"])("says what holds it, on its card and in its panel (%s)", (reason) => {
  const said = i18next.t(`surfaces.ladder.reasons.${reason}`);
  const card = cardHeldBy(reason);
  expect(notesOf(card)).toContain(said);
  expect(mediumCardMarkup(card as never).replaceAll("&#39;", "'").replaceAll("&#x27;", "'")).toContain(said);
  expect(notesOf(cardHeldBy())).not.toContain(said);
});
