// A refused « Supprimer » of a folder set aside says so, and throws nothing at the page.
//
// WHAT MAKES THIS NON-VACUOUS. The confirming action is RUN the way the dialog runs it, and the
// layer refuses the deletion with the problem body a refusal really is (a plain object, not an
// `Error`). Before the repair the act threw that object at the page: an unhandled rejection that a
// browser prints as « Object », with no toast and a queue left as it was. Here the refusal must come
// out as the toast's words, the folder must stay in the reads, and no rejection may escape the act.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { sizeOf } from "../../lib/byte-size";
import type { DialogDescriptor } from "../../ui/dialog/contract";

// THE RUNNER'S OWN PROCESS, typed by what is used of it: the app's types carry no Node.
const runner = (globalThis as unknown as {
  process: { on: (event: string, listener: (reason: unknown) => void) => void; off: (event: string, listener: (reason: unknown) => void) => void };
}).process;

const opened: DialogDescriptor[] = [];
const said: string[] = [];
const invalidated: unknown[] = [];
let refusal: unknown = null;
let answer: unknown;
/** Holds the server's answer to a write until it settles, when set. */
let answering: Promise<void> | null = null;
const addressed: string[] = [];
// How the copies read ends: its answer, or a refusal it throws.
const ONE_VIDEO = [{ name: "Lucky.mkv", sizeBytes: 2_000_000_000 }];
const folderOf = (label: string) => ({ case: "only_copy", label, videos: ONE_VIDEO, holdsOthers: false });
let copies: unknown = folderOf("Lucky");
/** What each write carried. */
const bodies: unknown[] = [];
/** The queue as read. */
const queues: unknown[] = [];

vi.mock("../../lib/query-client", () => ({
  read: async (address: string) => {
    addressed.push(`GET ${address}`);
    if (copies instanceof Error || (copies as { status?: number }).status !== undefined) throw copies;
    return copies;
  },
  HELD: Symbol.for("test-held"),
  send: async (method: string, address: string, body: unknown) => {
    addressed.push(`${method} ${address}`);
    bodies.push(body);
    if (answering !== null) await answering;
    if (refusal !== null) throw refusal;
    return answer;
  },
  isRequestFailure: (failure: unknown) => typeof failure === "object" && failure !== null && "status" in failure,
  sharedQueryClient: { getQueriesData: () => queues, invalidateQueries: async (filters: unknown) => void invalidated.push(filters) },
}));
vi.mock("../../lib/shell-doors", () => ({
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => said.push(message) },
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
  verbs.get("staging-delete")?.(title, { dataset } as unknown as HTMLElement);
}

await import("./delete-set-aside-verb");

/**
 * Taps « Supprimer » on a card and runs the action that confirms it, as the dialog's button does.
 *
 * @param title The card's title.
 * @param carried The card's staged medium as its act carries it; by default its served id.
 * @param journeyId The card's journey, if any.
 */
async function confirm(title: string, carried: string | undefined = `staged-${title}`, journeyId?: string): Promise<void> {
  tap(title, carried, journeyId);
  await vi.waitFor(() => expect(opened).toHaveLength(1));
  opened[0]?.actions.find((action) => action.tone === "danger")?.run?.();
  // The act is a promise nothing awaits: let it settle, and any rejection it leaves reach the runner.
  await new Promise((settle) => setTimeout(settle, 20));
}

describe("deleting a folder set aside", () => {
  const escaped: unknown[] = [];
  const catchEscaped = (reason: unknown) => void escaped.push(reason);

  beforeEach(() => {
    addressed.length = 0;
    opened.length = 0;
    said.length = 0;
    invalidated.length = 0;
    escaped.length = 0;
    refusal = null;
    answer = undefined;
    copies = folderOf("Lucky");
    bodies.length = 0;
    runner.on("unhandledRejection", catchEscaped);
  });
  afterEach(() => {
    runner.off("unhandledRejection", catchEscaped);
  });

  it("reads the copies and deletes by the staged medium its card serves, never by its title", async () => {
    answer = { ok: true };
    await confirm("Lucky");
    expect(addressed).toEqual([
      "GET /api/v1/staging/media/staged-Lucky/copies",
      "DELETE /api/v1/staging/media/staged-Lucky",
    ]);
  });

  it("sends one deletion for two clicks, and says it is under way to a tap meanwhile", async () => {
    let release = () => {};
    answering = new Promise((settle) => { release = settle; });
    await confirm("Lucky");
    opened[0]?.actions.find((action) => action.tone === "danger")?.run?.();
    tap("Lucky", "staged-Lucky");
    await new Promise((settle) => setTimeout(settle, 20));

    expect(addressed.filter((one) => one.startsWith("DELETE"))).toHaveLength(1);
    expect(opened).toHaveLength(1);
    expect(said).toEqual([i18next.t("message.underWay", { act: i18next.t("verbs.acquisition.deleteStaged.confirm") })]);
    release();
    answering = null;
    await vi.waitFor(() => expect(said).toHaveLength(2));
    expect(said[1]).toBe(i18next.t("verbs.acquisition.deleteStaged.done", { title: "Lucky" }));
  });

  it("names the season that stays in the folder its card stood for", async () => {
    const folderJourneys = [{ journeyId: "tunnel-1", season: 1, episode: null }, { journeyId: "tunnel-2", season: 2, episode: null }];
    queues.push([[], { arrivals: [{ title: "Owl", mediaId: "staged-Owl", journeyId: "tunnel-2", season: 2, folderJourneys }] }]);
    copies = { ...folderOf("Owl · S02E01"), staying: [] };
    tap("Owl", "staged-Owl", "tunnel-2");
    await vi.waitFor(() => expect(opened).toHaveLength(1));
    expect(JSON.stringify(opened[0]?.body)).toContain(i18next.t("verbs.acquisition.deleteStaged.bodyLeft", { left: "S01" }));
    queues.length = 0;
    copies = folderOf("Lucky");
  });

  it("says the folder is deleted when the layer accepts", async () => {
    await confirm("Lucky");
    expect(said).toEqual([i18next.t("verbs.acquisition.deleteStaged.done", { title: "Lucky" })]);
    expect(escaped).toEqual([]);
  });

  it("says the refusal in the interface's words, and lets nothing escape the act", async () => {
    refusal = { status: 403, title: "a right this account does not hold", code: "auth.forbidden" };
    await confirm("Lucky");
    expect(escaped).toEqual([]);
    expect(said).toHaveLength(1);
    expect(said[0]).not.toBe(i18next.t("verbs.acquisition.deleteStaged.done", { title: "Lucky" }));
    expect(said[0]).toBe(i18next.t("verbs.acquisition.deleteStaged.refused", { title: "Lucky" }));
  });

  it("says the deletion is held, never done, when the outbox keeps it", async () => {
    answer = Symbol.for("test-held");
    await confirm("Lucky");
    expect(said).toEqual([i18next.t("verbs.acquisition.deleteStaged.held", { title: "Lucky" })]);
    expect(said[0]).not.toBe(i18next.t("verbs.acquisition.deleteStaged.done", { title: "Lucky" }));
    expect(invalidated).toEqual([]);
    expect(escaped).toEqual([]);
  });

  it("does not word a network error as a refusal", async () => {
    refusal = new TypeError("network down");
    await confirm("Lucky");
    expect(escaped).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.acquisition.deleteStaged.failed", { title: "Lucky" })]);
    expect(said[0]).not.toBe(i18next.t("verbs.acquisition.deleteStaged.refused", { title: "Lucky" }));
    // NEVER HELD, AND NO ANSWER: the request may have been delivered, so the reads are asked again.
    expect(invalidated.length).toBeGreaterThan(0);
  });

  it("says a refusal in the words of its code, not the fallback", async () => {
    refusal = { status: 403, title: "a right this account does not hold", code: "right.missing", params: {} };
    await confirm("Lucky");
    expect(said).toEqual([i18next.t("refusals.right.missing")]);
  });

  /**
   * The sentence the confirmation says the folder's case in.
   *
   * @returns Its text.
   */
  const caseSaid = () => {
    const last = opened[0]?.body.at(-1) as { runs?: { text: string }[] } | undefined;
    return last?.runs?.at(-1)?.text;
  };

  it("reads the case of and deletes the tapped card's folder, whatever folder another card of its title names", async () => {
    answer = { ok: true };
    await confirm("Severance", "bbbbbbbbbbbbbbbb");
    expect(addressed).toEqual([
      "GET /api/v1/staging/media/bbbbbbbbbbbbbbbb/copies",
      "DELETE /api/v1/staging/media/bbbbbbbbbbbbbbbb",
    ]);
  });

  it.each([
    ["a card that served no staged medium", "", undefined],
    ["a folder whose read failed", "staged-Lucky", new TypeError("network down")],
    ["a folder that cannot be read whole", "staged-Lucky", { ...folderOf("Lucky"), videos: null }],
  ])("says so and offers no deletion for %s: what would go cannot be listed", async (_which, carried, answered) => {
    if (answered !== undefined) copies = answered;
    tap("Lucky", carried);
    await vi.waitFor(() => expect(opened).toHaveLength(1));
    expect(caseSaid()).toBe(i18next.t("verbs.acquisition.deleteStaged.unread"));
    expect(opened[0]?.actions.map((action) => action.tone)).toEqual(["ghost"]);
    expect(escaped).toEqual([]);
  });

  it("says its case when the copies read answers one", async () => {
    tap("Lucky", "staged-Lucky");
    await vi.waitFor(() => expect(opened).toHaveLength(1));
    expect(caseSaid()).toBe(i18next.t("verbs.acquisition.deleteStaged.caseOnlyCopy", { title: "Lucky" }));
  });

  const E01 = { name: "Season 01/Silo.S01E01.mkv", sizeBytes: 1_000_000_000 };
  const E02 = { name: "Season 01/Silo.S01E02.mkv", sizeBytes: 2_000_000_000 };

  it("names the whole folder and every video of it, asks for exactly those, and says them", async () => {
    copies = { ...folderOf("Silo · S01E01, S01E02"), videos: [E01, E02] };
    await confirm("Silo.S01E02");
    expect(opened[0]?.heading).toBe(i18next.t("verbs.acquisition.deleteStaged.heading", { title: "Silo · S01E01, S01E02" }));
    const listed = opened[0]?.body.find((block) => block.type === "manifest");
    expect(listed).toMatchObject({ entries: [
      { text: "Silo.S01E01.mkv", value: sizeOf(E01.sizeBytes) }, { text: "Silo.S01E02.mkv", value: sizeOf(E02.sizeBytes) },
    ] });
    expect(bodies).toEqual([{ videos: [E01, E02] }]);
    expect(said).toEqual([i18next.t("verbs.acquisition.deleteStaged.done", { title: "Silo · S01E01, S01E02" })]);
  });

  it("deletes one journey's own files alone while others use the folder, and names what stays in doubt", async () => {
    copies = { ...folderOf("Silo · S04E01"), staying: ["Saison 04/Bonus.mkv"] };
    await confirm("Silo", "staged-Silo", "tunnel-4");
    expect(addressed[0]).toBe("GET /api/v1/staging/media/staged-Silo/copies?journeyId=tunnel-4");
    expect(bodies).toEqual([{ videos: ONE_VIDEO, journeyId: "tunnel-4" }]);
    const shown = JSON.stringify(opened[0]?.body);
    expect(shown).toContain(i18next.t("verbs.acquisition.deleteStaged.ownAfter"));
    expect(shown).toContain(i18next.t("verbs.acquisition.deleteStaged.caseOnlyOwn"));
    expect(shown).toContain("Bonus.mkv");
  });

  it("offers nothing where the folder holds another account's files, and says it does", async () => {
    copies = { ...folderOf("Silo"), case: "unknown", videos: null, holdsOthers: true };
    tap("Silo", "staged-Silo");
    await vi.waitFor(() => expect(opened).toHaveLength(1));
    expect(caseSaid()).toBe(i18next.t("verbs.acquisition.stagedRemoval.holdsOthers"));
    expect(opened[0]?.actions.map((action) => action.tone)).toEqual(["ghost"]);
  });

  it.each([
    ["the folder left the staging", "staging.folder_gone", "verbs.acquisition.stagedRemoval.gone", true],
    ["it is not where its card says, renamed maybe", "media.not_found", "verbs.acquisition.stagedRemoval.notThere", true],
    ["its directory cannot be read", "staging.unreadable", "refusals.staging.unreadable", false],
  ])("says what the read met, never « try again », and reads an absent one's card again: %s", async (_what, code, sentence, again) => {
    copies = { status: 404, title: "no staged medium", code, params: {} };
    tap("Lucky", "staged-Lucky");
    await vi.waitFor(() => expect(opened).toHaveLength(1));
    expect(caseSaid()).toBe(i18next.t(sentence, { title: "Lucky" }));
    expect(i18next.exists(sentence)).toBe(true);
    expect(invalidated.length > 0).toBe(again);
    expect(opened[0]?.actions.map((action) => action.tone)).toEqual(["ghost"]);
  });

  it("folds a long list, and every video of it is there", async () => {
    const videos = Array.from({ length: 9 }, (_, at) => ({ name: `Silo.S01E0${at + 1}.mkv`, sizeBytes: 1 }));
    copies = { ...folderOf("Silo · S01E01-E09"), videos };
    await confirm("Silo");
    const listed = opened[0]?.body.find((block) => block.type === "manifest");
    if (listed?.type !== "manifest") throw new Error("nothing is listed");
    expect([...listed.entries, ...(listed.folded?.entries ?? [])].map((one) => one.text)).toEqual(videos.map((one) => one.name));
    expect(listed.folded?.entries).toHaveLength(4);
  });
});
