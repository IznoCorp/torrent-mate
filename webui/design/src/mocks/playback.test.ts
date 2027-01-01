// The playback mocks cut what a reader sees as the server does: oneself; the home now; everybody.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { playbackRoutes } from "./handlers/playback";
import { settled } from "./router";

const who = vi.hoisted(() => ({ account: "camille", rights: [] as string[] }));

vi.mock("./identity.ts", () => ({
  signedInId: () => who.account,
  signedInRights: () => ({ holds: (right: string) => who.rights.includes(right) }),
}));

const ask = (operation: string, query = "", parameters: Record<string, string> = {}) => {
  const route = playbackRoutes().find((one) => one.operationId === operation)!;
  return (settled(200, route.handle({ path: "", parameters, query: new URLSearchParams(query), body: undefined })) as {
    payload: Record<string, any>;
  }).payload;
};
const names = (list: { person: { name: string } }[]) => [...new Set(list.map((one) => one.person.name))].sort();

beforeEach(() => {
  who.account = "household-member";
  who.rights = ["playback.view"];
});
afterEach(() => vi.useRealTimers());

describe("what a reader of « Lecture » is served", () => {
  it("is their own alone, in the list, the total and the choices", () => {
    expect(ask("readPlaybacks").playbacks).toEqual([]);
    const history = ask("readViewings", "limit=200");
    expect(names(history.viewings)).toEqual(["Léa"]);
    expect(history.total).toBe(history.viewings.length);
    expect(ask("readViewingChoices").people.map((one: { name: string }) => one.name)).toEqual(["Léa"]);
    expect(ask("readMediumViewings", "kind=show", { provider: "tvdb", providerId: "403245" }).people).toEqual([]);
  });

  it("adds, with the home's right, what plays now for the home and nothing of its history", () => {
    who.rights.push("playback.see.home");
    expect(names(ask("readPlaybacks").playbacks)).toEqual(["Lina", "Nadia", "Théo"]);
    expect(names(ask("readViewings", "limit=200").viewings)).toEqual(["Léa"]);
  });

  it("is everybody's with the right to see all, friends included", () => {
    who.rights.push("playback.see.all");
    expect(names(ask("readPlaybacks").playbacks)).toEqual(["Hugo", "Lina", "Nadia", "Théo"]);
    expect(names(ask("readViewings", "limit=200").viewings)).toContain("Tom");
  });

  it("filters and pages the history", () => {
    who.rights.push("playback.see.all");
    const page = ask("readViewings", "person=4&kind=episode&limit=2");
    expect(page.viewings).toHaveLength(2);
    expect(page.total).toBeGreaterThan(2);
    expect(ask("readViewings", "q=port-clair").viewings.every((one: { played: { title: string } }) =>
      one.played.title === "Minuit à Port-Clair")).toBe(true);
  });
});
