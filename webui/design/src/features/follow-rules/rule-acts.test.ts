// What a tap on a rule sends, shows and says.
//
// WHAT MAKES THIS NON-VACUOUS. The verbs run as the delegation runs them, over a server the test answers for: an ask
// refused half-way keeps what was asked, a refusal is put back when the server says no, and nothing is asked for before
// the question « Tout demander » opens was answered.
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Sent = { method: string; address: string; body: unknown };
type Action = { text: string; run?: () => unknown; dismiss?: boolean };
const net = vi.hoisted(() => ({
  sent: [] as Sent[],
  answer: (_sent: Sent): unknown => undefined,
  toasts: [] as { message: string; undo?: () => void }[],
  asked: null as { heading: string; body: { runs?: { text: string }[] }[]; actions: Action[] } | null,
  verbs: new Map<string, (value: string, element: HTMLElement) => unknown>(),
  back: 0,
  client: undefined as QueryClient | undefined,
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => unknown) => { net.verbs.set(name, act); },
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: (said: { message: string; undo?: () => void }) => { net.toasts.push(said); } },
  dialog: { open: (question: never) => { net.asked = question; }, close: () => {} },
  bridge: { back: () => { net.back += 1; } },
  screens: { rules: () => {}, rule: () => {} },
}));
vi.mock("../../lib/query-client", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../lib/query-client")>();
  return {
    ...original,
    get sharedQueryClient() { return net.client; },
    send: async (method: string, address: string, body: unknown) => {
      const sent = { method, address, body };
      net.sent.push(sent);
      return net.answer(sent);
    },
  };
});

const { default: i18next } = await import("../../i18n");
await import("./rule-acts");
const { changeRule, creationFailure, requestAll, settleDeletion } = await import("./rule-acts");
const { ruleMatchesQuery, rulePreviewQuery } = await import("./queries");
const { isSaving, requestingOf } = await import("./requesting");
const { followRulesQuery } = await import("../../lib/follow-rules");

const RULE = {
  id: 7, criterion: "studio", value: "1", label: "A24", kinds: "both", sinceYear: null, paused: false, autoPerWeek: null,
  automaticThisWeek: 0, createdAt: 1, matchedAt: 1, failure: null, total: 12, read: 12, unread: 0, possessionUnknown: false,
  counts: { proposed: 12, requested: 0, held: 0, refused: 0 },
} as const;
const id = (n: number) => `movie:tmdb:${n}`;

/** Twelve proposals, the last of a size nothing tells. */
const matches = () => Array.from({ length: 12 }, (_, n) => ({
  id: id(n), title: `Film ${n}`, kind: "movie", year: 2020, releaseDate: null, poster: null, ids: { tmdb: n }, episodes: null,
  state: "proposed", automatic: false, waiting: false, seasonsBeyond: null, autoFailure: null, estimatedBytes: n === 11 ? null : 1_000,
}));
const held = () => net.client!.getQueryData(ruleMatchesQuery(7).queryKey)!;
const stateOf = (n: number) => held().matches.find((one) => one.id === id(n))!.state;
const tap = (verb: string, value: string) => net.verbs.get(verb)!(value, null as never);
/** What leaves the outcome unknown: no answer at all, or a server that broke down, maybe after it wrote. */
const LOST: [string, unknown][] = [
  ["no answer", new TypeError("Failed to fetch")], ["a proxy's 502", { status: 502 }], ["a breakdown", { status: 500, code: "internal" }],
];
/** A refusal the server did answer: nothing was written. */
const REFUSED = { status: 409, code: "rule.not_found" };
/** What the server answers of a rule that is no more. */
const GONE = { status: 404, title: "Not found", detail: "no such rule", code: "rule.not_found" };
const asked = (sent: Sent) => (sent.body as { matchIds: string[] }).matchIds;

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  Object.assign(net, { sent: [], toasts: [], asked: null, back: 0, client: new QueryClient() });
  net.answer = (sent) => asked(sent).map((one) => ({ id: one, result: "requested" }));
  net.client!.setQueryData(ruleMatchesQuery(7).queryKey, {
    rule: RULE, matches: matches(), estimate: { bytes: 11_000, unknown: 1 },
  } as never);
  vi.spyOn(net.client!, "invalidateQueries").mockResolvedValue();
  net.client!.setQueryData(followRulesQuery.queryKey, [RULE] as never);
});

describe("« Tout demander »", () => {
  it("says how many and about what they weigh, and asks for nothing before the answer", () => {
    tap("rule-request-all", "7");
    expect(net.sent).toEqual([]);
    expect(net.asked!.heading).toContain("12");
    expect(net.asked!.body[0].runs![0].text).toContain("sans compter 1 titre"); // french-ok: the rendered estimate
  });

  it("asks ten at a time, keeps its progress, and says the total once", async () => {
    const progress: (number | undefined)[] = [];
    const answer = net.answer;
    net.answer = (sent) => { progress.push(requestingOf(7)?.done); return answer(sent); };
    tap("rule-request-all", "7");
    await net.asked!.actions[0].run!();

    expect(net.sent.map((one) => asked(one).length)).toEqual([10, 2]);
    expect(progress).toEqual([0, 10]);
    expect(requestingOf(7)).toBeUndefined();
    expect(held().rule.counts).toEqual({ proposed: 0, requested: 12, held: 0, refused: 0 });
    expect(net.toasts).toHaveLength(1);
    expect(net.toasts[0].message).toContain("12");
  });

  it("never runs twice over one rule", async () => {
    tap("rule-request-all", "7");
    const [first] = net.asked!.actions;
    await Promise.all([first.run!(), first.run!()]);
    expect(net.sent).toHaveLength(2);
  });

  it("counts apart what was already asked for and what the library holds: neither was asked for", async () => {
    const results = ["requested", "held", "held", "already_requested"];
    net.answer = (sent) => asked(sent).map((one, n) => ({ id: one, result: results[n] ?? "requested" }));
    tap("rule-request-all", "7");
    await net.asked!.actions[0].run!();

    // Ten then two: the second call's two are answered « requested » and « held ».
    const said = (key: string, count: number) => i18next.t(`verbs.rules.all.${key}`, { count });
    expect(net.toasts[0].message).toBe([said("done", 8), said("already", 1), said("held", 3)].join(" "));
  });

  it("says both counts when a call fails half-way, and leaves the rest proposed", async () => {
    const answer = net.answer;
    net.answer = (sent) => { if (net.sent.length === 2) throw REFUSED; return answer(sent); };
    tap("rule-request-all", "7");
    await net.asked!.actions[0].run!();

    expect(net.toasts[0].message).toMatch(/10 .* 2 /);
    expect(stateOf(0)).toBe("requested");
    expect(stateOf(11)).toBe("proposed");
    expect(held().estimate).toEqual({ bytes: 1_000, unknown: 1 });
  });
});

describe("an ask whose answer was lost", () => {
  it.each(LOST)("%s: the call's titles are not known, those never sent are left, and the rule is read again", async (_how, lost) => {
    const many = Array.from({ length: 25 }, (_, n) => id(n));
    const answer = net.answer;
    net.answer = (sent) => { if (net.sent.length === 2) throw lost; return answer(sent); };
    await requestAll(7, many);

    const said = (key: string, count: number) => i18next.t(`verbs.rules.all.${key}`, { count });
    expect(net.toasts[0].message).toBe([said("done", 10), said("unknown", 10), said("left", 5)].join(" "));
    expect(held()).toBeUndefined();
  });

  it.each(LOST)("%s: one title is not said to be left, and is read again", async (_how, lost) => {
    net.answer = () => { throw lost; };
    await tap("rule-request", `7|${id(3)}`);
    expect(net.toasts[0].message).toBe(i18next.t("verbs.rules.one.unknown", { title: "Film 3" }));
    expect(net.toasts[0].message).toContain("Film 3");
    expect(held()).toBeUndefined();
  });

  it("a refusal is known: the title stays proposed", async () => {
    net.answer = () => { throw REFUSED; };
    await tap("rule-request", `7|${id(3)}`);
    expect(stateOf(3)).toBe("proposed");
  });
});

describe("one proposal", () => {
  it.each([["held", "held"], ["already_requested", "requested"], ["failed", "proposed"]])(
    "answered « %s » stands as %s, and the sentence is that outcome's", async (result, state) => {
      net.answer = (sent) => asked(sent).map((one) => ({ id: one, result }));
      await tap("rule-request", `7|${id(3)}`);
      expect(stateOf(3)).toBe(state);
      expect(net.toasts[0].message).toBe(i18next.t(`verbs.rules.one.${result}`, { title: "Film 3" }));
    });

  it("is refused at the tap, and the undo proposes it again", async () => {
    net.answer = () => ({ ok: true });
    const refusing = tap("rule-refuse", `7|${id(3)}`);
    expect(stateOf(3)).toBe("refused");
    await refusing;
    net.toasts[0].undo!();
    expect(stateOf(3)).toBe("proposed");
    const address = `/api/v1/acquisition/rules/7/matches/${encodeURIComponent(id(3))}/refusal`;
    expect(net.sent.map((one) => [one.method, one.address])).toEqual([["POST", address], ["DELETE", address]]);
  });

  it.each(LOST.flatMap(([how, lost]) => [["rule-refuse", "refuseUnknown", how, lost], ["rule-propose-again", "proposeUnknown", how, lost]] as const))(
    "%s: « %s » is said on %s, and the title is read again", async (verb, words, _how, lost) => {
      net.answer = () => { throw lost; };
      await tap(verb, `7|${id(3)}`);
      expect(net.toasts[0].message).toBe(i18next.t(`verbs.rules.${words}`, { title: "Film 3" }));
      expect(net.toasts[0].message).toContain("Film 3");
      expect(net.toasts[0].undo).toBeUndefined();
      expect(held()).toBeUndefined();
    });

  it("is proposed again when its refusal is not taken", async () => {
    net.answer = () => { throw REFUSED; };
    await tap("rule-refuse", `7|${id(3)}`);
    expect(stateOf(3)).toBe("proposed");
    expect(net.toasts[0].undo).toBeUndefined();
  });
});

describe("the rule itself", () => {
  it("is held until the server answered, and a second change is not sent meanwhile", async () => {
    let answered = (_rule: unknown): void => {};
    net.answer = () => new Promise((resolve) => { answered = resolve; });
    const changing = changeRule(RULE as never, { sinceYear: 2010 });
    expect(isSaving(7)).toBe(true);
    await changeRule(RULE as never, { paused: true });
    expect(net.sent.map((one) => one.body)).toEqual([{ sinceYear: 2010 }]);
    answered({ ...RULE, sinceYear: 2010 });
    await changing;
    expect(isSaving(7)).toBe(false);
  });

  it("draws a change at the gesture, and puts it back when the server refuses it", async () => {
    net.answer = () => { throw REFUSED; };
    const changing = changeRule(RULE as never, { autoPerWeek: 2 });
    expect(held().rule.autoPerWeek).toBe(2);
    await changing;
    expect(held().rule.autoPerWeek).toBeNull();
  });

  it.each(LOST)("%s: neither the change nor the former rule is drawn, on its screen nor in the list", async (_how, lost) => {
    net.answer = () => { throw lost; };
    await changeRule(RULE as never, { autoPerWeek: 2 });
    expect(held()).toBeUndefined();
    expect(net.client!.getQueryData(followRulesQuery.queryKey)).toBeUndefined();
    expect(net.toasts[0].message).toBe(i18next.t("verbs.rules.changeUnknown", { label: "A24" }));
    expect(net.toasts[0].message).toContain("A24");
    expect(isSaving(7)).toBe(false);
  });

  it("a change whose answer was lost is drawn as the server read again tells it", async () => {
    const query = ruleMatchesQuery(7);
    const watched = new QueryObserver(net.client!, {
      ...query, refetchOnMount: false, queryFn: async () => ({ rule: { ...RULE, autoPerWeek: 2 }, matches: [], estimate: { bytes: 0, unknown: 0 } }) as never,
    });
    const leave = watched.subscribe(() => {});
    net.answer = () => { throw new TypeError("Failed to fetch"); };
    await changeRule(RULE as never, { autoPerWeek: 2 });
    leave();
    expect(held().rule.autoPerWeek).toBe(2);
  });

  it.each(LOST)("%s to its deletion: it is not said to stand, its screen stays, and it is read again", async (_how, lost) => {
    const stated = rulePreviewQuery({ criterion: "studio", value: "1", kinds: "both", sinceYear: null });
    net.client!.setQueryData(stated.queryKey, { existingRuleId: 7 } as never);
    net.answer = () => { throw lost; };
    tap("rule-delete", "7");
    await net.asked!.actions[0].run!();
    expect(net.toasts[0].message).toBe(i18next.t("verbs.rules.deleteUnknown", { label: "A24" }));
    expect(net.toasts[0].message).toContain("A24");
    expect(net.back).toBe(0);
    expect([held(), net.client!.getQueryData(followRulesQuery.queryKey), net.client!.getQueryData(stated.queryKey)])
      .toEqual([undefined, undefined, undefined]);
  });

  describe("its deletion left without an answer, then found done", () => {
    const deleted = () => i18next.t("verbs.rules.deleted", { label: "A24" });
    /** Deletes the rule from its own screen, over a server that answers its next read as told. */
    const deleting = async (read: () => Promise<Response>) => {
      vi.stubGlobal("location", { pathname: "/acquisition/rules/7" });
      vi.stubGlobal("fetch", read);
      tap("rule-delete", "7");
      await net.asked!.actions[0].run!();
    };
    const down = async () => { throw new TypeError("Failed to fetch"); };
    afterEach(() => { vi.unstubAllGlobals(); settleDeletion(7, GONE); });

    it.each(LOST)("%s, and the read finds it gone: it is said deleted, and its screen closes", async (_how, lost) => {
      net.answer = () => { throw lost; };
      await deleting(async () => new Response(JSON.stringify(GONE), { status: 404 }));
      expect(net.toasts.at(-1)!.message).toBe(deleted());
      expect(net.back).toBe(1);
    });

    it("is said deleted by a later read, once", async () => {
      net.answer = () => { throw new TypeError("Failed to fetch"); };
      await deleting(down);
      expect([net.back, net.toasts.at(-1)!.message]).toEqual([0, i18next.t("verbs.rules.deleteUnknown", { label: "A24" })]);
      expect(settleDeletion(7, { status: 502 })).toBe(false);
      expect(settleDeletion(7, GONE)).toBe(true);
      expect([net.back, net.toasts.at(-1)!.message]).toEqual([1, deleted()]);
      expect(settleDeletion(7, GONE)).toBe(false);
    });

    it("is said deleted when deleted again: the first one had gone through", async () => {
      net.answer = () => { throw new TypeError("Failed to fetch"); };
      await deleting(down);
      net.answer = () => { throw GONE; };
      await deleting(down);
      expect([net.back, net.toasts.at(-1)!.message]).toEqual([1, deleted()]);
    });

    it("without a lost answer, a rule not found keeps the refusal's own sentence", async () => {
      net.answer = () => { throw GONE; };
      await deleting(down);
      expect([net.back, net.toasts.at(-1)!.message]).toEqual([0, i18next.t("refusals.rule.not_found")]);
    });
  });

  it("stands, and is drawn, when its deletion was refused", async () => {
    net.answer = () => { throw REFUSED; };
    tap("rule-delete", "7");
    await net.asked!.actions[0].run!();
    expect(held().rule.id).toBe(7);
  });

  it("deleted, no longer keeps the form from stating it again: its previews are read anew", async () => {
    const stated = rulePreviewQuery({ criterion: "studio", value: "1", kinds: "both", sinceYear: null });
    net.client!.setQueryData(stated.queryKey, { existingRuleId: 7 } as never);
    net.answer = () => ({ ok: true });
    tap("rule-delete", "7");
    vi.stubGlobal("location", { pathname: "/acquisition/rules" });
    await net.asked!.actions[0].run!();
    vi.unstubAllGlobals();
    expect(net.client!.getQueryData(stated.queryKey)).toBeUndefined();
  });

  it("is deleted only once confirmed", async () => {
    net.answer = () => ({ ok: true });
    tap("rule-delete", "7");
    expect(net.sent).toEqual([]);
    vi.stubGlobal("location", { pathname: "/acquisition/rules/7" });
    await net.asked!.actions[0].run!();
    vi.unstubAllGlobals();
    expect(net.sent).toEqual([{ method: "DELETE", address: "/api/v1/acquisition/rules/7", body: undefined }]);
    expect(net.back).toBe(1);
  });
});

describe("a creation that failed", () => {
  const stated = rulePreviewQuery({ criterion: "studio", value: "1", kinds: "both", sinceYear: null });
  beforeEach(() => { net.client!.setQueryData(stated.queryKey, { existingRuleId: null } as never); });

  it.each(LOST)("%s: the rule may stand, and whether the account has it is read again", async (_how, lost) => {
    expect(await creationFailure(lost)).toEqual({ words: i18next.t("verbs.rules.createUnknown"), known: false });
    expect(i18next.exists("verbs.rules.createUnknown")).toBe(true);
    expect(net.client!.getQueryData(stated.queryKey)).toBeUndefined();
    expect(net.client!.getQueryData(followRulesQuery.queryKey)).toBeUndefined();
  });

  it("refused, says why, and what was read stays", async () => {
    const { words, known } = await creationFailure({ status: 409, code: "rule.too_many", params: { count: 30 } });
    expect([known, words.includes("30")]).toEqual([true, true]);
    expect(net.client!.getQueryData(stated.queryKey)).toEqual({ existingRuleId: null });
  });
});
