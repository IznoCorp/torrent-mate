// What the layer answers of an act something holds: queued, never refused « busy » (product-intent § 6).
//
// WHAT MAKES THIS NON-VACUOUS. The deletion is asked while the pipeline runs — the ask that answered 409
// `library.locked` — and each test then reads the library itself: the row stays while the act waits, goes at the run's
// end, once, and stays for good when the act is taken back or the medium is owed by then.
import { beforeEach, describe, expect, it } from "vitest";
import { routes } from "./handlers";
import { resolve, settled } from "./router";
import { mockDials, mockState, resetMockState } from "./state";
import type { QueuedAct } from "./handlers/queued-acts";

const FILM = { provider: "tvdb", providerId: "72879" } as const;

/** Asks the layer one operation, as the interface would. */
function ask<Answer>(method: string, path: string, body?: unknown): { status: number; payload: Answer } {
  const found = resolve(routes(), method, path);
  if (found === null) throw new Error(`no route ${method} ${path}`);
  const answer = found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(), body });
  return settled(200, answer as never) as { status: number; payload: Answer };
}

const remove = () => ask<{ media: { outcome: string; act: string | null }[] }>("DELETE", "/library/items", { media: [FILM] });
const acts = () => ask<{ acts: QueuedAct[] }>("GET", "/acts").payload.acts;
const held = () => mockState().library.some((row) => String((row.ids as Record<string, unknown>)?.tvdb) === FILM.providerId);

beforeEach(() => {
  resetMockState();
  mockDials.setPipelineState("running");
});

describe("a deletion asked while the pipeline runs", () => {
  it("waits, joined by a second ask, and the medium stays meanwhile", () => {
    const [first] = remove().payload.media;
    const [second] = remove().payload.media;
    expect([first.outcome, second.act]).toEqual(["queued", first.act]);
    expect(acts().map((act) => [act.verb, act.state, act.waitReason, act.cancellable])).toEqual([
      ["delete_library", "queued", "behind_run", true],
    ]);
    expect(held()).toBe(true);
  });

  it("goes when the run ends, once, and its end is listed", () => {
    remove();
    mockDials.setPipelineState("idle");
    expect(acts().map((act) => [act.state, act.outcome, act.cancellable])).toEqual([["settled", "done", false]]);
    expect(held()).toBe(false);
    expect(acts()).toHaveLength(1);
  });

  it("never runs once taken back", () => {
    const [{ act }] = remove().payload.media;
    expect(ask("DELETE", `/acts/${act}`).status).toBe(200);
    mockDials.setPipelineState("idle");
    expect([acts(), held()]).toEqual([[], true]);
    expect(ask("DELETE", `/acts/${act}`)).toMatchObject({ status: 404, payload: { code: "act.unknown" } });
  });

  it("is judged again at its turn: owed by then, the medium is kept with its reason", () => {
    remove();
    mockDials.setDeletionKept(FILM, "seed_owed", 1_800_000_000);
    mockDials.setPipelineState("idle");
    expect(acts().map((act) => [act.outcome, act.reason, act.owedUntil])).toEqual([["kept", "seed_owed", 1_800_000_000]]);
    expect(held()).toBe(true);
  });
});
