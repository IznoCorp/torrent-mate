// The swipe row's « Chercher » searches, on the row's own follow (played on dev, 2026-12-26: it only said its label).
import { expect, it, vi } from "vitest";

const seen = vi.hoisted(() => ({ sent: [] as unknown[][], verbs: {} as Record<string, (value: string, element: HTMLElement) => unknown> }));
vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<typeof import("../../lib/query-client")>()),
  send: async (...asked: unknown[]) => { seen.sent.push(asked); return { result: "queued" }; },
}));

vi.mock("../../lib/verbs", () => ({ registerVerb: (name: string, act: (typeof seen.verbs)[string]) => void (seen.verbs[name] = act) }));
import "./verbs";

/** The swipe action of a row, carrying its follow's key or none. */
const action = (followKey?: string) => ({ dataset: followKey === undefined ? {} : { followKey }, closest: () => null }) as unknown as HTMLElement;

it("asks what « Chercher maintenant » asks, by the row's key", async () => {
  await seen.verbs["search-again"]("LOLA", action("tmdb:42"));
  expect(seen.sent[0]?.slice(0, 2)).toEqual(["POST", "/api/v1/acquisition/followed/tmdb%3A42/search"]);
});

it("sends nothing for a row that names no follow", async () => {
  seen.sent = [];
  await seen.verbs["search-again"]("LOLA", action());
  expect(seen.sent).toEqual([]);
});
