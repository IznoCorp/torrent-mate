// « En cours » and « À traiter » with the automatic trigger off (row 403), the tabs RENDERED.
//
// WHAT MAKES THIS NON-VACUOUS. The tabs are rendered over a queue holding a complete download in
// no tunnel and a download still running, with the trigger off by either reason: « En cours »
// that drops the split draws both under « En vol » and no waiting section; « À traiter » that
// drops the hold draws its empty text. The trigger on draws neither, as before.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { heldRights } from "../../lib/account";
import { triggerHoldCardAct } from "./no-medium-cards";
import type { TriggerOff } from "./trigger-wait";
import type { Follow } from "./types";

// What the queue's read serves, and why the trigger is off.
const held = vi.hoisted(() => ({
  inFlight: [] as unknown[], off: null as TriggerOff | null, follows: [] as unknown[] | undefined,
}));

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
  posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("../../lib/queue", async (original) => {
  const real = await original<typeof import("../../lib/queue")>();
  return {
    STAGED_MEDIUM: real.STAGED_MEDIUM,
    carriedMedium: real.carriedMedium,
    queueKey: (scenario: string) => ["queue", scenario],
    queueNow: () => ({ takeable: [], blocked: [], stuck: [] }),
    useStaging: () => ({ data: { stuck: [], moving: [], settled: [] } }),
    useAcquisitionQueue: () => ({
      data: { takeable: [], inFlight: held.inFlight, blocked: [], arrivals: [] }, isError: false,
    }),
  };
});
vi.mock("./resumed", () => ({ useResumedMessage: () => undefined }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTriggerOff: () => held.off,
  useGrabNextSearch: () => ({ data: undefined }),
  useFollows: () => ({ data: held.follows }),
}));
vi.mock("./todo-pills", () => ({
  TODO_SEARCH_KEY: "todoSearch", TodoPills: () => null,
  todoFilterInForce: () => "all", todoSortInForce: () => "urgency",
}));
vi.mock("./now-filters", () => ({
  NOW_SEARCH_KEY: "nowSearch", NowFilters: () => null,
  nowFilterInForce: () => "all", nowSortInForce: () => "queue",
}));

const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

/**
 * A card on its way, its ladder standing at one rung.
 *
 * @param title Its title.
 * @param current The rung it stands on.
 * @param state That rung's state.
 * @returns The card.
 */
function card(title: string, current: string, state: string): QueueCard {
  const at = RUNGS.indexOf(current);
  const ladder = RUNGS.map((rung, index) => ({
    rung, state: index < at ? "done" : index === at ? state : "pending", reason: null, at: null,
  }));
  return {
    title, kind: "movie", ids: { tmdb: title.length }, poster: null, ladder,
    journeyId: null, acquisitionId: `wanted-${title}`, mediaId: null,
  } as unknown as QueueCard;
}

const COMPLETE = "Furious";
const RUNNING = "Silo";

/**
 * A tab drawn in French over the queue held.
 *
 * @param tab Which tab.
 * @returns Its markup.
 */
async function drawn(tab: "now" | "todo"): Promise<string> {
  await i18next.changeLanguage("fr");
  if (tab === "now") {
    const { NowTab } = await import("./now-tab");
    return renderToStaticMarkup(createElement(NowTab));
  }
  const { TodoTab } = await import("./todo-tab");
  return renderToStaticMarkup(createElement(TodoTab));
}

/**
 * The card titles each section of a tab draws, by the section's `data-part`.
 *
 * @param markup A tab's markup.
 * @returns For each section drawn, in order, its part and its cards' titles.
 */
function sectionsIn(markup: string): { part: string; titles: string[] }[] {
  return markup.split("<section").slice(1).map((chunk) => ({
    part: /^[^>]*data-part="([^"]*)"/.exec(chunk)?.[1] ?? "",
    titles: [...chunk.matchAll(/data-part="card\/title"[^>]*>([^<]*)</g)].map(([, title]) => title.trim()),
  }));
}

/**
 * The trigger's hold cards « À traiter » draws: each one's reason attribute and the markup up to the next card.
 *
 * @param markup The tab's markup.
 * @returns The holds, in order.
 */
function holdsIn(markup: string): { reason: string; text: string }[] {
  return [...markup.matchAll(/data-trigger-hold="([^"]*)"/g)].map((found) => {
    const rest = markup.slice(found.index);
    const next = rest.indexOf('data-part="card"', 1);
    return { reason: found[1], text: next === -1 ? rest : rest.slice(0, next) };
  });
}

describe("the tabs with the automatic trigger off", () => {
  beforeEach(() => {
    held.inFlight = [card(RUNNING, "downloading", "now"), card(COMPLETE, "arrived", "pending")];
  });

  it.each(["configuration", "person"] as const)("« En cours » draws the complete download apart, off by %s", async (off) => {
    held.off = off;
    const markup = await drawn("now");
    // « EN VOL » IS THE TAB'S FIRST SECTION (its part is the plain `section`); the waiting one follows.
    expect(sectionsIn(markup)).toEqual([
      { part: "section", titles: [RUNNING] },
      { part: "section/trigger-waiting", titles: [COMPLETE] },
    ]);
    expect(markup).toContain(i18next.t(`screens.acquisition.triggerWaitingReason.${off}`));
  });

  it.each(["configuration", "person"] as const)("« À traiter » draws ONE card for the hold, off by %s", async (off) => {
    held.off = off;
    const markup = await drawn("todo");
    const holds = holdsIn(markup);
    expect(holds.map((one) => one.reason)).toEqual([off]);
    expect(holds[0]?.text).toContain(i18next.t(`screens.acquisition.triggerHold.cause.${off}`));
    expect(holds[0]?.text).toContain(i18next.t(`screens.acquisition.triggerHold.lift.${off}`));
    expect(holds[0]?.text).toContain(i18next.t("screens.acquisition.triggerHold.waiting", { count: 1 }));
    // THE DOOR TO SYSTÈME is a person's lever, in the card's panel; the configuration offers none in the interface.
    expect(markup).toContain(`data-panel="trigger-hold:${off}"`);
    expect(triggerHoldCardAct({ reason: off, waiting: 1 }, heldRights())?.attributes["data-dial"]).toBe(off === "person" ? "pipeline" : undefined);
    expect(markup).not.toContain(i18next.t("screens.acquisition.todoEmptyTitle"));
  });

  it("draws both tabs as before while the trigger is on", async () => {
    held.off = null;
    const now = await drawn("now");
    expect(sectionsIn(now)).toEqual([{ part: "section", titles: [RUNNING, COMPLETE] }]);
    const todo = await drawn("todo");
    expect(holdsIn(todo)).toEqual([]);
    expect(todo).toContain(i18next.t("screens.acquisition.todoEmptyTitle"));
  });
});

// « SUIVRE » SAYS THAT NOBODY FOLLOWS THE SHOW: with the follows unread, it stood on the card of one that is followed.
describe("« Suivre » in the panel of a card of « En cours »", () => {
  it("is offered only once the follows are read", async () => {
    const { nowActs } = await import("./now-acts");
    const arrived = { ...card("Silo", "downloading", "now"), kind: "show", ids: { tvdb: 7 }, requester: "alice" } as never;
    const verbs = (follows: Follow[] | undefined) => nowActs(arrived, follows, heldRights()).flatMap((act) => Object.keys(act.attributes ?? {}));
    expect(verbs(undefined)).not.toContain("data-follow");
    expect(verbs([])).toContain("data-follow");
  });
});
