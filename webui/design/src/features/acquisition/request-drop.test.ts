// « Abandonner la demande » (row 1016): drawn for a one-off its asker may drop, nothing grabbed; never without the
// right, never for a card a tunnel carries, a grab reached, a co-requester or a follow; and the confirmation leaves the
// request by `deleteFollow`, addressed by the key the act carried, then reads the queue again — or says it is held,
// refused, or failed, and throws nothing.
//
// EACH CASE FALLS ON ITS NAMED MUTANT of `request-drop.ts`: the tunnel guard, the empty-requesters guard, the
// sole-requester guard, the `via` test, the grab test, the right in `act-rights.ts`, the address, the refetch, and each
// of the four answers.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import { rightsOf, type Right } from "../../lib/rights";
import type { Schemas } from "../../lib/contract-schemas";

// THE RUNNER'S OWN PROCESS, typed by what is used of it: the app's types carry no Node.
const runner = (
  globalThis as unknown as {
    process: {
      on: (event: string, listener: (reason: unknown) => void) => void;
      off: (event: string, listener: (reason: unknown) => void) => void;
    };
  }
).process;

const opened: DialogDescriptor[] = [];
const said: string[] = [];
const invalidated: unknown[] = [];
const addressed: string[] = [];
let closed = 0;
let refusal: unknown = null;
let answer: unknown;

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  read: async () => [],
  send: async (method: string, address: string) => {
    addressed.push(`${method} ${address}`);
    if (refusal !== null) throw refusal;
    return answer;
  },
  isRequestFailure: (failure: unknown) =>
    typeof failure === "object" && failure !== null && "status" in failure,
  sharedQueryClient: {
    getQueriesData: () => [],
    invalidateQueries: async (filters: unknown) =>
      void invalidated.push(filters),
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => said.push(message) },
  panel: { close: () => void (closed += 1) },
  icons: { trash: "trash" },
}));
// THE TAP, AS `lib/verbs` HANDS IT: the verb's value and the element it was read on.
const verbs = new Map<string, (value: string, element: HTMLElement) => void>();
vi.mock("../../lib/verbs", () => ({
  registerVerb: (
    name: string,
    act: (value: string, element: HTMLElement) => void,
  ) => void verbs.set(name, act),
}));

const { droppableRequestKey, requestDropAction, requestDropFoot } =
  await import("./request-drop");
const { offeredFeet } = await import("./act-rights");

/** The signed-in account. */
const ME = "me";

/** A one-off season asked once by the signed-in account, nothing grabbed: the card the act stands on. */
const ONE_OFF = {
  journeyId: null,
  ids: { tvdb: 123 },
  kind: "show",
  requester: { via: "request" },
  requesters: [{ id: ME, via: "request" }],
  ladder: [
    { rung: "requested", state: "done" },
    { rung: "searched", state: "now" },
    { rung: "grabbed", state: "pending" },
    { rung: "downloading", state: "pending" },
  ],
};

/** The key the request is addressed by, and its path segment. */
const KEY = "tvdb:123";
const ADDRESS = "DELETE /api/v1/acquisition/followed/tvdb%3A123";

/**
 * An account holding exactly the rights named.
 *
 * @param rights The role's rights.
 * @returns The account's rights.
 */
function holding(rights: Right[]) {
  const role = {
    id: "r",
    name: "r",
    kind: "ordinary",
    rights,
  } as Schemas["Role"];
  return rightsOf({
    id: ME,
    name: "me",
    email: "me@example.invalid",
    avatar: "",
    role,
    signInKind: "plex",
    language: "en",
    forbiddenWrites: [],
  });
}

describe("which card offers « Abandonner la demande »", () => {
  it("a one-off its asker alone asked for, nothing grabbed, by its key", () => {
    expect(droppableRequestKey(ONE_OFF, ME)).toBe(KEY);
  });

  it("reads the card's first asker where its requesters carry no `via` (an older answer)", () => {
    expect(
      droppableRequestKey({ ...ONE_OFF, requesters: [{ id: ME }] }, ME),
    ).toBe(KEY);
  });

  it("not a card a tunnel carries (mutant: the journey guard dropped)", () => {
    expect(
      droppableRequestKey({ ...ONE_OFF, journeyId: "j-1" }, ME),
    ).toBeNull();
  });

  it("not once the grab is reached (mutant: the grab test dropped)", () => {
    const grabbed = ONE_OFF.ladder.map((rung) =>
      rung.rung === "grabbed" ? { ...rung, state: "done" } : rung,
    );
    expect(droppableRequestKey({ ...ONE_OFF, ladder: grabbed }, ME)).toBeNull();
  });

  it("not where another account asked too (mutant: the sole-requester guard dropped)", () => {
    expect(
      droppableRequestKey(
        {
          ...ONE_OFF,
          requesters: [...ONE_OFF.requesters, { id: "other", via: "request" }],
        },
        ME,
      ),
    ).toBeNull();
  });

  it("not on a card that names no requester, and throws nothing (mutant: the empty-requesters guard dropped)", () => {
    expect(droppableRequestKey({ ...ONE_OFF, requesters: [] }, ME)).toBeNull();
    expect(
      droppableRequestKey({ ...ONE_OFF, requesters: undefined }, ME),
    ).toBeNull();
  });

  it("not for an account that did not ask for it", () => {
    expect(droppableRequestKey(ONE_OFF, "other")).toBeNull();
  });

  it("not on a follow's card (mutant: the `via` test dropped)", () => {
    expect(
      droppableRequestKey(
        {
          ...ONE_OFF,
          requester: { via: "follow" },
          requesters: [{ id: ME, via: "follow" }],
        },
        ME,
      ),
    ).toBeNull();
  });

  it("the card's foot and the panel's act carry the verb and the key, the same on both", () => {
    expect(requestDropFoot(ONE_OFF, "Show", ME)?.attributes).toEqual({
      "data-request-drop": "Show",
      "data-follow-key": KEY,
      "data-one-request": "1",
    });
    expect(requestDropAction(ONE_OFF, "Show", ME)?.target).toEqual({
      "request-drop": "Show",
      "follow-key": KEY,
      "one-request": "1",
    });
    expect(requestDropAction(undefined, "Show", ME)).toBeNull();
  });

  it("is offered with `acquisition.follow`, and absent without it (mutant: the right dropped from `act-rights.ts`)", () => {
    const foot = requestDropFoot(ONE_OFF, "Show", ME);
    expect(offeredFeet(foot, ONE_OFF, holding(["acquisition.follow"]))).toEqual(
      foot,
    );
    expect(
      offeredFeet(
        foot,
        ONE_OFF,
        holding(["acquisition.request", "acquisition.pilot.any"]),
      ),
    ).toBeUndefined();
  });
});

/**
 * Taps the act, as the card's foot or a panel draws it.
 *
 * @param key The key the act carries; null when it carries none.
 * @param once Whether the act carries the mark of a request made once.
 */
function tap(key: string | null, once = false): void {
  verbs.get("request-drop")?.("Show", {
    dataset: { ...(key === null ? {} : { followKey: key }), ...(once ? { oneRequest: "1" } : {}) },
  } as unknown as HTMLElement);
}

/**
 * Taps the act and runs the action that confirms it, as the dialog's button does.
 *
 * @param key The key the act carries; null when it carries none.
 * @param once Whether the act carries the mark of a request made once.
 */
async function confirm(key: string | null = KEY, once = false): Promise<void> {
  tap(key, once);
  opened[0]?.actions.find((action) => action.tone === "danger")?.run?.();
  await new Promise((settle) => setTimeout(settle, 20));
}

describe("dropping the request", () => {
  const escaped: unknown[] = [];
  const catchEscaped = (reason: unknown) => void escaped.push(reason);

  beforeEach(() => {
    addressed.length = 0;
    opened.length = 0;
    said.length = 0;
    invalidated.length = 0;
    escaped.length = 0;
    closed = 0;
    refusal = null;
    answer = { ok: true };
    runner.on("unhandledRejection", catchEscaped);
  });
  afterEach(() => {
    runner.off("unhandledRejection", catchEscaped);
  });

  it("asks nothing before the confirmation, which names the request", () => {
    tap(KEY);
    expect(addressed).toEqual([]);
    expect(opened[0]?.heading).toBe(
      i18next.t("verbs.acquisition.requestDrop.heading", { title: "Show" }),
    );
  });

  it("leaves the request by `deleteFollow`, addressed by the key the act carried (mutant: another address)", async () => {
    await confirm();
    expect(addressed).toEqual([ADDRESS]);
  });

  it("tells the server a request made once is dropped, and says the title is followed now (mutant: the mark dropped)", async () => {
    refusal = { status: 409, title: "followed", code: "acquisition.now_followed" };
    await confirm(KEY, true);
    expect(addressed).toEqual([`${ADDRESS}?requestOnly=1`]);
    expect(said).toEqual([i18next.t("refusals.acquisition.now_followed")]);
  });

  it("reads the queue and the follows again, closes the sheet, and says it (mutant: the refetch dropped)", async () => {
    // TAPPED IN AN OPEN PANEL, as the panel host counts it: the one the answer closes.
    (await import("../../lib/panel-opening")).panelOpened();
    await confirm();
    expect(invalidated).toEqual([
      { queryKey: ["/api/v1/acquisition/to-handle"] },
      { queryKey: ["/api/v1/acquisition/followed"] },
    ]);
    expect(closed).toBe(1);
    expect(said).toEqual([
      i18next.t("verbs.acquisition.requestDrop.done", { title: "Show" }),
    ]);
  });

  it("says a request already ended is ended, closes its sheet and reads the queue again", async () => {
    refusal = { status: 404, title: "gone", code: "acquisition.not_found" };
    (await import("../../lib/panel-opening")).panelOpened();
    await confirm();
    expect(escaped).toEqual([]);
    expect(closed).toBe(1);
    expect(said).toEqual([
      i18next.t("verbs.acquisition.requestDrop.gone", { title: "Show" }),
    ]);
    expect(invalidated).toEqual([
      { queryKey: ["/api/v1/acquisition/to-handle"] },
      { queryKey: ["/api/v1/acquisition/followed"] },
    ]);
  });

  it("says the server's refusal in its own words, reads the card's truth again, and lets nothing escape", async () => {
    refusal = {
      status: 403,
      title: "not a requester",
      code: "acquisition.not_requester",
    };
    await confirm();
    expect(escaped).toEqual([]);
    expect(said).toEqual([i18next.t("refusals.acquisition.not_requester")]);
    expect(closed).toBe(0);
    expect(invalidated).toEqual([
      { queryKey: ["/api/v1/acquisition/to-handle"] },
      { queryKey: ["/api/v1/acquisition/followed"] },
    ]);
  });

  it("says the leave is held, never done, when the outbox keeps it", async () => {
    answer = Symbol.for("test-held");
    await confirm();
    expect(said).toEqual([
      i18next.t("verbs.acquisition.requestDrop.held", { title: "Show" }),
    ]);
    expect(invalidated).toEqual([]);
    expect(closed).toBe(0);
  });

  it("does not word a network error as a refusal, and marks the reads stale", async () => {
    refusal = new TypeError("network down");
    await confirm();
    expect(escaped).toEqual([]);
    expect(said).toEqual([
      i18next.t("verbs.acquisition.requestDrop.failed", { title: "Show" }),
    ]);
    expect(invalidated).toEqual([
      { queryKey: ["/api/v1/acquisition/to-handle"], refetchType: "none" },
      { queryKey: ["/api/v1/acquisition/followed"], refetchType: "none" },
    ]);
  });

  it("refuses an act that carried no key, and asks nothing", async () => {
    await confirm(null);
    expect(addressed).toEqual([]);
    expect(said).toEqual([
      i18next.t("verbs.acquisition.requestDrop.refused", { title: "Show" }),
    ]);
  });
});
