// « Abandonner » says what became of the quarantine — done, held, refused, or failed — and throws nothing.
//
// WHAT MAKES THIS NON-VACUOUS. The confirming action is RUN the way the dialog runs it. Before the
// repair a refusal escaped as an unhandled rejection (the runner's own hook catches it here), and a
// quarantine only HELD by the outbox was announced as done, with the reads invalidated over it.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";

// THE RUNNER'S OWN PROCESS, typed by what is used of it: the app's types carry no Node.
const runner = (globalThis as unknown as {
  process: { on: (event: string, listener: (reason: unknown) => void) => void; off: (event: string, listener: (reason: unknown) => void) => void };
}).process;

const opened: DialogDescriptor[] = [];
const said: string[] = [];
const invalidated: unknown[] = [];
let closed = 0;
let refusal: unknown = null;
let answer: unknown;
/** What the server's answer waits for: at once unless a test holds it. */
let network: Promise<void> = Promise.resolve();
const addressed: string[] = [];
/** The queue as the cache holds it. */
const queues: [unknown, unknown][] = [];
const VIDEOS = [{ name: "Lucky.mkv", sizeBytes: 2_000_000_000 }];
/** What the folder's read answers, or the failure it throws; its title is the medium's id less its prefix. */
let folder: unknown = null;
/** What each write carried. */
const bodies: unknown[] = [];
/** What each read of a folder asked. */
const asked: string[] = [];

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  read: async (address: string) => {
    asked.push(address);
    if (folder instanceof Error || (folder as { status?: number } | null)?.status !== undefined) throw folder;
    return folder ?? { case: "unknown", label: address.split("/").at(-2)?.replace("staged-", ""), videos: VIDEOS, holdsOthers: false };
  },
  send: async (method: string, address: string, body: unknown) => {
    addressed.push(`${method} ${address}`);
    bodies.push(body);
    await network;
    if (refusal !== null) throw refusal;
    return answer;
  },
  isRequestFailure: (failure: unknown) => typeof failure === "object" && failure !== null && "status" in failure,
  sharedQueryClient: {
    getQueriesData: () => queues,
    invalidateQueries: async (filters: unknown) => void invalidated.push(filters),
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => said.push(message) },
  panel: { close: () => { closed += 1; } },
}));
// THE TAP, AS `lib/verbs` HANDS IT: the verb's value and the element it was read on.
const verbs = new Map<string, (value: string, element: HTMLElement) => void>();
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => void) => void verbs.set(name, act),
}));
// THE REAL ADDRESSING: the staged medium is read off the tapped act and the address built from it.
vi.mock("../../lib/queue", async (original) => {
  const real = await original<typeof import("../../lib/queue")>();
  return { stagedMediaAddress: real.stagedMediaAddress, stagedMediumOf: real.stagedMediumOf };
});

/**
 * Taps the act on a card, as the card's foot or its panel draws it.
 *
 * @param title The card's title, the verb's value.
 * @param carried The card's staged medium as the act carries it; absent when no card drew the act.
 * @param journeyId The card's journey, as the act carries it.
 */
function tap(title: string, carried?: string, journeyId = ""): void {
  const dataset: Record<string, string> = carried === undefined ? {} : { stagedMedium: carried, journeyId };
  verbs.get("journey-abandon")?.(title, { dataset } as unknown as HTMLElement);
}

await import("./abandon-verb");
const { panelLeft, panelOpened } = await import("../../lib/panel-opening");

/**
 * Taps « Abandonner » on a card and runs the action that confirms it, as the dialog's button does.
 *
 * @param title The card's title.
 * @param carried The card's staged medium as its act carries it; by default its served id.
 * @param journeyId The card's journey, if any.
 */
async function confirm(title: string, carried: string | undefined = `staged-${title}`, journeyId?: string): Promise<void> {
  tap(title, carried, journeyId);
  await new Promise((settle) => setTimeout(settle, 5));
  opened[0]?.actions.find((action) => action.tone === "danger")?.run?.();
  await new Promise((settle) => setTimeout(settle, 20));
}

describe("abandoning a medium on its way to a disk", () => {
  /** What the confirmation says over a card of « En cours » whose filing stands there. */
  const saidOver = async (state: string): Promise<string> => {
    await i18next.changeLanguage("fr");
    queues.splice(0, 1, [["/api/v1/acquisition/to-handle"], {
      arrivals: [], blocked: [],
      inFlight: [{ title: "Heat", mediaId: "staged-Heat", ladder: [{ rung: "shelved", state: "now", filing: { state } }] }],
    }]);
    opened.length = 0;
    tap("Heat", "staged-Heat");
    await new Promise((settle) => setTimeout(settle, 5));
    const said = JSON.stringify(opened[0].body);
    queues.length = opened.length = 0;
    return said;
  };

  it("says that one waiting for its disk is taken out in time, and that a copy begun goes to its end", async () => {
    expect(await saidOver("waiting")).toContain("Il attend son disque");
    expect(await saidOver("copying")).toContain("ira à son terme"); // french-ok: the words of the catalogue
  });
});

describe("abandoning a tunnel error", () => {
  const escaped: unknown[] = [];
  const catchEscaped = (reason: unknown) => void escaped.push(reason);

  beforeEach(() => {
    addressed.length = 0;
    opened.length = 0;
    said.length = 0;
    invalidated.length = 0;
    escaped.length = 0;
    closed = 0;
    folder = null;
    bodies.length = 0;
    refusal = null;
    answer = { quarantine_path: "/q/Lucky" };
    runner.on("unhandledRejection", catchEscaped);
  });
  afterEach(() => {
    runner.off("unhandledRejection", catchEscaped);
  });

  it("quarantines by the staged medium its card serves, never by its title", async () => {
    await confirm("Lucky");
    expect(addressed).toEqual(["POST /api/v1/staging/media/staged-Lucky/discard"]);
  });

  it("says the folder is set aside when the layer accepts, with no path of the server's", async () => {
    await confirm("Lucky");
    expect(said).toEqual([i18next.t("verbs.acquisition.abandon.done", { title: "Lucky" })]);
    expect(said[0]).not.toContain("/q/");
    expect(invalidated).toHaveLength(3);
  });

  it("says that the act waits its turn when something holds the folder, never where it went", async () => {
    panelOpened();
    answer = { act: "act-1" };
    await confirm("Lucky");
    expect(said).toEqual([i18next.t("acts.taken", { what: i18next.t("acts.what.discard_staged"), title: "Lucky" })]);
    expect(closed).toBe(1);
    panelLeft();
  });

  it("closes the panel it was tapped in once the folder is gone, and keeps it on a refusal", async () => {
    panelOpened();
    refusal = { status: 409, title: "held", code: "library.locked" };
    await confirm("Lucky");
    expect(closed).toBe(0);
    refusal = null;
    opened.length = 0;
    await confirm("Lucky");
    expect(closed).toBe(1);
    panelLeft();
  });

  it("says the refusal and lets nothing escape the act", async () => {
    refusal = { status: 403, title: "a right this account does not hold", code: "auth.forbidden" };
    await confirm("Lucky");
    expect(escaped).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.acquisition.abandon.refused", { title: "Lucky" })]);
    expect(invalidated).toEqual([]);
  });

  it("says the quarantine is held, never done, when the outbox keeps it", async () => {
    answer = Symbol.for("test-held");
    await confirm("Lucky");
    expect(said).toEqual([i18next.t("verbs.acquisition.abandon.held", { title: "Lucky" })]);
    expect(invalidated).toEqual([]);
  });

  it("does not word a network error as a refusal", async () => {
    refusal = new TypeError("network down");
    await confirm("Lucky");
    expect(escaped).toEqual([]);
    // THE FOLDER MAY BE GONE: never said still there.
    expect(said).toEqual([i18next.t("verbs.acquisition.abandon.unconfirmed", { title: "Lucky" })]);
    // NEVER HELD, AND NO ANSWER: the request may have been delivered, so the reads are asked again.
    expect(invalidated).toHaveLength(3);
  });

  it("quarantines the tapped card's folder, whatever folder another card of its title names", async () => {
    await confirm("Severance", "bbbbbbbbbbbbbbbb");
    expect(addressed).toEqual(["POST /api/v1/staging/media/bbbbbbbbbbbbbbbb/discard"]);
  });

  it("sends nothing and says there is no folder, never that the network failed, for a card that served no staged medium", async () => {
    await confirm("Lucky", "");
    expect(addressed).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.acquisition.abandon.noFolder", { title: "Lucky" })]);
    expect(invalidated).toEqual([]);
  });

  it("is sent once while the server has not answered, and can be asked again once it has", async () => {
    let arrives = () => undefined as void;
    network = new Promise((settle) => { arrives = settle; });
    tap("Lucky", "staged-Lucky");
    await vi.waitFor(() => expect(opened).toHaveLength(1));
    const sure = opened[0].actions.find((action) => action.tone === "danger");
    void sure?.run?.();
    // THE SAME CONFIRMATION TAPPED TWICE, then the act tapped again on the card, which opens none.
    void sure?.run?.();
    tap("Lucky", "staged-Lucky");
    await new Promise((settle) => setTimeout(settle, 20));
    expect(addressed).toHaveLength(1);
    expect(opened).toHaveLength(1);
    expect(said).toEqual([i18next.t("message.underWay", { act: i18next.t("verbs.acquisition.abandon.confirm") })]);
    // Another card's own act is not held by it.
    tap("Other", "staged-Other");
    await vi.waitFor(() => expect(opened).toHaveLength(2));

    arrives();
    await new Promise((settle) => setTimeout(settle, 20));
    expect(said.at(-1)).toBe(i18next.t("verbs.acquisition.abandon.done", { title: "Lucky" }));
    tap("Lucky", "staged-Lucky");
    await vi.waitFor(() => expect(opened).toHaveLength(3));
  });

  it("sends exactly the videos it listed", async () => {
    await confirm("Lucky");
    expect(opened[0]?.body.find((block) => block.type === "manifest")).toMatchObject({ entries: [{ text: "Lucky.mkv" }] });
    expect(bodies).toEqual([{ videos: VIDEOS }]);
  });

  it("takes one journey's own files alone while others use the folder, and names what stays in doubt", async () => {
    asked.length = 0;
    folder = { case: "unknown", label: "Silo · S04E01", videos: VIDEOS, holdsOthers: false, staying: ["Saison 04/Bonus.mkv"] };
    await confirm("Silo", "staged-Silo", "tunnel-4");
    expect(asked).toEqual(["/api/v1/staging/media/staged-Silo/copies?journeyId=tunnel-4"]);
    expect(bodies).toEqual([{ videos: VIDEOS, journeyId: "tunnel-4" }]);
    const shown = JSON.stringify(opened[0]?.body);
    expect(shown).toContain(i18next.t("verbs.acquisition.abandon.ownAfter"));
    expect(shown).not.toContain(i18next.t("verbs.acquisition.abandon.bodyAfter"));
    expect(opened[0]?.body.at(-1)).toEqual({
      type: "excerpt", label: i18next.t("verbs.acquisition.stagedRemoval.staying"), text: "Bonus.mkv",
    });
  });

  it("names the season that stays to handle in the folder its card stood for", async () => {
    // THE CARD NAMED BOTH, and the act takes one journey's files: the other is said to go on, never left out.
    const on = (journeyId: string, season: number) => ({ title: "Silo", mediaId: "staged-Silo", journeyId, season, episode: null,
      folderJourneys: [{ journeyId: "tunnel-4", season: 4, episode: null }, { journeyId: "tunnel-5", season: 5, episode: null }],
      ladder: [{ rung: "identified", state: "blocked", reason: "identity" }] });
    queues.push([[], { arrivals: [on("tunnel-4", 4), on("tunnel-5", 5)] }]);
    folder = { case: "unknown", label: "Silo · S04E01", videos: VIDEOS, holdsOthers: false, staying: [] };
    await confirm("Silo", "staged-Silo", "tunnel-4");
    expect(JSON.stringify(opened[0]?.body)).toContain(i18next.t("verbs.acquisition.abandon.bodyLeft", { left: "S05" }));
    queues.length = 0;
  });

  it("closes a journey no file is surely of, and says that none moves", async () => {
    folder = { case: "unknown", label: "Silo", videos: [], holdsOthers: false, staying: [] };
    await confirm("Silo", "staged-Silo", "tunnel-4");
    expect(opened[0]?.body).toEqual([{ type: "paragraph", runs: [{ text: i18next.t("verbs.acquisition.abandon.bodyNone") }] }]);
    expect(said).toEqual([i18next.t("verbs.acquisition.abandon.doneNone", { title: "Silo" })]);
  });

  it("offers nothing on a folder others use whose videos could not be read", async () => {
    folder = { case: "unknown", label: "Silo", videos: null, holdsOthers: false, staying: [] };
    await confirm("Silo", "staged-Silo", "tunnel-4");
    expect(opened[0]?.actions.map((action) => action.tone)).toEqual(["ghost"]);
    expect(addressed).toEqual([]);
  });

  it("offers nothing where the folder holds another account's files, and says it does", async () => {
    folder = { case: "unknown", label: "Silo", videos: null, holdsOthers: true };
    await confirm("Silo");
    expect(opened[0]?.body).toEqual([{ type: "paragraph", runs: [{ text: i18next.t("verbs.acquisition.stagedRemoval.holdsOthers") }] }]);
    expect(opened[0]?.actions.map((action) => action.tone)).toEqual(["ghost"]);
    expect(bodies).toEqual([]);
  });

  it("opens nothing and says it failed when the folder cannot be asked about", async () => {
    folder = new TypeError("network down");
    await confirm("Lucky");
    expect(opened).toEqual([]);
    expect(addressed).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.acquisition.abandon.failed", { title: "Lucky" })]);
  });

  it("says the server's own refusal of the read, never the network's", async () => {
    folder = { status: 404, title: "no staged medium", code: "staging.folder_gone", params: {} };
    await confirm("Lucky");
    expect(opened).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.acquisition.stagedRemoval.gone", { title: "Lucky" })]);
    expect(invalidated).toHaveLength(3);
  });

  // The replay of 2026-12-28: « Ce média est inconnu », and the card stayed with its act.
  it("says the folder left the staging when it went before the confirmation, and reads the cards again", async () => {
    panelOpened();
    refusal = { status: 404, title: "no staged medium", code: "staging.folder_gone", params: {} };
    await confirm("Lucky");
    expect(said).toEqual([i18next.t("verbs.acquisition.stagedRemoval.gone", { title: "Lucky" })]);
    expect(said[0]).not.toBe("verbs.acquisition.stagedRemoval.gone");
    expect(invalidated).toHaveLength(3);
    expect(closed).toBe(1);
    panelLeft();
  });

  // RENAMED BY ITS JOURNEY, OR NOT READ: « nothing is left of it » was said of a folder still there.
  it.each([
    ["media.not_found", "verbs.acquisition.stagedRemoval.notThere"],
    ["staging.unreadable", "refusals.staging.unreadable"],
  ])("never says gone a folder that may be there, and keeps its panel: %s", async (code, sentence) => {
    panelOpened();
    refusal = { status: 404, title: "no staged medium", code, params: {} };
    await confirm("Lucky");
    expect(said).toEqual([i18next.t(sentence, { title: "Lucky" })]);
    expect(i18next.exists(sentence)).toBe(true);
    expect(closed).toBe(0);
    panelLeft();
  });

  it("sends nothing and says there is no folder for an act no card drew", async () => {
    tap("Lucky");
    opened[0]?.actions.find((action) => action.tone === "danger")?.run?.();
    await new Promise((settle) => setTimeout(settle, 20));
    expect(addressed).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.acquisition.abandon.noFolder", { title: "Lucky" })]);
  });
});
