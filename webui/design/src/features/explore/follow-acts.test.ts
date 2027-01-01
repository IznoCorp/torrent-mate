// The acts: one tap, one ask; a show of several seasons is confirmed first; a selection is said once and taken back whole.
import { beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../../i18n";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { Message } from "../../ui/toast";
import { followMany, followSelection, tapFollow, type FollowCame } from "./follow-acts";
import { aTitle } from "./title-sample";

const ui = vi.hoisted(() => ({ open: null as unknown, said: [] as unknown[], estimate: null as unknown }));

vi.mock("../../lib/shell-doors", () => ({
  dialog: {
    open: (descriptor: unknown) => void (ui.open = descriptor),
    replace: (previous: unknown, next: unknown) => (ui.open === previous ? ((ui.open = next), true) : false),
    close: () => void (ui.open = null),
  },
  toast: { show: (message: unknown) => void ui.said.push(message) },
}));
vi.mock("./queries", () => ({
  readEstimate: () => (ui.estimate instanceof Error ? Promise.reject(ui.estimate) : Promise.resolve(ui.estimate)),
}));

const estimate = (...seasons: (number | null)[]) => ({
  items: seasons.map((count) => ({ medium: "show:tmdb:1", kind: "show", seasons: count, episodes: null, bytes: 1 })),
  estimate: { bytes: 180_000_000_000, unknown: 0 },
});
const ports = (came: FollowCame = "added") => ({
  follow: vi.fn((..._asked: unknown[]) => Promise.resolve(came)),
  unfollow: vi.fn(() => Promise.resolve("done")),
  mayUnfollow: true,
});
const opened = () => ui.open as DialogDescriptor | null;
const said = () => ui.said as Message[];
const go = () => opened()?.actions.find((action) => action.run)?.run?.();
const text = () => JSON.stringify(ui.open);
const show = aTitle({ kind: "show", title: "Les Veilleurs" });

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  Object.assign(ui, { open: null, said: [], estimate: estimate(3) });
});

describe("one tap on a film", () => {
  it("follows it at once, with « Annuler » asked for", async () => {
    const acts = ports();
    await tapFollow(aTitle(), acts);
    expect(acts.follow).toHaveBeenCalledExactlyOnceWith(aTitle(), true);
    expect(ui.open).toBeNull();
  });

  it("asks once for two taps while the first is out", async () => {
    let release: (came: FollowCame) => void = () => {};
    const acts = { ...ports(), follow: vi.fn(() => new Promise<FollowCame>((done) => void (release = done))) };
    const first = tapFollow(aTitle(), acts);
    const second = tapFollow(aTitle(), acts);
    release("added");
    await Promise.all([first, second]);
    expect(acts.follow).toHaveBeenCalledTimes(1);
  });
});

describe("one tap on a show", () => {
  it("of one season follows it, no confirmation left standing", async () => {
    ui.estimate = estimate(1);
    const acts = ports();
    await tapFollow(show, acts);
    expect(acts.follow).toHaveBeenCalledTimes(1);
    expect(ui.open).toBeNull();
  });

  it("of several seasons asks nothing until confirmed, and says the seasons and the weight", async () => {
    const acts = ports();
    await tapFollow(show, acts);
    expect(acts.follow).not.toHaveBeenCalled();
    expect(text()).toContain("3 saisons déjà sorties");
    expect(text()).toContain("Environ");
    await go();
    expect(acts.follow).toHaveBeenCalledExactlyOnceWith(show, true);
  });

  it("with an unknown weight says nothing of it, never 0", async () => {
    ui.estimate = { items: estimate(3).items, estimate: { bytes: 0, unknown: 1 } };
    await tapFollow(show, ports());
    expect(text()).not.toContain("nviron");
  });

  it("asks nothing where the seasons cannot be read", async () => {
    ui.estimate = new Error("down");
    const acts = ports();
    await tapFollow(show, acts);
    expect(acts.follow).not.toHaveBeenCalled();
    expect(go()).toBeUndefined();
  });

  it("asks nothing once the confirmation was closed while it read", async () => {
    ui.estimate = estimate(1);
    const acts = ports();
    const asked = tapFollow(show, acts);
    ui.open = null;
    await asked;
    expect(acts.follow).not.toHaveBeenCalled();
  });
});

describe("a selection", () => {
  const films = [aTitle({ tmdbId: 1 }), aTitle({ tmdbId: 2 }), aTitle({ tmdbId: 3 })];

  it("asks one after the other, says it once and takes all back", async () => {
    const acts = ports();
    await followMany(films, acts);
    expect(acts.follow.mock.calls.map((call) => call[1])).toEqual([false, false, false]);
    expect(said()).toHaveLength(1);
    expect(said()[0].message).toBe("3 titres suivis.");
    said()[0].undo?.();
    await vi.waitFor(() => expect(acts.unfollow).toHaveBeenCalledTimes(3));
  });

  it("says how many were refused", async () => {
    const acts = ports();
    acts.follow.mockResolvedValueOnce("refused");
    await followMany(films, acts);
    expect(said()[0].message).toBe("Suivis\u00a0: 2. Refusés\u00a0: 1.");
  });

  it("offers no « Annuler » to an account that may not take a follow back", async () => {
    await followMany(films, { ...ports(), mayUnfollow: false });
    expect(said()[0].undo).toBeUndefined();
  });

  it("holding a show of several seasons is confirmed before anything is asked", async () => {
    const acts = ports();
    await followSelection([films[0], show], undefined, acts);
    expect(acts.follow).not.toHaveBeenCalled();
    await go();
    await vi.waitFor(() => expect(acts.follow).toHaveBeenCalledTimes(2));
  });
});
