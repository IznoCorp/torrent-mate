// « À traiter »'s order and filter (DECIDED 1): urgency groups, newest first
// inside each, a card with no time last; the filter by cause; the counts.
//
// WHAT MAKES THIS NON-VACUOUS. The cards are given in an order that is none of
// the expected ones, so an identity sort fails every case; the groups and the
// times disagree on purpose (the newest card is a closure, last by urgency).
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { lostSeedCardMarkup } from "./card-markup";
import { NO_RIGHTS } from "../../lib/rights";
import type { QueueCard } from "../../lib/engine-queue";
import type { TrackerOutage } from "../../lib/arrival-slots";
import { causeOf, orderTodo, orderTodoItems, todoCounts, type TodoItem } from "./todo-order";

/**
 * A card stopped on one rung.
 *
 * @param title Its title.
 * @param rung What its stopped rung carries.
 * @param extra Other fields of the card.
 * @returns The card.
 */
function card(title: string, rung: Record<string, unknown>, extra: Partial<QueueCard> = {}): QueueCard {
  return {
    title, secondaryLine: "", kind: "show", ids: null, poster: null,
    ladder: [{ rung: "arrived", at: null, ...rung }] as QueueCard["ladder"],
    ...extra,
  } as QueueCard;
}

const resolve = card("Lucky", { state: "blocked" });
const step = card("Furious", { state: "blocked", blockedSince: 300 }, { failedStep: "scrape" });
const disk = card("Silo", { state: "waiting", resumes: "auto", reason: "insufficient_space", blockedSince: 200 });
const ratio = card("Dune", { state: "waiting", resumes: "auto", reason: "ratio_below_threshold", blockedSince: 400 });
const closed = card("Alien", { state: "done" }, { closure: { reason: "torrent_removed", at: 900, winner: null } });
const ALL = [closed, disk, resolve, ratio, step];
const titles = (cards: QueueCard[]) => cards.map((one) => one.title);

describe("orderTodo", () => {
  it("orders by urgency: judgement, then external, then closures — newest first, no time last", () => {
    expect(titles(orderTodo(ALL, "all", "urgency"))).toEqual(["Furious", "Lucky", "Dune", "Silo", "Alien"]);
  });
  it("orders by time alone, both ways, a card with no time last", () => {
    expect(titles(orderTodo(ALL, "all", "newest"))).toEqual(["Alien", "Dune", "Furious", "Silo", "Lucky"]);
    expect(titles(orderTodo(ALL, "all", "oldest"))).toEqual(["Silo", "Furious", "Dune", "Alien", "Lucky"]);
  });
  it("keeps one cause", () => {
    expect(titles(orderTodo(ALL, "disks", "urgency"))).toEqual(["Silo"]);
    expect(titles(orderTodo(ALL, "closed", "urgency"))).toEqual(["Alien"]);
  });
});

describe("causeOf and todoCounts", () => {
  it("names a waiting rung the engine does not resume as no external cause", () => {
    expect(causeOf(card("Queued", { state: "waiting", reason: "insufficient_space" }))).toBe("resolve");
  });
  it("names a step error at the Plex rung, which serves no failedStep, a step cause, never an identity to resolve", () => {
    const plexStepError = card("Metropolis", { rung: "plex", state: "blocked", reason: "step_error" });
    expect(plexStepError.failedStep).toBeUndefined();
    expect(causeOf(plexStepError)).toBe("step");
  });
  it("counts every cause, and the whole", () => {
    expect(todoCounts(ALL)).toEqual({ yours: 5, all: 5, resolve: 1, plex: 0, step: 1, disks: 1, ratio: 1, unreachable: 0, closed: 1 });
  });
});

describe("the search typed in the zone", () => {
  it("narrows the cards by name, case and accents ignored, under the filter in force", () => {
    expect(titles(orderTodo(ALL, "all", "urgency", "  DUN"))).toEqual(["Dune"]);
    expect(titles(orderTodo(ALL, "disks", "urgency", "u"))).toEqual([]);
    expect(titles(orderTodo(ALL, "disks", "urgency", "sil"))).toEqual(["Silo"]);
  });
  it("counts each cause with the search applied", () => {
    expect(todoCounts(ALL, "l").all).toBe(1);
    expect(todoCounts(ALL, "u").all).toBe(0); // « u » opens no word of the three titles that hold it
    expect(todoCounts(ALL, "du").ratio).toBe(1);
    expect(todoCounts(ALL, "du").disks).toBe(0);
  });
});

// ONE CARD PER TRACKER THAT DOES NOT ANSWER (ruling A of 2026-12-10): an external
// cause the engine lifts, between the ratio's card (400) and the disk's (200) in time.
const outage: TrackerOutage = { tracker: "c411", since: 250, waiting: 3 };
const named = (items: TodoItem[]) => items.map((item) => (item.card ? item.card.title : item.outage?.tracker));

describe("a tracker's outage among the cards", () => {
  it("orders with the external causes by urgency, and by since when it does not answer", () => {
    expect(named(orderTodoItems(ALL, [outage], "all", "urgency")))
      .toEqual(["Furious", "Lucky", "Dune", "c411", "Silo", "Alien"]);
    expect(named(orderTodoItems(ALL, [outage], "all", "newest")))
      .toEqual(["Alien", "Dune", "Furious", "c411", "Silo", "Lucky"]);
    expect(named(orderTodoItems(ALL, [outage], "all", "oldest")))
      .toEqual(["Silo", "c411", "Furious", "Dune", "Alien", "Lucky"]);
  });
  it("is kept by « injoignable », and by no other cause", () => {
    expect(named(orderTodoItems(ALL, [outage], "unreachable", "urgency"))).toEqual(["c411"]);
    expect(named(orderTodoItems(ALL, [outage], "disks", "urgency"))).toEqual(["Silo"]);
  });
  it("is found by its tracker's name", () => {
    expect(named(orderTodoItems(ALL, [outage], "all", "urgency", "C41"))).toEqual(["c411"]);
    expect(named(orderTodoItems(ALL, [outage], "all", "urgency", "sil"))).toEqual(["Silo"]);
  });
  it("counts once in the whole and under « injoignable », with the search applied", () => {
    expect(todoCounts(ALL, "", [outage])).toEqual({ yours: 6, all: 6, resolve: 1, plex: 0, step: 1, disks: 1, ratio: 1, unreachable: 1, closed: 1 });
    expect(todoCounts(ALL, "sil", [outage]).unreachable).toBe(0);
  });
});

// A TORRENT WHOSE FILES LEFT THE DISK while its seeding was owed: his to settle, first among the urgent by its time.
const lost = { infoHash: "a".repeat(40), tracker: "c411", title: "Ronin", since: 350, filesBack: false };

describe("a lost seed among the cards", () => {
  const drawn = (filter: "all" | "disks", search = "") => orderTodoItems(ALL, [outage], filter, "urgency", search, [], [lost])
    .map((item) => item.card?.title ?? item.outage?.tracker ?? item.lost?.title);
  it("stands with what needs his judgement, before the causes that lift on their own", () => {
    expect(drawn("all").indexOf("Ronin")).toBeLessThan(drawn("all").indexOf("Dune"));
    expect(drawn("all").indexOf("Ronin")).toBeGreaterThan(-1);
  });
  it("is found by its title, and kept by « Tout » alone", () => {
    expect(drawn("all", "ron")).toEqual(["Ronin"]);
    expect(drawn("disks")).toEqual(["Silo"]);
  });
  it("counts once in the whole, under no cause", () => {
    const counts = todoCounts(ALL, "", [], [], [lost]);
    expect(counts).toEqual({ ...todoCounts(ALL), yours: ALL.length + 1, all: ALL.length + 1 });
  });
  it("asks for a recheck once its files are back, and for the files until then", () => {
    const words = (key: string) => i18next.t(`screens.acquisition.lostSeed.${key}`);
    const [gone, back] = [lostSeedCardMarkup(lost, NO_RIGHTS), lostSeedCardMarkup({ ...lost, filesBack: true }, NO_RIGHTS)];
    expect(words("backChip")).not.toBe(words("chip"));
    expect(gone).toContain(words("chip"));
    expect(gone).not.toContain(words("backChip"));
    expect(back).toContain(words("backChip"));
    expect(back).not.toContain(words("chip"));
  });
});
