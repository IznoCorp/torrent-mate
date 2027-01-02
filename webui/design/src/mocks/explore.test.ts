// The exploration mocks draw every state the screens will need.
import { afterEach, describe, expect, it } from "vitest";
import { exploreRoutes } from "./handlers/explore";
import { OPERATION_RIGHTS } from "./operation-rights";
import { resetMockState } from "./state";
import { settled } from "./router";

const ask = (operation: string, parameters: Record<string, string>, query = "") => {
  const route = exploreRoutes().find((one) => one.operationId === operation)!;
  return settled(200, route.handle({ path: "", parameters, query: new URLSearchParams(query), body: undefined })) as {
    status: number;
    payload: Record<string, any>;
  };
};

afterEach(() => resetMockState());

describe("the exploration mocks", () => {
  it("draws a long filmography, paged, newest first, each section apart", () => {
    const { payload } = ask("readPersonTitles", { personId: "900001" });
    expect(payload.total).toBeGreaterThan(40);
    expect(payload.items).toHaveLength(20);
    expect(payload.sections.self).toBeGreaterThan(0);
    const years = payload.items.map((one: { year: number }) => one.year);
    expect(years).toEqual([...years].sort((a, b) => b - a));
  });

  it("draws the short one and the empty one", () => {
    expect(ask("readPersonTitles", { personId: "900002" }).payload.total).toBe(3);
    expect(ask("readPerson", { personId: "900003" }).payload.jobs).toEqual([]);
  });

  it("draws a silent provider with and without a kept list", () => {
    expect(ask("readPerson", { personId: "900004" }).payload.keptFrom).toBeDefined();
    expect(ask("readPerson", { personId: "900005" }).status).toBe(503);
    expect(ask("readStudio", { studioId: "9005" }).status).toBe(503);
    expect(ask("readStudio", { studioId: "1" }).status).toBe(404);
  });

  it("says a studio's thousands, known first and everything on demand", () => {
    const head = ask("readStudio", { studioId: "9001" }).payload;
    const known = ask("readStudioTitles", { studioId: "9001" }).payload;
    const all = ask("readStudioTitles", { studioId: "9001" }, "all=true").payload;
    expect(head.movies).toBeGreaterThan(3000);
    expect(all.total).toBeGreaterThan(known.total);
    expect(ask("readStudioTitles", { studioId: "9101" }, "of=network").payload.kind).toBe("show");
  });

  it("says one state a title, the seasons of a partial show, a film's weight, and totals only when known", () => {
    const films = ask("readPersonTitles", { personId: "900001" }).payload.items;
    const states = new Set(films.map((one: { state: string }) => one.state));
    expect(states).toContain("none");
    expect(states).toContain("held");
    expect(films.find((one: { state: string }) => one.state === "none").estimatedBytes).toBeGreaterThan(0);
    const shows = ask("readPersonTitles", { personId: "900001" }, "kind=show").payload.items;
    expect(shows.find((one: { state: string }) => one.state === "partial").totalSeasons).toBeGreaterThan(2);
    expect(ask("readStudio", { studioId: "9002" }).payload.totals).toBeDefined();
    expect(ask("readStudio", { studioId: "9001" }).payload.totals).toBeUndefined();
  });

  it("counts the held, the followed and the missing apart", () => {
    const { items, tally } = ask("readPersonTitles", { personId: "900002" }, "job=directing").payload;
    expect(tally.held + tally.followed + tally.missing).toBeLessThanOrEqual(items.length);
    expect(tally.missing).toBe(items.filter((one: { state: string }) => one.state === "none").length);
  });

  it("draws a saga's films, newest first, some still to come, to the asking accounts", () => {
    const { items } = ask("readSagaTitles", { sagaId: "468552" }).payload;
    const dates = items.map((one: { releaseDate: string | null }) => one.releaseDate ?? "");
    expect(items.length).toBeGreaterThan(3);
    expect(dates).toEqual([...dates].sort().reverse());
    expect(ask("readSagaTitles", { sagaId: "2" }).payload.items.some((one: { upcoming: boolean }) => one.upcoming)).toBe(true);
    expect(OPERATION_RIGHTS.readSagaTitles).toBe("acquisition.request");
  });
});
