// The journey panel of an acquisition the pipeline's pause holds says so, in its card's own words.
//
// WHAT MAKES THIS NON-VACUOUS. Paused, a journey stood on its arrival rung « waiting », with no word of the pause,
// on its card as in its panel (play of 2026-12-27).
import { beforeEach, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { reasonInWords } from "../../lib/reasons";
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
await import("./panel-follow");

const ID = "acquisition-88";

/** The card of a journey standing on its arrival, for a reason or for none. */
const cardHeldBy = (reason?: string) => ({
  title: "An Invented Film", acquisitionId: ID, journeyId: "tunnel-88", ids: { tmdb: 88 }, kind: "movie",
  ladder: [{ rung: "downloading", state: "done" }, { rung: "arrived", state: "waiting", ...(reason ? { reason } : {}) }],
});

/**
 * The panel of a kind drawn over that card.
 *
 * @param card The card the queue serves.
 * @param kind The panel's kind.
 * @param journey The rungs the journey's own read holds; the card's when absent.
 * @param follows The follows the cache holds.
 */
function panelOf(
  card: ReturnType<typeof cardHeldBy>, kind: string, journey: unknown = card.ladder, follows: unknown[] = [],
) {
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      if (key[0] === "/api/v1/acquisition/journeys") return journey as Result;
      if (key[0] === "/api/v1/decisions/") return { pending: [], settled: [] } as Result;
      if (key[0] === "/api/v1/acquisition/to-handle")
        return { arrivals: [], inFlight: [card], blocked: [], takeable: [] } as Result;
      if (key[0] === "/api/v1/acquisition/followed") return (key[2] === "completeness" ? undefined : follows) as Result;
      if (String(key[0]).includes("incomplete")) return [] as Result;
      if (String(key[0]).includes("membership")) return { inLibrary: false, kind: "movie" } as Result;
      return undefined;
    },
  };
  return producerFor(kind)!(ID, cache);
}

/** The notes of a panel drawn over that card, the journey's sheet unless another kind is named. */
function notesOf(card: ReturnType<typeof cardHeldBy>, kind = "ladder", journey: unknown = card.ladder): string[] {
  const blocks = panelOf(card, kind, journey)?.blocs ?? [];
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

it("says it in the journey whose own read is from before the pause", () => {
  const said = i18next.t("surfaces.ladder.reasons.pipeline_paused");
  expect(notesOf(cardHeldBy("pipeline_paused"), "ladder", cardHeldBy().ladder)).toContain(said);
});

it("says it in the panel the card opens, and never « en cours » over it", () => {
  const said = i18next.t("surfaces.ladder.reasons.pipeline_paused");
  expect(notesOf(cardHeldBy("pipeline_paused"), "acquisition")).toContain(said);
  expect(panelOf(cardHeldBy("pipeline_paused"), "acquisition")?.puce?.[1])
    .toBe(i18next.t("surfaces.ladder.causeShort.pipeline_paused"));
  expect(notesOf(cardHeldBy(), "acquisition")).not.toContain(said);
});

it("says it on the chip of a followed medium's panel too", () => {
  const follow = {
    title: "An Invented Film", kind: "movie", status: "acquiring", ids: { tmdb: 88 }, addedAt: 1, searches: 0,
    fresh: false, poster: null, year: 2026, nextAirDate: null, showStatus: null,
  };
  const said = i18next.t("surfaces.ladder.causeShort.pipeline_paused");
  expect(panelOf(cardHeldBy("pipeline_paused"), "acquisition", undefined, [follow])?.puce?.[1]).toBe(said);
  expect(panelOf(cardHeldBy(), "acquisition", undefined, [follow])?.puce?.[1]).not.toBe(said);
});

it("says what a scrape that passed left for a person: in few words on the card, with its files on both sheets", () => {
  const left = { code: "step.scrape.subtitle_left" as const, params: { name: "Drift", files: ["Subs/eng.srt"] } };
  const kept = { ...cardHeldBy("pipeline_paused"), remarks: [left, left] };
  const drawn = (card: object) => words(mediumCardMarkup(card as Parameters<typeof mediumCardMarkup>[0]));
  const words = (markup: string) => markup.replace(/<[^>]*>/g, " ").replaceAll("&#39;", "'").replace(/\s+/g, " ");
  const said = i18next.t("surfaces.card.remarks", { said: i18next.t("reasons.short.step.scrape.subtitle_left.unknown") });
  const flat = said.replace(/\s+/g, " ");
  const card = drawn(kept);
  expect(card).toContain(i18next.t("surfaces.ladder.reasons.pipeline_paused").replace(/\s+/g, " "));
  expect(card.split(flat)).toHaveLength(2);
  expect(drawn(cardHeldBy())).not.toContain(flat);
  expect(notesOf(kept)).toContain(reasonInWords(left));
  expect(notesOf(kept, "acquisition")).toContain(reasonInWords(left));
});

it("says it no more on a card whose journey is closed", () => {
  const kept = { ...cardHeldBy(), closure: { reason: "abandoned" as const, at: 1 },
    remarks: [{ code: "step.scrape.subtitle_left" as const, params: { name: "Drift", files: ["Subs/eng.srt"] } }] };
  expect(mediumCardMarkup(kept as unknown as Parameters<typeof mediumCardMarkup>[0])).not.toContain(i18next.t("reasons.short.step.scrape.subtitle_left.unknown").split(",")[0]);
});

it("names everything a shared folder holds, on both sheets of its card", () => {
  const said = i18next.t("surfaces.card.folderHolds", { held: "S01E01, S01E02" });
  const shared = { ...cardHeldBy(), folderHolds: ["S01E01", "S01E02"] };
  expect(notesOf(shared)).toContain(said);
  expect(notesOf(shared, "acquisition")).toContain(said);
  expect(notesOf(cardHeldBy())).not.toContain(said);
});

// READ AS EACH ACCOUNT, 2027-01-02: red on its card, the same words stood blue in the panel the card opens, as if the
// step ran.
it("wears, over a step that stopped, the tone its card wears", () => {
  const stoppedAt = (state: string) => ({ ...cardHeldBy(), ladder: [{ rung: "downloading", state: "done" }, { rung: "identified", state }] });
  const stopped = stoppedAt("blocked");
  expect(mediumCardMarkup(stopped as never)).toContain('data-tone="danger"');
  expect(panelOf(stopped, "acquisition")?.puce?.[0]).toBe("danger");
  expect(panelOf(stoppedAt("now"), "acquisition")?.puce?.[0]).not.toBe("danger");
});
