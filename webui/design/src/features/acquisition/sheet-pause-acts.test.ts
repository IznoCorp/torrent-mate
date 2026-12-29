// The pause of a follow, tapped on a sheet: one gesture is one act, a follow just added has its requesters, and a follow
// that is gone is said gone.
//
// WHAT MAKES THIS NON-VACUOUS. The real verbs, the real tap registry and the real follows' cache, over a server that
// records what it is sent. Two taps sent « disabled » then « up_to_date »; a refusal for a follow removed in another tab
// put the follow back with its pause and said that « the change did not go through ».
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { Rights } from "../../lib/rights";

const server = vi.hoisted(() => ({ sent: [] as unknown[], answer: (): unknown => undefined }));
const said = vi.hoisted(() => [] as string[]);
const listeners: ((event: Event) => void)[] = [];
vi.stubGlobal("document", {
  body: null, addEventListener: (_name: string, heard: (event: Event) => void) => listeners.push(heard), getElementById: () => null,
});
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  read: async () => [],
  send: async (method: string, path: string, body: unknown) => {
    server.sent.push([method, path, body]);
    return server.answer();
  },
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: { scen: "" } }), touch: () => undefined } }));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => said.push(message) },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
}));

const queries = await import("./queries");
const { installVerbs } = await import("../../lib/verbs");
const { followVerbs } = await import("./follow-verbs");
const { installAcquisitionSettingVerbs } = await import("./acquisition-settings");
const { offeredPauses } = await import("./follow-pause");

const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
const KEY = queries.followsQuery().queryKey;
queries.installFollowActions(client);
installAcquisitionSettingVerbs(client);
installVerbs();

let number = 100;
let show = { title: "", kind: "show", status: "up_to_date", ids: { tvdb: 0 }, requesters: [{ id: "alice", name: "Alice" }] };
const everyRight = { known: true, id: "alice", holds: () => true, holdsAny: () => true } as unknown as Rights;
const drawn = () => client.getQueryData<(typeof show)[]>(KEY) ?? [];
const settled = () => new Promise((done) => setTimeout(done, 20));

/** Taps the button the sheet draws for an act: a fresh element each time, as a button drawn anew is. */
function tap(target: Record<string, string>): void {
  const dataset = Object.fromEntries(Object.entries(target)
    .map(([name, value]) => [name.replace(/-([a-z])/g, (_all, letter: string) => letter.toUpperCase()), value]));
  const held = new Map<string, string>();
  const element = {
    dataset, tagName: "BUTTON", parentElement: null, disabled: false, textContent: "", closest: () => null,
    getAttribute: (name: string) => held.get(name) ?? null,
    setAttribute: (name: string, value: string) => void held.set(name, value),
    removeAttribute: (name: string) => void held.delete(name),
  };
  const event = { target: element, preventDefault: () => undefined, stopPropagation: () => undefined };
  listeners.forEach((heard) => heard(event as unknown as Event));
}

/** Taps the first pause the sheet offers now. */
const tapPause = () => tap(offeredPauses(drawn()[0], everyRight)[0].target as Record<string, string>);

/** The refusal the server answers for a follow it does not hold. */
const gone = () => Promise.reject(Object.assign(new Error("gone"), { status: 404, title: "Not found", detail: "" }));

beforeEach(() => {
  number += 1;
  show = { ...show, title: `The Quiet Tin Orchard ${number}`, ids: { tvdb: number } };
  client.setQueryData(KEY, [show]);
  Object.assign(server, { sent: [], answer: () => undefined });
  said.length = 0;
});

describe("two taps on the pause", () => {
  it("send one pause, and a tap a moment later resumes", async () => {
    tapPause();
    await settled();
    client.setQueryData(KEY, [{ ...show, status: "disabled" }]);
    tapPause();
    await settled();
    expect(server.sent).toEqual([["PATCH", `/api/v1/acquisition/followed/tvdb%3A${number}`, { status: "disabled" }]]);

    await new Promise((done) => setTimeout(done, 750));
    tapPause();
    await settled();
    expect(server.sent.at(-1)).toEqual(["PATCH", `/api/v1/acquisition/followed/tvdb%3A${number}`, { status: "up_to_date" }]);
  });

  it("send one pause of one's own", async () => {
    tap({ "pause-own": `${show.title}|true`, "follow-key": `tvdb:${number}` });
    await settled();
    tap({ "pause-own": `${show.title}|false`, "follow-key": `tvdb:${number}` });
    await settled();
    expect(server.sent).toHaveLength(1);
  });

  it("follow, and never pause what they have just followed", async () => {
    client.setQueryData(KEY, []);
    server.answer = () => show;
    tap({ follow: show.title, "follow-ids": JSON.stringify(show.ids), fkind: "show" });
    await settled();
    client.setQueryData(KEY, [show]);
    tapPause();
    await settled();
    expect(server.sent.map((one) => (one as string[])[0])).toEqual(["POST"]);
  });
});

describe("a show just followed", () => {
  it("offers its only requester one pause, before the server answers and after", async () => {
    client.setQueryData(KEY, []);
    server.answer = () => show;
    const followed = followVerbs.follow(show.title, "show", show.ids);
    expect(offeredPauses(drawn()[0], everyRight)).toHaveLength(1);
    // THE FOLLOWS ARE NOT READ AGAIN HERE: what is drawn is what the server answered to the act itself.
    const again = vi.spyOn(client, "invalidateQueries").mockResolvedValue();
    await followed;
    again.mockRestore();
    expect(drawn()).toMatchObject([{ requesters: [{ id: "alice" }] }]);
    expect(offeredPauses(drawn()[0], everyRight)).toHaveLength(1);
  });
});

describe("an act on a follow removed from elsewhere", () => {
  it.each(["pause", "remove"])("%s: takes it off the screen and says so", async (verb) => {
    server.answer = gone;
    tap({ [verb]: show.title, "follow-key": `tvdb:${number}` });
    await settled();
    expect(drawn()).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.follows.gone", { title: show.title })]);
  });

  it.each(["pause", "remove"])("%s: says so for one no longer held here", async (verb) => {
    client.setQueryData(KEY, []);
    tap({ [verb]: show.title, "follow-key": `tvdb:${number}` });
    await settled();
    expect(server.sent).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.follows.gone", { title: show.title })]);
  });

  it("a pause of one's own: reads the follows again and says so", async () => {
    server.answer = gone;
    const again = vi.spyOn(client, "refetchQueries").mockResolvedValue();
    tap({ "pause-own": `${show.title}|true`, "follow-key": `tvdb:${number}` });
    await settled();
    expect(again).toHaveBeenCalledTimes(1);
    again.mockRestore();
    expect(said).toEqual([i18next.t("verbs.follows.gone", { title: show.title })]);
  });

  it("is put back when it was refused for another reason", async () => {
    server.answer = () => Promise.reject(Object.assign(new Error("refused"), { status: 409, title: "Conflict", detail: "" }));
    tapPause();
    await settled();
    expect(drawn()).toEqual([show]);
    expect(said).toEqual([i18next.t("verbs.follows.actRefused", { title: show.title })]);
  });
});
