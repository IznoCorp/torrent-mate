// A medium identified otherwise than asked, before it is filed: its card is the medium identified's, and says what was
// asked for in the sentence its torrent's card already says it with.
//
// The card linked to the medium identified under the title and the poster of the one asked for.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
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
await import("./panel-follow");

const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];
const CARD = {
  title: "Harbour Lights", kind: "movie", ids: { tmdb: 7000002 }, journeyId: "j1", acquisitionId: "1", mediaId: null,
  poster: null, withoutPoster: true, askedFor: "Autumn Quarry", plexMatch: undefined,
  ladder: RUNGS.map((rung, index) => ({ rung, state: index < 6 ? "done" : index === 6 ? "waiting" : "pending",
    at: index < 7 ? 1 : null, ...(index === 6 ? { reason: "pipeline_paused" } : {}) })),
};
const FILM = i18next.t("screens.torrents.notAsked", { asked: "Autumn Quarry" });
const SHOW = i18next.t("screens.torrents.notAskedShow", { asked: "Autumn Quarry" });

/** The notes a panel holds over the queue holding one card. */
function notesOf(producer: string, subject: string, card: object): string[] {
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/journeys") return CARD.ladder as Result;
      if (address === "/api/v1/acquisition/to-handle")
        return { arrivals: [card], inFlight: [], blocked: [], takeable: [] } as Result;
      if (/followed|incomplete/.test(address)) return [] as Result;
      return (address.includes("membership") ? { inLibrary: false } : undefined) as Result;
    },
  };
  const blocks = (producerFor(producer)!(subject, cache)?.blocs ?? []) as ({ type: string; text?: string } | null)[];
  return blocks.flatMap((block) => (block?.type === "note" && block.text !== undefined ? [block.text] : []));
}

describe("a medium identified otherwise than asked", () => {
  it("says what was asked for on its card, and still what it waits on", () => {
    const markup = mediumCardMarkup(CARD as unknown as MediumCard);
    expect(markup).toContain(`${FILM} ${i18next.t("surfaces.ladder.reasons.pipeline_paused")}`);
    expect(markup).toContain("Harbour Lights");
  });

  it("names a show as a show", () => {
    expect(mediumCardMarkup({ ...CARD, kind: "show" } as unknown as MediumCard)).toContain(SHOW);
  });

  it("says it in its journey sheet and in the panel its card opens", () => {
    const address = /data-panel="([^":]+):([^"]+)"/.exec(mediumCardMarkup(CARD as unknown as MediumCard));
    expect(notesOf("ladder", "1", CARD)).toContain(FILM);
    expect(notesOf(address![1], address![2], CARD)).toContain(FILM);
  });

  it("says nothing of a medium identified as asked", () => {
    const { askedFor: _, ...asked } = CARD;
    const said = i18next.t("screens.torrents.notAsked", { asked: "" }).slice(0, 20);
    expect(mediumCardMarkup(asked as unknown as MediumCard)).not.toContain(said);
    expect(notesOf("ladder", "1", asked).join()).not.toContain(said);
  });
});
