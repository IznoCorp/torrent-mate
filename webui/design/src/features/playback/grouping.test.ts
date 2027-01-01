import { describe, expect, it } from "vitest";
import type { Schemas } from "../../lib/contract-schemas";
import { grouped } from "./grouping";

type Viewing = Schemas["Viewing"];

const PERSON = { id: 4, name: "Lina", circle: "home" as const, me: false };
const HOUR = 3600;
let next = 100;

/** One viewing of an episode, started at an hour and watched for half of one. */
function episode(number: number, startedAt: number, more: Partial<Viewing> = {}): Viewing {
  return {
    id: next--, person: PERSON, device: { id: 1, name: "Apple TV", kind: "appleTv" }, finished: true, marked: false,
    played: { kind: "episode", showTitle: "Atelier Zéro", season: 1, episode: number, medium: { provider: "tvdb", providerId: "9" } },
    startedAt, endedAt: startedAt + HOUR / 2, watchedSeconds: HOUR / 2, ...more,
  };
}

const marked = (number: number, endedAt: number) =>
  episode(number, 0, { marked: true, startedAt: undefined, watchedSeconds: undefined, device: undefined, endedAt });

describe("viewings that follow one another share a row", () => {
  it("groups the same person, device and show less than thirty minutes apart, newest first", () => {
    const rows = grouped([episode(3, 7200), episode(2, 5300), episode(1, 3400)]);
    expect(rows.map((row) => row.viewings.length)).toEqual([3]);
  });

  it("parts them past thirty minutes, on another device, by another person or of another show", () => {
    expect(grouped([episode(2, 4 * HOUR), episode(1, HOUR)])).toHaveLength(2);
    expect(grouped([episode(2, 5300, { device: { id: 2, name: "TV", kind: "television" } }), episode(1, 3400)])).toHaveLength(2);
    expect(grouped([episode(2, 5300, { person: { ...PERSON, id: 5 } }), episode(1, 3400)])).toHaveLength(2);
    const other = episode(2, 5300);
    other.played = { ...other.played, showTitle: "Comète 9", medium: { provider: "tvdb", providerId: "10" } };
    expect(grouped([other, episode(1, 3400)])).toHaveLength(2);
  });

  it("keeps a run marked as watched by hand on one row, whatever the show's device", () => {
    const rows = grouped([marked(3, 900), marked(2, 895), marked(1, 890), episode(9, -9 * HOUR)]);
    expect(rows.map((row) => row.viewings.length)).toEqual([3, 1]);
    expect(rows[0].marked).toBe(true);
  });

  it("never mixes a marked viewing with a watched one", () => {
    expect(grouped([episode(2, 5300), marked(1, 5000)])).toHaveLength(2);
  });

  it("completes a group cut by a page once the next page is read, being read over the flat list", () => {
    const pages = [[episode(3, 7200), episode(2, 5300)], [episode(1, 3400)]];
    expect(grouped(pages.flat())).toHaveLength(1);
  });

  it("leaves films alone", () => {
    const film = (id: number, startedAt: number): Viewing =>
      ({ ...episode(1, startedAt), id, played: { kind: "movie", title: "Nos étés" } });
    expect(grouped([film(1, 5300), film(2, 3400)])).toHaveLength(2);
  });
});
