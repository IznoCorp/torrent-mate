// Where « Ce que ce passage a laissé » points (row 906): the passage's own card in « À traiter », found by the
// journey the server names, or the tab as a whole, never a card that is not there.
//
// WHAT MAKES THIS NON-VACUOUS. The same passage is drawn against four queues — its card stopped in « À traiter »,
// its card gone, its card only « En cours », and no answer — and a run that is no passage beside it: the card's
// words and its landing appear in the first case alone.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import type { AcquisitionQueue } from "../../lib/queue";
import { leftBehindPointer } from "./run-left-behind";
import { RunBody } from "./run-screen";

await i18next.changeLanguage("fr");

const say = i18next.t.bind(i18next) as unknown as (key: string) => string;

const JOURNEY = "journey-7";
const ACQUISITION = "41";

/**
 * One medium's passage whose Plex check failed: it left its medium blocked.
 *
 * @param journeyId The journey the server names for it.
 * @returns The passage, as the run's page reads it.
 */
function passage(journeyId: string | null): Schemas["RunDetail"] {
  return {
    runUid: "a", trigger: "completion", dryRun: false, startedAt: "2026-08-14T05:08:22+00:00",
    endedAt: "2026-08-14T05:10:06+00:00", outcome: "error", durationS: 104, kind: "pipeline", command: null,
    steps: [{ name: "plex", status: "error", startedAt: null, endedAt: null, counts: { blocked: 1 }, reasons: [] }],
    error: null, optionsJson: null, outputTail: null, subject: "Les Grues de Marbre", journeyId,
  };
}

/**
 * A card of the passage's journey, on its ladder.
 *
 * @param state The state of its Plex rung.
 * @returns The card.
 */
function card(state: "blocked" | "now"): AcquisitionQueue["blocked"][number] {
  return {
    journeyId: JOURNEY, acquisitionId: ACQUISITION, mediaId: null, title: "Les Grues de Marbre", kind: "movie",
    ids: null, poster: null, ladder: [{ id: "plex", state }],
  } as unknown as AcquisitionQueue["blocked"][number];
}

/**
 * A queue answer.
 *
 * @param lists The lists it holds.
 * @returns The answer.
 */
function queue(lists: Partial<AcquisitionQueue>): AcquisitionQueue {
  return { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [], ...lists } as AcquisitionQueue;
}

/** The pointer's markup on the run's page, or "" when none is drawn. */
function pointer(run: Schemas["RunDetail"], answered?: AcquisitionQueue): string {
  const html = renderToStaticMarkup(createElement(RunBody, { run, queue: answered }));
  return html.match(/<button[^>]*data-part="cross-reference"[^>]*>.*?<\/button>/)?.[0] ?? "";
}

describe("« Ce que ce passage a laissé »", () => {
  it("points at the passage's own card when « À traiter » holds it", () => {
    const drawn = pointer(passage(JOURNEY), queue({ blocked: [card("blocked")] }));
    expect(drawn).toContain(`data-dial="todo:${ACQUISITION}"`);
    expect(drawn).toContain(say("screens.run.leftBehindCardLink"));
  });

  it("lands on the tab when the card it finds names no acquisition", () => {
    const named = { ...card("blocked"), acquisitionId: null };
    expect(leftBehindPointer(JOURNEY, true, queue({ blocked: [named] }))).toEqual({ dial: "todo", card: true });
  });

  it("points at the tab, never at a card, when the card is gone", () => {
    const drawn = pointer(passage(JOURNEY), queue({}));
    expect(drawn).toContain('data-dial="todo"');
    expect(drawn).toContain(say("screens.run.leftBehindLink"));
    expect(drawn).not.toContain(say("screens.run.leftBehindCardLink"));
  });

  it("points at no card « En cours » holds: « dans À traiter » would be false", () => {
    const drawn = pointer(passage(JOURNEY), queue({ inFlight: [card("now")] }));
    expect(drawn).toContain('data-dial="todo"');
    expect(drawn).not.toContain(say("screens.run.leftBehindCardLink"));
  });

  it("points at the tab, never at a card, while the queue has not answered or was refused", () => {
    const drawn = pointer(passage(JOURNEY));
    expect(drawn).toContain('data-dial="todo"');
    expect(drawn).not.toContain(say("screens.run.leftBehindCardLink"));
  });

  it("points at the tab for a run that is no passage, whatever the queue holds", () => {
    const drawn = pointer(passage(null), queue({ blocked: [card("blocked")] }));
    expect(drawn).toContain('data-dial="todo"');
    expect(drawn).not.toContain(say("screens.run.leftBehindCardLink"));
  });

  it("draws nothing for a passage that left nothing and has no card in « À traiter »", () => {
    expect(leftBehindPointer(JOURNEY, false, queue({}))).toBeNull();
  });
});
