// The follow rules of the mock layer behave as the server's: nothing asked by a creation, one answer per title.
import { beforeEach, describe, expect, it } from "vitest";

import type { components } from "../contract/types";
import { routes } from "./handlers";
import { resolve } from "./router";
import { mockState, resetMockState } from "./state";

type Schemas = components["schemas"];

/** Asks one operation, as the network layer does. */
function ask<Answer>(method: string, address: string, body?: unknown): Answer {
  const [path, query] = address.split("?");
  const found = resolve(routes(), method as never, path);
  if (found === null) throw new Error(`no route for ${method} ${path}`);
  return found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(query), body }) as Answer;
}
const read = (id: number) => ask<Schemas["RuleMatches"]>("GET", `/acquisition/rules/${id}/matches`);

beforeEach(() => resetMockState());

describe("the follow rules", () => {
  it("creates a rule and asks for none of its titles", () => {
    const follows = mockState().follows.length;
    const made = ask<Schemas["FollowRule"]>("POST", "/acquisition/rules", { criterion: "studio", value: "41077", label: "A24" });
    expect(made.counts.proposed).toBeGreaterThan(0);
    expect(mockState().follows).toHaveLength(follows);
  });

  it("says which titles wait once the week is taken", () => {
    const { rule } = mockState().followRules[0];
    expect(read(1).matches.some((one) => one.waiting)).toBe(false);
    Object.assign(rule, { autoPerWeek: 2, automaticThisWeek: 2 });
    const waiting = read(1).matches.filter((one) => one.waiting);
    expect(waiting.length).toBeGreaterThan(0);
    expect(waiting.every((one) => one.state === "proposed" && one.seasonsBeyond === null)).toBe(true);
    const beyond = read(1).matches.filter((one) => one.seasonsBeyond !== null);
    expect(beyond.length).toBeGreaterThan(0);
    expect(beyond.every((one) => one.kind === "show" && Number(one.seasonsBeyond) > 2 && !one.waiting)).toBe(true);
  });

  it("says what it could not ask for by itself, and what it could not read", () => {
    Object.assign(mockState().followRules[0].rule, { autoPerWeek: 5, automaticThisWeek: 0 });
    const failed = read(1).matches.filter((one) => one.autoFailure !== null);
    expect(failed.length).toBeGreaterThan(0);
    expect(failed.every((one) => one.state === "proposed" && !one.waiting && one.seasonsBeyond === null)).toBe(true);
    const preview = ask<Schemas["RulePreview"]>("GET", "/acquisition/rules/preview?criterion=studio&value=10342");
    expect(preview.unread).toBeGreaterThan(0);
  });

  it("refuses a rule more than an account may have, with the number", () => {
    const state = mockState();
    while (state.followRules.length < 30) state.followRules.push({ ...state.followRules[0], requested: [] });
    expect(ask("POST", "/acquisition/rules", { criterion: "title", value: "Wonder Woman" })).toMatchObject({
      status: 409, coded: { code: "rule.too_many", params: { count: 30 } },
    });
  });

  it("refuses a second rule on the same thing, and names the first", () => {
    const again = ask("POST", "/acquisition/rules", { criterion: "title", value: "Green Lantern" });
    expect(again).toMatchObject({
      status: 409, coded: { code: "rule.already_exists", params: { label: "Green Lantern" } },
    });
  });

  it("follows what is asked for, says which rule asked, and never proposes it again", () => {
    const [first, second] = read(1).matches;
    const asked = () => ask("POST", "/acquisition/rules/1/requests", { matchIds: [first.id] });
    expect(asked()).toEqual([{ id: first.id, result: "requested" }]);
    expect(asked()).toEqual([{ id: first.id, result: "already_requested" }]);
    expect(mockState().follows.at(-1)).toMatchObject({ title: first.title, rule: { label: "DC Entertainment", automatic: false } });

    ask("POST", `/acquisition/rules/1/matches/${encodeURIComponent(second.id)}/refusal`);
    const states = new Map(read(1).matches.map((one) => [one.id, one.state]));
    expect([states.get(first.id), states.get(second.id)]).toEqual(["requested", "refused"]);
  });
});
